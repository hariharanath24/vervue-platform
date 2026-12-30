"""Application configuration loaded from environment variables."""

from __future__ import annotations

import os
from functools import lru_cache
from pathlib import Path
from typing import List

from dotenv import load_dotenv

BACKEND_DIR = Path(__file__).resolve().parent.parent
PROJECT_ROOT = BACKEND_DIR.parent


def _normalize_database_url(database_url: str) -> str:
    if database_url.startswith("postgres://"):
        return "postgresql+psycopg://" + database_url[len("postgres://") :]
    if database_url.startswith("postgresql://"):
        return "postgresql+psycopg://" + database_url[len("postgresql://") :]
    return database_url


# Load .env from backend/ if present (does not override already-set env vars)
load_dotenv(BACKEND_DIR / ".env", override=False)


class Settings:
    """Centralized, validated backend settings."""

    def __init__(self) -> None:
        self.app_name: str = "VERVUE — AI-Based Adaptive Interviewer"
        self.app_version: str = "1.0.0"

        # AI settings (exclusively backend-side; never exposed to frontend)
        self.gemini_api_key: str = os.getenv("GEMINI_API_KEY", "").strip()
        self.gemini_model: str = os.getenv("GEMINI_MODEL", "gemini-3.5-flash-lite").strip() or "gemini-3.5-flash-lite"
        self.gemini_timeout_seconds: int = int(os.getenv("GEMINI_TIMEOUT_SECONDS", "45"))
        self.gemini_max_retries: int = int(os.getenv("GEMINI_MAX_RETRIES", "2"))

        self.is_serverless: bool = bool(
            os.getenv("VERCEL") or os.getenv("AWS_LAMBDA_FUNCTION_NAME")
        )

        # Writable storage base (Vercel deployment package is read-only outside /tmp)
        runtime_base = Path("/tmp/vervue") if self.is_serverless else BACKEND_DIR

        # Database settings (prefer managed PostgreSQL via DATABASE_URL in production)
        default_db = f"sqlite:///{(runtime_base / 'vervue.db').as_posix()}"
        self.database_url: str = _normalize_database_url(
            os.getenv("DATABASE_URL", default_db).strip() or default_db
        )
        self.database_backend: str = (
            "postgresql" if self.database_url.startswith("postgresql") else "sqlite"
        )

        # CORS (avoid defaulting to localhost in serverless production)
        default_cors = (
            ""
            if self.is_serverless
            else "http://localhost:8000,http://127.0.0.1:8000,http://localhost:5173,http://127.0.0.1:5173"
        )
        raw_origins = os.getenv("CORS_ORIGINS", default_cors)
        origins: List[str] = [o.strip() for o in raw_origins.split(",") if o.strip()]
        vercel_url = os.getenv("VERCEL_URL", "").strip()
        if vercel_url:
            v_origin = vercel_url if vercel_url.startswith("https://") else f"https://{vercel_url}"
            if v_origin not in origins:
                origins.append(v_origin)
        vercel_prod = os.getenv("VERCEL_PROJECT_PRODUCTION_URL", "").strip()
        if vercel_prod:
            vp_origin = vercel_prod if vercel_prod.startswith("https://") else f"https://{vercel_prod}"
            if vp_origin not in origins:
                origins.append(vp_origin)
        self.cors_origins: List[str] = origins

        # File upload constraints
        self.max_upload_size_mb: int = max(1, int(os.getenv("MAX_UPLOAD_SIZE_MB", "10")))
        self.max_upload_bytes: int = self.max_upload_size_mb * 1024 * 1024
        self.allowed_resume_extensions: tuple[str, ...] = (".pdf", ".docx", ".txt", ".md")

        # Storage directories
        self.upload_dir: Path = runtime_base / "uploads"
        self.project_upload_dir: Path = runtime_base / "project_uploads"
        self.report_dir: Path = runtime_base / "reports"
        self.frontend_html_path: Path = PROJECT_ROOT / "vervue_ai.html"

        # Project Deep-Dive delayed evaluation configuration (days)
        self.deep_dive_review_days_min: int = max(0, int(os.getenv("DEEP_DIVE_REVIEW_DAYS_MIN", "7")))
        self.deep_dive_review_days_max: int = max(self.deep_dive_review_days_min, int(os.getenv("DEEP_DIVE_REVIEW_DAYS_MAX", "14")))
        self.deep_dive_default_review_days: int = max(
            self.deep_dive_review_days_min,
            min(self.deep_dive_review_days_max, int(os.getenv("DEEP_DIVE_DEFAULT_REVIEW_DAYS", "10"))),
        )
        self.deep_dive_required_live_rounds: int = max(1, int(os.getenv("DEEP_DIVE_REQUIRED_LIVE_ROUNDS", "3")))
        self.admin_eval_token: str = os.getenv("ADMIN_EVAL_TOKEN", "").strip()
        self.max_project_upload_mb: int = max(1, int(os.getenv("MAX_PROJECT_UPLOAD_MB", "25")))
        self.max_project_upload_bytes: int = self.max_project_upload_mb * 1024 * 1024

        self.debug: bool = os.getenv("DEBUG", "false").lower() in ("1", "true", "yes")

        self.upload_dir.mkdir(parents=True, exist_ok=True)
        self.project_upload_dir.mkdir(parents=True, exist_ok=True)
        self.report_dir.mkdir(parents=True, exist_ok=True)

    @property
    def is_gemini_configured(self) -> bool:
        return bool(self.gemini_api_key and self.gemini_api_key != "your_gemini_api_key_here")


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    return Settings()
