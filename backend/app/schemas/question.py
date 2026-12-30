"""Question generation Pydantic schemas."""

from __future__ import annotations

from datetime import datetime
from typing import Optional

from pydantic import BaseModel, Field


class AIGeneratedQuestion(BaseModel):
    """Structured schema for Gemini-generated interview questions."""

    question_text: str = Field(..., min_length=10)
    question_type: str = Field(default="Conceptual")
    competency: str = Field(..., min_length=2)
    topic: str = Field(default="")
    difficulty: str = Field(default="Intermediate")
    adaptive_action: str = Field(default="Initial Assessment")
    adaptive_rationale: str = Field(default="")
    expected_concepts: str = Field(default="")


class QuestionOut(BaseModel):
    id: str
    interview_id: str
    sequence_number: int
    is_warmup: bool
    is_followup: bool
    parent_question_id: Optional[str] = None
    question_text: str
    question_type: str
    competency: str
    topic: str
    difficulty: str
    adaptive_action: str
    adaptive_rationale: str
    created_at: datetime

    model_config = {"from_attributes": True}
