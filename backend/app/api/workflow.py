"""Six-stage VERVUE Workflow Enforcement & Demo Evaluation API.

Exact required stage order:
1. Configure Interview
2. Resume Analysis
3. Live Interview Room (three rounds)
4. Project Deep-Dive
5. Unfamiliar Project
   -> PENDING_FINAL_EVALUATION (7-day persistent waiting period starts ONLY here)
6. Final Results (backend-enforced lock until review period completes or Demo Mode simulates it)
"""

from __future__ import annotations

import hmac
from datetime import datetime, timedelta, timezone
from typing import Dict

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from app.config import get_settings
from app.database import get_db
from app.models.candidate import Candidate
from app.models.deep_dive import DeepDiveAssessment, ProjectSubmission
from app.models.interview import InterviewSession
from app.models.project_assessment import ProjectAssessmentSession
from app.models.resume import ExtractedProfile
from app.models.workflow import CandidateWorkflowState
from app.services.intelligence_engine import build_candidate_intelligence_report

router = APIRouter(prefix="/api/workflow", tags=["6-Stage Workflow"])

STAGE_LABELS = [
    "Configure Interview",
    "Resume Analysis",
    "Live Interview Room",
    "Project Deep-Dive",
    "Unfamiliar Project",
    "Final Results",
]

WAITING_TITLE = "You've completed all your interview stages!"
WAITING_BODY = (
    "Your interview performances, project submission and technical assessments have been "
    "successfully recorded. Our evaluation process is now underway. Your final VERVUE "
    "assessment will be available after the review period."
)


def _utcnow() -> datetime:
    return datetime.now(timezone.utc)


def _get_or_create_wf(db: Session, candidate: Candidate) -> CandidateWorkflowState:
    wf = db.query(CandidateWorkflowState).filter(CandidateWorkflowState.candidate_id == candidate.id).first()
    if not wf:
        wf = CandidateWorkflowState(
            candidate_id=candidate.id,
            is_sample=bool(candidate.is_sample),
            overall_status="IN_PROGRESS",
            review_window_days=7,
        )
        db.add(wf)
        db.commit()
        db.refresh(wf)
    return wf


def _compute_stage_snapshot(db: Session, candidate_id: str, wf: CandidateWorkflowState) -> Dict:
    interviews = (
        db.query(InterviewSession)
        .filter(InterviewSession.candidate_id == candidate_id, InterviewSession.is_sample.is_(False))
        .all()
    )
    completed_live = [i for i in interviews if i.status == "completed"]
    has_profile = db.query(ExtractedProfile).filter(ExtractedProfile.candidate_id == candidate_id).first() is not None
    dd_subs = db.query(ProjectSubmission).filter(ProjectSubmission.candidate_id == candidate_id).all()
    dd_done = any(
        s.status in ("Project Interview Completed", "Pending Evaluation", "Evaluation In Progress", "Final Report Generated")
        or bool(db.query(DeepDiveAssessment).filter(DeepDiveAssessment.submission_id == s.id).first())
        for s in dd_subs
    )
    pa_done = False
    for iv in interviews:
        pa = db.query(ProjectAssessmentSession).filter(ProjectAssessmentSession.interview_id == iv.id).first()
        if pa and pa.status == "completed":
            pa_done = True
            break

    s1_done = len(interviews) > 0 or wf.stage1_completed_at is not None
    s2_done = has_profile or wf.stage2_completed_at is not None
    s3_done = len(completed_live) >= 3 or wf.stage3_completed_at is not None
    s4_done = dd_done or wf.stage4_completed_at is not None
    s5_done = pa_done or wf.stage5_completed_at is not None

    # Auto-unlock if 7-day waiting period has genuinely elapsed
    now = _utcnow()
    if (
        wf.overall_status == "PENDING_FINAL_EVALUATION"
        and wf.expected_result_date is not None
        and wf.expected_result_date.replace(tzinfo=timezone.utc) <= now
    ):
        wf.overall_status = "FINAL_RESULTS_AVAILABLE"
        wf.final_results_unlocked_at = now
        db.commit()

    s6_unlocked = wf.overall_status == "FINAL_RESULTS_AVAILABLE"

    return {
        "candidate_id": candidate_id,
        "overall_status": wf.overall_status,
        "is_simulated_demo": wf.is_simulated_demo,
        "waiting_title": WAITING_TITLE if wf.overall_status == "PENDING_FINAL_EVALUATION" else None,
        "waiting_body": WAITING_BODY if wf.overall_status == "PENDING_FINAL_EVALUATION" else None,
        "expected_result_date": wf.expected_result_date.isoformat() if wf.expected_result_date else None,
        "review_window_days": wf.review_window_days,
        "completed_live_rounds": len(completed_live),
        "stages": [
            {"number": 1, "name": STAGE_LABELS[0], "completed": s1_done, "unlocked": True, "completed_at": wf.stage1_completed_at.isoformat() if wf.stage1_completed_at else None},
            {"number": 2, "name": STAGE_LABELS[1], "completed": s2_done, "unlocked": s1_done, "completed_at": wf.stage2_completed_at.isoformat() if wf.stage2_completed_at else None},
            {"number": 3, "name": STAGE_LABELS[2], "completed": s3_done, "unlocked": True, "completed_at": wf.stage3_completed_at.isoformat() if wf.stage3_completed_at else None},
            {"number": 4, "name": STAGE_LABELS[3], "completed": s4_done, "unlocked": s3_done, "completed_at": wf.stage4_completed_at.isoformat() if wf.stage4_completed_at else None},
            {"number": 5, "name": STAGE_LABELS[4], "completed": s5_done, "unlocked": s4_done, "completed_at": wf.stage5_completed_at.isoformat() if wf.stage5_completed_at else None},
            {"number": 6, "name": STAGE_LABELS[5], "completed": s6_unlocked, "unlocked": s6_unlocked, "completed_at": wf.final_results_unlocked_at.isoformat() if wf.final_results_unlocked_at else None},
        ],
    }


@router.get("/status/{candidate_id}")
def get_workflow_status(candidate_id: str, db: Session = Depends(get_db)):
    candidate = db.query(Candidate).filter(Candidate.id == candidate_id).first()
    if not candidate:
        raise HTTPException(status_code=404, detail="Candidate not found.")
    wf = _get_or_create_wf(db, candidate)
    return _compute_stage_snapshot(db, candidate_id, wf)


class CompleteStage5Request(BaseModel):
    candidate_id: str
    review_days: int = Field(default=7, ge=7, le=14)


@router.post("/complete-stage-5")
def complete_stage_5_start_waiting_period(payload: CompleteStage5Request, db: Session = Depends(get_db)):
    """Start the 7-day waiting period ONLY after Session 5 (Unfamiliar Project) is completed."""
    candidate = db.query(Candidate).filter(Candidate.id == payload.candidate_id).first()
    if not candidate:
        raise HTTPException(status_code=404, detail="Candidate not found.")
    wf = _get_or_create_wf(db, candidate)

    snap = _compute_stage_snapshot(db, candidate.id, wf)
    # Require Stage 4 (Project Deep-Dive) completed before starting final evaluation wait
    if not snap["stages"][3]["completed"]:
        raise HTTPException(
            status_code=403,
            detail="Session 4 (Project Deep-Dive) must be completed before starting the final evaluation period.",
        )

    now = _utcnow()
    if wf.overall_status == "IN_PROGRESS":
        wf.stage5_completed_at = now
        wf.review_window_days = payload.review_days
        wf.expected_result_date = now + timedelta(days=payload.review_days)
        wf.overall_status = "PENDING_FINAL_EVALUATION"
        db.commit()
        db.refresh(wf)

    return _compute_stage_snapshot(db, candidate.id, wf)


@router.get("/final-results/{candidate_id}")
def get_final_results(candidate_id: str, db: Session = Depends(get_db)):
    """Backend-enforced Session 6 access control (locks real candidates until 7-day evaluation completes)."""
    candidate = db.query(Candidate).filter(Candidate.id == candidate_id).first()
    if not candidate:
        raise HTTPException(status_code=404, detail="Candidate not found.")
    wf = _get_or_create_wf(db, candidate)
    snap = _compute_stage_snapshot(db, candidate_id, wf)

    if not snap["stages"][5]["unlocked"]:
        raise HTTPException(
            status_code=403,
            detail=(
                "Session 6 (Final Results) is locked until the review period after Session 5 "
                f"(Unfamiliar Project) completes. Current status: {wf.overall_status}."
            ),
        )

    if wf.is_simulated_demo and wf.final_report_payload:
        return wf.final_report_payload

    # Generate unified real report combining all completed stages
    latest_iv = (
        db.query(InterviewSession)
        .filter(InterviewSession.candidate_id == candidate_id)
        .order_by(InterviewSession.created_at.desc())
        .first()
    )
    role = latest_iv.target_role if latest_iv else "Applied AI Engineer"
    intel = build_candidate_intelligence_report(db, candidate_id=candidate_id, target_role=role)
    return {
        "result_label": "VERIFIED CANDIDATE RESULT",
        "is_sample_demo": False,
        "overall_status": wf.overall_status,
        "workflow": snap,
        "intelligence": intel.report_payload,
    }


class AdminFinalizeRequest(BaseModel):
    candidate_id: str
    admin_token: str = Field(..., min_length=1)


@router.post("/admin/finalize-now")
def admin_finalize_real_candidate(payload: AdminFinalizeRequest, db: Session = Depends(get_db)):
    """Authorized administrative trigger to complete the 7-day waiting period early for a real candidate."""
    settings = get_settings()
    if not settings.admin_eval_token:
        raise HTTPException(status_code=503, detail="Admin evaluation token is not configured.")
    if not hmac.compare_digest(payload.admin_token, settings.admin_eval_token):
        raise HTTPException(status_code=403, detail="Unauthorized evaluation token.")
    candidate = db.query(Candidate).filter(Candidate.id == payload.candidate_id).first()
    if not candidate:
        raise HTTPException(status_code=404, detail="Candidate not found.")
    wf = _get_or_create_wf(db, candidate)
    wf.overall_status = "FINAL_RESULTS_AVAILABLE"
    wf.final_results_unlocked_at = _utcnow()
    db.commit()
    return _compute_stage_snapshot(db, candidate.id, wf)


@router.post("/demo/simulate-completion")
def demo_simulate_evaluation_completion(db: Session = Depends(get_db)):
    """DEMO MODE ONLY: Simulates the 7-day waiting period on a strictly isolated sample candidate.

    Never modifies or mixes with real candidate records.
    """
    now = _utcnow()
    sample_cand = (
        db.query(Candidate)
        .filter(Candidate.is_sample.is_(True), Candidate.full_name == "Aarav Kulkarni (Demo)")
        .first()
    )
    if not sample_cand:
        sample_cand = Candidate(
            full_name="Aarav Kulkarni (Demo)",
            email="demo-sample@vervue.local",
            is_sample=True,
        )
        db.add(sample_cand)
        db.flush()

    wf = _get_or_create_wf(db, sample_cand)
    wf.is_sample = True
    wf.is_simulated_demo = True
    wf.overall_status = "FINAL_RESULTS_AVAILABLE"
    wf.stage1_completed_at = now - timedelta(days=8)
    wf.stage2_completed_at = now - timedelta(days=8)
    wf.stage3_completed_at = now - timedelta(days=7)
    wf.stage4_completed_at = now - timedelta(days=7)
    wf.stage5_completed_at = now - timedelta(days=7)
    wf.expected_result_date = now
    wf.final_results_unlocked_at = now

    demo_payload = {
        "result_label": "SAMPLE DEMO RESULT",
        "is_sample_demo": True,
        "overall_status": "FINAL_RESULTS_AVAILABLE",
        "demo_notice": "Simulated completion of the 7-day review period for hackathon demonstration. Not a real candidate evaluation.",
        "candidate": {
            "id": sample_cand.id,
            "full_name": "Aarav Kulkarni (Demo)",
            "target_role": "Applied AI & ML Engineer",
            "experience_level": "Intermediate",
        },
        "overall_score_10": 8.6,
        "overall_role_fit_pct": 84.5,
        "eligibility_decision": "Meets Expectations",
        "decision_explanation": "Consistent high performance across resume verification, 3 live interview rounds, submitted RAG project deep-dive, and unfamiliar codebase adaptability.",
        "stages_summary": [
            {"stage": "1. Configure Interview", "score": "Completed", "detail": "Applied AI & ML Engineer (Intermediate)"},
            {"stage": "2. Resume Analysis", "score": "Direct Match", "detail": "Python, PyTorch, RAG, FastAPI, FAISS verified"},
            {"stage": "3. Live Interview Room (3 Rounds)", "score": "8.5 / 10", "detail": "HR (STAR-L): 8.2 | Technical: 8.8 | Managerial: 8.4"},
            {"stage": "4. Project Deep-Dive", "score": "8.9 / 10", "detail": "Enterprise RAG Assistant — verified hybrid retrieval & reranking code"},
            {"stage": "5. Unfamiliar Project", "score": "8.3 / 10", "detail": "QuickCart codebase — strong debugging, API & transaction reasoning"},
        ],
        "skill_assessments": [
            {"skill_name": "Core AI/ML & Technical Knowledge", "required_proficiency": "Intermediate", "weight_pct": 25, "demonstrated_proficiency": "Advanced", "display_probability": "89.2%"},
            {"skill_name": "Architecture & System Design", "required_proficiency": "Intermediate", "weight_pct": 20, "demonstrated_proficiency": "Proficient", "display_probability": "81.5%"},
            {"skill_name": "Project Ownership & Implementation", "required_proficiency": "Intermediate", "weight_pct": 20, "demonstrated_proficiency": "Advanced", "display_probability": "91.0%"},
            {"skill_name": "Debugging & Adaptability", "required_proficiency": "Intermediate", "weight_pct": 20, "demonstrated_proficiency": "Proficient", "display_probability": "78.4%"},
            {"skill_name": "Communication & Clarity", "required_proficiency": "Intermediate", "weight_pct": 15, "demonstrated_proficiency": "Proficient", "display_probability": "80.0%"},
        ],
        "strengths": [
            "Strong end-to-end ownership of hybrid BM25 + dense vector retrieval architecture.",
            "Distinguished production data drift from model overfitting under counterfactual questioning.",
            "Rapidly traced order/inventory race conditions in unfamiliar QuickCart codebase.",
        ],
        "improvement_areas": [
            "Add automated integration tests for database failover scenarios.",
            "Quantify drift thresholds (e.g., PSI / KS-test) more explicitly.",
        ],
        "differentiating_factor": "Verified production-aware RAG engineering depth across both personal project defence and unfamiliar code debugging.",
        "final_recommendation": "SAMPLE DEMO: Advance to final hiring committee round.",
    }
    wf.final_report_payload = demo_payload
    db.commit()
    return demo_payload
