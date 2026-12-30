"""Resume and ExtractedProfile ORM models."""

from __future__ import annotations

import uuid
from datetime import datetime, timezone

from sqlalchemy import Boolean, DateTime, ForeignKey, Integer, JSON, String, Text
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.database import Base


def _utcnow() -> datetime:
    return datetime.now(timezone.utc)


class Resume(Base):
    __tablename__ = "resumes"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=lambda: str(uuid.uuid4()))
    candidate_id: Mapped[str] = mapped_column(String(36), ForeignKey("candidates.id", ondelete="CASCADE"), nullable=False, index=True)
    filename: Mapped[str] = mapped_column(String(255), nullable=False)
    file_type: Mapped[str] = mapped_column(String(16), nullable=False)
    file_size_bytes: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    raw_text: Mapped[str] = mapped_column(Text, nullable=False)
    parse_status: Mapped[str] = mapped_column(String(32), nullable=False, default="parsed")
    parse_error: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow)

    candidate = relationship("Candidate", back_populates="resumes")
    profile = relationship("ExtractedProfile", back_populates="resume", uselist=False, cascade="all, delete-orphan")


class ExtractedProfile(Base):
    __tablename__ = "extracted_profiles"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=lambda: str(uuid.uuid4()))
    candidate_id: Mapped[str] = mapped_column(String(36), ForeignKey("candidates.id", ondelete="CASCADE"), nullable=False, index=True)
    resume_id: Mapped[str | None] = mapped_column(String(36), ForeignKey("resumes.id", ondelete="SET NULL"), nullable=True, index=True)

    full_name: Mapped[str] = mapped_column(String(200), nullable=False, default="Candidate")
    summary: Mapped[str] = mapped_column(Text, nullable=False, default="")
    contact_info: Mapped[dict] = mapped_column(JSON, nullable=False, default=dict)
    education: Mapped[list] = mapped_column(JSON, nullable=False, default=list)
    skills: Mapped[list] = mapped_column(JSON, nullable=False, default=list)
    projects: Mapped[list] = mapped_column(JSON, nullable=False, default=list)
    experience: Mapped[list] = mapped_column(JSON, nullable=False, default=list)
    certifications: Mapped[list] = mapped_column(JSON, nullable=False, default=list)
    achievements: Mapped[list] = mapped_column(JSON, nullable=False, default=list)

    # Evidence matrix & JD matching
    evidence_matrix: Mapped[list] = mapped_column(JSON, nullable=False, default=list)
    jd_match: Mapped[dict] = mapped_column(JSON, nullable=False, default=dict)
    skills_not_mentioned: Mapped[list] = mapped_column(JSON, nullable=False, default=list)
    unsupported_skills: Mapped[list] = mapped_column(JSON, nullable=False, default=list)
    partially_supported_skills: Mapped[list] = mapped_column(JSON, nullable=False, default=list)
    claims_to_verify: Mapped[list] = mapped_column(JSON, nullable=False, default=list)

    reviewed_by_candidate: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    is_ai_analyzed: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow, onupdate=_utcnow)

    candidate = relationship("Candidate", back_populates="profiles")
    resume = relationship("Resume", back_populates="profile")
