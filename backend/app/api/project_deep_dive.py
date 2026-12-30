"""REST API endpoints for AI Project Deep-Dive & Delayed Evaluation."""

from __future__ import annotations

import hmac
from pathlib import Path
from typing import List, Optional

from fastapi import APIRouter, Depends, File, Form, HTTPException, UploadFile
from fastapi.responses import FileResponse
from sqlalchemy.orm import Session

from app.config import get_settings
from app.database import get_db
from app.models.candidate import Candidate
from app.models.deep_dive import (
    DeepDiveEvaluationSchedule,
    DeepDiveQuestion,
    DeepDiveReport,
    ProjectSubmission,
)
from app.schemas.deep_dive import DeepDiveAdminEvaluateRequest, DeepDiveAnswerRequest
from app.services.deep_dive_service import (
    COMPLETION_MESSAGE,
    _serialize_dd_question,
    _serialize_schedule,
    analyze_submission,
    complete_deep_dive_interview,
    generate_deep_dive_report,
    get_unlock_status,
    process_due_evaluations,
    start_deep_dive_interview,
    submit_deep_dive_answer,
)
from app.services.project_analyzer_service import ALLOWED_UPLOAD_EXTS
from app.utils.validators import sanitize_filename

router = APIRouter(prefix="/api/project-deep-dive", tags=["AI Project Deep-Dive"])


@router.get("/unlock-status/{candidate_id}")
def check_unlock_status(candidate_id: str, db: Session = Depends(get_db)):
    return get_unlock_status(db, candidate_id)


@router.post("/submit", status_code=201)
async def submit_project(
    candidate_id: str = Form(...),
    project_title: str = Form(...),
    project_description: str = Form(""),
    technologies_claimed: str = Form(""),
    individual_role: str = Form(""),
    team_size: int = Form(1),
    main_features: str = Form(""),
    challenges_faced: str = Form(""),
    project_duration: str = Form(""),
    github_url: Optional[str] = Form(None),
    question_limit: int = Form(15),
    files: List[UploadFile] = File(default=[]),
    db: Session = Depends(get_db),
):
    """Upload project files (ZIP, code, docs, README, screenshots) & metadata safely without execution."""
    candidate = db.query(Candidate).filter(Candidate.id == candidate_id).first()
    if not candidate:
        raise HTTPException(status_code=404, detail="Candidate not found.")

    unlock = get_unlock_status(db, candidate_id)
    if not unlock["unlocked"]:
        raise HTTPException(status_code=403, detail=unlock["message"])

    settings = get_settings()
    stored_files = []
    total_bytes = 0

    for uf in files or []:
        if not uf.filename:
            continue
        safe_name = sanitize_filename(uf.filename)
        ext = Path(safe_name).suffix.lower()
        if ext not in ALLOWED_UPLOAD_EXTS:
            raise HTTPException(
                status_code=400,
                detail=f"Unsupported file type '{ext}' for '{safe_name}'.",
            )
        content = await uf.read()
        total_bytes += len(content)
        if total_bytes > settings.max_project_upload_bytes:
            raise HTTPException(
                status_code=413,
                detail=f"Total project upload exceeds {settings.max_project_upload_mb} MB limit.",
            )
        if not content:
            continue
        save_dir = settings.project_upload_dir / candidate_id
        save_dir.mkdir(parents=True, exist_ok=True)
        dest = save_dir / f"{Path(safe_name).stem}_{total_bytes}{ext}"
        dest.write_bytes(content)
        stored_files.append({
            "filename": safe_name,
            "file_type": ext.lstrip("."),
            "size_bytes": len(content),
            "stored_path": str(dest),
        })

    if not stored_files and not (github_url and github_url.strip()):
        raise HTTPException(
            status_code=400,
            detail="Please upload at least one project file (ZIP/code/docs/README) or provide a GitHub repository URL.",
        )

    sub = ProjectSubmission(
        candidate_id=candidate_id,
        unlock_interview_ids=unlock["completed_interview_ids"],
        project_title=project_title.strip()[:240],
        project_description=project_description.strip(),
        technologies_claimed=[t.strip() for t in technologies_claimed.split(",") if t.strip()],
        individual_role=individual_role.strip(),
        team_size=max(1, int(team_size)),
        main_features=[f.strip() for f in main_features.split(",") if f.strip()],
        challenges_faced=challenges_faced.strip(),
        project_duration=project_duration.strip()[:120],
        github_url=github_url.strip() if github_url and github_url.strip() else None,
        uploaded_files=stored_files,
        question_limit=max(2, min(25, int(question_limit))),
        status="Project Submitted",
    )
    db.add(sub)
    db.commit()
    db.refresh(sub)
    return {
        "id": sub.id,
        "candidate_id": sub.candidate_id,
        "project_title": sub.project_title,
        "status": sub.status,
        "files_uploaded": [{"filename": f["filename"], "size_bytes": f["size_bytes"]} for f in stored_files],
        "github_url": sub.github_url,
        "submitted_at": sub.submitted_at.isoformat() if sub.submitted_at else None,
    }


@router.post("/adaptability/submit", status_code=201)
async def submit_existing_project_adaptability(
    project_title: str = Form(...),
    candidate_id: Optional[str] = Form(None),
    candidate_name: str = Form("Candidate"),
    project_description: str = Form(""),
    technologies_claimed: str = Form(""),
    individual_role: str = Form(""),
    team_size: int = Form(1),
    main_features: str = Form(""),
    challenges_faced: str = Form(""),
    project_duration: str = Form(""),
    github_url: Optional[str] = Form(None),
    question_limit: int = Form(8),
    files: List[UploadFile] = File(default=[]),
    db: Session = Depends(get_db),
):
    """Submit an existing project directly under Existing Project Adaptability mode.

    Reuses the exact same safe static analyzer, adaptive interview engine, and ORCE/BARS
    evaluation pipeline without duplicating services, and feeds evidence directly into
    the Unified Evidence-Based Candidate Intelligence Engine.
    """
    candidate = None
    if candidate_id:
        candidate = db.query(Candidate).filter(Candidate.id == candidate_id).first()
    if not candidate:
        candidate = Candidate(full_name=candidate_name.strip()[:200] or "Candidate")
        db.add(candidate)
        db.flush()

    settings = get_settings()
    stored_files = []
    total_bytes = 0

    for uf in files or []:
        if not uf.filename:
            continue
        safe_name = sanitize_filename(uf.filename)
        ext = Path(safe_name).suffix.lower()
        if ext not in ALLOWED_UPLOAD_EXTS:
            raise HTTPException(status_code=400, detail=f"Unsupported file type '{ext}' for '{safe_name}'.")
        content = await uf.read()
        total_bytes += len(content)
        if total_bytes > settings.max_project_upload_bytes:
            raise HTTPException(status_code=413, detail=f"Total project upload exceeds {settings.max_project_upload_mb} MB limit.")
        if not content:
            continue
        save_dir = settings.project_upload_dir / candidate.id
        save_dir.mkdir(parents=True, exist_ok=True)
        dest = save_dir / f"{Path(safe_name).stem}_{total_bytes}{ext}"
        dest.write_bytes(content)
        stored_files.append({
            "filename": safe_name,
            "file_type": ext.lstrip("."),
            "size_bytes": len(content),
            "stored_path": str(dest),
        })

    if not stored_files and not (github_url and github_url.strip()):
        raise HTTPException(
            status_code=400,
            detail="Please upload at least one project file (ZIP/source/docs/README) or provide a GitHub repository URL.",
        )

    sub = ProjectSubmission(
        candidate_id=candidate.id,
        unlock_interview_ids=[],
        project_title=project_title.strip()[:240],
        project_description=project_description.strip(),
        technologies_claimed=[t.strip() for t in technologies_claimed.split(",") if t.strip()],
        individual_role=individual_role.strip(),
        team_size=max(1, int(team_size)),
        main_features=[f.strip() for f in main_features.split(",") if f.strip()],
        challenges_faced=challenges_faced.strip(),
        project_duration=project_duration.strip()[:120],
        github_url=github_url.strip() if github_url and github_url.strip() else None,
        uploaded_files=stored_files,
        question_limit=max(2, min(25, int(question_limit))),
        status="Project Submitted",
    )
    db.add(sub)
    db.commit()
    db.refresh(sub)
    return {
        "id": sub.id,
        "candidate_id": sub.candidate_id,
        "project_title": sub.project_title,
        "mode": "Existing Project Adaptability",
        "status": sub.status,
        "files_uploaded": [{"filename": f["filename"], "size_bytes": f["size_bytes"]} for f in stored_files],
        "github_url": sub.github_url,
        "submitted_at": sub.submitted_at.isoformat() if sub.submitted_at else None,
    }


@router.post("/{submission_id}/analyze")
def analyze_project(submission_id: str, db: Session = Depends(get_db)):
    sub = analyze_submission(db, submission_id)
    return {
        "id": sub.id,
        "status": sub.status,
        "static_inventory": sub.static_inventory,
        "analysis_profile": sub.analysis_profile,
        "analysis_limitations": sub.analysis_limitations,
        "analyzed_at": sub.analyzed_at.isoformat() if sub.analyzed_at else None,
    }


@router.post("/{submission_id}/start-interview")
def start_interview(submission_id: str, db: Session = Depends(get_db)):
    sub, q1 = start_deep_dive_interview(db, submission_id)
    return {
        "submission_id": sub.id,
        "status": sub.status,
        "question_limit": sub.question_limit,
        "current_question": _serialize_dd_question(q1),
    }


@router.post("/{submission_id}/respond")
def respond_question(submission_id: str, payload: DeepDiveAnswerRequest, db: Session = Depends(get_db)):
    return submit_deep_dive_answer(
        db,
        submission_id=submission_id,
        question_id=payload.question_id,
        answer_text=payload.answer_text,
    )


@router.post("/{submission_id}/complete-interview")
def complete_interview(submission_id: str, db: Session = Depends(get_db)):
    sched = complete_deep_dive_interview(db, submission_id)
    return {
        "submission_id": submission_id,
        "status": sched.status,
        "status_code": "PENDING_EVALUATION" if sched.status == "Pending Evaluation" else sched.status.upper().replace(" ", "_"),
        "completion_message": COMPLETION_MESSAGE,
        "schedule": _serialize_schedule(sched),
    }


@router.get("/{submission_id}/status")
def get_evaluation_status(submission_id: str, db: Session = Depends(get_db)):
    sub = db.query(ProjectSubmission).filter(ProjectSubmission.id == submission_id).first()
    if not sub:
        raise HTTPException(status_code=404, detail="Project submission not found.")
    sched = db.query(DeepDiveEvaluationSchedule).filter(DeepDiveEvaluationSchedule.submission_id == submission_id).first()
    rep = db.query(DeepDiveReport).filter(DeepDiveReport.submission_id == submission_id).first()
    return {
        "submission_id": sub.id,
        "project_title": sub.project_title,
        "status": sub.status,
        "status_code": "PENDING_EVALUATION" if sub.status == "Pending Evaluation" else sub.status.upper().replace(" ", "_"),
        "submitted_at": sub.submitted_at.isoformat() if sub.submitted_at else None,
        "interview_completed_at": sub.interview_completed_at.isoformat() if sub.interview_completed_at else None,
        "schedule": _serialize_schedule(sched) if sched else None,
        "report_available": rep is not None,
        "analysis_limitations": sub.analysis_limitations,
    }


@router.get("/{submission_id}/report")
def get_project_report(submission_id: str, db: Session = Depends(get_db)):
    rep = db.query(DeepDiveReport).filter(DeepDiveReport.submission_id == submission_id).first()
    if not rep:
        raise HTTPException(status_code=404, detail="Final project report is not yet generated. Evaluation is still pending.")
    return {
        "id": rep.id,
        "submission_id": rep.submission_id,
        "overall_score_10": rep.overall_score_10,
        "overall_label": rep.overall_label,
        "evaluation_type": rep.evaluation_type,
        "human_verified": rep.human_verified,
        "report_payload": rep.report_payload,
        "pdf_available": bool(rep.pdf_path and Path(rep.pdf_path).exists()),
        "generated_at": rep.generated_at.isoformat() if rep.generated_at else None,
    }


@router.get("/{submission_id}/report/pdf")
def download_project_report_pdf(submission_id: str, db: Session = Depends(get_db)):
    rep = db.query(DeepDiveReport).filter(DeepDiveReport.submission_id == submission_id).first()
    if not rep or not rep.pdf_path or not Path(rep.pdf_path).exists():
        raise HTTPException(status_code=404, detail="Project Deep-Dive PDF is not available yet.")
    return FileResponse(path=rep.pdf_path, media_type="application/pdf", filename=f"VERVUE_DeepDive_{submission_id[:8]}.pdf")


@router.post("/{submission_id}/admin/evaluate-now")
def admin_trigger_evaluation(
    submission_id: str,
    payload: DeepDiveAdminEvaluateRequest,
    db: Session = Depends(get_db),
):
    """Authorized administrative endpoint to trigger/complete a pending delayed evaluation early."""
    settings = get_settings()
    if not settings.admin_eval_token:
        raise HTTPException(status_code=503, detail="Admin evaluation token is not configured.")
    if not hmac.compare_digest(payload.admin_token, settings.admin_eval_token):
        raise HTTPException(status_code=403, detail="Unauthorized evaluation token.")
    rep = generate_deep_dive_report(
        db,
        submission_id,
        triggered_by=payload.triggered_by,
        human_verified=payload.human_verified,
    )
    return {
        "submission_id": rep.submission_id,
        "status": "Final Report Generated",
        "overall_score_10": rep.overall_score_10,
        "evaluation_type": rep.evaluation_type,
        "human_verified": rep.human_verified,
        "generated_at": rep.generated_at.isoformat() if rep.generated_at else None,
    }


@router.post("/admin/process-due")
def admin_process_due(admin_token: str = Form(...), db: Session = Depends(get_db)):
    settings = get_settings()
    if not settings.admin_eval_token:
        raise HTTPException(status_code=503, detail="Admin evaluation token is not configured.")
    if not hmac.compare_digest(admin_token, settings.admin_eval_token):
        raise HTTPException(status_code=403, detail="Unauthorized evaluation token.")
    count = process_due_evaluations(db)
    return {"processed_count": count}


@router.get("/candidate/{candidate_id}/submissions")
def list_candidate_submissions(candidate_id: str, db: Session = Depends(get_db)):
    subs = (
        db.query(ProjectSubmission)
        .filter(ProjectSubmission.candidate_id == candidate_id)
        .order_by(ProjectSubmission.submitted_at.desc())
        .all()
    )
    return [
        {
            "id": s.id,
            "project_title": s.project_title,
            "status": s.status,
            "submitted_at": s.submitted_at.isoformat() if s.submitted_at else None,
            "schedule": _serialize_schedule(s.schedule) if s.schedule else None,
            "report_available": s.report is not None,
        }
        for s in subs
    ]
