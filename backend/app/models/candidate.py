"""Candidate ORM model."""

from __future__ import annotations

import uuid
from datetime import datetime, timezone

from sqlalchemy import Boolean, DateTime, String
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.database import Base


def _utcnow() -> datetime:
    return datetime.now(timezone.utc)


class Candidate(Base):
    __tablename__ = "candidates"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=lambda: str(uuid.uuid4()))
    full_name: Mapped[str] = mapped_column(String(200), nullable=False, default="Candidate")
    email: Mapped[str | None] = mapped_column(String(255), nullable=True, index=True)
    is_sample: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow, onupdate=_utcnow)

    resumes = relationship("Resume", back_populates="candidate", cascade="all, delete-orphan")
    profiles = relationship("ExtractedProfile", back_populates="candidate", cascade="all, delete-orphan")
    interviews = relationship("InterviewSession", back_populates="candidate", cascade="all, delete-orphan")
