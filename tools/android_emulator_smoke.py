import base64
import json
import re
import socket
import ssl
import subprocess
import tempfile
import threading
import time
import xml.etree.ElementTree as ET
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path


ANDROID_HOME = Path(__import__("os").environ["ANDROID_HOME"])
ADB = str(ANDROID_HOME / "platform-tools" / "adb")
ANDROID_BUILD_TOOLS = ANDROID_HOME / "build-tools"
FIXTURES = Path(__file__).parent / "emulator-fixtures"
AUTH_PORT = 18444
TEST_EMAIL = "tester@example.test"
TEST_PASSWORD = "CIpassword1"
NETWORK_ERROR_TEXT = (
    "Backend konnte nicht sicher erreicht werden",
    "The backend could not be reached securely",
)
PACKAGE_MANAGER_TRANSIENT_ERRORS = (
    "broken pipe",
    "failure calling service package",
    "can't find service: package",
    "could not access the package manager",
    "package manager has died",
    "deadobjectexception",
    "device offline",
    "device not found",
    "connection reset",
    "timed out",
    "packagemanagerinternal",
    "storagemanagerservice.allocatebytes",
    "storagemanager.getvolumes()",
)


def run_adb(*args, timeout=30):
    return subprocess.run(
        [ADB, *args],
        capture_output=True,
        text=True,
        timeout=timeout,
        check=False,
    )


def adb(*args, timeout=30):
    result = run_adb(*args, timeout=timeout)
    if result.returncode:
        raise subprocess.CalledProcessError(
            result.returncode,
            [ADB, *args],
            output=result.stdout,
            stderr=result.stderr,
        )
    return result.stdout.strip()


def parse_apk_launch_target(badging):
    package = re.search(r"(?m)^package: name='([^']+)'", badging)
    activity = re.search(r"(?m)^launchable-activity: name='([^']+)'", badging)
    if package is None or activity is None:
        raise AssertionError(f"APK manifest has no application ID or launcher activity:\n{badging}")
    package_name = package.group(1)
    activity_name = activity.group(1)
    if activity_name.startswith("."):
        activity_name = f"{package_name}{activity_name}"
    elif "." not in activity_name:
        activity_name = f"{package_name}.{activity_name}"
    return package_name, activity_name


def resolve_apk_launch_target(apk):
    tools = sorted(
        (path for path in ANDROID_BUILD_TOOLS.glob("*/aapt") if path.is_file()),
        key=lambda path: tuple(int(part) for part in re.findall(r"\d+", path.parent.name)),
    )
    if not tools:
        raise AssertionError(f"Android build-tools aapt was not found under {ANDROID_BUILD_TOOLS}")
    result = subprocess.run(
        [str(tools[-1]), "dump", "badging", str(apk)],
        capture_output=True,
        text=True,
        timeout=30,
        check=True,
    )
    return parse_apk_launch_target(result.stdout)


def package_diagnostics(package):
    diagnostics = []
    for label, args in (
        ("adb state", ("get-state",)),
        ("boot completed", ("shell", "getprop", "sys.boot_completed")),
        ("user CE available", ("shell", "getprop", "sys.user.0.ce_available")),
        ("installed APK", ("shell", "pm", "path", package)),
        ("package state", ("shell", "dumpsys", "package", package)),
    ):
        try:
            result = run_adb(*args, timeout=10)
            output = (result.stdout + "\n" + result.stderr).strip()
            if label == "package state":
                output = output[:600]
            diagnostics.append(f"{label} (exit {result.returncode}): {output or '<no output>'}")
        except (OSError, subprocess.SubprocessError) as exc:
            diagnostics.append(f"{label}: {exc}")
    return "; ".join(diagnostics)


def clear_app_data(package, attempts=3):
    for attempt in range(attempts):
        try:
            result = run_adb("shell", "pm", "clear", package, timeout=30)
            output = f"{result.stdout}\n{result.stderr}".strip()
            if result.returncode == 0 and result.stdout.strip() == "Success":
                return
            returncode = result.returncode
        except subprocess.TimeoutExpired as exc:
            stdout, stderr = (
                value.decode("utf-8", errors="replace")
                if isinstance(value, bytes)
                else value or ""
                for value in (exc.stdout, exc.stderr)
            )
            output = f"timed out after {exc.timeout}s\n{stdout}\n{stderr}".strip()
            returncode = "timeout"

        diagnostics = package_diagnostics(package)
        diagnostic_text = diagnostics.lower()
        transient = any(
            error in output.lower() for error in PACKAGE_MANAGER_TRANSIENT_ERRORS
        ) or (
            returncode == 224
            and not output
            and "adb state (exit 0): device" in diagnostic_text
            and "boot completed (exit 0): 1" in diagnostic_text
            and "user ce available (exit 0): true" in diagnostic_text
            and "installed apk (exit 0): package:" in diagnostic_text
        )
        message = (
            f"pm clear attempt {attempt + 1} failed for {package} "
            f"(exit {returncode}): {output or '<no output>'}; {diagnostics}"
        )
        print(message, flush=True)
        if not transient or attempt + 1 == attempts:
            raise AssertionError(message)
        time.sleep(2)


def verify_package_installed(package, attempts=3):
    for attempt in range(attempts):
        try:
            result = run_adb("shell", "pm", "path", package, timeout=15)
            output = f"{result.stdout}\n{result.stderr}".strip()
            returncode = result.returncode
            if returncode == 0 and result.stdout.strip().startswith("package:"):
                return
        except subprocess.TimeoutExpired as exc:
            stdout, stderr = (
                value.decode("utf-8", errors="replace")
                if isinstance(value, bytes)
                else value or ""
                for value in (exc.stdout, exc.stderr)
            )
            output = f"timed out after {exc.timeout}s\n{stdout}\n{stderr}".strip()
            returncode = "timeout"

        diagnostics = package_diagnostics(package)
        transient = any(
            error in output.lower() for error in PACKAGE_MANAGER_TRANSIENT_ERRORS
        )
        message = (
            f"APK package {package} is not installed "
            f"(verification attempt {attempt + 1}, exit {returncode}): "
            f"{output or '<no output>'}; {diagnostics}"
        )
        print(message, flush=True)
        if not transient or attempt + 1 == attempts:
            raise AssertionError(message)
        time.sleep(2)


def verify_installed_launcher(package, manifest_activity):
    verify_package_installed(package)
    return resolve_installed_launcher(package, manifest_activity)


def install_apk(apk, package, attempts=6):
    for attempt in range(attempts):
        try:
            # Alternate to the legacy installer when streamed installs hit
            # a not-yet-ready storage/package service.
            install_args = ("install", "-r") + (
                ("--no-streaming",) if attempt % 2 else ()
            )
            result = run_adb(*install_args, str(apk), timeout=120)
            output = f"{result.stdout}\n{result.stderr}".strip()
            returncode = result.returncode
            if returncode == 0 and "success" in result.stdout.lower():
                return
        except subprocess.TimeoutExpired as exc:
            stdout, stderr = (
                value.decode("utf-8", errors="replace")
                if isinstance(value, bytes)
                else value or ""
                for value in (exc.stdout, exc.stderr)
            )
            output = f"timed out after {exc.timeout}s\n{stdout}\n{stderr}".strip()
            returncode = "timeout"

        diagnostics = package_diagnostics(package)
        transient = any(
            error in output.lower() for error in PACKAGE_MANAGER_TRANSIENT_ERRORS
        )
        message = (
            f"APK install attempt {attempt + 1} failed for {package} "
            f"(exit {returncode}): {output or '<no output>'}; {diagnostics}"
        )
        print(message, flush=True)
        if not transient or attempt + 1 == attempts:
            raise AssertionError(message)
        time.sleep(5 * (attempt + 1))


def resolve_installed_launcher(package, manifest_activity, attempts=5):
    base = (
        "-a",
        "android.intent.action.MAIN",
        "-c",
        "android.intent.category.LAUNCHER",
        "-p",
        package,
    )
    # resolve-activity can report "No activity found" on newer Android releases
    # even when the launcher is registered, so rotate through query-activities and the package dump on retries.
    variants = (
        ("shell", "cmd", "package", "resolve-activity", "--brief", "--user", "0", *base),
        ("shell", "cmd", "package", "query-activities", "--brief", "--user", "0", *base),
        ("shell", "dumpsys", "package", package),
    )
    for attempt in range(attempts):
        args = variants[attempt % len(variants)]
        try:
            result = run_adb(*args, timeout=15)
            output = f"{result.stdout}\n{result.stderr}".strip()
            returncode = result.returncode
            stdout = result.stdout
        except subprocess.TimeoutExpired as exc:
            stdout, stderr = (
                value.decode("utf-8", errors="replace")
                if isinstance(value, bytes)
                else value or ""
                for value in (exc.stdout, exc.stderr)
            )
            output = f"timed out after {exc.timeout}s\n{stdout}\n{stderr}".strip()
            returncode = "timeout"
        component = re.search(
            rf"(?m)^\s*{re.escape(package)}/([^\s]+)\s*$",
            stdout,
        ) or re.search(
            rf"(?m)^\s*\w+ {re.escape(package)}/(\S+) filter \w+\s*\n"
            r'\s*Action: "android\.intent\.action\.MAIN"\s*\n'
            r'\s*Category: "android\.intent\.category\.LAUNCHER"',
            stdout,
        )
        if returncode == 0 and component is not None:
            activity = component.group(1)
            if activity.startswith("."):
                activity = f"{package}{activity}"
            elif "." not in activity:
                activity = f"{package}.{activity}"
            if activity != manifest_activity:
                raise AssertionError(
                    f"Installed launcher for {package} is {activity}, "
                    f"but the APK manifest declares {manifest_activity}; "
                    f"{package_diagnostics(package)}"
                )
            return activity

        diagnostics = package_diagnostics(package)
        transient = (
            any(error in output.lower() for error in PACKAGE_MANAGER_TRANSIENT_ERRORS)
            or "no activit" in output.lower()
            or (returncode == 0 and not output)
            or (returncode == 0 and args == variants[2])
        )
        message = (
            f"Installed launcher resolution attempt {attempt + 1} failed for {package} "
            f"(exit {returncode}): {output or '<no output>'}; {diagnostics}"
        )
        print(message, flush=True)
        if not transient or attempt + 1 == attempts:
            raise AssertionError(message)
        time.sleep(2)


def wait_for_activity_service(timeout=90):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        try:
            result = run_adb("shell", "cmd", "activity", "get-current-user", timeout=10)
            if result.returncode == 0 and result.stdout.strip().isdigit():
                return True
        except (subprocess.SubprocessError, OSError):
            pass
        time.sleep(3)
    return False


def start_activity(package, main_activity, attempts=8, recover=None):
    # am can fail transiently right after install/pm clear while the system settles.
    for attempt in range(attempts):
        try:
            result = subprocess.run(
                [ADB, "shell", "am", "start", "-W", "-n", f"{package}/{main_activity}"],
                capture_output=True,
                text=True,
                timeout=60,
            )
            output = f"{result.stdout}\n{result.stderr}"
            if (
                result.returncode == 0
                and "Error" not in output
                and "Status: timeout" not in output
            ):
                print(f"Activity start succeeded for {package}/{main_activity}: {output.strip()}", flush=True)
                return
        except subprocess.TimeoutExpired as exc:
            stdout, stderr = (
                value.decode("utf-8", errors="replace") if isinstance(value, bytes) else value or ""
                for value in (exc.stdout, exc.stderr)
            )
            output = f"timed out after {exc.timeout}s\n{stdout}\n{stderr}"
        print(f"am start attempt {attempt + 1} failed: {output.strip()}", flush=True)
        if attempt + 1 < attempts and (
            "broken pipe" in output.lower()
            or "failure calling service" in output.lower()
            or "can't find service: activity" in output.lower()
        ):
            # system_server is restarting; wait for the activity service instead of retrying blindly.
            print(f"Activity service ready: {wait_for_activity_service()}", flush=True)
        if recover is not None and attempt + 1 < attempts and "does not exist" in output:
            # A system_server restart can leave the package unloadable; reinstall it.
            try:
                recover()
            except (AssertionError, subprocess.SubprocessError, OSError) as exc:
                print(f"Recovery reinstall failed: {exc}", flush=True)
        try:
            adb("shell", "input", "keyevent", "KEYCODE_HOME")
        except (subprocess.SubprocessError, OSError) as exc:
            print(f"HOME keyevent failed: {exc}", flush=True)
        time.sleep(3)
    raise AssertionError(f"Could not start {package}/{main_activity}: {output.strip()}")


class HttpsProbeServer:
    def __init__(self, certificate, private_key):
        context = ssl.create_default_context(ssl.Purpose.CLIENT_AUTH)
        context.minimum_version = ssl.TLSVersion.TLSv1_2
        context.load_cert_chain(certificate, private_key)
        self.context = context
        self.connections = 0
        self.server = socket.socket()
        self.server.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        self.server.bind(("127.0.0.1", 18443))
        self.server.listen()
        self.server.settimeout(0.5)
        self.thread = threading.Thread(target=self._serve, daemon=True)

    def start(self):
        self.thread.start()

    def _serve(self):
        while True:
            try:
                connection, _ = self.server.accept()
            except socket.timeout:
                continue
            except OSError:
                return
            self.connections += 1
            with connection:
                try:
                    with self.context.wrap_socket(connection, server_side=True) as secure_connection:
                        secure_connection.recv(4096)
                        body = b'{"status":"ready"}'
                        secure_connection.sendall(
                            b"HTTP/1.1 200 OK\r\n"
                            b"Content-Type: application/json\r\n"
                            b"Content-Length: 18\r\n"
                            b"Connection: close\r\n\r\n"
                            + body
                        )
                except (OSError, ssl.SSLError):
                    pass

    def close(self):
        self.server.close()
        self.thread.join(timeout=2)


class AccountProbeServer:
    """Account server on localhost with the Supabase password/refresh/logout contract; counts what the apps do."""

    def __init__(self, certificate, private_key):
        outer = self
        self.app_area = "niknolig"
        self.grants = []
        self.logouts = 0

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *args):
                pass

            def do_POST(self):
                body = self.rfile.read(int(self.headers.get("Content-Length", "0")))
                if self.path.startswith("/auth/v1/logout"):
                    outer.logouts += 1
                    self.send_response(204)
                    self.send_header("Content-Length", "0")
                    self.end_headers()
                    return
                grant = self.path.partition("grant_type=")[2]
                payload = json.loads(body or b"{}")
                outer.grants.append(grant)
                if grant == "password" and payload.get("password") != TEST_PASSWORD:
                    return self._json(400, {"error_code": "invalid_credentials"})
                if grant == "refresh_token" and payload.get("refresh_token") != "ci-refresh-token":
                    return self._json(400, {"error_code": "refresh_token_not_found"})
                if grant not in ("password", "refresh_token"):
                    return self._json(400, {"error_code": "bad_grant"})
                self._json(200, {"access_token": outer.fake_jwt(), "refresh_token": "ci-refresh-token"})

            def _json(self, status, payload):
                data = json.dumps(payload).encode()
                self.send_response(status)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)

        context = ssl.create_default_context(ssl.Purpose.CLIENT_AUTH)
        context.minimum_version = ssl.TLSVersion.TLSv1_2
        context.load_cert_chain(certificate, private_key)
        self.httpd = ThreadingHTTPServer(("127.0.0.1", AUTH_PORT), Handler)
        self.httpd.socket = context.wrap_socket(self.httpd.socket, server_side=True)
        self.thread = threading.Thread(target=self.httpd.serve_forever, daemon=True)

    def fake_jwt(self):
        def part(value):
            return base64.urlsafe_b64encode(json.dumps(value).encode()).rstrip(b"=").decode()

        claims = {"exp": int(time.time()) + 3600, "app_metadata": {"app_area": self.app_area}}
        return f"{part({'alg': 'none'})}.{part(claims)}.signature"

    def start(self):
        self.thread.start()

    def close(self):
        self.httpd.shutdown()
        self.httpd.server_close()
        self.thread.join(timeout=2)


# /sdcard is a FUSE mount that can drop (ENOTCONN) while vold remounts storage
# after boot; /data/local/tmp is shell-writable and unaffected.
DUMP_PATH = "/data/local/tmp/window.xml"


def hierarchy(attempts=6):
    for attempt in range(attempts):
        reading_dump = False
        try:
            subprocess.run(
                [ADB, "shell", "rm", "-f", DUMP_PATH],
                check=False,
                timeout=15,
                capture_output=True,
            )
            adb("shell", "uiautomator", "dump", DUMP_PATH, timeout=30)
            reading_dump = True
            return ET.fromstring(adb("exec-out", "cat", DUMP_PATH))
        except subprocess.TimeoutExpired as exc:
            failure = exc
            transient = True
            message = f"UI hierarchy attempt {attempt + 1} timed out: {exc}"
        except subprocess.CalledProcessError as exc:
            failure = exc
            output = "\n".join(value for value in (exc.stdout, exc.stderr) if value)
            transient = (
                (reading_dump and "no such file or directory" in output.lower())
                or exc.returncode == 137
                or any(
                    error in output.lower()
                    for error in (
                        "deadobjectexception",
                        "error while registering uitestautomationservice",
                    )
                )
            )
            message = (
                f"UI hierarchy attempt {attempt + 1} failed "
                f"(exit {exc.returncode}): {output or exc}"
            )
        except ET.ParseError as exc:
            failure = exc
            transient = True
            message = f"UI hierarchy attempt {attempt + 1} returned invalid XML: {exc}"

        print(message, flush=True)
        if not transient or attempt + 1 == attempts:
            raise AssertionError(message) from failure
        time.sleep(2 + 2 * attempt)


def screen_size():
    match = re.findall(r"(\d+)x(\d+)", adb("shell", "wm", "size"))
    if not match:
        raise AssertionError("Could not determine emulator display size")
    return tuple(map(int, match[-1]))


def visible_node(resource_id):
    width, height = screen_size()
    suffix = f":id/{resource_id}"
    for node in hierarchy().iter("node"):
        if not node.get("resource-id", "").endswith(suffix):
            continue
        bounds = re.fullmatch(r"\[(\d+),(\d+)\]\[(\d+),(\d+)\]", node.get("bounds", ""))
        if bounds is None:
            continue
        left, top, right, bottom = map(int, bounds.groups())
        x, y = (left + right) // 2, (top + bottom) // 2
        if 0 <= x < width and 0 <= y < height and node.get("enabled", "true") == "true":
            return x, y, node
    return None


def tap(resource_id):
    width, height = screen_size()
    for start_y, end_y in (
        (height * 4 // 5, height // 3),
        (height // 3, height * 4 // 5),
    ):
        for _ in range(10):
            target = visible_node(resource_id)
            if target is not None:
                x, y, _ = target
                adb("shell", "input", "tap", str(x), str(y))
                time.sleep(0.5)
                return
            adb(
                "shell",
                "input",
                "swipe",
                str(width // 2),
                str(start_y),
                str(width // 2),
                str(end_y),
                "350",
            )
            time.sleep(0.2)
    raise AssertionError(f"Could not find visible, enabled control {resource_id}")


def wait_for_text(*expected, timeout=15):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        text = " ".join(
            value
            for node in hierarchy().iter("node")
            for value in (node.get("text", ""), node.get("content-desc", ""))
            if value
        )
        if any(value in text for value in expected):
            return text
        time.sleep(0.5)
    raise AssertionError(f"Expected UI text not found: {expected}")


def tap_until_text(resource_id, *expected, status_resource_id=None, attempts=3):
    failure = None
    for _ in range(attempts):
        try:
            tap(resource_id)
            if status_resource_id is not None:
                tap(status_resource_id)
            return wait_for_text(*expected, timeout=3)
        except AssertionError as exc:
            failure = exc
    raise failure


def wait_for_input_text(resource_id, expected, timeout=15):
    deadline = time.monotonic() + timeout
    suffix = f":id/{resource_id}"
    while time.monotonic() < deadline:
        for node in hierarchy().iter("node"):
            if (
                node.get("resource-id", "").endswith(suffix)
                and node.get("text") == expected
            ):
                return
        time.sleep(0.5)
    raise AssertionError(f"Expected {resource_id} to contain {expected!r}")


def wait_for_node(resource_id, timeout=20):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        node = visible_node(resource_id)
        if node is not None:
            return node
        time.sleep(0.5)
    raise AssertionError(f"Control {resource_id} did not appear")


def type_into(resource_id, value):
    tap(resource_id)
    adb("shell", "input", "text", value)
    adb("shell", "input", "keyevent", "KEYCODE_BACK")


def sign_in(package, accounts):
    wait_for_node("login_submit")
    wait_for_node("login_password")
    if wait_for_node("login_password")[2].get("password") != "true":
        raise AssertionError(f"{package} password is not masked by default")
    type_into("login_email", TEST_EMAIL)
    type_into("login_password", "wrong-password")
    tap("login_password_toggle")
    if wait_for_node("login_password")[2].get("password") == "true":
        raise AssertionError(f"{package} password was not revealed by the toggle")
    tap("login_password_toggle")
    if wait_for_node("login_password")[2].get("password") != "true":
        raise AssertionError(f"{package} password was not hidden again")
    tap("login_submit")
    wait_for_text("E-Mail oder Passwort", "Email or password", timeout=20)
    if visible_node("assistant_button") is not None:
        raise AssertionError(f"{package} unlocked features with wrong credentials")
    tap("login_password")
    adb("shell", "input", "keyevent", "KEYCODE_MOVE_END")
    for _ in range(len("wrong-password")):
        adb("shell", "input", "keyevent", "KEYCODE_DEL")
    adb("shell", "input", "text", TEST_PASSWORD)
    adb("shell", "input", "keyevent", "KEYCODE_BACK")
    tap("login_submit")
    wait_for_node("assistant_button", timeout=30)
    if "password" not in accounts.grants:
        raise AssertionError(f"{package} never asked the account server to sign in")


def has_resumed_activity(activity_state, package):
    return re.search(
        rf"(?m)^\s*(?:mResumedActivity|topResumedActivity)\s*[:=]\s*"
        rf"ActivityRecord\{{[^\n]*\b{re.escape(package)}/",
        activity_state,
    ) is not None


def wait_for_resumed_activity(package, attempts=5):
    for attempt in range(attempts):
        try:
            result = run_adb("shell", "dumpsys", "activity", "activities", timeout=15)
        except subprocess.TimeoutExpired as exc:
            message = (
                f"Activity readiness attempt {attempt + 1} timed out for {package}: {exc}"
            )
        else:
            if result.returncode == 0 and has_resumed_activity(result.stdout, package):
                return
            output = result.stdout.strip()
            message = (
                f"Activity readiness attempt {attempt + 1} failed for {package} "
                f"(exit {result.returncode}): {output[:800] or result.stderr.strip() or '<no output>'}"
            )
        print(message, flush=True)
        if attempt + 1 == attempts:
            raise AssertionError(f"{message}; {package_diagnostics(package)}")
        time.sleep(2)


def wake_and_unlock_device(attempts=10):
    adb("shell", "input", "keyevent", "KEYCODE_WAKEUP")
    adb("shell", "wm", "dismiss-keyguard")
    for _ in range(attempts):
        state = adb("shell", "dumpsys", "window", "policy")
        keyguard = re.search(
            r"(?m)^(?P<indent>[ \t]*)KeyguardServiceDelegate\r?\n"
            r"(?P<state>(?:(?P=indent)[ \t]+[^\n]*\n?)+)",
            state,
        )
        if keyguard:
            showing = re.findall(
                r"(?m)^[ \t]*(?:showing|mIsShowing)=(true|false)[ \t]*\r?$",
                keyguard["state"],
            )
            if showing and all(value == "false" for value in showing):
                return
        time.sleep(1)
    raise AssertionError("Android keyguard remained visible after dismiss request")


def test_app(apk, brand, server, accounts, app_area):
    accounts.app_area = app_area
    package, main_activity = resolve_apk_launch_target(apk)
    print(
        f"Testing {apk}: applicationId={package}, launcherActivity={main_activity}",
        flush=True,
    )
    install_apk(apk, package)
    verify_package_installed(package)
    clear_app_data(package)
    main_activity = verify_installed_launcher(package, main_activity)
    package_state = adb("shell", "dumpsys", "package", package)
    if re.search(
        r"(?m)^\s*android\.permission\.INTERNET:\s+granted=true(?:,|$)",
        package_state,
    ) is None:
        raise AssertionError(f"{package} INTERNET is not granted")

    wake_and_unlock_device()
    start_activity(package, main_activity, recover=lambda: install_apk(apk, package))
    wait_for_resumed_activity(package)
    wait_for_text(brand)
    sign_in(package, accounts)

    tap("assistant_button")
    tap_until_text(
        "assistant_request_button",
        "Bitte gib zuerst",
        "Enter a term",
        status_resource_id="assistant_request_status",
    )
    tap("assistant_close_button")

    tap("learning_profile_button")
    switch = visible_node("learning_enabled_switch")
    if switch is None:
        tap("learning_enabled_switch")
        switch = visible_node("learning_enabled_switch")
    else:
        _, _, node = switch
        if node.get("checked") != "true":
            tap("learning_enabled_switch")
    switch = visible_node("learning_enabled_switch")
    if switch is None or switch[2].get("checked") != "true":
        raise AssertionError(f"{package} could not enable the learning profile")

    tap("session_summary_input")
    adb("shell", "input", "text", "CIemulatorcheck")
    adb("shell", "input", "keyevent", "KEYCODE_BACK")
    tap("save_session_summary_button")
    wait_for_text("Zusammenfassung lokal gespeichert", "Summary saved locally")

    adb("shell", "input", "keyevent", "KEYCODE_BACK")
    adb("shell", "am", "force-stop", package)
    refreshes = accounts.grants.count("refresh_token")
    start_activity(package, main_activity)
    wait_for_node("assistant_button", timeout=30)
    if accounts.grants.count("refresh_token") <= refreshes:
        raise AssertionError(f"{package} did not restore the stored session")
    tap("learning_profile_button")
    wait_for_input_text("session_summary_input", "CIemulatorcheck")

    adb("shell", "input", "keyevent", "KEYCODE_BACK")
    tap("support_contact_button")
    previous_connections = server.connections
    tap("support_check_ai")
    wait_for_text(*NETWORK_ERROR_TEXT, timeout=20)
    deadline = time.monotonic() + 5
    while server.connections == previous_connections and time.monotonic() < deadline:
        time.sleep(0.1)
    if server.connections <= previous_connections:
        raise AssertionError(f"{package} did not reach the local HTTPS test endpoint")

    adb("shell", "input", "keyevent", "KEYCODE_BACK")
    logouts = accounts.logouts
    tap("sign_out_button")
    wait_for_node("login_submit")
    deadline = time.monotonic() + 10
    while accounts.logouts == logouts and time.monotonic() < deadline:
        time.sleep(0.2)
    if accounts.logouts == logouts:
        raise AssertionError(f"{package} did not revoke the session on sign-out")
    adb("shell", "am", "force-stop", package)
    start_activity(package, main_activity)
    wait_for_node("login_submit")
    if visible_node("assistant_button") is not None:
        raise AssertionError(f"{package} restored a session after sign-out")

    activity_state = adb("shell", "dumpsys", "activity", "activities")
    if not has_resumed_activity(activity_state, package):
        raise AssertionError(f"{package} has no resumed or top-resumed activity")
    print(f"{package}: app start, assistant, profile persistence, INTERNET, HTTPS failure handling passed")


def main():
    with tempfile.TemporaryDirectory(prefix="android-emulator-smoke-") as directory:
        certificate = Path(directory) / "probe.crt"
        private_key = Path(directory) / "probe.key"
        subprocess.run(
            [
                "openssl",
                "req",
                "-x509",
                "-newkey",
                "rsa:2048",
                "-nodes",
                "-days",
                "1",
                "-subj",
                "/CN=emulator-network-probe.invalid",
                "-keyout",
                str(private_key),
                "-out",
                str(certificate),
            ],
            check=True,
            capture_output=True,
        )
        server = HttpsProbeServer(certificate, private_key)
        server.start()
        accounts = AccountProbeServer(FIXTURES / "auth-probe.crt", FIXTURES / "auth-probe.key")
        accounts.start()
        try:
            niknolig_apk = next(
                Path("apps/niknolig/build/outputs/apk/debug").glob("*.apk")
            )
            test_app(
                niknolig_apk,
                "NIKNOLIG",
                server,
                accounts,
                "niknolig",
            )
            defense_apk = next(
                Path("apps/niknolig-defense/build/outputs/apk/debug").glob("*.apk")
            )
            test_app(
                defense_apk,
                "NIKNOLIG Defense",
                server,
                accounts,
                "niknolig-defense",
            )
        finally:
            accounts.close()
            server.close()


if __name__ == "__main__":
    main()
