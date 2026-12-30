"""Unfamiliar Project Assessment API."""

from __future__ import annotations

from fastapi import APIRouter, Depends
from sqlalchemy.orm import Session

from app.database import get_db
from app.schemas.project_assessment import (
    ProjectAssessmentAnswerRequest,
    ProjectAssessmentStartRequest,
    ProjectAssessmentSubmitRequest,
)
from app.services.project_assessment_service import (
    complete_assessment,
    get_assessment_challenge,
    get_assessment_report,
    record_response,
    start_assessment,
)
from app.services.code_execution_service import execution_status, run_candidate_code
from app.services.project_repository_service import list_projects

router = APIRouter(prefix="/api/project-assessment", tags=["Unfamiliar Project Assessment"])


@router.get("/projects")
def projects():
    execution = execution_status()
    return {
        "projects": list_projects(),
        "execution_available": bool(execution["available"]),
        "execution": execution,
    }


@router.post("/start", status_code=201)
def start(payload: ProjectAssessmentStartRequest, db: Session = Depends(get_db)):
    session = start_assessment(db, payload.interview_id, payload.scoring_weights)
    return get_assessment_challenge(db, session.id)


@router.get("/challenge/{session_id}")
def challenge(session_id: str, db: Session = Depends(get_db)):
    return get_assessment_challenge(db, session_id)


@router.post("/answer")
def answer(payload: ProjectAssessmentAnswerRequest, db: Session = Depends(get_db)):
    return record_response(
        db,
        session_id=payload.session_id,
        explanation=payload.explanation,
        challenge_index=payload.challenge_index,
    )


@router.post("/submit")
def submit(payload: ProjectAssessmentSubmitRequest, db: Session = Depends(get_db)):
    return record_response(
        db,
        session_id=payload.session_id,
        explanation=payload.explanation,
        submitted_code=payload.code,
        challenge_index=payload.challenge_index,
    )


@router.post("/run-code")
def run_code():
    run_candidate_code("")


@router.get("/report/{session_id}")
def report(session_id: str, db: Session = Depends(get_db)):
    return get_assessment_report(db, session_id)


@router.post("/complete/{session_id}")
def complete(session_id: str, db: Session = Depends(get_db)):
    return complete_assessment(db, session_id)
