"""Assessment retrieval endpoints."""

from __future__ import annotations

from typing import List

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy.orm import Session

from app.database import get_db
from app.models.assessment import CompetencyAssessment, QuestionAssessment
from app.models.interview import InterviewSession
from app.schemas.assessment import CompetencyAssessmentOut, QuestionAssessmentOut
from app.services.assessment_engine import aggregate_interview_assessments

router = APIRouter(prefix="/api/interviews", tags=["Assessments"])


@router.get("/{interview_id}/assessments")
def get_interview_assessments(interview_id: str, db: Session = Depends(get_db)):
    session = db.query(InterviewSession).filter(InterviewSession.id == interview_id).first()
    if not session:
        raise HTTPException(status_code=404, detail="Interview session not found.")

    summary = aggregate_interview_assessments(db, interview_id)
    db.commit()

    q_items: List[QuestionAssessment] = (
        db.query(QuestionAssessment)
        .filter(QuestionAssessment.interview_id == interview_id)
        .order_by(QuestionAssessment.created_at)
        .all()
    )
    c_items: List[CompetencyAssessment] = (
        db.query(CompetencyAssessment)
        .filter(CompetencyAssessment.interview_id == interview_id)
        .all()
    )
    return {
        "summary": summary,
        "question_assessments": [QuestionAssessmentOut.model_validate(q).model_dump() for q in q_items],
        "competency_assessments": [CompetencyAssessmentOut.model_validate(c).model_dump() for c in c_items],
    }
