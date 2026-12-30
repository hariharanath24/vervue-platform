"""Final Report Pydantic schemas."""

from __future__ import annotations

from datetime import datetime
from typing import Dict, List, Optional

from pydantic import BaseModel, Field


class AIFeedbackSummary(BaseModel):
    """Structured narrative synthesis from Gemini Feedback Generator."""

    overall_assessment: str = ""
    demonstrated_strengths: List[str] = Field(default_factory=list)
    weak_areas: List[str] = Field(default_factory=list)
    improvement_recommendations: List[str] = Field(default_factory=list)
    learning_suggestions: List[str] = Field(default_factory=list)
    confidence_notes: str = ""


class FinalReportOut(BaseModel):
    id: str
    interview_id: str
    overall_score_10: float
    overall_label: str
    content_score_bars: float
    communication_score_bars: float
    questions_evaluated: int
    warmup_excluded_count: int
    summary_narrative: str
    report_payload: Dict
    pdf_available: bool = False
    generated_at: datetime

    model_config = {"from_attributes": True}
