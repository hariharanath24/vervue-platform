"""Explicit code-execution availability boundary; never executes in-process."""

from __future__ import annotations

from fastapi import HTTPException


def execution_status() -> dict[str, object]:
    return {
        "available": False,
        "reason": "No isolated execution service is configured.",
    }


def run_candidate_code(_code: str) -> None:
    raise HTTPException(
        status_code=503,
        detail=(
            "Code execution is unavailable: no isolated sandbox service is configured. "
            "Submitted code will not be executed or marked as passing."
        ),
    )
