"""VERVUE FastAPI Main Application."""

from __future__ import annotations

import asyncio
import json
import logging
import os
from contextlib import asynccontextmanager

from fastapi import FastAPI, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, JSONResponse, PlainTextResponse, Response

from app.api import (
    assessments,
    candidates,
    intelligence,
    interviews,
    project_assessment,
    project_deep_dive,
    reports,
    responses,
    resumes,
    workflow,
)
from app.config import get_settings
from app.database import SessionLocal, init_db
from app.services.deep_dive_service import process_due_evaluations

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s %(levelname)s [%(name)s] %(message)s",
)
logger = logging.getLogger("vervue")


async def _delayed_evaluation_worker() -> None:
    """Persistent non-blocking background scheduler checking due Project Deep-Dive evaluations."""
    while True:
        try:
            db = SessionLocal()
            try:
                count = process_due_evaluations(db)
                if count:
                    logger.info("Processed %d due Project Deep-Dive evaluation(s).", count)
            finally:
                db.close()
        except Exception as exc:
            logger.warning("Delayed evaluation worker tick error: %s", type(exc).__name__)
        await asyncio.sleep(3600)  # Check hourly (survives restarts via SQLite schedules)


@asynccontextmanager
async def lifespan(_app: FastAPI):
    init_db()
    logger.info("VERVUE database initialized.")
    is_serverless = bool(os.getenv("VERCEL") or os.getenv("AWS_LAMBDA_FUNCTION_NAME"))
    worker_task = None if is_serverless else asyncio.create_task(_delayed_evaluation_worker())
    try:
        yield
    finally:
        if worker_task is not None:
            worker_task.cancel()
            try:
                await worker_task
            except asyncio.CancelledError:
                pass


def create_app() -> FastAPI:
    settings = get_settings()
    app = FastAPI(
        title=settings.app_name,
        version=settings.app_version,
        description="Evidence-Driven Adaptive Interview Intelligence Backend",
        lifespan=lifespan,
    )

    # CORS configuration (restricted to configured origins)
    app.add_middleware(
        CORSMiddleware,
        allow_origins=settings.cors_origins,
        allow_credentials=True,
        allow_methods=["GET", "POST", "PUT", "DELETE", "OPTIONS"],
        allow_headers=["Content-Type", "Authorization"],
    )

    # Basic security headers middleware
    @app.middleware("http")
    async def add_security_headers(request: Request, call_next):
        response = await call_next(request)
        response.headers["X-Content-Type-Options"] = "nosniff"
        response.headers["X-Frame-Options"] = "SAMEORIGIN"
        response.headers["Referrer-Policy"] = "strict-origin-when-cross-origin"
        return response

    # Global fallback error handler (never leaks secrets or tracebacks)
    @app.exception_handler(Exception)
    async def unhandled_exception_handler(_request: Request, exc: Exception):
        logger.exception("Unhandled server error: %s", type(exc).__name__)
        return JSONResponse(
            status_code=500,
            content={"detail": "An unexpected server error occurred. Your saved data is safe—please retry."},
        )

    # Health check (never exposes API key or DB credentials)
    @app.get("/api/health", tags=["System"])
    def health_check():
        return {
            "status": "ok",
            "app": settings.app_name,
            "version": settings.app_version,
            "gemini_configured": settings.is_gemini_configured,
            "gemini_model": settings.gemini_model,
            "database_backend": settings.database_backend,
            "persistent_storage": settings.database_backend == "postgresql" or not settings.is_serverless,
        }

    # Local dev & FastAPI-hosted runtime config matching Vercel's api/config.js
    @app.get("/api/config.js", include_in_schema=False)
    def serve_runtime_config():
        from urllib.parse import urlparse

        configured = os.getenv("VERVUE_API_BASE_URL", "").strip()
        if not configured:
            body = 'window.VERVUE_API_BASE_URL = "";'
        else:
            parsed = urlparse(configured)
            if parsed.scheme != "https" or not parsed.netloc or parsed.path not in ("", "/") or parsed.query or parsed.fragment:
                body = 'window.VERVUE_API_CONFIG_ERROR = "The production API URL must be an HTTPS origin without a path.";'
            else:
                origin = f"{parsed.scheme}://{parsed.netloc}"
                body = f"window.VERVUE_API_BASE_URL = {json.dumps(origin)};"
        return PlainTextResponse(
            body,
            media_type="application/javascript; charset=utf-8",
            headers={"Cache-Control": "no-store"},
        )

    @app.get("/api/config.js", include_in_schema=False)
    def frontend_runtime_config():
        api_base_url = os.getenv("VERVUE_API_BASE_URL", "").strip().rstrip("/")
        return Response(
            content=f"window.VERVUE_API_BASE_URL = {json.dumps(api_base_url)};",
            media_type="application/javascript",
            headers={"Cache-Control": "no-store"},
        )

    # Include modular REST routers
    app.include_router(candidates.router)
    app.include_router(resumes.router)
    app.include_router(interviews.router)
    app.include_router(responses.router)
    app.include_router(assessments.router)
    app.include_router(reports.router)
    app.include_router(project_assessment.router)
    app.include_router(project_deep_dive.router)
    app.include_router(intelligence.router)
    app.include_router(workflow.router)

    # Serve the preserved & upgraded frontend
    @app.get("/", include_in_schema=False)
    def serve_frontend():
        if settings.frontend_html_path.exists():
            return FileResponse(settings.frontend_html_path, media_type="text/html")
        return JSONResponse(
            status_code=404,
            content={"detail": "Frontend file vervue_ai.html not found."},
        )

    return app


app = create_app()
