"""Strict Supabase-compatible JWT verification for protected API operations."""

from __future__ import annotations

from collections.abc import Mapping
from urllib.parse import urlparse

import jwt
from jwt import PyJWKClient
from jwt.exceptions import PyJWKClientConnectionError, PyJWTError

APP_AREAS = frozenset({"niknolig", "niknolig-defense"})
ALLOWED_ALGORITHMS = ("ES256", "RS256")
MAX_TOKEN_LENGTH = 16_384


class AuthenticationConfigurationError(ValueError):
    pass


class AuthenticationUnavailable(RuntimeError):
    pass


class InvalidAccessToken(ValueError):
    pass


class AppAreaMismatch(PermissionError):
    pass


def _valid_https_url(value: object, *, path: str | None = None) -> bool:
    if not isinstance(value, str) or len(value) > 2048:
        return False
    try:
        parsed = urlparse(value)
        port = parsed.port
    except ValueError:
        return False
    return (
        parsed.scheme == "https"
        and bool(parsed.hostname)
        and parsed.username is None
        and parsed.password is None
        and port in (None, 443)
        and parsed.query == ""
        and parsed.fragment == ""
        and (path is None or parsed.path == path)
    )


class SupabaseTokenAuthenticator:
    def __init__(self, settings: Mapping[str, str], jwks_client=None):
        def setting(name):
            value = settings.get(name, "")
            return value.strip() if isinstance(value, str) else ""

        self.issuer = setting("AUTH_ISSUER").rstrip("/")
        self.audience = setting("AUTH_AUDIENCE")
        self.app_area = setting("BACKEND_APP_AREA")
        self.jwks_url = setting("AUTH_JWKS_URL")

        if (
            not _valid_https_url(self.issuer, path="/auth/v1")
            or not _valid_https_url(
                self.jwks_url, path="/auth/v1/.well-known/jwks.json"
            )
            or not self.audience
            or len(self.audience) > 256
            or self.app_area not in APP_AREAS
        ):
            raise AuthenticationConfigurationError(
                "Supabase issuer, JWKS, audience, and app area must be configured."
            )
        issuer = urlparse(self.issuer)
        jwks = urlparse(self.jwks_url)
        if (
            issuer.hostname != jwks.hostname
            or not issuer.hostname.endswith(".supabase.co")
        ):
            raise AuthenticationConfigurationError(
                "Supabase issuer, JWKS, audience, and app area must be configured."
            )

        self._jwks_client = jwks_client or PyJWKClient(
            self.jwks_url,
            cache_keys=False,
            cache_jwk_set=True,
            lifespan=300,
            timeout=3,
        )

    def authenticate(self, token: str) -> tuple[str, str]:
        if not isinstance(token, str) or not token or len(token) > MAX_TOKEN_LENGTH:
            raise InvalidAccessToken
        try:
            signing_key = self._jwks_client.get_signing_key_from_jwt(token)
            claims = jwt.decode(
                token,
                signing_key.key,
                algorithms=ALLOWED_ALGORITHMS,
                audience=self.audience,
                issuer=self.issuer,
                leeway=30,
                options={
                    "require": ["exp", "iss", "aud", "sub"],
                },
            )
        except PyJWKClientConnectionError as error:
            raise AuthenticationUnavailable from error
        except (PyJWTError, TypeError, ValueError) as error:
            raise InvalidAccessToken from error

        subject = claims.get("sub")
        app_metadata = claims.get("app_metadata")
        if (
            not isinstance(subject, str)
            or not subject.strip()
            or len(subject) > 256
            or not isinstance(app_metadata, Mapping)
        ):
            raise InvalidAccessToken
        claim_app_area = app_metadata.get("app_area")
        if not isinstance(claim_app_area, str) or claim_app_area not in APP_AREAS:
            raise InvalidAccessToken
        if claim_app_area != self.app_area:
            raise AppAreaMismatch
        return subject, self.app_area


AREA_PREFIXES = {"niknolig": "NIKNOLIG_", "niknolig-defense": "DEFENSE_"}
_AUTH_FIELDS = ("AUTH_ISSUER", "AUTH_JWKS_URL", "AUTH_AUDIENCE")


def area_auth_settings(env: Mapping[str, str], area: str) -> dict[str, str] | None:
    """Settings for one app: NIKNOLIG_AUTH_* / DEFENSE_AUTH_*, else the legacy shared AUTH_*.

    Returns None when the area is not configured at all; a partial set is a configuration error.
    """
    prefix = AREA_PREFIXES[area]

    def read(name):
        value = env.get(name, "")
        return value.strip() if isinstance(value, str) else ""

    own = {field: read(prefix + field) for field in _AUTH_FIELDS}
    if any(own.values()):
        if not all(own.values()):
            raise AuthenticationConfigurationError(f"{prefix}AUTH_* is incomplete.")
        return {**own, "BACKEND_APP_AREA": area}
    shared = {field: read(field) for field in _AUTH_FIELDS}
    if any(shared.values()):
        return {**shared, "BACKEND_APP_AREA": area}
    return None


def configured_areas(env: Mapping[str, str]) -> list[str]:
    return [area for area in sorted(APP_AREAS) if area_auth_settings(env, area) is not None]


class MultiAppAuthenticator:
    """Verifies a token against each app's own issuer, JWKS, audience and app_area claim."""

    def __init__(self, verifiers: Mapping[str, SupabaseTokenAuthenticator]):
        if not verifiers:
            raise AuthenticationConfigurationError("No app authentication is configured.")
        self._verifiers = dict(verifiers)

    def authenticate(self, token: str) -> tuple[str, str]:
        if not isinstance(token, str) or not token or len(token) > MAX_TOKEN_LENGTH:
            raise InvalidAccessToken
        try:
            issuer = jwt.decode(token, options={"verify_signature": False}).get("iss")
        except (PyJWTError, TypeError, ValueError) as error:
            raise InvalidAccessToken from error
        if not isinstance(issuer, str):
            raise InvalidAccessToken
        candidates = [v for v in self._verifiers.values() if v.issuer == issuer.rstrip("/")]
        unavailable = False
        for verifier in candidates:
            try:
                return verifier.authenticate(token)
            except AppAreaMismatch:
                continue
            except AuthenticationUnavailable:
                unavailable = True
        if unavailable:
            raise AuthenticationUnavailable
        raise InvalidAccessToken

    __call__ = authenticate


def authenticator_from_env(env: Mapping[str, str]) -> MultiAppAuthenticator:
    verifiers = {}
    for area in sorted(APP_AREAS):
        settings = area_auth_settings(env, area)
        if settings is not None:
            verifiers[area] = SupabaseTokenAuthenticator(settings)
    return MultiAppAuthenticator(verifiers)
