"""Candidate and Resume Analysis Pydantic schemas."""

from __future__ import annotations

from datetime import datetime
from typing import Dict, List, Optional

from pydantic import BaseModel, Field


class CandidateCreate(BaseModel):
    full_name: str = Field(default="Candidate", min_length=1, max_length=200)
    email: Optional[str] = Field(default=None, max_length=255)


class CandidateOut(BaseModel):
    id: str
    full_name: str
    email: Optional[str] = None
    is_sample: bool = False
    created_at: datetime

    model_config = {"from_attributes": True}


class ProjectItem(BaseModel):
    title: str = Field(..., min_length=1)
    problem_addressed: str = ""
    objective: str = ""
    technologies: List[str] = Field(default_factory=list)
    implementation: str = ""
    contribution: str = ""
    challenges: str = ""
    results_outcomes: str = ""


class ExperienceItem(BaseModel):
    role: str = ""
    organization: str = ""
    duration: str = ""
    highlights: List[str] = Field(default_factory=list)


class EvidenceItem(BaseModel):
    skill: str
    classification: str = Field(
        default="Listed Skill",
        description="Listed Skill | Project Evidence | Experience Evidence | Certification Evidence",
    )
    supporting_detail: str = ""


class JDMatchItem(BaseModel):
    requirement: str
    status: str = Field(
        default="Not Established",
        description="Direct Match | Related Match | Not Established",
    )
    note: str = ""


class ContactInfo(BaseModel):
    """Explicit contact fields (avoids Dict/additionalProperties rejected by Gemini Developer API)."""

    email: str = ""
    phone: str = ""
    location: str = ""
    linkedin: str = ""
    github: str = ""


class AIResumeAnalysis(BaseModel):
    """Structured schema validated against Gemini resume analysis output."""

    full_name: str = "Candidate"
    summary: str = ""
    contact_info: ContactInfo = Field(default_factory=ContactInfo)
    education: List[str] = Field(default_factory=list)
    skills: List[str] = Field(default_factory=list)
    projects: List[ProjectItem] = Field(default_factory=list)
    experience: List[ExperienceItem] = Field(default_factory=list)
    certifications: List[str] = Field(default_factory=list)
    achievements: List[str] = Field(default_factory=list)
    evidence_matrix: List[EvidenceItem] = Field(default_factory=list)
    jd_match_items: List[JDMatchItem] = Field(default_factory=list)
    overall_jd_match_summary: str = "No job description provided."
    skills_not_mentioned: List[str] = Field(default_factory=list)
    unsupported_skills: List[str] = Field(default_factory=list)
    partially_supported_skills: List[str] = Field(default_factory=list)
    claims_to_verify: List[str] = Field(default_factory=list)


class ResumeAnalyzeTextRequest(BaseModel):
    candidate_id: Optional[str] = None
    resume_text: str = Field(..., min_length=20, max_length=60000)
    target_role: str = Field(default="Candidate", max_length=200)
    experience_level: str = Field(default="Intermediate", max_length=64)
    job_description: str = Field(default="", max_length=15000)
    filename: str = Field(default="pasted_resume.txt", max_length=255)


class ProfileUpdateRequest(BaseModel):
    full_name: Optional[str] = Field(default=None, max_length=200)
    summary: Optional[str] = None
    education: Optional[List[str]] = None
    skills: Optional[List[str]] = None
    projects: Optional[List[ProjectItem]] = None
    experience: Optional[List[ExperienceItem]] = None
    certifications: Optional[List[str]] = None
    achievements: Optional[List[str]] = None
    claims_to_verify: Optional[List[str]] = None
    reviewed_by_candidate: bool = True


class ProfileOut(BaseModel):
    id: str
    candidate_id: str
    resume_id: Optional[str] = None
    full_name: str
    summary: str
    contact_info: Dict
    education: List
    skills: List
    projects: List
    experience: List
    certifications: List
    achievements: List
    evidence_matrix: List
    jd_match: Dict
    skills_not_mentioned: List
    unsupported_skills: List
    partially_supported_skills: List
    claims_to_verify: List
    reviewed_by_candidate: bool
    is_ai_analyzed: bool
    created_at: datetime
    updated_at: datetime

    model_config = {"from_attributes": True}
