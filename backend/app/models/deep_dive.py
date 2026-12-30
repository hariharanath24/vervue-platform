"""ORM models for AI Project Deep-Dive & Delayed Evaluation."""

from __future__ import annotations

import uuid
from datetime import datetime, timezone

from sqlalchemy import Boolean, DateTime, Float, ForeignKey, Integer, JSON, String, Text
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.database import Base


def _utcnow() -> datetime:
    return datetime.now(timezone.utc)


class ProjectSubmission(Base):
    __tablename__ = "project_submissions"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=lambda: str(uuid.uuid4()))
    candidate_id: Mapped[str] = mapped_column(String(36), ForeignKey("candidates.id", ondelete="CASCADE"), nullable=False, index=True)
    unlock_interview_ids: Mapped[list] = mapped_column(JSON, nullable=False, default=list)

    # Candidate-provided project metadata
    project_title: Mapped[str] = mapped_column(String(240), nullable=False)
    project_description: Mapped[str] = mapped_column(Text, nullable=False, default="")
    technologies_claimed: Mapped[list] = mapped_column(JSON, nullable=False, default=list)
    individual_role: Mapped[str] = mapped_column(Text, nullable=False, default="")
    team_size: Mapped[int] = mapped_column(Integer, nullable=False, default=1)
    main_features: Mapped[list] = mapped_column(JSON, nullable=False, default=list)
    challenges_faced: Mapped[str] = mapped_column(Text, nullable=False, default="")
    project_duration: Mapped[str] = mapped_column(String(120), nullable=False, default="")
    github_url: Mapped[str | None] = mapped_column(String(500), nullable=True)

    # Stored uploaded file references (never executed)
    uploaded_files: Mapped[list] = mapped_column(JSON, nullable=False, default=list)

    # Static + AI analysis profile
    static_inventory: Mapped[dict] = mapped_column(JSON, nullable=False, default=dict)
    analysis_profile: Mapped[dict] = mapped_column(JSON, nullable=False, default=dict)
    analysis_limitations: Mapped[list] = mapped_column(JSON, nullable=False, default=list)

    # Lifecycle status
    # Project Submitted | Project Analysis Completed | Project Interview In Progress |
    # Project Interview Completed | Pending Evaluation | Evaluation In Progress | Final Report Generated
    status: Mapped[str] = mapped_column(String(64), nullable=False, default="Project Submitted", index=True)

    # Interview tracking
    question_limit: Mapped[int] = mapped_column(Integer, nullable=False, default=8)
    adaptive_state: Mapped[dict] = mapped_column(JSON, nullable=False, default=dict)

    # Delayed evaluation metadata
    submitted_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow)
    analyzed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    interview_started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    interview_completed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)

    questions = relationship(
        "DeepDiveQuestion",
        back_populates="submission",
        cascade="all, delete-orphan",
        order_by="DeepDiveQuestion.sequence_number",
    )
    schedule = relationship("DeepDiveEvaluationSchedule", back_populates="submission", uselist=False, cascade="all, delete-orphan")
    report = relationship("DeepDiveReport", back_populates="submission", uselist=False, cascade="all, delete-orphan")


class DeepDiveQuestion(Base):
    __tablename__ = "deep_dive_questions"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=lambda: str(uuid.uuid4()))
    submission_id: Mapped[str] = mapped_column(String(36), ForeignKey("project_submissions.id", ondelete="CASCADE"), nullable=False, index=True)
    sequence_number: Mapped[int] = mapped_column(Integer, nullable=False)
    area: Mapped[str] = mapped_column(String(120), nullable=False)
    competency: Mapped[str] = mapped_column(String(120), nullable=False)
    question_text: Mapped[str] = mapped_column(Text, nullable=False)
    evidence_file_ref: Mapped[str] = mapped_column(String(400), nullable=False, default="")
    adaptive_action: Mapped[str] = mapped_column(String(80), nullable=False, default="Initial Probe")
    adaptive_rationale: Mapped[str] = mapped_column(Text, nullable=False, default="")
    is_followup: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow)

    submission = relationship("ProjectSubmission", back_populates="questions")
    response = relationship("DeepDiveResponse", back_populates="question", uselist=False, cascade="all, delete-orphan")
    assessment = relationship("DeepDiveAssessment", back_populates="question", uselist=False, cascade="all, delete-orphan")


class DeepDiveResponse(Base):
    __tablename__ = "deep_dive_responses"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=lambda: str(uuid.uuid4()))
    submission_id: Mapped[str] = mapped_column(String(36), ForeignKey("project_submissions.id", ondelete="CASCADE"), nullable=False, index=True)
    question_id: Mapped[str] = mapped_column(String(36), ForeignKey("deep_dive_questions.id", ondelete="CASCADE"), nullable=False, unique=True)
    answer_text: Mapped[str] = mapped_column(Text, nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow)

    question = relationship("DeepDiveQuestion", back_populates="response")
    assessment = relationship("DeepDiveAssessment", back_populates="response", uselist=False, cascade="all, delete-orphan")


class DeepDiveAssessment(Base):
    __tablename__ = "deep_dive_assessments"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=lambda: str(uuid.uuid4()))
    submission_id: Mapped[str] = mapped_column(String(36), ForeignKey("project_submissions.id", ondelete="CASCADE"), nullable=False, index=True)
    question_id: Mapped[str] = mapped_column(String(36), ForeignKey("deep_dive_questions.id", ondelete="CASCADE"), nullable=False, unique=True)
    response_id: Mapped[str] = mapped_column(String(36), ForeignKey("deep_dive_responses.id", ondelete="CASCADE"), nullable=False, unique=True)

    competency: Mapped[str] = mapped_column(String(120), nullable=False)
    content_score: Mapped[float] = mapped_column(Float, nullable=False)
    communication_score: Mapped[float] = mapped_column(Float, nullable=False)
    bars_level: Mapped[int] = mapped_column(Integer, nullable=False)
    bars_label: Mapped[str] = mapped_column(String(80), nullable=False)
    evidence_quotes: Mapped[list] = mapped_column(JSON, nullable=False, default=list)
    project_evidence_refs: Mapped[list] = mapped_column(JSON, nullable=False, default=list)
    strengths: Mapped[list] = mapped_column(JSON, nullable=False, default=list)
    improvement_areas: Mapped[list] = mapped_column(JSON, nullable=False, default=list)
    contradictions: Mapped[list] = mapped_column(JSON, nullable=False, default=list)
    confidence_level: Mapped[str] = mapped_column(String(32), nullable=False, default="Moderate")
    adaptive_action_chosen: Mapped[str] = mapped_column(String(80), nullable=False, default="")
    adaptive_rationale: Mapped[str] = mapped_column(Text, nullable=False, default="")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow)

    question = relationship("DeepDiveQuestion", back_populates="assessment")
    response = relationship("DeepDiveResponse", back_populates="assessment")


class DeepDiveEvaluationSchedule(Base):
    __tablename__ = "deep_dive_evaluation_schedules"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=lambda: str(uuid.uuid4()))
    submission_id: Mapped[str] = mapped_column(String(36), ForeignKey("project_submissions.id", ondelete="CASCADE"), nullable=False, unique=True, index=True)
    submission_date: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow)
    review_start_date: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow)
    expected_result_date: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, index=True)
    review_window_days: Mapped[int] = mapped_column(Integer, nullable=False, default=10)
    status: Mapped[str] = mapped_column(String(64), nullable=False, default="Pending Evaluation", index=True)
    evaluation_type: Mapped[str] = mapped_column(String(64), nullable=False, default="Automated AI Evaluation")
    human_verified: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    triggered_by: Mapped[str | None] = mapped_column(String(120), nullable=True)
    completed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    last_error: Mapped[str | None] = mapped_column(Text, nullable=True)

    submission = relationship("ProjectSubmission", back_populates="schedule")


class DeepDiveReport(Base):
    __tablename__ = "deep_dive_reports"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=lambda: str(uuid.uuid4()))
    submission_id: Mapped[str] = mapped_column(String(36), ForeignKey("project_submissions.id", ondelete="CASCADE"), nullable=False, unique=True, index=True)
    overall_score_10: Mapped[float] = mapped_column(Float, nullable=False)
    overall_label: Mapped[str] = mapped_column(String(80), nullable=False)
    evaluation_type: Mapped[str] = mapped_column(String(64), nullable=False, default="Automated AI Evaluation")
    human_verified: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    report_payload: Mapped[dict] = mapped_column(JSON, nullable=False, default=dict)
    pdf_path: Mapped[str | None] = mapped_column(String(500), nullable=True)
    generated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow)

    submission = relationship("ProjectSubmission", back_populates="report")
