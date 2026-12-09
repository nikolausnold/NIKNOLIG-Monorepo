"""Operator-configured wiring of the Elektro-Engel / support AI service.

Nothing here contains credentials. The service stays fail-closed (AI_DISABLED)
unless the operator sets AI_ENABLED=1 and supplies every required setting.
"""

import json
import sys
import time

from ai_support import (
    CloudflareWorkersAI, Limits, Principal, RuntimeControls, SupportService,
)
from authentication import (
    AppAreaMismatch, AuthenticationConfigurationError, InvalidAccessToken, configured_areas,
)

PROVIDER_SETTINGS = {
    # OpenAI is primary; its spend is metered in the shared ledger, so the database login is required too.
    "openai": ("OPENAI_API_KEY_FILE", "PGHOST", "PGDATABASE", "DEVICE_API_DB_USER",
               "DEVICE_API_DB_PASSWORD_FILE"),
    "cloudflare": ("CLOUDFLARE_ACCOUNT_ID", "CLOUDFLARE_AI_TOKEN_FILE"),
}
PERMISSIONS = frozenset({"ai:support", "ai:electro-engel"})
# Access tokens are re-verified on every request, so this only bounds a single call.
PRINCIPAL_TTL_SECONDS = 300


class StderrAudit:
    """Audit events carry no prompts, answers or identities (see SupportService)."""

    def write(self, event):
        sys.stderr.write(json.dumps({"event": "ai_audit", **event}, separators=(",", ":")) + "\n")


class BearerAuthenticator:
    def __init__(self, verify_token, clock=time.time):
        self._verify = verify_token
        self._clock = clock

    def authenticate(self, authorization):
        scheme, _, token = (authorization or "").partition(" ")
        if scheme.lower() != "bearer" or not token:
            return None
        try:
            subject, area = self._verify(token)
        except (InvalidAccessToken, AppAreaMismatch):
            return None
        return Principal(subject, area, PERMISSIONS, self._clock() + PRINCIPAL_TTL_SECONDS, True)


def provider_name(env):
    return (env.get("AI_PROVIDER") or "openai").strip()


def missing_settings(env):
    required = PROVIDER_SETTINGS.get(provider_name(env), ("AI_PROVIDER",))
    missing = [name for name in required if not (env.get(name) or "").strip()]
    try:
        if not configured_areas(env):
            missing.append("NIKNOLIG_AUTH_*/DEFENSE_AUTH_*")
    except AuthenticationConfigurationError:
        missing.append("NIKNOLIG_AUTH_*/DEFENSE_AUTH_*")
    return missing


def _limits(env):
    names = {
        "AI_APP_DAILY_CALLS": "app_daily_calls", "AI_GLOBAL_DAILY_CALLS": "global_daily_calls",
        "AI_APP_DAILY_TOKENS": "app_daily_tokens", "AI_CALLS_PER_MINUTE": "calls_per_minute",
    }
    values = {field: int(env[name]) for name, field in names.items() if env.get(name)}
    return Limits(**values)


def _log(event, **fields):
    try:
        sys.stderr.write(json.dumps({"event": event, **fields}, separators=(",", ":")) + "\n")
    except (OSError, ValueError):
        pass


def service_from_environment(env):
    """Return an enabled SupportService, or a disabled one naming what is missing."""
    if env.get("AI_ENABLED") != "1":
        return SupportService()
    missing = missing_settings(env)
    if missing:
        _log("ai_disabled_missing_configuration", missing=missing)
        return SupportService()
    try:
        from device_api import principal_authenticator_from_env

        if provider_name(env) == "openai":
            import ai_budget
            import chat_api
            import chat_store
            import openai_responses

            client, pricing = openai_responses.from_environment(env)
            provider = openai_responses.OpenAISupportProvider(
                client, chat_store.UsageLedger(chat_api.connect_from_environment(env),
                                               ai_budget.policy_from_environment(env)),
                openai_responses.support_limits(chat_api.limits_from_environment(env)), pricing)
        else:
            from workers_ai import WorkersAIHTTPTransport

            provider = CloudflareWorkersAI(WorkersAIHTTPTransport(
                account_id=env["CLOUDFLARE_ACCOUNT_ID"].strip(),
                token_file=env["CLOUDFLARE_AI_TOKEN_FILE"]))
        authenticator = BearerAuthenticator(principal_authenticator_from_env(env))
        limits = _limits(env)
    except (ValueError, KeyError, OSError, AuthenticationConfigurationError):
        _log("ai_disabled_invalid_configuration")
        return SupportService()
    controls = RuntimeControls()
    killed = env.get("AI_KILL_SWITCH") == "1"
    # AI_ENABLED is the operator's explicit provider and cost approval.
    controls.configure(enabled=True, provider_approved=True, cost_approved=True, killed=killed)
    return SupportService(authenticator=authenticator, provider=provider, audit=StderrAudit(),
                          controls=controls, limits=limits)
