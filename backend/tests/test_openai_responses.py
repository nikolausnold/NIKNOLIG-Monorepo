import io
import json
import sys
import tempfile
import unittest
from datetime import date
from email.message import Message
from pathlib import Path
from unittest.mock import MagicMock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import chat_store as cs
import openai_responses as oa
from ai_support import ProviderResult, SYSTEM_PROMPT

KEY = "sk-proj-" + "a" * 40


def payload(text="Antwort", input_tokens=10, output_tokens=5, **changes):
    body = {"status": "completed", "error": None, "output": [
        {"type": "reasoning", "summary": []},
        {"type": "message", "role": "assistant", "content": [{"type": "output_text", "text": text}]}],
        "usage": {"input_tokens": input_tokens, "output_tokens": output_tokens}}
    body.update(changes)
    return body


class ParseTests(unittest.TestCase):
    def test_valid_response(self):
        result = oa.parse_response(payload(), request_bytes=100, max_tokens=512)
        self.assertEqual(ProviderResult("Antwort", 10, 5), result)

    def test_everything_else_fails_closed(self):
        part = lambda *parts: payload(output=[{"type": "message", "content": list(parts)}])
        for bad in (payload(status="incomplete"), payload(error={"code": "x"}), payload(output="x"),
                    payload(text=""), payload(text="x" * 5000), payload(input_tokens=1000),
                    payload(output_tokens=513), payload(input_tokens=True), payload(usage=None),
                    part({"type": "refusal", "refusal": "no"}), part({"type": "output_text", "text": 1}),
                    payload(output=[]), [], None):
            with self.assertRaises(ValueError):
                oa.parse_response(bad, request_bytes=100, max_tokens=512)


class EnvironmentTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.key_file = Path(directory.name, "openai_api_key")
        self.key_file.write_text(KEY + "\n", encoding="utf-8")

    def test_key_comes_only_from_the_secret_file(self):
        provider, pricing = oa.from_environment({"OPENAI_API_KEY_FILE": str(self.key_file)})
        self.assertEqual((oa.DEFAULT_MODEL, "openai"), (provider.model_id, provider.provider_id))
        self.assertEqual(oa.Pricing().cost(1_000_000, 0), pricing.cost(1_000_000, 0))
        for bad in ("", "not-a-key", "sk-short", KEY + " x"):
            self.key_file.write_text(bad, encoding="utf-8")
            with self.assertRaises(ValueError):
                oa.from_environment({"OPENAI_API_KEY_FILE": str(self.key_file)})
        with self.assertRaises(KeyError):
            oa.from_environment({})

    def test_other_models_need_explicit_prices(self):
        env = {"OPENAI_API_KEY_FILE": str(self.key_file), "OPENAI_MODEL": "gpt-5-mini"}
        with self.assertRaises(ValueError):
            oa.from_environment(env)
        _, pricing = oa.from_environment({**env, "CHAT_PRICE_INPUT_MICRO_USD_PER_MTOKEN": "300000",
                                          "CHAT_PRICE_OUTPUT_MICRO_USD_PER_MTOKEN": "2500000"})
        self.assertEqual(300_000, pricing.cost(1_000_000, 0))
        with self.assertRaises(ValueError):
            oa.from_environment({**env, "OPENAI_MODEL": "../evil"})


class TransportTests(unittest.TestCase):
    def setUp(self):
        self.response = MagicMock(status=200)
        self.response.isclosed.return_value = False
        self.response.headers = Message()
        self.response.headers["Content-Type"] = "application/json"
        self.response.getheader.return_value = None
        self.body(payload())
        self.connection = MagicMock()
        self.connection.getresponse.return_value = self.response
        patcher = patch("openai_responses.http.client.HTTPSConnection", return_value=self.connection)
        self.factory = patcher.start()
        self.addCleanup(patcher.stop)
        self.provider = oa.OpenAIResponsesProvider(api_key=KEY)
        self.messages = [{"role": "system", "content": "Regeln"}, {"role": "user", "content": "Hallo"},
                         {"role": "assistant", "content": "Hi"}, {"role": "user", "content": "Und?"}]

    def body(self, value):
        self.response.read1.side_effect = io.BytesIO(
            value if isinstance(value, bytes) else json.dumps(value).encode()).read1

    def test_responses_api_request_shape_and_fixed_destination(self):
        result = self.provider.complete(self.messages, 512)
        self.assertEqual(ProviderResult("Antwort", 10, 5), result)
        self.assertEqual(("api.openai.com",), self.factory.call_args.args)
        self.assertTrue(self.factory.call_args.kwargs["context"].check_hostname)
        args, kwargs = self.connection.request.call_args
        self.assertEqual(("POST", "/v1/responses"), args)
        sent = json.loads(kwargs["body"])
        self.assertEqual({"model": "gpt-4.1-mini", "instructions": "Regeln", "max_output_tokens": 512,
                          "store": False, "truncation": "disabled",
                          "input": [{"role": "user", "content": "Hallo"},
                                    {"role": "assistant", "content": "Hi"},
                                    {"role": "user", "content": "Und?"}]}, sent)
        self.assertEqual("Bearer " + KEY, kwargs["headers"]["Authorization"])
        self.assertNotIn(KEY, kwargs["body"].decode())
        self.connection.close.assert_called_once()

    def test_http_errors_are_refusals_and_never_retried(self):
        for status in (301, 400, 401, 429, 500):
            self.connection.reset_mock()
            self.response.status = status
            with self.assertRaises(oa.ProviderRefused):
                self.provider.complete(self.messages, 512)
            self.connection.request.assert_called_once()

    def test_malformed_output_and_network_errors_are_sanitized_and_ambiguous(self):
        for raw in (b'{"status":"completed","status":"failed"}', b'{"x":NaN}', b"nope",
                    json.dumps(payload(status="incomplete")).encode(), b"x" * (oa.MAX_RESPONSE_BYTES + 1)):
            self.body(raw)
            with self.assertRaisesRegex(RuntimeError, "^Provider request failed$") as raised:
                self.provider.complete(self.messages, 512)
            self.assertNotIsInstance(raised.exception, oa.ProviderRefused)
        self.connection.getresponse.side_effect = TimeoutError("private " + KEY)
        with self.assertRaisesRegex(RuntimeError, "^Provider request failed$") as raised:
            self.provider.complete(self.messages, 512)
        self.assertNotIn(KEY, repr(raised.exception.__cause__))


class FakeLedger:
    def __init__(self, fail_reserve=False):
        self.events, self.fail_reserve = [], fail_reserve

    def reserve(self, app, subject, day, *, cost, limits):
        if self.fail_reserve:
            raise cs.LimitReached("BUDGET_EXHAUSTED")
        self.events.append(("reserve", app, subject, day, cost, limits))

    def settle(self, app, subject, day, *, reserved, actual, input_tokens, output_tokens, refund_call=False):
        self.events.append(("settle", reserved, actual, input_tokens, output_tokens, refund_call))


class SupportProviderTests(unittest.TestCase):
    def build(self, client, ledger):
        limits = oa.support_limits(cs.ChatLimits())
        return oa.OpenAISupportProvider(client, ledger, limits, clock=lambda: 1_800_000_000)

    def client(self, **kwargs):
        client = MagicMock(model_id="gpt-4.1-mini")
        client.complete.configure_mock(**kwargs)
        return client

    def test_budget_is_reserved_before_and_settled_with_measured_tokens(self):
        ledger, client = FakeLedger(), self.client(return_value=ProviderResult("ok", 20, 7))
        provider = self.build(client, ledger)
        self.assertEqual(ProviderResult("ok", 20, 7), provider.generate("Hilfe", "niknolig-defense"))
        reserve, settle = ledger.events
        self.assertEqual(("reserve", "niknolig-defense", oa.SUPPORT_SUBJECT, date(2027, 1, 15)), reserve[:4])
        self.assertEqual(("settle", reserve[4], oa.Pricing().cost(20, 7), 20, 7, False), settle)
        self.assertEqual(client.complete.call_args.args[0][0], {"role": "system", "content": SYSTEM_PROMPT})
        self.assertEqual(10_000_000, reserve[5].global_monthly_cost)

    def test_exhausted_budget_never_reaches_the_provider(self):
        client = self.client()
        with self.assertRaises(cs.LimitReached):
            self.build(client, FakeLedger(fail_reserve=True)).generate("Hilfe", "niknolig")
        client.complete.assert_not_called()

    def test_failures_settle_conservatively(self):
        ledger = FakeLedger()
        provider = self.build(self.client(side_effect=RuntimeError("timeout")), ledger)
        with self.assertRaises(RuntimeError):
            provider.generate("Hilfe", "niknolig")
        self.assertEqual(ledger.events[0][4], ledger.events[1][2])  # whole reservation stays charged
        ledger = FakeLedger()
        provider = self.build(self.client(side_effect=oa.ProviderRefused), ledger)
        with self.assertRaises(oa.ProviderRefused):
            provider.generate("Hilfe", "niknolig")
        self.assertEqual((0, True), (ledger.events[1][2], ledger.events[1][5]))

    def test_support_service_routes_the_verified_app_into_the_budget(self):
        from ai_support import Principal, RuntimeControls, SupportService
        ledger = FakeLedger()
        provider = self.build(self.client(return_value=ProviderResult("ok", 20, 7)), ledger)
        controls = RuntimeControls()
        controls.configure(enabled=True, provider_approved=True, cost_approved=True)
        authenticator = MagicMock()
        authenticator.authenticate.return_value = Principal(
            "u", "niknolig-defense", frozenset({"ai:support"}), 2_000_000_000, True)
        service = SupportService(authenticator=authenticator, provider=provider, controls=controls,
                                 audit=MagicMock(), clock=lambda: 1_800_000_000)
        status, body = service.handle("Bearer x", {
            "app": "niknolig-defense", "feature": "support", "prompt": "Hilfe"})
        self.assertEqual((200, "ok"), (status, body["text"]))
        self.assertEqual("niknolig-defense", ledger.events[0][1])


if __name__ == "__main__":
    unittest.main()
