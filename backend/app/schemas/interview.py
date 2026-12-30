"""Interview configuration and session Pydantic schemas."""

from __future__ import annotations

from datetime import datetime
from typing import Dict, List, Literal, Optional

from pydantic import BaseModel, Field

InterviewCategory = Literal["HR", "Technical", "Managerial", "Academic"]
ExperienceLevel = Literal["Entry-Level", "Intermediate", "Senior"]
InterviewMode = Literal["Voice-to-Voice", "Text-Based"]


class InterviewCreateRequest(BaseModel):
    candidate_id: Optional[str] = None
    candidate_name: str = Field(default="Candidate", max_length=200)
    candidate_email: Optional[str] = Field(default=None, max_length=255)
    profile_id: Optional[str] = None

    category: InterviewCategory
    experience_level: ExperienceLevel
    target_role: str = Field(..., min_length=2, max_length=200)
    subdomain: str = Field(..., min_length=2, max_length=120)
    language: str = Field(default="en-US", max_length=24)
    duration_minutes: int = Field(default=15, ge=5, le=90)
    question_limit: int = Field(default=6, ge=2, le=20)
    mode: InterviewMode = "Text-Based"
    webcam_enabled_preference: bool = False
    job_description: str = Field(default="", max_length=15000)
    academic_level: Optional[str] = Field(default=None, max_length=80)
    project_assessment_enabled: bool = False


class InterviewConfigCatalogOut(BaseModel):
    categories: Dict[str, List[str]]
    experience_levels: List[str]
    modes: List[str]
    languages: List[Dict[str, str]]
    academic_levels: List[str]
    gemini_configured: bool
    gemini_model: str


class InterviewOut(BaseModel):
    id: str
    candidate_id: str
    profile_id: Optional[str] = None
    category: str
    experience_level: str
    target_role: str
    subdomain: str
    language: str
    duration_minutes: int
    question_limit: int
    mode: str
    webcam_enabled_preference: bool
    project_assessment_enabled: bool = False
    status: str
    is_sample: bool
    elapsed_seconds: int
    adaptive_state: Dict
    started_at: Optional[datetime] = None
    completed_at: Optional[datetime] = None
    created_at: datetime

    model_config = {"from_attributes": True}
