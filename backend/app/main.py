"""FastAPI application entry point for the Multi-Agent Business Assistant."""

from __future__ import annotations

import logging
import re
import uuid
from collections.abc import AsyncGenerator
from contextlib import asynccontextmanager

from fastapi import FastAPI, HTTPException, Request, status
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from sqlalchemy import text
from sqlalchemy.exc import SQLAlchemyError

from app.api.routes.admin_qa import router as admin_qa_router
from app.api.routes.analytics import router as analytics_router
from app.api.routes.auth import router as auth_router
from app.api.routes.chat import router as chat_router
from app.api.routes.handoffs import router as handoffs_router
from app.api.routes.kb import router as kb_router
from app.api.routes.sales import router as sales_router
from app.core.config import Settings, get_settings
from app.database.session import get_engine, reset_engine

logger = logging.getLogger(__name__)

_REQUEST_ID_SAFE_PATTERN = re.compile(r"^[A-Za-z0-9._-]{1,64}$")


def _parse_cors_origins(raw: str) -> list[str]:
    origins = [item.strip().rstrip("/") for item in raw.split(",") if item.strip()]
    return [origin for origin in origins if origin != "*"]


def create_app(
    *,
    settings: Settings | None = None,
    dispose_engine_on_shutdown: bool = False,
) -> FastAPI:
    """Create and configure the FastAPI application instance."""
    runtime_settings = get_settings() if settings is None else settings

    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncGenerator[None, None]:
        logger.info("Starting Multi-Agent Business Assistant API.")
        yield
        logger.info("Shutting down Multi-Agent Business Assistant API.")
        if dispose_engine_on_shutdown:
            reset_engine()

    app = FastAPI(
        title="Multi-Agent Business Assistant API",
        version="0.2.0",
        docs_url="/docs",
        redoc_url="/redoc",
        lifespan=lifespan,
    )
    app.state.settings = runtime_settings

    cors_origins = _parse_cors_origins(runtime_settings.api_cors_origins)
    if cors_origins:
        app.add_middleware(
            CORSMiddleware,
            allow_origins=cors_origins,
            allow_credentials=True,
            allow_methods=["GET", "POST", "PUT", "PATCH", "DELETE", "OPTIONS"],
            allow_headers=["Authorization", "Content-Type", "X-Request-ID"],
            expose_headers=["X-Request-ID", "Retry-After"],
        )

    @app.middleware("http")
    async def security_and_request_limits_middleware(request: Request, call_next):
        incoming_id = request.headers.get("X-Request-ID", "").strip()
        request_id = (
            incoming_id
            if _REQUEST_ID_SAFE_PATTERN.fullmatch(incoming_id)
            else str(uuid.uuid4())
        )
        request.state.request_id = request_id

        max_bytes = runtime_settings.api_max_request_body_bytes
        if request.method == "POST" and request.url.path == "/api/v1/analytics/datasets":
            # Allow configured dataset upload cap (+256 KiB multipart framing overhead)
            # strictly on the dataset upload route; all other endpoints keep the 64 KiB cap.
            max_bytes = max(
                max_bytes,
                int(runtime_settings.analytics_max_upload_size_mb) * 1024 * 1024 + 262_144,
            )
        elif request.method == "POST" and request.url.path == "/api/v1/admin/kb/documents":
            max_bytes = max(
                max_bytes,
                int(runtime_settings.kb_max_upload_size_mb) * 1024 * 1024 + 262_144,
            )
        elif request.method == "PUT" and request.url.path.startswith("/api/v1/chat/threads/"):
            # Allow persisted chat threads with embedded Analytics tables/charts up to 512 KiB.
            max_bytes = max(max_bytes, 512 * 1024)
        if request.method in {"POST", "PUT", "PATCH"}:
            content_length_raw = request.headers.get("content-length")
            if content_length_raw is not None:
                try:
                    content_length = int(content_length_raw)
                except ValueError:
                    return JSONResponse(
                        status_code=status.HTTP_400_BAD_REQUEST,
                        content={
                            "detail": "Invalid Content-Length header.",
                            "request_id": request_id,
                        },
                        headers={"X-Request-ID": request_id},
                    )
                if content_length > max_bytes:
                    return JSONResponse(
                        status_code=status.HTTP_413_REQUEST_ENTITY_TOO_LARGE,
                        content={
                            "detail": "Request body exceeds maximum allowed size.",
                            "request_id": request_id,
                        },
                        headers={"X-Request-ID": request_id},
                    )
            else:
                body = await request.body()
                if len(body) > max_bytes:
                    return JSONResponse(
                        status_code=status.HTTP_413_REQUEST_ENTITY_TOO_LARGE,
                        content={
                            "detail": "Request body exceeds maximum allowed size.",
                            "request_id": request_id,
                        },
                        headers={"X-Request-ID": request_id},
                    )

        response = await call_next(request)
        response.headers["X-Request-ID"] = request_id
        response.headers["X-Content-Type-Options"] = "nosniff"
        response.headers["X-Frame-Options"] = "DENY"
        response.headers["Referrer-Policy"] = "no-referrer"
        if request.url.path.startswith("/api/"):
            response.headers["Cache-Control"] = "no-store"
        return response

    @app.exception_handler(HTTPException)
    async def http_exception_handler(request: Request, exc: HTTPException):
        request_id = getattr(request.state, "request_id", None)
        return JSONResponse(
            status_code=exc.status_code,
            content={"detail": str(exc.detail), "request_id": request_id},
            headers=dict(exc.headers or {}),
        )

    @app.exception_handler(RequestValidationError)
    async def validation_exception_handler(
        request: Request,
        exc: RequestValidationError,
    ):
        request_id = getattr(request.state, "request_id", None)
        safe_errors = [
            {
                "loc": list(err.get("loc", ())),
                "msg": str(err.get("msg", "Invalid value")),
                "type": str(err.get("type", "validation_error")),
            }
            for err in exc.errors()[:20]
        ]
        return JSONResponse(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            content={
                "detail": "Request validation failed.",
                "errors": safe_errors,
                "request_id": request_id,
            },
        )

    @app.exception_handler(Exception)
    async def unhandled_exception_handler(request: Request, exc: Exception):
        request_id = getattr(request.state, "request_id", None)
        logger.exception("Unhandled API error request_id=%s", request_id)
        return JSONResponse(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            content={
                "detail": "Internal server error.",
                "request_id": request_id,
            },
        )

    @app.get("/health/live", tags=["health"])
    def health_live() -> dict[str, str]:
        return {"status": "ok"}

    @app.get("/health/ready", tags=["health"])
    def health_ready():
        try:
            with get_engine().connect() as conn:
                conn.execute(text("SELECT 1"))
        except SQLAlchemyError:
            return JSONResponse(
                status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                content={"status": "unavailable", "database": "error"},
            )
        return {"status": "ok", "database": "ok"}

    app.include_router(auth_router)
    app.include_router(sales_router)
    app.include_router(analytics_router)
    app.include_router(chat_router)
    app.include_router(handoffs_router)
    app.include_router(kb_router)
    app.include_router(admin_qa_router)
    return app


app = create_app()
