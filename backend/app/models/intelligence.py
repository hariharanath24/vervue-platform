"""ORM model for Unified Evidence-Based Candidate Intelligence Report."""

from __future__ import annotations

import uuid
from datetime import datetime, timezone

from sqlalchemy import Boolean, DateTime, Float, ForeignKey, JSON, String, Text
from sqlalchemy.orm import Mapped, mapped_column

from app.database import Base


def _utcnow() -> datetime:
    return datetime.now(timezone.utc)


class CandidateIntelligenceReport(Base):
    __tablename__ = "candidate_intelligence_reports"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=lambda: str(uuid.uuid4()))
    candidate_id: Mapped[str] = mapped_column(String(36), ForeignKey("candidates.id", ondelete="CASCADE"), nullable=False, index=True)
    target_role: Mapped[str] = mapped_column(String(200), nullable=False)
    job_description: Mapped[str] = mapped_column(Text, nullable=False, default="")

    # Primary calculated metrics (deterministic — never invented by LLM)
    overall_role_fit_pct: Mapped[float] = mapped_column(Float, nullable=False)
    eligibility_decision: Mapped[str] = mapped_column(String(64), nullable=False)  # Meets Expectations | Further Evaluation Required | Does Not Meet Expectations
    decision_explanation: Mapped[str] = mapped_column(Text, nullable=False, default="")
    is_provisional: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    mandatory_failure_flagged: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)

    # Recruiter-safe public payload (NO restricted statistical terminology)
    benchmark_config: Mapped[list] = mapped_column(JSON, nullable=False, default=list)
    skill_assessments: Mapped[list] = mapped_column(JSON, nullable=False, default=list)
    report_payload: Mapped[dict] = mapped_column(JSON, nullable=False, default=dict)

    # Internal calculation audit trail (NOT exposed in user-facing API responses)
    internal_calc_trace: Mapped[dict] = mapped_column(JSON, nullable=False, default=dict)

    pdf_path: Mapped[str | None] = mapped_column(String(500), nullable=True)
    generated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow)
