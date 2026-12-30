"""InterviewQuestion ORM model."""

from __future__ import annotations

import uuid
from datetime import datetime, timezone

from sqlalchemy import Boolean, DateTime, ForeignKey, Integer, String, Text
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.database import Base


def _utcnow() -> datetime:
    return datetime.now(timezone.utc)


class InterviewQuestion(Base):
    __tablename__ = "interview_questions"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=lambda: str(uuid.uuid4()))
    interview_id: Mapped[str] = mapped_column(String(36), ForeignKey("interview_sessions.id", ondelete="CASCADE"), nullable=False, index=True)
    sequence_number: Mapped[int] = mapped_column(Integer, nullable=False)
    is_warmup: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    is_followup: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    parent_question_id: Mapped[str | None] = mapped_column(String(36), nullable=True)

    question_text: Mapped[str] = mapped_column(Text, nullable=False)
    question_type: Mapped[str] = mapped_column(String(64), nullable=False, default="Conceptual")
    competency: Mapped[str] = mapped_column(String(120), nullable=False)
    topic: Mapped[str] = mapped_column(String(160), nullable=False, default="")
    difficulty: Mapped[str] = mapped_column(String(48), nullable=False, default="Intermediate")
    adaptive_action: Mapped[str] = mapped_column(String(80), nullable=False, default="Initial Assessment")
    adaptive_rationale: Mapped[str] = mapped_column(Text, nullable=False, default="")
    expected_concepts: Mapped[str] = mapped_column(Text, nullable=False, default="")

    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow)

    interview = relationship("InterviewSession", back_populates="questions")
    response = relationship("CandidateResponse", back_populates="question", uselist=False, cascade="all, delete-orphan")
    assessment = relationship("QuestionAssessment", back_populates="question", uselist=False, cascade="all, delete-orphan")
