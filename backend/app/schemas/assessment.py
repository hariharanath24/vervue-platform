"""ORCE + BARS response analysis & assessment Pydantic schemas."""

from __future__ import annotations

from typing import Dict, List, Optional

from pydantic import BaseModel, Field


class ContentDimensions(BaseModel):
    relevance: float = Field(..., ge=0.0, le=4.0)
    technical_accuracy: float = Field(..., ge=0.0, le=4.0)
    completeness: float = Field(..., ge=0.0, le=4.0)
    clarity: float = Field(..., ge=0.0, le=4.0)
    depth_of_understanding: float = Field(..., ge=0.0, le=4.0)
    practical_application: float = Field(..., ge=0.0, le=4.0)
    problem_solving_reasoning: float = Field(..., ge=0.0, le=4.0)
    supporting_evidence: float = Field(..., ge=0.0, le=4.0)


class CommunicationDimensions(BaseModel):
    answer_organisation: float = Field(..., ge=0.0, le=4.0)
    logical_flow: float = Field(..., ge=0.0, le=4.0)
    explanation_clarity: float = Field(..., ge=0.0, le=4.0)
    conciseness: float = Field(..., ge=0.0, le=4.0)
    technical_communication: float = Field(..., ge=0.0, le=4.0)
    responsiveness: float = Field(..., ge=0.0, le=4.0)


class AIResponseEvaluation(BaseModel):
    """Structured output returned by Gemini Response Evaluator."""

    dimension_scores: ContentDimensions
    communication_dimensions: CommunicationDimensions

    # Verbatim quotes from candidate response (verified by backend against transcript)
    observed_evidence: List[str] = Field(default_factory=list)
    correct_concepts: List[str] = Field(default_factory=list)
    incorrect_concepts: List[str] = Field(default_factory=list)
    missing_concepts: List[str] = Field(default_factory=list)
    misconceptions: List[str] = Field(default_factory=list)
    unsupported_claims: List[str] = Field(default_factory=list)
    strong_reasoning: List[str] = Field(default_factory=list)
    weak_reasoning: List[str] = Field(default_factory=list)
    evidence_of_practical_understanding: str = ""
    improvement_tip: str = ""
    recommended_adaptive_action: str = Field(
        default="probe_deeper",
        description="probe_deeper | increase_difficulty | reduce_difficulty | verify_claim | ask_example | present_scenario | challenge_assumption | explore_missing | move_competency",
    )
    adaptive_rationale: str = ""


class QuestionAssessmentOut(BaseModel):
    id: str
    interview_id: str
    question_id: str
    response_id: str
    competency: str
    is_warmup: bool
    excluded_from_scoring: bool
    content_score: float
    communication_score: float
    bars_level: int
    bars_label: str
    dimension_scores: Dict
    communication_dimensions: Dict
    observed_evidence: List[str]
    unverified_quotes_filtered: List[str]
    correct_concepts: List[str]
    incorrect_concepts: List[str]
    missing_concepts: List[str]
    misconceptions: List[str]
    unsupported_claims: List[str]
    strong_reasoning: List[str]
    weak_reasoning: List[str]
    evidence_of_practical_understanding: str
    improvement_tip: str
    adaptive_action_chosen: str
    adaptive_rationale: str
    evaluation_source: str

    model_config = {"from_attributes": True}


class CompetencyAssessmentOut(BaseModel):
    id: str
    competency: str
    questions_evaluated: int
    average_content_score: float
    average_communication_score: float
    bars_level: int
    bars_label: str
    evidence_summary: List[str]
    missing_concepts: List[str]
    confidence: str

    model_config = {"from_attributes": True}


class SubmitResponseResultOut(BaseModel):
    response_id: str
    assessment: QuestionAssessmentOut
    interview_completed: bool
    next_question: Optional[Dict] = None
    adaptive_state: Dict
