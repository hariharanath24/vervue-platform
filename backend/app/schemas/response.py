"""Candidate response submission Pydantic schemas."""

from __future__ import annotations

from datetime import datetime
from typing import Dict, Literal, Optional

from pydantic import BaseModel, Field


class ResponseSubmitRequest(BaseModel):
    question_id: str
    answer_text: str = Field(..., min_length=1, max_length=15000)
    input_mode: Literal["text", "voice"] = "text"
    response_duration_seconds: Optional[int] = Field(default=None, ge=0, le=3600)
    elapsed_seconds: Optional[int] = Field(default=None, ge=0, le=14400)
    voice_metadata: Dict = Field(default_factory=dict)


class ResponseOut(BaseModel):
    id: str
    interview_id: str
    question_id: str
    answer_text: str
    input_mode: str
    response_duration_seconds: Optional[int] = None
    voice_metadata: Dict = Field(default_factory=dict)
    created_at: datetime

    model_config = {"from_attributes": True}
