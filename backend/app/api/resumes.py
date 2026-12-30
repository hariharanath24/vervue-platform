"""Resume upload, parsing, analysis, and profile review endpoints."""

from __future__ import annotations

from fastapi import APIRouter, Depends, File, Form, HTTPException, UploadFile
from sqlalchemy.orm import Session

from app.database import get_db
from app.models.resume import ExtractedProfile
from app.schemas.candidate import ProfileOut, ProfileUpdateRequest, ResumeAnalyzeTextRequest
from app.services.resume_service import (
    analyze_and_persist_resume,
    extract_text_from_bytes,
    update_candidate_profile,
)

router = APIRouter(prefix="/api/resumes", tags=["Resumes"])


@router.post("/upload", response_model=ProfileOut)
async def upload_resume(
    file: UploadFile = File(...),
    target_role: str = Form("Candidate"),
    experience_level: str = Form("Intermediate"),
    job_description: str = Form(""),
    candidate_id: str | None = Form(None),
    db: Session = Depends(get_db),
):
    """Upload and parse a PDF, DOCX, TXT, or MD resume, then analyze with Gemini."""
    content = await file.read()
    raw_text, file_type = extract_text_from_bytes(file.filename or "resume.txt", content)
    _resume, profile = analyze_and_persist_resume(
        db,
        raw_text=raw_text,
        filename=file.filename or "resume.txt",
        file_type=file_type,
        file_size_bytes=len(content),
        target_role=target_role,
        experience_level=experience_level,
        job_description=job_description,
        candidate_id=candidate_id or None,
    )
    return profile


@router.post("/analyze-text", response_model=ProfileOut)
def analyze_resume_text(payload: ResumeAnalyzeTextRequest, db: Session = Depends(get_db)):
    """Analyze pasted resume text with Gemini and persist structured profile."""
    _resume, profile = analyze_and_persist_resume(
        db,
        raw_text=payload.resume_text,
        filename=payload.filename,
        file_type="txt",
        file_size_bytes=len(payload.resume_text.encode("utf-8")),
        target_role=payload.target_role,
        experience_level=payload.experience_level,
        job_description=payload.job_description,
        candidate_id=payload.candidate_id,
    )
    return profile


@router.get("/profiles/{profile_id}", response_model=ProfileOut)
def get_profile(profile_id: str, db: Session = Depends(get_db)):
    profile = db.query(ExtractedProfile).filter(ExtractedProfile.id == profile_id).first()
    if not profile:
        raise HTTPException(status_code=404, detail="Profile not found.")
    return profile


@router.put("/profiles/{profile_id}", response_model=ProfileOut)
def edit_profile(
    profile_id: str,
    payload: ProfileUpdateRequest,
    db: Session = Depends(get_db),
):
    """Save candidate edits/corrections to their extracted profile before the interview."""
    return update_candidate_profile(db, profile_id, payload)
