"""ORM model tracking the 6-stage candidate workflow and 7-day waiting period after Session 5."""

from __future__ import annotations

import uuid
from datetime import datetime, timezone

from sqlalchemy import Boolean, DateTime, ForeignKey, Integer, JSON, String, Text
from sqlalchemy.orm import Mapped, mapped_column

from app.database import Base


def _utcnow() -> datetime:
    return datetime.now(timezone.utc)


class CandidateWorkflowState(Base):
    __tablename__ = "candidate_workflow_states"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=lambda: str(uuid.uuid4()))
    candidate_id: Mapped[str] = mapped_column(String(36), ForeignKey("candidates.id", ondelete="CASCADE"), nullable=False, unique=True, index=True)
    is_sample: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)

    # Overall status: IN_PROGRESS | PENDING_FINAL_EVALUATION | FINAL_RESULTS_AVAILABLE
    overall_status: Mapped[str] = mapped_column(String(64), nullable=False, default="IN_PROGRESS", index=True)

    # Stage completion timestamps
    stage1_completed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    stage2_completed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    stage3_completed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    stage4_completed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    stage5_completed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)

    # 7-day waiting period starts ONLY after Session 5 (Unfamiliar Project)
    review_window_days: Mapped[int] = mapped_column(Integer, nullable=False, default=7)
    expected_result_date: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True, index=True)
    final_results_unlocked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    is_simulated_demo: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)

    final_report_payload: Mapped[dict] = mapped_column(JSON, nullable=False, default=dict)
    notes: Mapped[str] = mapped_column(Text, nullable=False, default="")
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow, onupdate=_utcnow)
