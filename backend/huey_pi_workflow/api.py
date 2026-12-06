"""FastAPI HTTP transport for huey-pi-ai-workflow with outermost CORS, bounded threadpool, and error envelopes."""

from __future__ import annotations

import re
import uuid
from typing import Any

from anyio import CapacityLimiter, to_thread
from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse, Response
from starlette.datastructures import Headers
from starlette.exceptions import HTTPException as StarletteHTTPException
from starlette.types import ASGIApp, Message, Receive, Scope, Send

from . import __version__
from .api_models import (
    BenchmarksResponse,
    ErrorEnvelopeModel,
    HealthResponse,
    InspectCustomRequest,
    InspectionResponse,
    InspectPresetRequest,
    LabSimulateRequest,
    LabSimulateResponse,
    MetaResponse,
    PresetsListResponse,
    SecurityAuditRequest,
    SecurityAuditResponse,
)
from .config import HARD_API_BODY_BYTES, Settings
from .errors import HueyPiError, UnsafeSerializationError
from .security import sanitize_response_text, strict_json_loads
from .service import WorkflowGuardService

_REQUEST_ID_RE = re.compile(r"^[A-Za-z0-9._-]{1,64}$")
_JSON_POST_PATHS = frozenset({
    "/api/v1/inspect/preset", "/api/v1/inspect/custom", "/api/v1/lab/simulate", "/api/v1/security/audit",
})


def _extract_request_id(headers: list[tuple[bytes, bytes]]) -> str:
    """Validate X-Request-ID using strict ASCII decoding + fullmatch (never silently drop bytes)."""
    for raw_k, raw_v in headers:
        if raw_k.lower() == b"x-request-id":
            try:
                candidate = raw_v.decode("ascii")
            except UnicodeDecodeError:
                break
            if _REQUEST_ID_RE.fullmatch(candidate):
                return candidate
            break
    return f"req_{uuid.uuid4().hex[:12]}"


def _error_payload(code: str, message: str, request_id: str, detail: Any = None) -> dict[str, Any]:
    return {
        "error": {
            "code": code,
            "message": message,
            "detail": detail,
            "request_id": request_id,
        }
    }


class RequestGuardMiddleware:
    """Pure ASGI middleware enforcing hard HTTP body ceiling (413), X-Request-ID, and sanitized 500s."""

    def __init__(self, app: ASGIApp, *, max_body_bytes: int = HARD_API_BODY_BYTES) -> None:
        self.app = app
        self.max_body_bytes = max_body_bytes

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return

        headers: list[tuple[bytes, bytes]] = list(scope.get("headers", []))
        request_id = _extract_request_id(headers)
        state = scope.setdefault("state", {})
        state["request_id"] = request_id

        # Fast-reject oversized Content-Length header
        for raw_k, raw_v in headers:
            if raw_k.lower() == b"content-length":
                try:
                    cl = int(raw_v.decode("ascii").strip())
                except (UnicodeDecodeError, ValueError):
                    cl = -1
                if cl > self.max_body_bytes:
                    resp = JSONResponse(
                        status_code=413,
                        content=_error_payload(
                            "PAYLOAD_TOO_LARGE",
                            f"Request body exceeds hard API limit of {self.max_body_bytes} bytes.",
                            request_id,
                        ),
                        headers={"X-Request-ID": request_id},
                    )
                    await resp(scope, receive, send)
                    return

        received_bytes = 0
        response_started = False

        async def guarded_receive() -> Message:
            nonlocal received_bytes
            message = await receive()
            if message["type"] == "http.request":
                chunk = message.get("body", b"")
                received_bytes += len(chunk)
                if received_bytes > self.max_body_bytes:
                    raise _BodyLimitExceeded()
            return message

        async def send_with_request_id(message: Message) -> None:
            nonlocal response_started
            if message["type"] == "http.response.start":
                response_started = True
                raw_headers = [(k, v) for k, v in message.get("headers", []) if k.lower() != b"x-request-id"]
                message["headers"] = [*raw_headers, (b"x-request-id", request_id.encode("ascii"))]
            await send(message)

        try:
            route_path = scope["path"]
            root_path = scope.get("root_path", "")
            if root_path and route_path.startswith(root_path + "/"):
                route_path = route_path[len(root_path):]
            if scope["method"] == "POST" and route_path in _JSON_POST_PATHS:
                # Read once under the streaming ceiling before FastAPI's permissive JSON decoder.
                buffered = bytearray()
                while True:
                    chunk = await guarded_receive()
                    if chunk["type"] == "http.disconnect":
                        return
                    buffered.extend(chunk.get("body", b""))
                    if not chunk.get("more_body", False):
                        break
                body = bytes(buffered)
                if body:
                    strict_json_loads(body, max_bytes=self.max_body_bytes, max_depth=64)
                first = True

                async def replay_body() -> Message:
                    nonlocal first
                    if first:
                        first = False
                        return {"type": "http.request", "body": body, "more_body": False}
                    return await receive()

                await self.app(scope, replay_body, send_with_request_id)
            else:
                await self.app(scope, guarded_receive, send_with_request_id)
            return
        except _BodyLimitExceeded:
            if response_started:
                raise
            status = 413
            content = _error_payload(
                "PAYLOAD_TOO_LARGE", f"Request body exceeds hard API limit of {self.max_body_bytes} bytes.", request_id
            )
        except UnsafeSerializationError as exc:
            if response_started:
                raise
            status = 422
            content = _error_payload(
                "VALIDATION_ERROR", "Request schema validation failed.", request_id,
                [{"loc": ["body"], "msg": exc.message, "type": "value_error.json"}],
            )
        except Exception:
            if response_started:
                raise
            status = 500
            content = _error_payload("INTERNAL_ERROR", "An unexpected internal error occurred.", request_id)
        await JSONResponse(content=content, status_code=status)(scope, receive, send_with_request_id)


class _BodyLimitExceeded(Exception):
    pass


class RequestIdCORSMiddleware(CORSMiddleware):
    def preflight_response(self, request_headers: Headers) -> Response:
        response = super().preflight_response(request_headers)
        request_id = _extract_request_id(request_headers.raw)
        if response.status_code == 400:
            cors_headers = {
                key: value for key, value in response.headers.items()
                if key not in ("content-type", "content-length")
            }
            response = JSONResponse(
                _error_payload("BAD_REQUEST", "CORS preflight was rejected.", request_id),
                status_code=400,
                headers=cors_headers,
            )
        response.headers["X-Request-ID"] = request_id
        return response


class WorkflowAPI(FastAPI):
    def build_middleware_stack(self) -> ASGIApp:
        cfg: Settings = self.state.settings
        return RequestIdCORSMiddleware(
            super().build_middleware_stack(),
            allow_origins=cfg.cors_origin_list,
            allow_credentials=False,
            allow_methods=["GET", "POST", "OPTIONS"],
            allow_headers=["Content-Type", "X-Request-ID"],
            expose_headers=["X-Request-ID"],
        )


def _disable_fastapi_otel_if_needed(app: FastAPI) -> None:
    """Guard against FastAPI 0.165 native OTel middleware mismatch with opentelemetry-api 1.46."""
    if hasattr(app, "otel_enabled"):
        app.otel_enabled = False


def create_app(settings: Settings | None = None) -> FastAPI:
    cfg = settings or Settings()
    svc = WorkflowGuardService(cfg)
    general_limiter = CapacityLimiter(8)
    sim_limiter = CapacityLimiter(2)

    app = WorkflowAPI(
        title="huey-pi-ai-workflow API",
        version=__version__,
        description=(
            "Durable Raspberry Pi 4B (4GB RAM) embedded AI workflow DAG runtime, "
            "4GB model-slot & thermal governor, and forensic console built on unmodified coleifer/huey."
        ),
        responses={
            400: {"model": ErrorEnvelopeModel, "description": "Domain validation or policy error"},
            413: {"model": ErrorEnvelopeModel, "description": "Request body or field exceeds hard ceiling"},
            422: {"model": ErrorEnvelopeModel, "description": "Schema validation error"},
            500: {"model": ErrorEnvelopeModel, "description": "Sanitized internal server error"},
        },
    )
    _disable_fastapi_otel_if_needed(app)
    app.state.service = svc
    app.state.settings = cfg

    app.add_middleware(RequestGuardMiddleware, max_body_bytes=HARD_API_BODY_BYTES)

    def _rid(request: Request) -> str:
        rid = getattr(request.state, "request_id", None)
        return str(rid) if isinstance(rid, str) and rid else f"req_{uuid.uuid4().hex[:12]}"

    @app.exception_handler(HueyPiError)
    async def handle_domain_error(request: Request, exc: HueyPiError) -> JSONResponse:
        rid = _rid(request)
        return JSONResponse(
            status_code=exc.status_code,
            content=_error_payload(exc.code, sanitize_response_text(exc.message), rid, detail=exc.detail),
            headers={"X-Request-ID": rid},
        )

    @app.exception_handler(RequestValidationError)
    async def handle_validation_error(request: Request, exc: RequestValidationError) -> JSONResponse:
        rid = _rid(request)
        sanitized = [
            {
                "loc": [
                    sanitize_response_text(part) if isinstance(part, str) else part for part in err.get("loc", ())
                ],
                "msg": sanitize_response_text(str(err.get("msg", "Invalid field"))),
                "type": str(err.get("type", "value_error")),
            }
            for err in exc.errors()
        ]
        return JSONResponse(
            status_code=422,
            content=_error_payload("VALIDATION_ERROR", "Request schema validation failed.", rid, detail=sanitized),
            headers={"X-Request-ID": rid},
        )

    @app.exception_handler(StarletteHTTPException)
    async def handle_http_exception(request: Request, exc: StarletteHTTPException) -> JSONResponse:
        rid = _rid(request)
        code = "NOT_FOUND" if exc.status_code == 404 else "BAD_REQUEST"
        return JSONResponse(
            status_code=exc.status_code,
            content=_error_payload(code, sanitize_response_text(str(exc.detail or "HTTP error")), rid),
            headers=exc.headers,
        )

    @app.get("/health", response_model=HealthResponse, tags=["system"])
    async def health() -> HealthResponse:
        return HealthResponse(status="ok")

    @app.get("/api/v1/meta", response_model=MetaResponse, tags=["system"])
    async def get_meta() -> MetaResponse:
        return await to_thread.run_sync(svc.get_meta, limiter=general_limiter)

    @app.get("/api/v1/presets", response_model=PresetsListResponse, tags=["inspector"])
    async def list_presets() -> PresetsListResponse:
        return svc.list_presets()

    @app.post(
        "/api/v1/inspect/preset",
        response_model=InspectionResponse,
        responses={404: {"model": ErrorEnvelopeModel, "description": "Preset not found"}},
        tags=["inspector"],
    )
    async def inspect_preset(req: InspectPresetRequest) -> InspectionResponse:
        return await to_thread.run_sync(svc.inspect_preset, req, limiter=general_limiter)

    @app.post("/api/v1/inspect/custom", response_model=InspectionResponse, tags=["inspector"])
    async def inspect_custom(req: InspectCustomRequest) -> InspectionResponse:
        return await to_thread.run_sync(svc.inspect_custom, req, limiter=general_limiter)

    @app.post(
        "/api/v1/lab/simulate",
        response_model=LabSimulateResponse,
        responses={400: {"model": ErrorEnvelopeModel, "description": "Invalid Pi 4B simulation policy"}},
        tags=["lab"],
    )
    async def simulate_lab(req: LabSimulateRequest) -> LabSimulateResponse:
        return await to_thread.run_sync(svc.simulate_lab, req, limiter=sim_limiter)

    @app.post(
        "/api/v1/security/audit",
        response_model=SecurityAuditResponse,
        responses={429: {"model": ErrorEnvelopeModel, "description": "Audit replay cache capacity exhausted"}},
        tags=["security"],
    )
    async def security_audit(req: SecurityAuditRequest) -> SecurityAuditResponse:
        return await to_thread.run_sync(svc.security_audit, req, limiter=general_limiter)

    @app.get("/api/v1/benchmarks", response_model=BenchmarksResponse, tags=["benchmarks"])
    async def get_benchmarks() -> BenchmarksResponse:
        return await to_thread.run_sync(svc.get_benchmarks, limiter=general_limiter)

    return app


app = create_app()
