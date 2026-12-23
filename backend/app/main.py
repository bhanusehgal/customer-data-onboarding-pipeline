"""FastAPI application factory."""
from __future__ import annotations

import uuid
from contextlib import asynccontextmanager

import structlog
from fastapi import Depends, FastAPI, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse, Response
from prometheus_client import CONTENT_TYPE_LATEST, generate_latest

from app import db
from app.api import exceptions, mappings, misc, runs, sources
from app.api.deps import require_api_key
from app.config import get_settings
from app.exceptions.queue import QueueError
from app.idempotency import IdempotencyMiddleware
from app.mapping.registry import MappingError
from app.mock_api import billing
from app.observability.logging import configure_logging
from app.pipeline.orchestrator import PipelineError

log = structlog.get_logger(__name__)


def create_app() -> FastAPI:
    settings = get_settings()
    configure_logging()

    @asynccontextmanager
    async def lifespan(_: FastAPI):
        if settings.auto_create_schema:
            db.create_all()
        settings.upload_dir.mkdir(parents=True, exist_ok=True)
        log.info("startup", env=settings.env, mapper_mode=settings.mapper_mode, db=settings.db_url.split("://")[0])
        yield

    app = FastAPI(
        title="Customer Data Onboarding Pipeline",
        version="0.1.0",
        description="Profile -> propose mapping (LLM + rules) -> human approval -> deterministic validation -> "
                    "load or exception queue. Mutating endpoints accept an `Idempotency-Key` header.",
        lifespan=lifespan,
    )

    @app.middleware("http")
    async def correlation(request: Request, call_next):
        cid = request.headers.get("x-correlation-id") or uuid.uuid4().hex[:16]
        structlog.contextvars.clear_contextvars()
        structlog.contextvars.bind_contextvars(correlation_id=cid, path=request.url.path, method=request.method)
        response = await call_next(request)
        response.headers["x-correlation-id"] = cid
        return response

    app.add_middleware(IdempotencyMiddleware)
    app.add_middleware(CORSMiddleware, allow_origins=[o.strip() for o in settings.cors_origins.split(",") if o.strip()],
                       allow_methods=["*"], allow_headers=["*"], expose_headers=["x-correlation-id", "idempotent-replayed"])

    for exc_type in (PipelineError, MappingError, QueueError):
        @app.exception_handler(exc_type)
        async def handle(_: Request, exc: Exception):
            body = {"detail": exc.message}  # type: ignore[attr-defined]
            if getattr(exc, "details", None) is not None:
                body["details"] = exc.details  # type: ignore[attr-defined]
            return JSONResponse(status_code=exc.status, content=body)  # type: ignore[attr-defined]

    api_deps = [Depends(require_api_key)]
    for r in (sources.router, runs.router, mappings.router, exceptions.router, misc.router):
        app.include_router(r, prefix="/api", dependencies=api_deps)
    app.include_router(billing.router)

    @app.get("/healthz", tags=["ops"])
    def healthz():
        from sqlalchemy import text

        with db.session_scope() as s:
            s.execute(text("SELECT 1"))
        return {"status": "ok", "env": settings.env, "mapper_mode": settings.mapper_mode}

    @app.get("/metrics", tags=["ops"], include_in_schema=False)
    def metrics():
        return Response(generate_latest(), media_type=CONTENT_TYPE_LATEST)

    return app


app = create_app()
