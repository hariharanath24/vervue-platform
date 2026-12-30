"""CandidateResponse ORM model."""

from __future__ import annotations

import uuid
from datetime import datetime, timezone

from sqlalchemy import DateTime, ForeignKey, Integer, JSON, String, Text
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.database import Base


def _utcnow() -> datetime:
    return datetime.now(timezone.utc)


class CandidateResponse(Base):
    __tablename__ = "candidate_responses"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=lambda: str(uuid.uuid4()))
    interview_id: Mapped[str] = mapped_column(String(36), ForeignKey("interview_sessions.id", ondelete="CASCADE"), nullable=False, index=True)
    question_id: Mapped[str] = mapped_column(String(36), ForeignKey("interview_questions.id", ondelete="CASCADE"), nullable=False, unique=True, index=True)

    answer_text: Mapped[str] = mapped_column(Text, nullable=False)
    input_mode: Mapped[str] = mapped_column(String(32), nullable=False, default="text")  # text | voice
    response_duration_seconds: Mapped[int | None] = mapped_column(Integer, nullable=True)

    # Optional non-scoring voice delivery observations (never used to penalize accent/appearance)
    voice_metadata: Mapped[dict] = mapped_column(JSON, nullable=False, default=dict)

    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow)

    interview = relationship("InterviewSession", back_populates="responses")
    question = relationship("InterviewQuestion", back_populates="response")
    assessment = relationship("QuestionAssessment", back_populates="response", uselist=False, cascade="all, delete-orphan")
