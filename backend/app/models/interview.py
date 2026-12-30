"""InterviewSession ORM model storing configuration and live adaptive state."""

from __future__ import annotations

import uuid
from datetime import datetime, timezone

from sqlalchemy import Boolean, DateTime, ForeignKey, Integer, JSON, String, Text
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.database import Base


def _utcnow() -> datetime:
    return datetime.now(timezone.utc)


class InterviewSession(Base):
    __tablename__ = "interview_sessions"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=lambda: str(uuid.uuid4()))
    candidate_id: Mapped[str] = mapped_column(String(36), ForeignKey("candidates.id", ondelete="CASCADE"), nullable=False, index=True)
    profile_id: Mapped[str | None] = mapped_column(String(36), ForeignKey("extracted_profiles.id", ondelete="SET NULL"), nullable=True)

    # Configuration
    category: Mapped[str] = mapped_column(String(64), nullable=False)  # HR | Technical | Managerial | Academic
    experience_level: Mapped[str] = mapped_column(String(64), nullable=False)  # Entry-Level | Intermediate | Senior
    target_role: Mapped[str] = mapped_column(String(200), nullable=False)
    subdomain: Mapped[str] = mapped_column(String(120), nullable=False)
    language: Mapped[str] = mapped_column(String(24), nullable=False, default="en-US")
    duration_minutes: Mapped[int] = mapped_column(Integer, nullable=False, default=15)
    question_limit: Mapped[int] = mapped_column(Integer, nullable=False, default=6)
    mode: Mapped[str] = mapped_column(String(64), nullable=False, default="Text-Based")  # Voice-to-Voice | Text-Based
    webcam_enabled_preference: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    job_description: Mapped[str] = mapped_column(Text, nullable=False, default="")
    academic_level: Mapped[str | None] = mapped_column(String(80), nullable=True)
    project_assessment_enabled: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)

    # Lifecycle & State Machine
    status: Mapped[str] = mapped_column(String(32), nullable=False, default="created")  # created | active | paused | completed
    is_sample: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    elapsed_seconds: Mapped[int] = mapped_column(Integer, nullable=False, default=0)

    # Structured Adaptive Engine State (controlled by backend)
    adaptive_state: Mapped[dict] = mapped_column(JSON, nullable=False, default=dict)

    started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    completed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow, onupdate=_utcnow)

    candidate = relationship("Candidate", back_populates="interviews")
    questions = relationship(
        "InterviewQuestion",
        back_populates="interview",
        cascade="all, delete-orphan",
        order_by="InterviewQuestion.sequence_number",
    )
    responses = relationship("CandidateResponse", back_populates="interview", cascade="all, delete-orphan")
    question_assessments = relationship("QuestionAssessment", back_populates="interview", cascade="all, delete-orphan")
    competency_assessments = relationship("CompetencyAssessment", back_populates="interview", cascade="all, delete-orphan")
    report = relationship("FinalReport", back_populates="interview", uselist=False, cascade="all, delete-orphan")
