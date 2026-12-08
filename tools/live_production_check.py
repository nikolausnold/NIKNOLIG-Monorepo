"""Live production integration check for the NIKNOLIG backend and both Supabase projects.

Runs only from an authorized workflow. Configuration comes from the environment; secret values are never
printed. A check is reported as PASS only when it ran against the live system; missing configuration or
credentials is reported as FAIL (required) or NOT_VERIFIED (optional authenticated checks), never as success.
"""
from __future__ import annotations

import base64
import json
import os
import sys
import urllib.error
import urllib.request
from dataclasses import dataclass, field

TIMEOUT = 20
APPS = {
    "niknolig": "NIKNOLIG",
    "niknolig-defense": "NIKNOLIG_DEFENSE",
}


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        return None


_opener = urllib.request.build_opener(_NoRedirect)


def request(method: str, url: str, headers=None, body=None):
    if not url.startswith("https://"):
        raise ValueError("HTTPS required")
    data = json.dumps(body).encode() if body is not None else None
    hdrs = dict(headers or {})
    if data is not None:
        hdrs["Content-Type"] = "application/json"
    req = urllib.request.Request(url, data=data, headers=hdrs, method=method)
    try:
        with _opener.open(req, timeout=TIMEOUT) as resp:
            status, raw = resp.status, resp.read(65536)
    except urllib.error.HTTPError as exc:
        status, raw = exc.code, exc.read(65536)
    try:
        return status, json.loads(raw.decode() or "null")
    except ValueError:
        return status, None


def jwt_claims(token: str) -> dict:
    payload = token.split(".")[1]
    payload += "=" * (-len(payload) % 4)
    return json.loads(base64.urlsafe_b64decode(payload))


@dataclass
class Report:
    results: list = field(default_factory=list)

    def add(self, name: str, status: str, detail: str = ""):
        self.results.append({"check": name, "status": status, "detail": detail})
        print(f"{status:12} {name}" + (f" - {detail}" if detail else ""))

    def check(self, name: str, fn):
        try:
            ok, detail = fn()
        except Exception as exc:  # network/TLS/DNS failures must fail the run, without leaking URLs
            self.add(name, "FAIL", type(exc).__name__)
            return False
        self.add(name, "PASS" if ok else "FAIL", detail)
        return ok

    @property
    def failed(self) -> bool:
        return any(r["status"] == "FAIL" for r in self.results)


def check_backend(report: Report, base: str):
    base = base.rstrip("/")
    report.check("backend live", lambda: _expect(request("GET", f"{base}/health/live"), 200, {"status": "live"}))
    report.check("backend ready", lambda: _expect(request("GET", f"{base}/health/ready"), 200, {"status": "ready"}))


def _expect(response, status, body=None):
    got_status, got_body = response
    ok = got_status == status and (body is None or got_body == body)
    return ok, f"HTTP {got_status}"


def check_app(report: Report, app: str, base: str, auth_url: str, auth_key: str, creds):
    base, auth_url = base.rstrip("/"), auth_url.rstrip("/")
    key_hdr = {"apikey": auth_key}

    def anon_key():
        role = jwt_claims(auth_key).get("role") if auth_key.count(".") == 2 else "publishable"
        return role in ("anon", "publishable"), f"role={role}"

    report.check(f"{app}: auth key is public (not service role)", anon_key)

    def settings():
        status, body = request("GET", f"{auth_url}/auth/v1/settings", key_hdr)
        if status != 200 or not isinstance(body, dict):
            return False, f"HTTP {status}"
        problems = []
        if not body.get("external", {}).get("email"):
            problems.append("email provider disabled")
        if body.get("disable_signup"):
            problems.append("signup disabled")
        if body.get("mailer_autoconfirm"):
            problems.append("email confirmation disabled")
        return not problems, "; ".join(problems) or "email signup with confirmation enabled"

    report.check(f"{app}: supabase signup/confirmation settings", settings)

    def jwks():
        status, body = request("GET", f"{auth_url}/auth/v1/.well-known/jwks.json", key_hdr)
        return status == 200 and bool(body and body.get("keys")), f"HTTP {status}"

    report.check(f"{app}: supabase JWKS published", jwks)

    def recover():
        # Malformed address: proves the recovery endpoint is live without sending any email.
        status, _ = request("POST", f"{auth_url}/auth/v1/recover", key_hdr, {"email": "not-an-email"})
        return status in (400, 422), f"HTTP {status}"

    report.check(f"{app}: password recovery endpoint reachable", recover)

    ai_body = {"app": app, "feature": "support", "prompt": "Hallo"}
    report.check(f"{app}: session rejects anonymous", lambda: _expect(request("GET", f"{base}/v1/session"), 401))
    report.check(f"{app}: AI rejects anonymous", lambda: _expect(request("POST", f"{base}/v1/ai/support", None, ai_body), 401))

    if not creds:
        for name in ("user sign-in", "backend session", "AI answer"):
            report.add(f"{app}: {name}", "NOT_VERIFIED", "no production test account configured")
        return

    email, password = creds

    def sign_in():
        status, body = request("POST", f"{auth_url}/auth/v1/token?grant_type=password", key_hdr,
                               {"email": email, "password": password})
        token = body.get("access_token") if isinstance(body, dict) else None
        sign_in.token = token
        return bool(token), f"HTTP {status}"

    sign_in.token = None
    if not report.check(f"{app}: user sign-in", sign_in):
        return
    token = sign_in.token
    auth = {"Authorization": f"Bearer {token}"}
    report.check(f"{app}: backend session", lambda: _session(base, auth, app))

    def ai():
        status, body = request("POST", f"{base}/v1/ai/support", auth, ai_body)
        ok = status == 200 and isinstance(body, dict) and bool(body.get("text"))
        code = body.get("error", {}).get("code") if isinstance(body, dict) and status != 200 else ""
        return ok, f"HTTP {status} {code}".strip()

    report.check(f"{app}: AI answer via backend", ai)


def _session(base, auth, app):
    status, body = request("GET", f"{base}/v1/session", auth)
    return status == 200 and body == {"authenticated": True, "appArea": app}, f"HTTP {status}"


def main() -> int:
    env = os.environ
    report = Report()
    base = env.get("NIKNOLIG_BACKEND_URL", "")
    if not base:
        report.add("configuration: NIKNOLIG_BACKEND_URL", "FAIL", "missing")
    else:
        check_backend(report, base)
    auth_urls = {}
    for app, prefix in APPS.items():
        url, key = env.get(f"{prefix}_AUTH_URL", ""), env.get(f"{prefix}_AUTH_KEY", "")
        if not (url and key):
            report.add(f"{app}: configuration", "FAIL", f"missing {prefix}_AUTH_URL/{prefix}_AUTH_KEY")
            continue
        auth_urls[app] = url.rstrip("/")
        email, password = env.get(f"{prefix}_TEST_EMAIL", ""), env.get(f"{prefix}_TEST_PASSWORD", "")
        if base:
            check_app(report, app, base, url, key, (email, password) if email and password else None)
    if len(auth_urls) == 2:
        report.check("supabase projects are separate",
                     lambda: (auth_urls["niknolig"] != auth_urls["niknolig-defense"], ""))
    with open(env.get("LIVE_REPORT", "live-production-report.json"), "w") as fh:
        json.dump(report.results, fh, indent=2)
    return 1 if report.failed else 0


if __name__ == "__main__":
    sys.exit(main())
