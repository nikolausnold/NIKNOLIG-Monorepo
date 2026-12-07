import json
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import ai_runtime
from ai_support import ProviderResult
from authentication import InvalidAccessToken


def enabled_env(token_file, **changes):
    env = {
        "AI_ENABLED": "1",
        "AI_PROVIDER": "cloudflare",
        "CLOUDFLARE_ACCOUNT_ID": "0" * 32,
        "CLOUDFLARE_AI_TOKEN_FILE": token_file,
        "AUTH_ISSUER": "https://project.supabase.co/auth/v1",
        "AUTH_JWKS_URL": "https://project.supabase.co/auth/v1/.well-known/jwks.json",
        "AUTH_AUDIENCE": "authenticated",
    }
    env.update(changes)
    return env


class AiRuntimeTests(unittest.TestCase):
    def setUp(self):
        self.directory = tempfile.TemporaryDirectory()
        self.addCleanup(self.directory.cleanup)
        token = Path(self.directory.name, "token")
        token.write_text("operator-token\n", encoding="utf-8")
        self.token_file = str(token)

    def test_disabled_by_default(self):
        status, body = ai_runtime.service_from_environment({}).handle("Bearer x", {})
        self.assertEqual((503, "AI_DISABLED"), (status, body["error"]["code"]))

    def test_missing_credentials_are_named_and_service_stays_disabled(self):
        env = enabled_env(self.token_file)
        del env["CLOUDFLARE_ACCOUNT_ID"]
        self.assertEqual(["CLOUDFLARE_ACCOUNT_ID"], ai_runtime.missing_settings(env))
        with patch("sys.stderr") as stderr:
            service = ai_runtime.service_from_environment(env)
        self.assertIn("CLOUDFLARE_ACCOUNT_ID", "".join(c.args[0] for c in stderr.write.call_args_list))
        status, body = service.handle("Bearer x", {})
        self.assertEqual((503, "AI_DISABLED"), (status, body["error"]["code"]))

    def test_openai_is_the_default_provider_and_needs_key_file_and_ledger_login(self):
        env = enabled_env(self.token_file)
        del env["AI_PROVIDER"]
        self.assertEqual(["OPENAI_API_KEY_FILE", "PGHOST", "PGDATABASE", "DEVICE_API_DB_USER",
                          "DEVICE_API_DB_PASSWORD_FILE"], ai_runtime.missing_settings(env))
        key, password = Path(self.directory.name, "key"), Path(self.directory.name, "db")
        key.write_text("sk-proj-" + "b" * 40 + "\n", encoding="utf-8")
        password.write_text("pw\n", encoding="utf-8")
        env.update(OPENAI_API_KEY_FILE=str(key), PGHOST="postgres", PGDATABASE="d",
                   DEVICE_API_DB_USER="u", DEVICE_API_DB_PASSWORD_FILE=str(password))
        self.assertEqual([], ai_runtime.missing_settings(env))
        with patch("device_api.principal_authenticator_from_env", return_value=lambda token: None):
            provider = ai_runtime.service_from_environment(env).provider
        self.assertEqual(("openai", "gpt-4.1-mini", True),
                         (provider.provider_id, provider.model_id, provider.accepts_app))
        env["OPENAI_API_KEY_FILE"] = str(Path(self.directory.name, "missing"))
        self.assertEqual(503, ai_runtime.service_from_environment(env).handle("Bearer x", {})[0])

    def test_unreadable_token_file_keeps_service_disabled(self):
        service = ai_runtime.service_from_environment(
            enabled_env(str(Path(self.directory.name, "missing"))))
        self.assertEqual(503, service.handle("Bearer x", {})[0])

    def test_enabled_service_authenticates_and_answers_for_the_token_app(self):
        provider_calls = []

        class Provider:
            provider_id = "local-mock"

            def generate(self, prompt):
                provider_calls.append(prompt)
                return ProviderResult("Antwort", 10, 5)

        service = ai_runtime.service_from_environment(enabled_env(self.token_file))
        service.provider = Provider()
        service.audit = type("A", (), {"write": lambda self, event: None})()
        service.authenticator = ai_runtime.BearerAuthenticator(
            lambda token: ("user-1", "niknolig-defense") if token == "good" else (_ for _ in ()).throw(InvalidAccessToken()))
        payload = {"app": "niknolig-defense", "feature": "electro-engel", "prompt": "Hallo"}

        status, body = service.handle("Bearer good", payload)
        self.assertEqual(200, status)
        self.assertEqual("Antwort", body["text"])
        self.assertEqual(401, service.handle("Bearer bad", payload)[0])
        self.assertEqual(401, service.handle(None, payload)[0])
        self.assertEqual(403, service.handle("Bearer good", {**payload, "app": "niknolig"})[0])
        self.assertEqual(["Hallo"], provider_calls)

    def test_kill_switch_disables_enabled_service(self):
        service = ai_runtime.service_from_environment(enabled_env(self.token_file, AI_KILL_SWITCH="1"))
        status, body = service.handle("Bearer x", {})
        self.assertEqual((503, "AI_DISABLED"), (status, body["error"]["code"]))

    def test_audit_events_are_single_line_json_without_content(self):
        with patch("sys.stderr") as stderr:
            ai_runtime.StderrAudit().write({"requestId": "r", "outcome": "reserved"})
        line = stderr.write.call_args.args[0]
        self.assertEqual({"event": "ai_audit", "requestId": "r", "outcome": "reserved"}, json.loads(line))


if __name__ == "__main__":
    unittest.main()
