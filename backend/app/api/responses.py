"""Response submission, evaluation, and adaptive next-question endpoints."""

from __future__ import annotations

from fastapi import APIRouter, Depends
from sqlalchemy.orm import Session

from app.database import get_db
from app.schemas.assessment import QuestionAssessmentOut, SubmitResponseResultOut
from app.schemas.response import ResponseSubmitRequest
from app.services.interview_service import submit_and_adapt

router = APIRouter(prefix="/api/interviews", tags=["Responses"])


@router.post("/{interview_id}/responses", response_model=SubmitResponseResultOut)
def submit_response(
    interview_id: str,
    payload: ResponseSubmitRequest,
    db: Session = Depends(get_db),
):
    """Persist candidate answer, evaluate with ORCE/BARS via Gemini, and generate next adaptive question."""
    result = submit_and_adapt(db, interview_id=interview_id, payload=payload)
    return SubmitResponseResultOut(
        response_id=result["response_id"],
        assessment=QuestionAssessmentOut.model_validate(result["assessment"]),
        interview_completed=result["interview_completed"],
        next_question=result["next_question"],
        adaptive_state=result["adaptive_state"],
    )
