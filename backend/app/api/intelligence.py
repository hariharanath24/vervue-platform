"""REST API endpoints for Unified Evidence-Based Candidate Intelligence Engine.

STRICT TERMINOLOGY RULE:
User-facing API responses never expose internal statistical terminology.
"""

from __future__ import annotations

from pathlib import Path

from fastapi import APIRouter, Depends, HTTPException
from fastapi.responses import FileResponse
from sqlalchemy.orm import Session

from app.database import get_db
from app.models.intelligence import CandidateIntelligenceReport
from app.schemas.intelligence import IntelligenceEvaluateRequest
from app.services.intelligence_engine import build_candidate_intelligence_report

router = APIRouter(prefix="/api/intelligence", tags=["Candidate Intelligence"])


@router.post("/evaluate", status_code=201)
def evaluate_candidate(payload: IntelligenceEvaluateRequest, db: Session = Depends(get_db)):
    rep = build_candidate_intelligence_report(
        db,
        candidate_id=payload.candidate_id,
        target_role=payload.target_role,
        job_description=payload.job_description,
        benchmarks_input=payload.benchmarks,
        eligibility_threshold_pct=payload.eligibility_threshold_pct,
    )
    return {
        "id": rep.id,
        "candidate_id": rep.candidate_id,
        "target_role": rep.target_role,
        "overall_role_fit_pct": rep.overall_role_fit_pct,
        "eligibility_decision": rep.eligibility_decision,
        "decision_explanation": rep.decision_explanation,
        "is_provisional": rep.is_provisional,
        "mandatory_failure_flagged": rep.mandatory_failure_flagged,
        "report_payload": rep.report_payload,
        "pdf_available": bool(rep.pdf_path and Path(rep.pdf_path).exists()),
        "generated_at": rep.generated_at.isoformat() if rep.generated_at else None,
    }


@router.get("/candidate/{candidate_id}/latest")
def get_latest_candidate_report(candidate_id: str, db: Session = Depends(get_db)):
    rep = (
        db.query(CandidateIntelligenceReport)
        .filter(CandidateIntelligenceReport.candidate_id == candidate_id)
        .order_by(CandidateIntelligenceReport.generated_at.desc())
        .first()
    )
    if not rep:
        raise HTTPException(status_code=404, detail="No unified recruiter report found for this candidate yet.")
    return {
        "id": rep.id,
        "candidate_id": rep.candidate_id,
        "target_role": rep.target_role,
        "overall_role_fit_pct": rep.overall_role_fit_pct,
        "eligibility_decision": rep.eligibility_decision,
        "decision_explanation": rep.decision_explanation,
        "is_provisional": rep.is_provisional,
        "mandatory_failure_flagged": rep.mandatory_failure_flagged,
        "report_payload": rep.report_payload,
        "pdf_available": bool(rep.pdf_path and Path(rep.pdf_path).exists()),
        "generated_at": rep.generated_at.isoformat() if rep.generated_at else None,
    }


@router.get("/reports/{report_id}/pdf")
def download_recruiter_pdf(report_id: str, db: Session = Depends(get_db)):
    rep = db.query(CandidateIntelligenceReport).filter(CandidateIntelligenceReport.id == report_id).first()
    if not rep or not rep.pdf_path or not Path(rep.pdf_path).exists():
        raise HTTPException(status_code=404, detail="Recruiter PDF report not found.")
    return FileResponse(
        path=rep.pdf_path,
        media_type="application/pdf",
        filename=f"VERVUE_Recruiter_Report_{report_id[:8]}.pdf",
    )
