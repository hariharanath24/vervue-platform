"""Candidate REST endpoints."""

from __future__ import annotations

from typing import List

from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy.orm import Session

from app.database import get_db
from app.models.candidate import Candidate
from app.models.interview import InterviewSession
from app.schemas.candidate import CandidateCreate, CandidateOut
from app.schemas.interview import InterviewOut

router = APIRouter(prefix="/api/candidates", tags=["Candidates"])


@router.post("", response_model=CandidateOut, status_code=status.HTTP_201_CREATED)
def create_candidate(payload: CandidateCreate, db: Session = Depends(get_db)):
    candidate = Candidate(full_name=payload.full_name.strip(), email=payload.email)
    db.add(candidate)
    db.commit()
    db.refresh(candidate)
    return candidate


@router.get("", response_model=List[CandidateOut])
def list_candidates(include_samples: bool = False, db: Session = Depends(get_db)):
    q = db.query(Candidate)
    if not include_samples:
        q = q.filter(Candidate.is_sample.is_(False))
    return q.order_by(Candidate.created_at.desc()).limit(50).all()


@router.get("/{candidate_id}", response_model=CandidateOut)
def get_candidate(candidate_id: str, db: Session = Depends(get_db)):
    candidate = db.query(Candidate).filter(Candidate.id == candidate_id).first()
    if not candidate:
        raise HTTPException(status_code=404, detail="Candidate not found.")
    return candidate


@router.get("/{candidate_id}/interviews", response_model=List[InterviewOut])
def list_candidate_interviews(candidate_id: str, db: Session = Depends(get_db)):
    candidate = db.query(Candidate).filter(Candidate.id == candidate_id).first()
    if not candidate:
        raise HTTPException(status_code=404, detail="Candidate not found.")
    return (
        db.query(InterviewSession)
        .filter(InterviewSession.candidate_id == candidate_id)
        .order_by(InterviewSession.created_at.desc())
        .all()
    )
