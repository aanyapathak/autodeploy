"""Supported ASGI entrypoint for the LaunchControl reference service-request API."""
import asyncio
from contextlib import asynccontextmanager
import json
import logging
import os
import time
from uuid import UUID, uuid4

from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse

from app.service import (
    MAX_BODY,
    MAX_COMPATIBLE_SCHEMA_VERSION,
    MIN_COMPATIBLE_SCHEMA_VERSION,
    SchemaCompatibilityError,
    Store,
    sanitize_log_value,
    validate_fault_policy,
    validate_request_payload,
    version_metadata,
)

LOG = logging.getLogger("reference-api-asgi")


def create_asgi_app(database_url=None, fault=None, delay=None):
    """Build a FastAPI ASGI application backed by the versioned Store."""
    resolved_fault = fault if fault is not None else os.getenv("TEST_FAULT", "none")
    resolved_delay = float(delay if delay is not None else os.getenv("TEST_DELAY_SECONDS", "2"))
    validate_fault_policy(resolved_fault, resolved_delay)
    if resolved_fault == "startup":
        raise RuntimeError("Injected startup failure")

    store = Store(database_url or os.getenv("DATABASE_URL", "sqlite:///data/requests.sqlite3"))
    try:
        mig = store.migrate()
        schema_ver = mig["schema_version"]
    except SchemaCompatibilityError as exc:
        schema_ver = exc.observed_version
    meta = version_metadata(schema_version=schema_ver)

    @asynccontextmanager
    async def lifespan(_app: FastAPI):
        yield

    app = FastAPI(title="LaunchControl Reference API", version=meta["image_version"], lifespan=lifespan)
    app.state.store = store
    app.state.meta = meta
    app.state.fault = resolved_fault
    app.state.delay = resolved_delay

    def _reply(status_code, payload, request_id):
        return JSONResponse(
            status_code=status_code,
            content=payload,
            headers={"X-Request-ID": request_id, "Cache-Control": "no-store"},
        )

    @app.middleware("http")
    async def structured_logging_middleware(request: Request, call_next):
        start = time.monotonic()
        request_id = str(uuid4())
        request.state.request_id = request_id
        status_code = 500
        try:
            response = await call_next(request)
            status_code = response.status_code
            response.headers["X-Request-ID"] = request_id
            response.headers["Cache-Control"] = "no-store"
            return response
        except Exception:
            status_code = 503
            return _reply(503, {"error": "dependency_unavailable"}, request_id)
        finally:
            path = request.url.path
            LOG.info(
                json.dumps(
                    {
                        "event": "http_request",
                        "runtime": "asgi",
                        "request_id": request_id,
                        "method": request.method,
                        "route": sanitize_log_value("requests" if path.startswith("/requests") else path),
                        "status": status_code,
                        "duration_ms": round((time.monotonic() - start) * 1000, 3),
                        "commit_sha": sanitize_log_value(meta["commit_sha"]),
                        "image_version": sanitize_log_value(meta["image_version"]),
                        "image_digest": sanitize_log_value(meta["image_digest"]),
                        "configuration_version": sanitize_log_value(meta["configuration_version"]),
                        "schema_version": meta["schema_version"],
                    }
                )
            )

    @app.get("/live")
    async def live(request: Request):
        return _reply(200, {"status": "alive"}, request.state.request_id)

    @app.get("/ready")
    async def ready(request: Request):
        if app.state.fault == "readiness":
            return _reply(503, {"status": "not_ready", "reason": "injected_readiness_failure"}, request.state.request_id)
        try:
            info = app.state.store.check_readiness()
            return _reply(200, info, request.state.request_id)
        except SchemaCompatibilityError as exc:
            return _reply(
                503,
                {
                    "status": "not_ready",
                    "reason": exc.reason,
                    "observed_schema_version": exc.observed_version,
                    "supported_schema_range": [MIN_COMPATIBLE_SCHEMA_VERSION, MAX_COMPATIBLE_SCHEMA_VERSION],
                },
                request.state.request_id,
            )
        except Exception:
            return _reply(503, {"status": "not_ready", "reason": "database_unavailable"}, request.state.request_id)

    @app.get("/version")
    async def version(request: Request):
        try:
            current_ver = app.state.store.current_schema_version()
        except Exception:
            current_ver = app.state.meta["schema_version"]
        return _reply(200, {**app.state.meta, "schema_version": current_ver}, request.state.request_id)

    @app.post("/requests")
    async def create_request(request: Request):
        req_id = request.state.request_id
        if app.state.fault == "business":
            return _reply(503, {"error": "injected_business_failure"}, req_id)
        if app.state.fault == "delay":
            await asyncio.sleep(app.state.delay)
        if request.headers.get("transfer-encoding"):
            return _reply(400, {"error": "transfer_encoding_not_supported"}, req_id)
        ctype = (request.headers.get("content-type") or "").split(";")[0].strip().lower()
        if ctype != "application/json":
            return _reply(415, {"error": "application_json_required"}, req_id)
        raw = await request.body()
        if len(raw) > MAX_BODY:
            return _reply(413, {"error": "body_too_large"}, req_id)
        try:
            data = json.loads(raw)
        except (ValueError, UnicodeDecodeError):
            return _reply(400, {"error": "invalid_json"}, req_id)
        parsed, err = validate_request_payload(data)
        if err:
            return _reply(err[0], err[1], req_id)
        title, description = parsed
        key = request.headers.get("idempotency-key")
        if key is not None and not 1 <= len(key) <= 128:
            return _reply(400, {"error": "invalid_idempotency_key"}, req_id)
        synthetic = request.headers.get("x-synthetic-check") == "1" or title.startswith("smoke-")
        try:
            record, created = app.state.store.create(title, description, key, synthetic=synthetic)
        except ValueError:
            return _reply(409, {"error": "idempotency_payload_conflict"}, req_id)
        return _reply(201 if created else 200, record, req_id)

    @app.get("/requests/{request_id}")
    async def get_request(request_id: str, request: Request):
        req_id = request.state.request_id
        if app.state.fault == "business":
            return _reply(503, {"error": "injected_business_failure"}, req_id)
        if app.state.fault == "delay":
            await asyncio.sleep(app.state.delay)
        try:
            UUID(request_id)
        except ValueError:
            return _reply(404, {"error": "not_found"}, req_id)
        record = app.state.store.get(request_id)
        if not record:
            return _reply(404, {"error": "not_found"}, req_id)
        return _reply(200, record, req_id)

    return app


def app():
    """Uvicorn factory entrypoint: uvicorn app.asgi:app --factory."""
    logging.basicConfig(level=logging.INFO, format="%(message)s")
    return create_asgi_app()
