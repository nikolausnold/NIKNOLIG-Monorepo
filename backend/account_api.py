"""Account data export and account deletion for the verified account of one app area.

Both routes authenticate with the account (Supabase) token and only ever touch the area of that token, so
NIKNOLIG and NIKNOLIG Defense stay separate. Deletion erases the backend data of the account and then removes
the account in Supabase through its admin API; it is only offered when the operator configured the service
key (NIKNOLIG_/DEFENSE_ACCOUNT_ADMIN_KEY_FILE) and otherwise answers 503 without touching any data. Every step is idempotent, so
a failed attempt is simply repeated by the client.
"""

from __future__ import annotations

import json
import os
import sys
import urllib.error
import urllib.request
from collections.abc import Mapping
from datetime import datetime, timezone
from uuid import UUID, uuid4

from fastapi import APIRouter, FastAPI, Request
from fastapi.responses import JSONResponse
from pydantic import BaseModel, ConfigDict, StrictStr
from starlette.concurrency import run_in_threadpool

import device_api
import device_security as sec
from authentication import (
    APP_AREAS, AREA_PREFIXES, AppAreaMismatch, AuthenticationUnavailable, InvalidAccessToken,
    _valid_https_url, area_auth_settings,
)

HEADERS = device_api.HEADERS
ADMIN_TIMEOUT_SECONDS = 5.0
CONFIRMATION = "DELETE_ACCOUNT"


class AccountAdminError(Exception):
    pass


class DeleteBody(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    confirm: StrictStr


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        return None


class SupabaseAdmin:
    """Deletes one user through the Supabase auth admin API; the service key never leaves the server."""

    def __init__(self, issuer: str, service_key: str, opener=None):
        if not _valid_https_url(issuer.rstrip("/"), path="/auth/v1") or not service_key:
            raise ValueError("invalid account admin configuration")
        self._base = issuer.rstrip("/")
        self._key = service_key
        self._open = opener or urllib.request.build_opener(_NoRedirect).open

    def delete_user(self, user_id: str) -> None:
        user_id = str(UUID(user_id))
        request = urllib.request.Request(
            f"{self._base}/admin/users/{user_id}", method="DELETE",
            headers={"apikey": self._key, "Authorization": f"Bearer {self._key}",
                     "Content-Type": "application/json"},
            data=b'{"should_soft_delete":false}')
        try:
            with self._open(request, timeout=ADMIN_TIMEOUT_SECONDS) as response:
                if not 200 <= response.status < 300:
                    raise AccountAdminError
        except urllib.error.HTTPError as error:
            if error.code != 404:  # an already removed user counts as deleted
                raise AccountAdminError from None
        except (OSError, ValueError):
            raise AccountAdminError from None


def _fail(status, code, message):
    return JSONResponse(
        status_code=status, headers=HEADERS,
        content={"error": {"code": code, "message": message, "requestId": str(uuid4())}},
    )


def install(application: FastAPI, *, store, authenticate_principal, admin=None, entitlement_store=None,
            memory_store=None, consent_ledger=None, chat_store=None, subscription_store=None, limits=None):
    limits = limits or {"export": sec.SlidingWindowLimiter(6, 3600),
                        "delete": sec.SlidingWindowLimiter(5, 3600)}
    router = APIRouter()

    async def account(request: Request, limiter):
        scheme, _, token = request.headers.get("authorization", "").partition(" ")
        if scheme.lower() != "bearer" or not token or len(token) > 16_384:
            return None, _fail(401, "UNAUTHENTICATED", "Authentication failed.")
        try:
            principal, area = await run_in_threadpool(authenticate_principal, token)
        except (InvalidAccessToken, AppAreaMismatch):
            return None, _fail(401, "UNAUTHENTICATED", "Authentication failed.")
        except AuthenticationUnavailable:
            return None, _fail(503, "SERVICE_UNAVAILABLE", "Service is temporarily unavailable.")
        if not limits[limiter].allow(f"{area}:{principal}"):
            return None, _fail(429, "RATE_LIMITED", "Too many requests.")
        return (principal, area), None

    def collect(principal, area):
        export = {
            "exportedAt": datetime.now(timezone.utc).isoformat(),
            "app": area,
            "account": {"id": principal},
        }
        export["devices"] = store.export_principal(area, principal)
        if entitlement_store is not None and area == "niknolig-defense":
            export["entitlement"] = _jsonable(entitlement_store.status(principal))
        if memory_store is not None and consent_ledger is not None:
            export["memory"] = {
                "consent": consent_ledger.status(area, principal),
                "records": [
                    {"id": str(r.id), "kind": r.kind, "content": r.content,
                     "createdAt": r.created_at, "updatedAt": r.updated_at, "expiresAt": r.expires_at}
                    for r in memory_store.list(area, principal)],
            }
        if chat_store is not None:
            export["chat"] = {"conversations": [
                {**item, "messages": [
                    {"id": str(m.id), "role": m.role, "content": m.content, "createdAt": m.created_at}
                    for m in item["messages"]]}
                for item in chat_store.export(area, principal)]}
        return export

    @router.get("/v1/account/export")
    async def export_account(request: Request):
        who, failure = await account(request, "export")
        if failure:
            return failure
        try:
            body = await run_in_threadpool(collect, *who)
        except Exception:
            return _fail(503, "SERVICE_UNAVAILABLE", "Service is temporarily unavailable.")
        return JSONResponse(body, headers=HEADERS)

    @router.delete("/v1/account")
    async def delete_account(body: DeleteBody, request: Request):
        if not admin:
            return _fail(503, "ACCOUNT_DELETION_UNAVAILABLE", "Account deletion is not available.")
        who, failure = await account(request, "delete")
        if failure:
            return failure
        if body.confirm != CONFIRMATION:
            return _fail(400, "VALIDATION_FAILED", "Request validation failed.")
        principal, area = who
        target = admin.get(area) if isinstance(admin, Mapping) else admin
        if target is None:
            return _fail(503, "ACCOUNT_DELETION_UNAVAILABLE", "Account deletion is not available.")

        def erase():
            store.erase_principal(area, principal)
            if memory_store is not None and consent_ledger is not None:
                consent_ledger.withdraw(area, principal)
            if chat_store is not None:
                chat_store.delete_all(area, principal, include_usage=True)
            if subscription_store is not None:
                subscription_store.erase(area, principal)
            target.delete_user(principal)

        try:
            await run_in_threadpool(erase)
        except Exception:
            return _fail(503, "ACCOUNT_DELETION_UNAVAILABLE",
                         "Account deletion could not be completed; repeat the request.")
        return JSONResponse({"status": "deleted"}, headers=HEADERS)

    application.include_router(router)


def _jsonable(value):
    return json.loads(json.dumps(value, default=lambda item: item.isoformat()
                                 if hasattr(item, "isoformat") else str(item)))


def install_from_environment(application: FastAPI, environ=None):
    """Mount the account routes on top of an enabled device API; deletion needs the admin key as well."""
    env = os.environ if environ is None else environ
    store = getattr(application.state, "device_store", None)
    if store is None:
        return False
    admin = {}
    for area in sorted(APP_AREAS):
        prefix = AREA_PREFIXES[area]
        key_file = env.get(prefix + "ACCOUNT_ADMIN_KEY_FILE")
        if not key_file and not env.get(prefix + "AUTH_ISSUER"):
            key_file = env.get("ACCOUNT_ADMIN_KEY_FILE")  # legacy single-project setup
        settings = area_auth_settings(env, area)
        if not key_file or settings is None:
            continue
        try:
            import database
            admin[area] = SupabaseAdmin(settings["AUTH_ISSUER"], database.read_secret(key_file))
        except (KeyError, ValueError, OSError):
            try:
                sys.stderr.write('{"event":"account_deletion_disabled_invalid_configuration"}\n')
            except (OSError, ValueError):
                pass
    state = application.state
    import ai_subscriptions
    install(application, store=store, authenticate_principal=device_api.principal_authenticator_from_env(env),
            admin=admin, entitlement_store=getattr(state, "entitlement_store", None),
            memory_store=getattr(state, "memory_store", None),
            consent_ledger=getattr(state, "memory_ledger", None),
            chat_store=getattr(state, "chat_store", None),
            subscription_store=ai_subscriptions.SubscriptionStore(store._connect))
    return True
