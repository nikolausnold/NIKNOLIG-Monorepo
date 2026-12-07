"""HTTP routes for consent, storage, review and erasure of Elektro-Engel memory, plus memory-aware AI.

Fail closed: routes exist only with complete operator configuration (a dedicated database
login, an encryption key and verified account tokens). Every request is bound to the
(app, subject) of a verified account token, so the two app areas never share memory.
Storing, reading and recalling additionally require the consent receipt that the account
received when it granted consent (X-Memory-Consent header).
"""

from __future__ import annotations

import os
import sys
import time
from uuid import UUID, uuid4

from fastapi import APIRouter, FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from pydantic import BaseModel, ConfigDict, Field, StrictBool, StrictInt, StrictStr
from starlette.concurrency import run_in_threadpool

import device_api
import memory_engine as me
from ai_support import Principal
from authentication import AppAreaMismatch, AuthenticationUnavailable, InvalidAccessToken
from device_security import SlidingWindowLimiter

HEADERS = {"Cache-Control": "no-store", "X-Content-Type-Options": "nosniff"}
CONSENT_HEADER = "x-memory-consent"
MAX_BODY = 4096
PRINCIPAL_TTL_SECONDS = 300
PERMISSIONS = frozenset({"memory:read", "memory:write"})
CONSENT_VERSION = "1"
PREFIX = "/v1/memory"

_ERRORS = {
    "VALIDATION_FAILED": 400,
    "AUTHENTICATION_INVALID": 401,
    "CONSENT_REQUIRED": 403,
    "AUTHORIZATION_DENIED": 403,
    "NOT_FOUND": 404,
    "QUOTA_EXCEEDED": 409,
    "MEMORY_DISABLED": 503,
    "STORE_UNAVAILABLE": 503,
}


class Strict(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)


class ConsentBody(Strict):
    purpose: StrictStr
    version: StrictStr
    accepted: StrictBool


class RememberBody(Strict):
    content: StrictStr = Field(min_length=1, max_length=me.MAX_CONTENT_CHARS * 4)
    kind: StrictStr
    retentionDays: StrictInt = Field(default=me.DEFAULT_RETENTION_DAYS, ge=1, le=me.MAX_RETENTION_DAYS)


class UpdateBody(Strict):
    content: StrictStr = Field(min_length=1, max_length=me.MAX_CONTENT_CHARS * 4)


class AssistBody(Strict):
    prompt: StrictStr = Field(min_length=1, max_length=2048)


def _fail(status, code, message):
    return JSONResponse(
        status_code=status, headers=HEADERS,
        content={"error": {"code": code, "message": message, "requestId": str(uuid4())}})


def _engine_failure(error):
    status = _ERRORS.get(error.code, 503)
    message = {
        "CONSENT_REQUIRED": "Valid memory consent is required.",
        "NOT_FOUND": "Resource was not found.",
        "VALIDATION_FAILED": "Request validation failed.",
        "QUOTA_EXCEEDED": "Memory limit reached.",
    }.get(error.code, "Operation could not be completed.")
    return _fail(status, error.code if status != 503 else "SERVICE_UNAVAILABLE", message)


def _view(record):
    return {
        "id": str(record.id), "kind": record.kind, "content": record.content,
        "createdAt": record.created_at, "updatedAt": record.updated_at,
        "expiresAt": record.expires_at,
    }


def install(application: FastAPI, *, service: me.MemoryService, ledger, authenticate_principal,
            support=None, clock=time.time, limits=None):
    limits = limits or {
        "read": SlidingWindowLimiter(120, 60),
        "write": SlidingWindowLimiter(60, 60),
        "assist": SlidingWindowLimiter(20, 60),
    }
    router = APIRouter()

    @application.exception_handler(RequestValidationError)
    async def invalid_request(request, exception):
        return _fail(400, "VALIDATION_FAILED", "Request validation failed.")

    @application.middleware("http")
    async def body_guard(request, call_next):
        if request.url.path.startswith(PREFIX) or request.url.path == "/v1/ai/memory-assist":
            length = request.headers.get("content-length", "0")
            if (request.headers.get("transfer-encoding") or not length.isascii()
                    or not length.isdigit() or len(length) > 8):
                return _fail(400, "VALIDATION_FAILED", "Request validation failed.")
            if int(length) > MAX_BODY:
                return _fail(413, "PAYLOAD_TOO_LARGE", "Request body is too large.")
            if (int(length) and request.headers.get("content-type", "")
                    .split(";")[0].strip().lower() != "application/json"):
                return _fail(400, "VALIDATION_FAILED", "Request validation failed.")
        return await call_next(request)

    application.add_middleware(device_api.BodyDeadline, paths=(PREFIX, "/v1/ai/memory-assist"))

    async def authenticate(request: Request, limiter_name):
        authorization = request.headers.get("authorization", "")
        scheme, _, token = authorization.partition(" ")
        if scheme.lower() != "bearer" or not token or len(token) > 16_384:
            return None, _fail(401, "UNAUTHENTICATED", "Authentication failed.")
        try:
            subject, area = await run_in_threadpool(authenticate_principal, token)
        except (InvalidAccessToken, AppAreaMismatch):
            return None, _fail(401, "UNAUTHENTICATED", "Authentication failed.")
        except AuthenticationUnavailable:
            return None, _fail(503, "SERVICE_UNAVAILABLE", "Service is temporarily unavailable.")
        if not limits[limiter_name].allow(f"{area}:{subject}"):
            return None, _fail(429, "RATE_LIMITED", "Too many requests.")
        return Principal(subject, area, PERMISSIONS, clock() + PRINCIPAL_TTL_SECONDS, True), None

    def evidence(request):
        return request.headers.get(CONSENT_HEADER, "")

    async def run(request, limiter_name, work, status=200):
        principal, failure = await authenticate(request, limiter_name)
        if failure is not None:
            return failure
        try:
            body = await run_in_threadpool(work, principal)
        except me.MemoryEngineError as error:
            return _engine_failure(error)
        except Exception:
            return _fail(503, "SERVICE_UNAVAILABLE", "Service is temporarily unavailable.")
        return JSONResponse(body, status_code=status, headers=HEADERS)

    def record_id(value):
        try:
            parsed = UUID(value)
        except ValueError:
            raise me.MemoryEngineError("VALIDATION_FAILED") from None
        if str(parsed) != value:
            raise me.MemoryEngineError("VALIDATION_FAILED")
        return parsed

    @router.get(f"{PREFIX}/consent")
    async def consent_status(request: Request):
        return await run(request, "read", lambda p: ledger.status(p.app, p.subject))

    @router.put(f"{PREFIX}/consent")
    async def grant_consent(body: ConsentBody, request: Request):
        def work(principal):
            if (body.accepted is not True or body.purpose != "long-term-memory"
                    or body.version != CONSENT_VERSION):
                raise me.MemoryEngineError("VALIDATION_FAILED")
            receipt, expires_at = ledger.grant(principal.app, principal.subject)
            return {"consentReceipt": receipt, "expiresAt": expires_at.isoformat(),
                    "purpose": body.purpose, "version": CONSENT_VERSION}

        return await run(request, "write", work, 201)

    @router.delete(f"{PREFIX}/consent")
    async def withdraw_consent(request: Request):
        def work(principal):
            return {"consent": "withdrawn", "erased": ledger.withdraw(principal.app, principal.subject)}

        return await run(request, "write", work)

    @router.post(PREFIX)
    async def remember(body: RememberBody, request: Request):
        def work(principal):
            return _view(service.remember(
                principal, content=body.content, kind=body.kind,
                consent_evidence=evidence(request), retention_days=body.retentionDays))

        return await run(request, "write", work, 201)

    @router.get(PREFIX)
    async def list_or_recall(request: Request, q: str | None = None):
        def work(principal):
            if q is None:
                records = service.list_records(principal, consent_evidence=evidence(request))
            else:
                records = service.recall(principal, q, consent_evidence=evidence(request))
            return {"memories": [_view(r) for r in records]}

        return await run(request, "read", work)

    @router.patch(f"{PREFIX}/{{memory_id}}")
    async def update(memory_id: str, body: UpdateBody, request: Request):
        def work(principal):
            return _view(service.update(
                principal, record_id(memory_id), content=body.content,
                consent_evidence=evidence(request)))

        return await run(request, "write", work)

    @router.delete(f"{PREFIX}/{{memory_id}}")
    async def forget(memory_id: str, request: Request):
        def work(principal):
            service.forget(principal, record_id(memory_id))
            return {"deleted": 1}

        return await run(request, "write", work)

    @router.delete(PREFIX)
    async def forget_all(request: Request):
        return await run(request, "write", lambda p: {"deleted": service.forget_all(p)})

    if support is not None:
        @router.post("/v1/ai/memory-assist")
        async def assist(body: AssistBody, request: Request):
            # Memory is used only with a valid consent receipt; an invalid one fails closed.
            def work(principal):
                notes = ()
                if evidence(request):
                    notes = tuple(r.content for r in service.recall(
                        principal, body.prompt, consent_evidence=evidence(request)))
                payload = {"app": principal.app, "feature": "electro-engel", "prompt": body.prompt}
                status, answer = support.handle(
                    request.headers.get("authorization"), payload, memories=notes)
                return status, {**answer, "memoriesUsed": len(notes)}

            principal, failure = await authenticate(request, "assist")
            if failure is not None:
                return failure
            try:
                status, answer = await run_in_threadpool(work, principal)
            except me.MemoryEngineError as error:
                return _engine_failure(error)
            except Exception:
                return _fail(503, "SERVICE_UNAVAILABLE", "Service is temporarily unavailable.")
            return JSONResponse(answer, status_code=status, headers=HEADERS)

    application.include_router(router)
    application.state.memory_store = service.store
    application.state.memory_ledger = ledger


def install_from_environment(application: FastAPI, support=None, environ=None):
    """Enable the memory API only with complete, valid operator configuration."""
    env = os.environ if environ is None else environ
    if env.get("MEMORY_ENABLED") != "1":
        return False
    import database
    import psycopg
    from authentication import AuthenticationConfigurationError
    import memory_postgres as mp

    try:
        password_file = env["DEVICE_API_DB_PASSWORD_FILE"]
        database.read_secret(password_file)
        key = mp.load_encryption_key(env["MEMORY_ENCRYPTION_KEY_FILE"])
        authenticate = device_api.principal_authenticator_from_env(env)
        host, dbname, user = env["PGHOST"], env["PGDATABASE"], env["DEVICE_API_DB_USER"]
        port = int(env.get("PGPORT") or 5432)
        if not 1 <= port <= 65535:
            raise ValueError("invalid PGPORT")
    except (KeyError, ValueError, TypeError, OSError, AuthenticationConfigurationError):
        try:
            sys.stderr.write('{"event":"memory_disabled_invalid_configuration"}\n')
        except (OSError, ValueError):
            pass
        return False

    def connect():
        return psycopg.connect(
            host=host, port=port, dbname=dbname, user=user,
            password=database.read_secret(password_file), connect_timeout=3,
            options="-c statement_timeout=3000 -c lock_timeout=2000")

    store = mp.PostgresMemoryStore(connect, key)
    ledger = mp.PostgresConsentLedger(connect)
    service = me.MemoryService(store=store, enabled=True, consent_verifier=ledger)
    install(application, service=service, ledger=ledger, authenticate_principal=authenticate,
            support=support)
    mp.ExpiryJanitor(store, time.time).start()
    return True
