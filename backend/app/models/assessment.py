"""QuestionAssessment and CompetencyAssessment ORM models (ORCE + BARS)."""

from __future__ import annotations

import uuid
from datetime import datetime, timezone

from sqlalchemy import Boolean, DateTime, Float, ForeignKey, Integer, JSON, String, Text
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.database import Base


def _utcnow() -> datetime:
    return datetime.now(timezone.utc)


class QuestionAssessment(Base):
    __tablename__ = "question_assessments"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=lambda: str(uuid.uuid4()))
    interview_id: Mapped[str] = mapped_column(String(36), ForeignKey("interview_sessions.id", ondelete="CASCADE"), nullable=False, index=True)
    question_id: Mapped[str] = mapped_column(String(36), ForeignKey("interview_questions.id", ondelete="CASCADE"), nullable=False, unique=True, index=True)
    response_id: Mapped[str] = mapped_column(String(36), ForeignKey("candidate_responses.id", ondelete="CASCADE"), nullable=False, unique=True)

    competency: Mapped[str] = mapped_column(String(120), nullable=False)
    is_warmup: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    excluded_from_scoring: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)

    # Separate Content vs Communication scores (BARS 1-4; 0.0 allowed if zero evidence)
    content_score: Mapped[float] = mapped_column(Float, nullable=False)
    communication_score: Mapped[float] = mapped_column(Float, nullable=False)
    bars_level: Mapped[int] = mapped_column(Integer, nullable=False)  # 1, 2, 3, or 4
    bars_label: Mapped[str] = mapped_column(String(80), nullable=False)

    # Independent Response Analysis dimensions (0-4)
    dimension_scores: Mapped[dict] = mapped_column(JSON, nullable=False, default=dict)
    communication_dimensions: Mapped[dict] = mapped_column(JSON, nullable=False, default=dict)

    # ORCE structured evidence
    observed_evidence: Mapped[list] = mapped_column(JSON, nullable=False, default=list)
    unverified_quotes_filtered: Mapped[list] = mapped_column(JSON, nullable=False, default=list)
    correct_concepts: Mapped[list] = mapped_column(JSON, nullable=False, default=list)
    incorrect_concepts: Mapped[list] = mapped_column(JSON, nullable=False, default=list)
    missing_concepts: Mapped[list] = mapped_column(JSON, nullable=False, default=list)
    misconceptions: Mapped[list] = mapped_column(JSON, nullable=False, default=list)
    unsupported_claims: Mapped[list] = mapped_column(JSON, nullable=False, default=list)
    strong_reasoning: Mapped[list] = mapped_column(JSON, nullable=False, default=list)
    weak_reasoning: Mapped[list] = mapped_column(JSON, nullable=False, default=list)
    evidence_of_practical_understanding: Mapped[str] = mapped_column(Text, nullable=False, default="")

    improvement_tip: Mapped[str] = mapped_column(Text, nullable=False, default="")
    adaptive_action_chosen: Mapped[str] = mapped_column(String(80), nullable=False, default="")
    adaptive_rationale: Mapped[str] = mapped_column(Text, nullable=False, default="")
    evaluation_source: Mapped[str] = mapped_column(String(32), nullable=False, default="gemini")

    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow)

    interview = relationship("InterviewSession", back_populates="question_assessments")
    question = relationship("InterviewQuestion", back_populates="assessment")
    response = relationship("CandidateResponse", back_populates="assessment")


class CompetencyAssessment(Base):
    __tablename__ = "competency_assessments"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=lambda: str(uuid.uuid4()))
    interview_id: Mapped[str] = mapped_column(String(36), ForeignKey("interview_sessions.id", ondelete="CASCADE"), nullable=False, index=True)
    competency: Mapped[str] = mapped_column(String(120), nullable=False)
    questions_evaluated: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    average_content_score: Mapped[float] = mapped_column(Float, nullable=False, default=0.0)
    average_communication_score: Mapped[float] = mapped_column(Float, nullable=False, default=0.0)
    bars_level: Mapped[int] = mapped_column(Integer, nullable=False, default=1)
    bars_label: Mapped[str] = mapped_column(String(80), nullable=False, default="Insufficient Evidence")
    evidence_summary: Mapped[list] = mapped_column(JSON, nullable=False, default=list)
    missing_concepts: Mapped[list] = mapped_column(JSON, nullable=False, default=list)
    confidence: Mapped[str] = mapped_column(String(32), nullable=False, default="Low")

    interview = relationship("InterviewSession", back_populates="competency_assessments")
