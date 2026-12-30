"""Interview configuration, lifecycle, and state endpoints."""

from __future__ import annotations

from typing import List

from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy.orm import Session

from app.config import get_settings
from app.database import get_db
from app.models.interview import InterviewSession
from app.models.question import InterviewQuestion
from app.schemas.interview import InterviewConfigCatalogOut, InterviewCreateRequest, InterviewOut
from app.schemas.question import QuestionOut
from app.services.frameworks import (
    ACADEMIC_LEVELS,
    EXPERIENCE_LEVELS,
    INTERVIEW_MODES,
    SUBDOMAINS_BY_CATEGORY,
    SUPPORTED_LANGUAGES,
)
from app.services.interview_service import create_interview_session, start_interview_session

router = APIRouter(prefix="/api/interviews", tags=["Interviews"])


@router.get("/config", response_model=InterviewConfigCatalogOut)
def get_interview_config_catalog():
    settings = get_settings()
    return InterviewConfigCatalogOut(
        categories=SUBDOMAINS_BY_CATEGORY,
        experience_levels=EXPERIENCE_LEVELS,
        modes=INTERVIEW_MODES,
        languages=SUPPORTED_LANGUAGES,
        academic_levels=ACADEMIC_LEVELS,
        gemini_configured=settings.is_gemini_configured,
        gemini_model=settings.gemini_model,
    )


@router.get("", response_model=List[InterviewOut])
def list_interviews(include_samples: bool = False, db: Session = Depends(get_db)):
    q = db.query(InterviewSession)
    if not include_samples:
        q = q.filter(InterviewSession.is_sample.is_(False))
    return q.order_by(InterviewSession.created_at.desc()).limit(50).all()


@router.post("", response_model=InterviewOut, status_code=status.HTTP_201_CREATED)
def create_interview(payload: InterviewCreateRequest, db: Session = Depends(get_db)):
    return create_interview_session(db, payload)


@router.get("/{interview_id}", response_model=InterviewOut)
def get_interview(interview_id: str, db: Session = Depends(get_db)):
    session = db.query(InterviewSession).filter(InterviewSession.id == interview_id).first()
    if not session:
        raise HTTPException(status_code=404, detail="Interview session not found.")
    return session


@router.post("/{interview_id}/start")
def start_interview(interview_id: str, db: Session = Depends(get_db)):
    session, first_q = start_interview_session(db, interview_id)
    return {
        "interview": InterviewOut.model_validate(session).model_dump(),
        "current_question": QuestionOut.model_validate(first_q).model_dump(),
    }


@router.get("/{interview_id}/state")
def get_interview_state(interview_id: str, db: Session = Depends(get_db)):
    session = db.query(InterviewSession).filter(InterviewSession.id == interview_id).first()
    if not session:
        raise HTTPException(status_code=404, detail="Interview session not found.")
    questions = (
        db.query(InterviewQuestion)
        .filter(InterviewQuestion.interview_id == interview_id)
        .order_by(InterviewQuestion.sequence_number)
        .all()
    )
    transcript = []
    for q in questions:
        transcript.append(
            {
                "question": QuestionOut.model_validate(q).model_dump(),
                "answer_text": q.response.answer_text if q.response else None,
                "assessment": (
                    {
                        "content_score": q.assessment.content_score,
                        "communication_score": q.assessment.communication_score,
                        "bars_level": q.assessment.bars_level,
                        "bars_label": q.assessment.bars_label,
                        "adaptive_action_chosen": q.assessment.adaptive_action_chosen,
                    }
                    if q.assessment
                    else None
                ),
            }
        )
    return {
        "interview": InterviewOut.model_validate(session).model_dump(),
        "adaptive_state": session.adaptive_state,
        "transcript": transcript,
    }


@router.post("/{interview_id}/complete", response_model=InterviewOut)
def complete_interview(interview_id: str, db: Session = Depends(get_db)):
    from datetime import datetime, timezone

    session = db.query(InterviewSession).filter(InterviewSession.id == interview_id).first()
    if not session:
        raise HTTPException(status_code=404, detail="Interview session not found.")
    session.status = "completed"
    session.completed_at = datetime.now(timezone.utc)
    db.commit()
    db.refresh(session)
    return session
