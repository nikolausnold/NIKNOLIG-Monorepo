"""Server-side OpenAI Responses API client, prices and the shared monthly budget gate.

The API key exists only in a Docker secret file (OPENAI_API_KEY_FILE). Construction never performs I/O.
The transport talks to one fixed TLS destination (api.openai.com), follows no redirects, retries nothing
automatically, bounds time and response size, and never lets a key, prompt, answer or network
exception escape. Requests set store=false, so OpenAI keeps no response object for later retrieval.
"""

from __future__ import annotations

import dataclasses
import http.client
import json
import re
import socket
import ssl
import threading
import time
from contextlib import suppress
from datetime import datetime, timezone

import chat_store as cs
from ai_support import ProviderResult, SYSTEM_PROMPT
from support_http import _reject_json_constant, _unique_json_object

HOST = "api.openai.com"
PATH = "/v1/responses"
DEFAULT_MODEL = "gpt-4.1-mini"
# Micro-USD per million tokens, set above the list price of DEFAULT_MODEL ($0.40 / $1.60).
DEFAULT_INPUT_PRICE = 500_000
DEFAULT_OUTPUT_PRICE = 2_000_000
TIMEOUT_SECONDS = 20.0
MAX_RESPONSE_BYTES = 65_536
MAX_ANSWER_BYTES = 4096
SUPPORT_MAX_OUTPUT_TOKENS = 200
# Shared ledger row for the Elektro-Engel support/memory-assist route. Per-account limits of that route
# are enforced by SupportService; this row only feeds the app, daily and monthly budget ceilings.
SUPPORT_SUBJECT = "~support"
_UNLIMITED = 10 ** 15
_MODEL = re.compile(r"[A-Za-z0-9][A-Za-z0-9._:-]{0,63}")
_KEY = re.compile(r"sk-[A-Za-z0-9_-]{16,512}")


class ProviderRefused(RuntimeError):
    """The provider answered with an HTTP error, so nothing was generated or billed."""


class Pricing:
    """Operator-set prices in micro-USD per million tokens (kept above the list price)."""

    def __init__(self, input_per_mtoken=DEFAULT_INPUT_PRICE, output_per_mtoken=DEFAULT_OUTPUT_PRICE):
        for value in (input_per_mtoken, output_per_mtoken):
            if type(value) is not int or not 0 < value <= 100_000_000:
                raise ValueError("Pricing must be bounded positive integers")
        self.input, self.output = input_per_mtoken, output_per_mtoken

    def cost(self, input_tokens, output_tokens):
        return -(-(input_tokens * self.input + output_tokens * self.output) // 1_000_000)


def load_api_key(path):
    from database import read_secret
    key = read_secret(path)
    if not _KEY.fullmatch(key):
        raise ValueError("An operator-provided OpenAI API key file is required")
    return key


def from_environment(env):
    """Build the provider and its prices from OPENAI_API_KEY_FILE, OPENAI_MODEL and CHAT_PRICE_*."""
    provider = OpenAIResponsesProvider(
        api_key=load_api_key(env["OPENAI_API_KEY_FILE"]),
        model=(env.get("OPENAI_MODEL") or DEFAULT_MODEL).strip())
    prices = [env.get("CHAT_PRICE_INPUT_MICRO_USD_PER_MTOKEN"),
              env.get("CHAT_PRICE_OUTPUT_MICRO_USD_PER_MTOKEN")]
    if provider.model_id != DEFAULT_MODEL and not all(prices):
        raise ValueError("Prices are required for a non-default model")  # never guess a cost
    pricing = Pricing(int(prices[0]) if prices[0] else DEFAULT_INPUT_PRICE,
                      int(prices[1]) if prices[1] else DEFAULT_OUTPUT_PRICE)
    return provider, pricing


def parse_response(payload, *, request_bytes, max_tokens):
    """Validate a Responses API result and return its text and measured usage."""
    if (type(payload) is not dict or payload.get("status") != "completed"
            or payload.get("error") is not None or type(payload.get("output")) is not list):
        raise ValueError("Invalid provider result")
    parts = []
    for item in payload["output"]:
        if type(item) is not dict or item.get("type") != "message":
            continue
        content = item.get("content")
        if type(content) is not list:
            raise ValueError("Invalid provider output")
        for part in content:
            if type(part) is not dict or part.get("type") != "output_text" or type(part.get("text")) is not str:
                raise ValueError("Invalid provider output")  # refusals and unknown parts are not answers
            parts.append(part["text"])
    text = "".join(parts)
    usage = payload.get("usage")
    if (not text.strip() or len(text.encode("utf-8")) > MAX_ANSWER_BYTES or type(usage) is not dict
            or type(usage.get("input_tokens")) is not int
            or not 0 <= usage["input_tokens"] <= request_bytes
            or type(usage.get("output_tokens")) is not int
            or not 0 <= usage["output_tokens"] <= max_tokens):
        raise ValueError("Invalid provider output")
    return ProviderResult(text, usage["input_tokens"], usage["output_tokens"])


class OpenAIResponsesProvider:
    """OpenAI Responses API. ``messages`` are chat-style dicts; the system message becomes instructions."""

    provider_id = "openai"

    def __init__(self, *, api_key, model=DEFAULT_MODEL):
        if type(api_key) is not str or not _KEY.fullmatch(api_key):
            raise ValueError("An operator-provided OpenAI API key is required")
        if type(model) is not str or not _MODEL.fullmatch(model):
            raise ValueError("A valid OpenAI model name is required")
        self._key, self.model_id = api_key, model

    def complete(self, messages, max_tokens, timeout_seconds=TIMEOUT_SECONDS):
        instructions = "\n\n".join(m["content"] for m in messages if m["role"] == "system")
        body = json.dumps({
            "model": self.model_id,
            "instructions": instructions,
            "input": [{"role": m["role"], "content": m["content"]} for m in messages
                      if m["role"] != "system"],
            "max_output_tokens": max_tokens,
            "store": False,
            "truncation": "disabled",
        }).encode("utf-8")
        connection = http.client.HTTPSConnection(
            HOST, timeout=timeout_seconds, context=ssl.create_default_context())
        deadline = time.monotonic() + timeout_seconds
        timer = None
        try:
            # Fixed TLS destination, no environment proxy, redirects or automatic retries.
            connection.connect()
            sock = connection.sock

            def expire():
                with suppress(OSError):
                    sock.shutdown(socket.SHUT_RDWR)

            timer = threading.Timer(max(deadline - time.monotonic(), 0.001), expire)
            timer.daemon = True
            timer.start()
            connection.request("POST", PATH, body=body, headers={
                "Authorization": "Bearer " + self._key,
                "Content-Type": "application/json", "Accept": "application/json"})
            response = connection.getresponse()
            if response.status != 200:
                raise ProviderRefused
            if (response.headers.get_content_type() != "application/json"
                    or response.getheader("Content-Encoding") not in (None, "identity")):
                raise ValueError("Provider unavailable")
            raw = bytearray()
            while not response.isclosed():
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    raise TimeoutError("Provider response deadline expired")
                sock.settimeout(remaining)
                chunk = response.read1(MAX_RESPONSE_BYTES + 1 - len(raw))
                if not chunk:
                    break
                raw.extend(chunk)
                if len(raw) > MAX_RESPONSE_BYTES:
                    raise ValueError("Provider response too large")
            payload = json.loads(raw.decode("utf-8"), object_pairs_hook=_unique_json_object,
                                 parse_constant=_reject_json_constant)
            return parse_response(payload, request_bytes=len(body), max_tokens=max_tokens)
        except ProviderRefused:
            raise ProviderRefused("Provider request refused") from None
        except Exception:
            # Never propagate a key, provider response, prompt or network exception.
            raise RuntimeError("Provider request failed") from None
        finally:
            if timer is not None:
                timer.cancel()
            connection.close()


class OpenAISupportProvider:
    """Support/memory-assist adapter: one prompt in, budget reserved before and settled after the call."""

    provider_id = "openai"
    accepts_app = True

    def __init__(self, client, store, limits, pricing=None, clock=time.time):
        self._client, self._store, self._limits = client, store, limits
        self._pricing, self._clock = pricing or Pricing(), clock
        self.model_id = client.model_id

    def generate(self, prompt, app):
        messages = [{"role": "system", "content": SYSTEM_PROMPT}, {"role": "user", "content": prompt}]
        estimate = sum(len(m["content"].encode("utf-8")) + 16 for m in messages)
        reserved = self._pricing.cost(estimate, SUPPORT_MAX_OUTPUT_TOKENS)
        day = datetime.fromtimestamp(self._clock(), timezone.utc).date()
        # LimitReached (budget exhausted) and store errors both make the call fail closed.
        self._store.reserve(app, SUPPORT_SUBJECT, day, cost=reserved, limits=self._limits)
        actual, tokens = reserved, (0, 0)
        try:
            result = self._client.complete(messages, SUPPORT_MAX_OUTPUT_TOKENS)
            actual, tokens = self._pricing.cost(result.input_tokens, result.output_tokens), (
                result.input_tokens, result.output_tokens)
            return result
        except ProviderRefused:
            actual = 0
            raise
        finally:
            # An ambiguous failure keeps the whole reservation charged: it may still have been billed.
            with suppress(Exception):
                self._store.settle(app, SUPPORT_SUBJECT, day, reserved=reserved, actual=actual,
                                   input_tokens=tokens[0], output_tokens=tokens[1], refund_call=actual == 0)


def support_limits(base: cs.ChatLimits):
    """Budget-only limits for the shared support row: per-account ceilings are not applied to it."""
    return dataclasses.replace(base, user_daily_calls=_UNLIMITED, user_daily_cost=_UNLIMITED)
