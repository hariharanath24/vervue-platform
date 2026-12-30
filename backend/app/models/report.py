"""FinalReport ORM model."""

from __future__ import annotations

import uuid
from datetime import datetime, timezone

from sqlalchemy import DateTime, Float, ForeignKey, Integer, JSON, String, Text
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.database import Base


def _utcnow() -> datetime:
    return datetime.now(timezone.utc)


class FinalReport(Base):
    __tablename__ = "final_reports"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=lambda: str(uuid.uuid4()))
    interview_id: Mapped[str] = mapped_column(String(36), ForeignKey("interview_sessions.id", ondelete="CASCADE"), nullable=False, unique=True, index=True)

    overall_score_10: Mapped[float] = mapped_column(Float, nullable=False)
    overall_label: Mapped[str] = mapped_column(String(80), nullable=False)
    content_score_bars: Mapped[float] = mapped_column(Float, nullable=False)
    communication_score_bars: Mapped[float] = mapped_column(Float, nullable=False)
    questions_evaluated: Mapped[int] = mapped_column(Integer, nullable=False)
    warmup_excluded_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)

    summary_narrative: Mapped[str] = mapped_column(Text, nullable=False, default="")
    report_payload: Mapped[dict] = mapped_column(JSON, nullable=False, default=dict)
    pdf_path: Mapped[str | None] = mapped_column(String(500), nullable=True)

    generated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow)

    interview = relationship("InterviewSession", back_populates="report")
