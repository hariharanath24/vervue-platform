"""Validation schemas for unfamiliar-project assessments."""

from __future__ import annotations

import math
from typing import Literal

from pydantic import BaseModel, Field, field_validator, model_validator


ChallengeCategory = Literal[
    "Code Comprehension",
    "Logic Tracing",
    "Bug Identification",
    "Debugging",
    "Feature Implementation",
    "Code Improvement and Optimisation",
]


class ProjectAssessmentStartRequest(BaseModel):
    interview_id: str = Field(..., min_length=1, max_length=36)
    scoring_weights: dict[str, float] = Field(default_factory=dict)

    @model_validator(mode="after")
    def validate_scoring_weights(self):
        if self.scoring_weights:
            expected = {
                "code_comprehension",
                "logical_reasoning",
                "debugging_ability",
                "implementation_ability",
                "engineering_judgement",
                "code_quality",
            }
            if set(self.scoring_weights) != expected:
                raise ValueError("Scoring weights must include each configured competency exactly once.")
            if any(
                not math.isfinite(weight) or weight < 0 or weight > 1
                for weight in self.scoring_weights.values()
            ):
                raise ValueError("Each scoring weight must be between 0 and 1.")
            if abs(sum(self.scoring_weights.values()) - 1.0) > 0.001:
                raise ValueError("Scoring weights must sum to 1.")
        return self


class ProjectAssessmentAnswerRequest(BaseModel):
    session_id: str = Field(..., min_length=1, max_length=36)
    challenge_index: int | None = Field(default=None, ge=0, le=20)
    explanation: str = Field(..., min_length=1, max_length=12000)

    @field_validator("explanation")
    @classmethod
    def validate_explanation(cls, value: str) -> str:
        if not value.strip():
            raise ValueError("Explanation cannot be blank.")
        return value


class ProjectAssessmentSubmitRequest(ProjectAssessmentAnswerRequest):
    code: str = Field(..., min_length=1, max_length=30000)

    @field_validator("code")
    @classmethod
    def validate_code(cls, value: str) -> str:
        if not value.strip():
            raise ValueError("Code submission cannot be blank.")
        return value


class ProjectAssessmentEvaluation(BaseModel):
    reasoning_score: float = Field(allow_inf_nan=False)
    communication_score: float = Field(allow_inf_nan=False)
    observed_evidence: list[str] = Field(default_factory=list)
    demonstrated_competencies: list[str] = Field(default_factory=list)
    development_areas: list[str] = Field(default_factory=list)
    follow_up_question: str = ""
    rationale: str = ""
