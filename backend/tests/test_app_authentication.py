import sys
import time
import unittest
from pathlib import Path
from types import SimpleNamespace

import jwt
from cryptography.hazmat.primitives.asymmetric import rsa
from jwt.exceptions import PyJWKClientConnectionError

BACKEND = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(BACKEND))

import ai_runtime
from authentication import (
    AuthenticationConfigurationError, AuthenticationUnavailable, InvalidAccessToken,
    MultiAppAuthenticator, SupabaseTokenAuthenticator, area_auth_settings, authenticator_from_env,
)

NIK = "https://niknolig-proj.supabase.co/auth/v1"
DEF = "https://defense-proj.supabase.co/auth/v1"


def env(prefix, issuer, audience="authenticated"):
    return {f"{prefix}AUTH_ISSUER": issuer, f"{prefix}AUTH_JWKS_URL": issuer + "/.well-known/jwks.json",
            f"{prefix}AUTH_AUDIENCE": audience}


class Keys:
    def __init__(self, key):
        self.key = key

    def get_signing_key_from_jwt(self, token):
        return SimpleNamespace(key=self.key.public_key())


class Down:
    def get_signing_key_from_jwt(self, token):
        raise PyJWKClientConnectionError("down")


class SeparateAppAuthenticationTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.nik_key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
        cls.def_key = rsa.generate_private_key(public_exponent=65537, key_size=2048)

    def setUp(self):
        self.environment = {**env("NIKNOLIG_", NIK), **env("DEFENSE_", DEF, "defense-aud")}
        self.auth = authenticator_from_env(self.environment)
        self.auth._verifiers["niknolig"]._jwks_client = Keys(self.nik_key)
        self.auth._verifiers["niknolig-defense"]._jwks_client = Keys(self.def_key)

    def token(self, issuer, key, area, audience="authenticated", sub="user-1"):
        return jwt.encode({"iss": issuer, "aud": audience, "sub": sub, "exp": int(time.time()) + 300,
                           "app_metadata": {"app_area": area}}, key, algorithm="RS256")

    def test_each_app_accepts_only_its_own_tokens(self):
        self.assertEqual(("a", "niknolig"), self.auth.authenticate(self.token(NIK, self.nik_key, "niknolig", sub="a")))
        self.assertEqual(("b", "niknolig-defense"), self.auth.authenticate(
            self.token(DEF, self.def_key, "niknolig-defense", "defense-aud", "b")))

    def test_tokens_are_rejected_across_apps(self):
        cases = (
            self.token(NIK, self.nik_key, "niknolig-defense"),  # wrong app claim
            self.token(DEF, self.def_key, "niknolig", "defense-aud"),
            self.token(DEF, self.nik_key, "niknolig-defense", "defense-aud"),  # wrong signing key
            self.token(DEF, self.def_key, "niknolig-defense", "authenticated"),  # wrong audience
            self.token("https://other.supabase.co/auth/v1", self.nik_key, "niknolig"),
            "not-a-jwt",
        )
        for token in cases:
            with self.subTest(token=token[:20]), self.assertRaises(InvalidAccessToken):
                self.auth.authenticate(token)

    def test_outage_of_one_app_does_not_affect_the_other(self):
        self.auth._verifiers["niknolig-defense"]._jwks_client = Down()
        self.auth.authenticate(self.token(NIK, self.nik_key, "niknolig"))
        with self.assertRaises(AuthenticationUnavailable):
            self.auth.authenticate(self.token(DEF, self.def_key, "niknolig-defense", "defense-aud"))

    def test_single_app_configuration_leaves_other_app_unauthenticated(self):
        auth = authenticator_from_env(env("DEFENSE_", DEF))
        auth._verifiers["niknolig-defense"]._jwks_client = Keys(self.def_key)
        auth.authenticate(self.token(DEF, self.def_key, "niknolig-defense"))
        with self.assertRaises(InvalidAccessToken):
            auth.authenticate(self.token(NIK, self.nik_key, "niknolig"))

    def test_shared_legacy_settings_still_separate_apps_by_claim(self):
        auth = authenticator_from_env(env("", NIK))
        for verifier in auth._verifiers.values():
            verifier._jwks_client = Keys(self.nik_key)
        self.assertEqual("niknolig", auth.authenticate(self.token(NIK, self.nik_key, "niknolig"))[1])
        self.assertEqual("niknolig-defense",
                         auth.authenticate(self.token(NIK, self.nik_key, "niknolig-defense"))[1])

    def test_configuration_is_strict(self):
        partial = {"NIKNOLIG_AUTH_ISSUER": NIK}
        with self.assertRaises(AuthenticationConfigurationError):
            area_auth_settings(partial, "niknolig")
        with self.assertRaises(AuthenticationConfigurationError):
            authenticator_from_env({})
        with self.assertRaises(AuthenticationConfigurationError):
            authenticator_from_env(env("DEFENSE_", "http://defense-proj.supabase.co/auth/v1"))
        self.assertIsNone(area_auth_settings(env("DEFENSE_", DEF), "niknolig"))

    def test_ai_runtime_requires_some_app_authentication(self):
        base = {"AI_PROVIDER": "cloudflare", "CLOUDFLARE_ACCOUNT_ID": "a", "CLOUDFLARE_AI_TOKEN_FILE": "/t"}
        self.assertEqual(["NIKNOLIG_AUTH_*/DEFENSE_AUTH_*"], ai_runtime.missing_settings(base))
        self.assertEqual([], ai_runtime.missing_settings({**base, **env("DEFENSE_", DEF)}))


if __name__ == "__main__":
    unittest.main()
