"""Final report generation & ReportLab PDF download endpoints."""

from __future__ import annotations

from pathlib import Path

from fastapi import APIRouter, Depends, HTTPException
from fastapi.responses import FileResponse
from sqlalchemy.orm import Session

from app.database import get_db
from app.models.report import FinalReport
from app.schemas.report import FinalReportOut
from app.services.report_service import generate_final_report

router = APIRouter(prefix="/api/interviews", tags=["Reports"])


@router.post("/{interview_id}/report", response_model=FinalReportOut)
def create_or_get_report(
    interview_id: str,
    refresh: bool = False,
    db: Session = Depends(get_db),
):
    report = generate_final_report(db, interview_id, force_refresh=refresh)
    return FinalReportOut(
        id=report.id,
        interview_id=report.interview_id,
        overall_score_10=report.overall_score_10,
        overall_label=report.overall_label,
        content_score_bars=report.content_score_bars,
        communication_score_bars=report.communication_score_bars,
        questions_evaluated=report.questions_evaluated,
        warmup_excluded_count=report.warmup_excluded_count,
        summary_narrative=report.summary_narrative,
        report_payload=report.report_payload,
        pdf_available=bool(report.pdf_path and Path(report.pdf_path).exists()),
        generated_at=report.generated_at,
    )


@router.get("/{interview_id}/report", response_model=FinalReportOut)
def get_report(interview_id: str, db: Session = Depends(get_db)):
    report = db.query(FinalReport).filter(FinalReport.interview_id == interview_id).first()
    if not report:
        raise HTTPException(status_code=404, detail="Report not generated yet. Call POST /report first.")
    return FinalReportOut(
        id=report.id,
        interview_id=report.interview_id,
        overall_score_10=report.overall_score_10,
        overall_label=report.overall_label,
        content_score_bars=report.content_score_bars,
        communication_score_bars=report.communication_score_bars,
        questions_evaluated=report.questions_evaluated,
        warmup_excluded_count=report.warmup_excluded_count,
        summary_narrative=report.summary_narrative,
        report_payload=report.report_payload,
        pdf_available=bool(report.pdf_path and Path(report.pdf_path).exists()),
        generated_at=report.generated_at,
    )


@router.get("/{interview_id}/report/pdf")
def download_report_pdf(interview_id: str, db: Session = Depends(get_db)):
    report = generate_final_report(db, interview_id, force_refresh=False)
    if not report.pdf_path or not Path(report.pdf_path).exists():
        raise HTTPException(status_code=500, detail="PDF report file could not be generated.")
    return FileResponse(
        path=report.pdf_path,
        media_type="application/pdf",
        filename=f"VERVUE_Report_{interview_id[:8]}.pdf",
    )
