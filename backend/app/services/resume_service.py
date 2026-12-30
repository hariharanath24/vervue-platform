"""Real document parsing (PyMuPDF, python-docx, TXT) and AI-assisted resume analysis."""

from __future__ import annotations

import io
import logging

import pymupdf
from docx import Document
from fastapi import HTTPException, status
from sqlalchemy.orm import Session

from app.config import get_settings
from app.models.candidate import Candidate
from app.models.resume import ExtractedProfile, Resume
from app.schemas.candidate import AIResumeAnalysis, ProfileUpdateRequest
from app.services.gemini_service import GeminiServiceError, gemini_service
from app.utils.validators import sanitize_filename, validate_resume_file

logger = logging.getLogger(__name__)


def extract_text_from_bytes(filename: str, content_bytes: bytes) -> tuple[str, str]:
    """Validate and extract readable text from PDF, DOCX, TXT, or MD files."""
    settings = get_settings()
    ext = validate_resume_file(
        filename=filename,
        content_bytes=content_bytes,
        max_bytes=settings.max_upload_bytes,
        allowed_exts=settings.allowed_resume_extensions,
    )

    try:
        if ext == ".pdf":
            with pymupdf.open(stream=content_bytes, filetype="pdf") as doc:
                if doc.is_encrypted:
                    raise HTTPException(
                        status_code=status.HTTP_400_BAD_REQUEST,
                        detail="This PDF is password-protected. Please upload an unlocked PDF.",
                    )
                pages = [page.get_text("text") for page in doc]
                text = "\n".join(p.strip() for p in pages if p and p.strip())
        elif ext == ".docx":
            doc = Document(io.BytesIO(content_bytes))
            parts = [p.text.strip() for p in doc.paragraphs if p.text and p.text.strip()]
            for table in doc.tables:
                for row in table.rows:
                    cells = [c.text.strip() for c in row.cells if c.text and c.text.strip()]
                    if cells:
                        parts.append(" | ".join(cells))
            text = "\n".join(parts)
        else:
            text = content_bytes.decode("utf-8", errors="replace").strip()
    except HTTPException:
        raise
    except Exception as exc:
        logger.warning("Resume extraction failed for %s: %s", ext, type(exc).__name__)
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"Could not read the {ext.upper().lstrip('.')} file. The file may be corrupted or malformed. Please try another file or paste your resume text.",
        ) from exc

    cleaned = text.strip()
    if len(cleaned) < 20:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Very little text could be extracted from this file (it may be a scanned image PDF). Please upload a text-based PDF/DOCX or paste your resume text.",
        )

    return cleaned[:60000], ext.lstrip(".")


def analyze_and_persist_resume(
    db: Session,
    *,
    raw_text: str,
    filename: str,
    file_type: str,
    file_size_bytes: int,
    target_role: str,
    experience_level: str,
    job_description: str = "",
    candidate_id: str | None = None,
) -> tuple[Resume, ExtractedProfile]:
    """Run Gemini resume analysis and persist Resume + ExtractedProfile in SQLite."""
    candidate: Candidate | None = None
    if candidate_id:
        candidate = db.query(Candidate).filter(Candidate.id == candidate_id).first()
        if not candidate:
            raise HTTPException(status_code=404, detail="Candidate not found.")
    else:
        candidate = Candidate(full_name="Candidate")
        db.add(candidate)
        db.flush()

    resume = Resume(
        candidate_id=candidate.id,
        filename=sanitize_filename(filename),
        file_type=file_type,
        file_size_bytes=file_size_bytes,
        raw_text=raw_text,
        parse_status="parsed",
    )
    db.add(resume)
    db.flush()

    prompt = f"""Analyze the following candidate resume for the target role.

Target Role: {target_role}
Experience Level: {experience_level}
Job Description (optional):
{job_description.strip() or "None provided."}

Resume Text:
{raw_text}

Requirements:
1. Extract candidate name, summary, contact_info (email, phone, location if present), education, skills, projects (with title, problem_addressed, objective, technologies, implementation, contribution, challenges, results_outcomes where stated), experience, certifications, and achievements.
2. Build evidence_matrix classifying EVERY key skill strictly as 'Listed Skill', 'Project Evidence', 'Experience Evidence', or 'Certification Evidence' with brief supporting_detail.
3. If a job description is provided, populate jd_match_items with status 'Direct Match', 'Related Match', or 'Not Established'.
4. Identify skills_not_mentioned (remember: absence from resume does NOT prove lack of skill), unsupported_skills, partially_supported_skills, and 3-5 claims_to_verify during the interview.
"""

    try:
        analysis: AIResumeAnalysis = gemini_service.generate_structured(
            role="resume_analyser",
            user_prompt=prompt,
            response_model=AIResumeAnalysis,
            temperature=0.1,
        )
    except GeminiServiceError as exc:
        resume.parse_status = "ai_failed"
        resume.parse_error = str(exc)
        db.commit()
        raise HTTPException(status_code=exc.status_code, detail=str(exc)) from exc

    # Update candidate display name if extracted
    if analysis.full_name and analysis.full_name.strip() and analysis.full_name.strip().lower() != "candidate":
        candidate.full_name = analysis.full_name.strip()[:200]
    contact_dict = analysis.contact_info.model_dump() if hasattr(analysis.contact_info, "model_dump") else dict(analysis.contact_info or {})
    email_val = contact_dict.get("email") or None
    if email_val and not candidate.email:
        candidate.email = email_val[:255]

    profile = ExtractedProfile(
        candidate_id=candidate.id,
        resume_id=resume.id,
        full_name=analysis.full_name or candidate.full_name,
        summary=analysis.summary,
        contact_info=contact_dict,
        education=analysis.education,
        skills=analysis.skills,
        projects=[p.model_dump() for p in analysis.projects],
        experience=[e.model_dump() for e in analysis.experience],
        certifications=analysis.certifications,
        achievements=analysis.achievements,
        evidence_matrix=[m.model_dump() for m in analysis.evidence_matrix],
        jd_match={
            "overall_summary": analysis.overall_jd_match_summary,
            "items": [j.model_dump() for j in analysis.jd_match_items],
        },
        skills_not_mentioned=analysis.skills_not_mentioned,
        unsupported_skills=analysis.unsupported_skills,
        partially_supported_skills=analysis.partially_supported_skills,
        claims_to_verify=analysis.claims_to_verify,
        reviewed_by_candidate=False,
        is_ai_analyzed=True,
    )
    db.add(profile)
    db.commit()
    db.refresh(resume)
    db.refresh(profile)
    return resume, profile


def update_candidate_profile(db: Session, profile_id: str, payload: ProfileUpdateRequest) -> ExtractedProfile:
    """Allow candidate to review and edit extracted profile before the interview."""
    profile = db.query(ExtractedProfile).filter(ExtractedProfile.id == profile_id).first()
    if not profile:
        raise HTTPException(status_code=404, detail="Candidate profile not found.")

    if payload.full_name is not None:
        profile.full_name = payload.full_name.strip() or profile.full_name
        candidate = db.query(Candidate).filter(Candidate.id == profile.candidate_id).first()
        if candidate:
            candidate.full_name = profile.full_name
    if payload.summary is not None:
        profile.summary = payload.summary.strip()
    if payload.education is not None:
        profile.education = [x.strip() for x in payload.education if x and x.strip()]
    if payload.skills is not None:
        profile.skills = [x.strip() for x in payload.skills if x and x.strip()]
    if payload.projects is not None:
        profile.projects = [p.model_dump() for p in payload.projects]
    if payload.experience is not None:
        profile.experience = [e.model_dump() for e in payload.experience]
    if payload.certifications is not None:
        profile.certifications = [x.strip() for x in payload.certifications if x and x.strip()]
    if payload.achievements is not None:
        profile.achievements = [x.strip() for x in payload.achievements if x and x.strip()]
    if payload.claims_to_verify is not None:
        profile.claims_to_verify = [x.strip() for x in payload.claims_to_verify if x and x.strip()]

    profile.reviewed_by_candidate = payload.reviewed_by_candidate
    db.commit()
    db.refresh(profile)
    return profile
