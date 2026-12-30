"""Pydantic schemas for AI Project Deep-Dive & Delayed Evaluation."""

from __future__ import annotations

from typing import List, Optional

from pydantic import BaseModel, Field


class ProjectModuleItem(BaseModel):
    name: str = ""
    purpose: str = ""
    evidence_files: List[str] = Field(default_factory=list)


class ProjectEvidenceRef(BaseModel):
    file_path: str = ""
    observation: str = ""
    category: str = ""


class AIProjectAnalysisProfile(BaseModel):
    """Gemini-validated static project analysis profile (no Dict fields)."""

    project_overview: str = ""
    technical_stack: List[str] = Field(default_factory=list)
    architecture_summary: str = ""
    major_modules: List[ProjectModuleItem] = Field(default_factory=list)
    implementation_highlights: List[str] = Field(default_factory=list)
    identified_features: List[str] = Field(default_factory=list)
    potential_weaknesses: List[str] = Field(default_factory=list)
    areas_requiring_clarification: List[str] = Field(default_factory=list)
    evidence_references: List[ProjectEvidenceRef] = Field(default_factory=list)
    verified_technologies: List[str] = Field(default_factory=list)
    unverified_claims: List[str] = Field(default_factory=list)
    analysis_limitations: List[str] = Field(default_factory=list)


class AIDeepDiveQuestion(BaseModel):
    area: str = Field(..., description="One of Areas A-H")
    competency: str = Field(..., min_length=2)
    question_text: str = Field(..., min_length=10)
    evidence_file_ref: str = ""
    adaptive_action: str = "Initial Probe"
    adaptive_rationale: str = ""


class AIDeepDiveEvaluation(BaseModel):
    content_score: float = Field(..., ge=0.0, le=4.0)
    communication_score: float = Field(..., ge=0.0, le=4.0)
    evidence_quotes: List[str] = Field(default_factory=list)
    project_evidence_refs: List[str] = Field(default_factory=list)
    strengths: List[str] = Field(default_factory=list)
    improvement_areas: List[str] = Field(default_factory=list)
    contradictions: List[str] = Field(default_factory=list)
    confidence_level: str = "Moderate"
    recommended_action: str = "probe_deeper"
    adaptive_rationale: str = ""


class DeepDiveAnswerRequest(BaseModel):
    question_id: str
    answer_text: str = Field(..., min_length=1, max_length=15000)


class DeepDiveAdminEvaluateRequest(BaseModel):
    admin_token: str = Field(..., min_length=1)
    triggered_by: str = Field(default="Authorized Reviewer", max_length=120)
    human_verified: bool = False
    review_notes: Optional[str] = None
