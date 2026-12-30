"""Input sanitization and validation helpers."""

from __future__ import annotations

import re
from pathlib import Path
from typing import Optional

from fastapi import HTTPException, status

SAFE_FILENAME_RE = re.compile(r"[^a-zA-Z0-9._-]+")


def sanitize_filename(filename: str) -> str:
    """Strip path separators and unsafe characters from uploaded filenames."""
    base = Path(filename or "resume.txt").name
    cleaned = SAFE_FILENAME_RE.sub("_", base).strip("._")
    return cleaned[:120] or "resume.txt"


def validate_resume_file(filename: str, content_bytes: bytes, max_bytes: int, allowed_exts: tuple[str, ...]) -> str:
    """Validate uploaded resume extension, non-empty content, and size limit."""
    safe_name = sanitize_filename(filename)
    ext = Path(safe_name).suffix.lower()
    if ext not in allowed_exts:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"Unsupported file type '{ext or 'unknown'}'. Allowed formats: {', '.join(allowed_exts)}",
        )
    if not content_bytes:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Uploaded file is empty.",
        )
    if len(content_bytes) > max_bytes:
        max_mb = max_bytes / (1024 * 1024)
        raise HTTPException(
            status_code=status.HTTP_413_REQUEST_ENTITY_TOO_LARGE,
            detail=f"File exceeds maximum allowed size of {max_mb:.0f} MB.",
        )
    return ext


def clamp_score(value: Optional[float], low: float = 0.0, high: float = 4.0) -> Optional[float]:
    """Clamp a numeric score safely WITHOUT converting valid 0.0 to a default."""
    if value is None:
        return None
    try:
        num = float(value)
    except (TypeError, ValueError):
        return None
    if num != num:  # NaN check
        return None
    return round(max(low, min(high, num)), 2)


def clean_text(value: Optional[str], max_len: int = 12000) -> str:
    """Normalize whitespace-only strings and cap maximum length."""
    if not value:
        return ""
    return str(value).strip()[:max_len]
