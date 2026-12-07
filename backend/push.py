"""Firebase Cloud Messaging delivery for the device connection API (HTTP v1).

Each app area has its own Firebase project and service account, so the two apps are registered and addressed
separately. Messages are data-only wake-ups ("something changed, synchronise now"): they never carry message
text, names or security findings, so Google never sees content; the app fetches everything over its own
authenticated device session. Delivery is best effort - the apps also synchronise periodically.

Without a valid service account for an area the sender for that area is absent and registration answers 503;
nothing is simulated.
"""

from __future__ import annotations

import json
import os
import sys
import threading
import urllib.parse
import time
import urllib.error
import urllib.request

import jwt
from cryptography.exceptions import UnsupportedAlgorithm
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import rsa

TOKEN_URI = "https://oauth2.googleapis.com/token"
SCOPE = "https://www.googleapis.com/auth/firebase.messaging"
SEND_URL = "https://fcm.googleapis.com/v1/projects/{project}/messages:send"
REQUEST_TIMEOUT_SECONDS = 5
MAX_SERVICE_ACCOUNT_BYTES = 16_384
AREA_ENVIRONMENT = {
    "niknolig": "PUSH_FCM_NIKNOLIG_SERVICE_ACCOUNT_FILE",
    "niknolig-defense": "PUSH_FCM_DEFENSE_SERVICE_ACCOUNT_FILE",
}
# Outcomes of a send attempt.
DELIVERED, TOKEN_INVALID, FAILED = "delivered", "token_invalid", "failed"


class PushConfigurationError(Exception):
    pass


def _load_service_account(path):
    try:
        if os.path.getsize(path) > MAX_SERVICE_ACCOUNT_BYTES:
            raise PushConfigurationError("service account file is too large")
        with open(path, encoding="utf-8") as handle:
            document = json.load(handle)
    except (OSError, ValueError) as error:
        raise PushConfigurationError("service account file is unreadable") from error
    if not isinstance(document, dict):
        raise PushConfigurationError("service account must be a JSON object")
    fields = {key: document.get(key) for key in ("project_id", "client_email", "private_key")}
    if not all(isinstance(value, str) and value.strip() for value in fields.values()):
        raise PushConfigurationError("service account is incomplete")
    if document.get("token_uri", TOKEN_URI) != TOKEN_URI:
        raise PushConfigurationError("service account token endpoint is not allowed")
    if not all(character.isalnum() or character in "-_" for character in fields["project_id"]):
        raise PushConfigurationError("service account project id is invalid")
    try:
        key = serialization.load_pem_private_key(fields["private_key"].encode(), None)
    except (ValueError, TypeError, UnsupportedAlgorithm) as error:
        raise PushConfigurationError("service account private key is invalid") from error
    if not isinstance(key, rsa.RSAPrivateKey):
        raise PushConfigurationError("service account private key is not RSA")
    return fields


class FcmSender:
    """Sends data-only wake-ups for one Firebase project; the OAuth access token is cached until it expires."""

    def __init__(self, service_account, opener=None, clock=time.time):
        self._account = service_account
        self._open = opener or urllib.request.urlopen
        self._clock = clock
        self._lock = threading.Lock()
        self._access_token = None
        self._expires_at = 0.0

    def _token(self):
        with self._lock:
            now = self._clock()
            if self._access_token and now < self._expires_at - 60:
                return self._access_token
            assertion = jwt.encode(
                {"iss": self._account["client_email"], "scope": SCOPE, "aud": TOKEN_URI,
                 "iat": int(now), "exp": int(now) + 3600},
                self._account["private_key"], algorithm="RS256")
            body = urllib.parse.urlencode({
                "grant_type": "urn:ietf:params:oauth:grant-type:jwt-bearer", "assertion": assertion,
            }).encode()
            request = urllib.request.Request(
                TOKEN_URI, data=body, method="POST",
                headers={"Content-Type": "application/x-www-form-urlencoded"})
            with self._open(request, timeout=REQUEST_TIMEOUT_SECONDS) as response:
                grant = json.loads(response.read(65_536))
            token, lifetime = grant["access_token"], int(grant.get("expires_in", 3600))
            if not isinstance(token, str) or not token:
                raise ValueError("no access token")
            self._access_token, self._expires_at = token, now + lifetime
            return token

    def send(self, token, kind):
        """Returns DELIVERED, TOKEN_INVALID (the registration is dead and should be removed) or FAILED."""
        message = {"message": {
            "token": token,
            "data": {"type": "sync", "kind": kind},
            "android": {"priority": "HIGH", "ttl": "3600s", "collapse_key": "sync"},
        }}
        try:
            request = urllib.request.Request(
                SEND_URL.format(project=self._account["project_id"]),
                data=json.dumps(message).encode(), method="POST",
                headers={"Authorization": f"Bearer {self._token()}", "Content-Type": "application/json"})
            with self._open(request, timeout=REQUEST_TIMEOUT_SECONDS):
                return DELIVERED
        except urllib.error.HTTPError as error:
            if error.code == 401:
                with self._lock:
                    self._access_token = None
            if error.code == 404:
                return TOKEN_INVALID
            if error.code == 400:
                try:
                    details = json.loads(error.read(8192)).get("error", {})
                except (ValueError, AttributeError):
                    return FAILED
                codes = {d.get("errorCode") for d in details.get("details", []) if isinstance(d, dict)}
                if "UNREGISTERED" in codes or "INVALID_ARGUMENT" in codes:
                    return TOKEN_INVALID
            return FAILED
        except (OSError, ValueError, KeyError, jwt.PyJWTError):
            return FAILED


def senders_from_environment(environ=None):
    """One sender per configured app area. Invalid configuration disables only that area and is logged."""
    env = os.environ if environ is None else environ
    senders = {}
    for area, variable in AREA_ENVIRONMENT.items():
        path = env.get(variable)
        if not path or path == os.devnull:
            continue
        try:
            senders[area] = FcmSender(_load_service_account(path))
        except PushConfigurationError:
            try:
                sys.stderr.write(json.dumps({"event": "push_disabled_invalid_configuration", "area": area}) + "\n")
            except (OSError, ValueError):
                pass
    return senders
