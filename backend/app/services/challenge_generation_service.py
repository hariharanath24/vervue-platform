"""Build and validate candidate-safe challenges from curated project source."""

from __future__ import annotations

import logging

from app.services.project_repository_service import get_challenge

logger = logging.getLogger(__name__)


class ChallengeUnavailableError(RuntimeError):
    """Raised when a configured challenge cannot be built from its source."""


def generate_challenge(
    index: int,
    *,
    difficulty_adjustment: int = 0,
    follow_up: str = "",
) -> dict:
    try:
        challenge = get_challenge(
            index,
            difficulty_adjustment=difficulty_adjustment,
            follow_up=follow_up,
        )
    except (IndexError, KeyError, OSError, TypeError, ValueError) as exc:
        logger.exception("Could not build assessment challenge index=%s.", index)
        raise ChallengeUnavailableError("The configured assessment challenge could not be loaded.") from exc

    required_text = ("challenge_id", "project_id", "title", "instructions", "code", "language")
    missing = [field for field in required_text if not challenge.get(field)]
    if missing:
        logger.error(
            "Assessment challenge index=%s is incomplete; missing fields=%s.",
            index,
            missing,
        )
        raise ChallengeUnavailableError("The configured assessment challenge is incomplete.")
    return challenge
