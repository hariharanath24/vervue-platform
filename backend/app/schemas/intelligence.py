"""Pydantic schemas for Unified Evidence-Based Candidate Intelligence Engine.

NOTE: Public-facing schemas strictly use recruiter-friendly terminology.
Internal statistical terms are never exposed.
"""

from __future__ import annotations

from typing import List, Optional

from pydantic import BaseModel, Field


class RoleCompetencyBenchmarkInput(BaseModel):
    skill_name: str = Field(..., min_length=2, max_length=120)
    required_proficiency: str = Field(default="Intermediate")  # Foundational | Intermediate | Advanced | Expert
    weight_pct: float = Field(..., gt=0.0, le=100.0)
    mandatory: bool = False


class IntelligenceEvaluateRequest(BaseModel):
    candidate_id: str
    target_role: str = Field(..., min_length=2, max_length=200)
    job_description: str = Field(default="", max_length=15000)
    benchmarks: Optional[List[RoleCompetencyBenchmarkInput]] = None
    eligibility_threshold_pct: float = Field(default=68.0, ge=40.0, le=95.0)
