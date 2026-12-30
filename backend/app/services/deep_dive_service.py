"""AI Project Deep-Dive & Delayed Evaluation orchestration service."""

from __future__ import annotations

import logging
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Dict, List, Optional

from fastapi import HTTPException
from reportlab.lib import colors
from reportlab.lib.pagesizes import A4
from reportlab.lib.styles import ParagraphStyle, getSampleStyleSheet
from reportlab.lib.units import cm
from reportlab.platypus import Paragraph, SimpleDocTemplate, Spacer, Table, TableStyle
from sqlalchemy.orm import Session
from xml.sax.saxutils import escape as xml_escape

from app.config import get_settings
from app.models.candidate import Candidate
from app.models.deep_dive import (
    DeepDiveAssessment,
    DeepDiveEvaluationSchedule,
    DeepDiveQuestion,
    DeepDiveReport,
    DeepDiveResponse,
    ProjectSubmission,
)
from app.models.interview import InterviewSession
from app.schemas.deep_dive import AIDeepDiveEvaluation, AIDeepDiveQuestion
from app.services.frameworks import score_to_bars
from app.services.gemini_service import GeminiServiceError, gemini_service
from app.services.project_analyzer_service import build_ai_project_profile, inspect_project_files
from app.utils.evidence_validator import filter_verified_quotes
from app.utils.validators import clamp_score

logger = logging.getLogger(__name__)

DEEP_DIVE_AREAS: List[tuple[str, str]] = [
    ("1. Project Overview", "Project understanding"),
    ("2. Problem Being Solved", "Project understanding"),
    ("3. Technology Selection", "Technical knowledge"),
    ("4. Architecture", "Architecture understanding"),
    ("5. Frontend Implementation", "Implementation knowledge"),
    ("6. Backend Implementation", "Implementation knowledge"),
    ("7. Database & Schema", "Architecture understanding"),
    ("8. API Integration", "Implementation knowledge"),
    ("9. Important Code & Functions", "Implementation knowledge"),
    ("10. Algorithms & Business Logic", "Technical knowledge"),
    ("11. Security", "Technical knowledge"),
    ("12. Performance", "Technical knowledge"),
    ("13. Debugging", "Debugging ability"),
    ("14. Technical Challenges", "Problem-solving ability"),
    ("15. Individual Contribution", "Individual contribution"),
    ("16. Scenario-Based Questions", "Problem-solving ability"),
    ("17. Future Improvements", "Architecture understanding"),
]

UNLOCK_MESSAGE = (
    "You've completed all three interview rounds! Now it's time to demonstrate "
    "your practical knowledge through your project."
)

COMPLETION_MESSAGE = (
    "Your Project Deep-Dive Interview is complete! "
    "Your project and technical responses have been successfully submitted for evaluation."
)


def _utcnow() -> datetime:
    return datetime.now(timezone.utc)


def get_unlock_status(db: Session, candidate_id: str) -> Dict:
    """Check whether a candidate has completed the required 3 Live Interview Room sessions."""
    settings = get_settings()
    required = settings.deep_dive_required_live_rounds
    completed = (
        db.query(InterviewSession)
        .filter(
            InterviewSession.candidate_id == candidate_id,
            InterviewSession.status == "completed",
            InterviewSession.is_sample.is_(False),
        )
        .order_by(InterviewSession.completed_at.desc())
        .all()
    )
    count = len(completed)
    unlocked = count >= required
    return {
        "candidate_id": candidate_id,
        "completed_live_rounds": count,
        "required_live_rounds": required,
        "unlocked": unlocked,
        "completed_interview_ids": [i.id for i in completed],
        "message": UNLOCK_MESSAGE if unlocked else f"Complete {required - count} more live interview round(s) to unlock AI Project Deep-Dive.",
    }


def analyze_submission(db: Session, submission_id: str) -> ProjectSubmission:
    """Run static + Gemini grounded project analysis and persist profile."""
    sub = db.query(ProjectSubmission).filter(ProjectSubmission.id == submission_id).first()
    if not sub:
        raise HTTPException(status_code=404, detail="Project submission not found.")

    inventory, snippets, limitations = inspect_project_files(
        stored_files=list(sub.uploaded_files or []),
        github_url=sub.github_url,
    )
    sub.static_inventory = inventory
    sub.analysis_limitations = limitations

    metadata = {
        "project_title": sub.project_title,
        "project_description": sub.project_description,
        "technologies_claimed": sub.technologies_claimed,
        "individual_role": sub.individual_role,
        "team_size": sub.team_size,
        "main_features": sub.main_features,
        "challenges_faced": sub.challenges_faced,
        "project_duration": sub.project_duration,
    }
    try:
        profile = build_ai_project_profile(
            metadata=metadata,
            inventory=inventory,
            snippets_text=snippets,
            limitations=limitations,
        )
        sub.analysis_profile = profile.model_dump()
        sub.analysis_limitations = profile.analysis_limitations
        sub.status = "Project Analysis Completed"
        sub.analyzed_at = _utcnow()
        db.commit()
        db.refresh(sub)
        return sub
    except GeminiServiceError as exc:
        db.commit()  # Preserve static inventory even if AI failed
        raise HTTPException(status_code=exc.status_code, detail=str(exc)) from exc


def _build_project_context(sub: ProjectSubmission) -> str:
    p = sub.analysis_profile or {}
    inv = sub.static_inventory or {}
    ev_refs = p.get("evidence_references") or []
    ev_str = "\n".join(
        f"  - [{r.get('file_path', '')}] {r.get('observation', '')}" for r in ev_refs[:10] if isinstance(r, dict)
    ) or "  - None extracted"
    return (
        f"Project Title: {sub.project_title}\n"
        f"Description: {sub.project_description[:600]}\n"
        f"Claimed Role: {sub.individual_role} (Team size: {sub.team_size})\n"
        f"Overview: {p.get('project_overview', '')[:500]}\n"
        f"Verified Technologies: {', '.join(p.get('verified_technologies') or inv.get('languages') or []) or 'None verified'}\n"
        f"Unverified Claims: {', '.join(p.get('unverified_claims') or []) or 'None'}\n"
        f"Architecture: {p.get('architecture_summary', '')[:500]}\n"
        f"Potential Weaknesses: {'; '.join((p.get('potential_weaknesses') or [])[:4]) or 'None noted'}\n"
        f"Areas Needing Clarification: {'; '.join((p.get('areas_requiring_clarification') or [])[:4]) or 'None noted'}\n"
        f"File Tree Sample: {', '.join((inv.get('file_tree') or [])[:30]) or 'No files'}\n"
        f"Evidence References:\n{ev_str}\n"
        f"Limitations: {'; '.join((sub.analysis_limitations or [])[:4]) or 'None'}"
    )


def start_deep_dive_interview(db: Session, submission_id: str) -> tuple[ProjectSubmission, DeepDiveQuestion]:
    """Start the adaptive Project Deep-Dive interview grounded in actual analyzed files."""
    sub = db.query(ProjectSubmission).filter(ProjectSubmission.id == submission_id).first()
    if not sub:
        raise HTTPException(status_code=404, detail="Project submission not found.")

    if sub.status == "Project Submitted":
        sub = analyze_submission(db, submission_id)

    existing_q = (
        db.query(DeepDiveQuestion)
        .filter(DeepDiveQuestion.submission_id == submission_id)
        .order_by(DeepDiveQuestion.sequence_number)
        .first()
    )
    if existing_q:
        return sub, existing_q

    area, competency = DEEP_DIVE_AREAS[0]
    prompt = f"""You are starting an adaptive technical Project Defence interview.
Ask ONE opening question in Area '{area}' (competency: '{competency}') grounded strictly in the analyzed project below.

{_build_project_context(sub)}

Do not repeat boilerplate. Reference the actual project title and, if available, a concrete module or file from the inventory.
"""
    try:
        gen_q: AIDeepDiveQuestion = gemini_service.generate_structured(
            role="interviewer",
            user_prompt=prompt,
            response_model=AIDeepDiveQuestion,
            temperature=0.3,
        )
    except GeminiServiceError as exc:
        raise HTTPException(status_code=exc.status_code, detail=str(exc)) from exc

    q1 = DeepDiveQuestion(
        submission_id=sub.id,
        sequence_number=1,
        area=area,
        competency=competency,
        question_text=gen_q.question_text,
        evidence_file_ref=gen_q.evidence_file_ref,
        adaptive_action="Initial Project Probe",
        adaptive_rationale=gen_q.adaptive_rationale or "Opening question grounded in submitted project overview.",
        is_followup=False,
    )
    db.add(q1)
    sub.status = "Project Interview In Progress"
    sub.interview_started_at = _utcnow()
    sub.adaptive_state = {
        "areas_covered": [area],
        "competencies_covered": {competency: 1},
        "asked_questions": [q1.question_text],
        "followup_streak": 0,
    }
    db.commit()
    db.refresh(sub)
    db.refresh(q1)
    return sub, q1


def submit_deep_dive_answer(db: Session, *, submission_id: str, question_id: str, answer_text: str) -> Dict:
    """Persist response, evaluate via ORCE/BARS against actual project evidence, and generate next adaptive question."""
    sub = db.query(ProjectSubmission).filter(ProjectSubmission.id == submission_id).first()
    if not sub:
        raise HTTPException(status_code=404, detail="Project submission not found.")

    q = (
        db.query(DeepDiveQuestion)
        .filter(DeepDiveQuestion.id == question_id, DeepDiveQuestion.submission_id == submission_id)
        .first()
    )
    if not q:
        raise HTTPException(status_code=404, detail="Question not found in this project session.")

    # Save response FIRST so candidate input is never lost if AI call fails
    resp = db.query(DeepDiveResponse).filter(DeepDiveResponse.question_id == q.id).first()
    if resp is None:
        resp = DeepDiveResponse(submission_id=sub.id, question_id=q.id, answer_text=answer_text.strip())
        db.add(resp)
        db.flush()
    else:
        resp.answer_text = answer_text.strip()
        db.flush()
    db.commit()

    existing_assess = db.query(DeepDiveAssessment).filter(DeepDiveAssessment.response_id == resp.id).first()
    if existing_assess:
        next_q = (
            db.query(DeepDiveQuestion)
            .filter(
                DeepDiveQuestion.submission_id == sub.id,
                DeepDiveQuestion.sequence_number == q.sequence_number + 1,
            )
            .first()
        )
        return {
            "response_id": resp.id,
            "assessment": _serialize_dd_assessment(existing_assess),
            "interview_completed": sub.status in ("Project Interview Completed", "Pending Evaluation", "Evaluation In Progress", "Final Report Generated"),
            "next_question": _serialize_dd_question(next_q) if next_q else None,
        }

    eval_prompt = f"""Evaluate this candidate's answer during an AI Project Deep-Dive technical defence.

Project Evidence Context:
{_build_project_context(sub)}

Question Area: {q.area}
Competency: {q.competency}
Question Asked: "{q.question_text}"
Candidate Answer: "{resp.answer_text}"

Rules:
1. Score content_score (0.0-4.0) and communication_score (0.0-4.0) separately using ORCE/BARS principles.
2. Copy 1-2 short VERBATIM quotes from the candidate's answer into evidence_quotes. Never invent quotes.
3. Compare candidate claims strictly against the project evidence context above; flag contradictions neutrally in contradictions.
4. Do NOT penalize valid alternative technologies or make unsupported plagiarism accusations.
5. Recommend next action: probe_deeper | clarify | ask_example | verify_contradiction | move_next_area.
"""
    try:
        ai_eval: AIDeepDiveEvaluation = gemini_service.generate_structured(
            role="response_evaluator",
            user_prompt=eval_prompt,
            response_model=AIDeepDiveEvaluation,
            temperature=0.1,
        )
    except GeminiServiceError as exc:
        raise HTTPException(status_code=exc.status_code, detail=str(exc)) from exc

    c_score = clamp_score(ai_eval.content_score, 0.0, 4.0) or 0.0
    m_score = clamp_score(ai_eval.communication_score, 0.0, 4.0) or 0.0
    bars_lvl, bars_lbl = score_to_bars(c_score)
    verified_quotes, _ = filter_verified_quotes(ai_eval.evidence_quotes, resp.answer_text)

    assess = DeepDiveAssessment(
        submission_id=sub.id,
        question_id=q.id,
        response_id=resp.id,
        competency=q.competency,
        content_score=c_score,
        communication_score=m_score,
        bars_level=bars_lvl,
        bars_label=bars_lbl,
        evidence_quotes=verified_quotes,
        project_evidence_refs=ai_eval.project_evidence_refs[:6],
        strengths=ai_eval.strengths[:6],
        improvement_areas=ai_eval.improvement_areas[:6],
        contradictions=ai_eval.contradictions[:4],
        confidence_level=ai_eval.confidence_level or "Moderate",
        adaptive_action_chosen=ai_eval.recommended_action,
        adaptive_rationale=ai_eval.adaptive_rationale,
    )
    db.add(assess)
    db.flush()

    state = dict(sub.adaptive_state or {})
    areas_covered = list(state.get("areas_covered") or [])
    asked_qs = list(state.get("asked_questions") or [])
    fu_streak = int(state.get("followup_streak", 0))

    if q.sequence_number >= sub.question_limit:
        db.commit()
        schedule = complete_deep_dive_interview(db, sub.id)
        return {
            "response_id": resp.id,
            "assessment": _serialize_dd_assessment(assess),
            "interview_completed": True,
            "completion_message": COMPLETION_MESSAGE,
            "schedule": _serialize_schedule(schedule),
            "next_question": None,
        }

    # Decide next area & follow-up adaptively
    remaining_qs = sub.question_limit - q.sequence_number
    uncovered = [(a, c) for a, c in DEEP_DIVE_AREAS if a not in areas_covered]
    force_move = (fu_streak >= 1 and len(uncovered) >= remaining_qs - 1) or len(uncovered) >= remaining_qs

    if not force_move and (ai_eval.contradictions or c_score < 2.2 or ai_eval.recommended_action in ("probe_deeper", "clarify", "ask_example", "verify_contradiction")):
        next_area, next_comp = q.area, q.competency
        is_fu = True
        fu_streak += 1
        action_label = "Contradiction Clarification" if ai_eval.contradictions else ("Clarification Follow-Up" if c_score < 2.2 else "Depth Follow-Up")
    elif uncovered:
        next_area, next_comp = uncovered[0]
        is_fu = False
        fu_streak = 0
        action_label = "Next Area Probe"
    else:
        next_area, next_comp = DEEP_DIVE_AREAS[q.sequence_number % len(DEEP_DIVE_AREAS)]
        is_fu = False
        fu_streak = 0
        action_label = "Scenario / Synthesis Probe"

    # Build full prior Q&A conversation context (never loses earlier claims)
    prior_qs = (
        db.query(DeepDiveQuestion)
        .filter(DeepDiveQuestion.submission_id == sub.id, DeepDiveQuestion.sequence_number <= q.sequence_number)
        .order_by(DeepDiveQuestion.sequence_number)
        .all()
    )
    prior_resps = {
        r.question_id: r.answer_text
        for r in db.query(DeepDiveResponse).filter(DeepDiveResponse.submission_id == sub.id).all()
    }
    transcript_lines = []
    for pq in prior_qs[-10:]:
        ans_snip = (prior_resps.get(pq.id) or "")[:240]
        transcript_lines.append(f"Q{pq.sequence_number} [{pq.area}]: {pq.question_text[:180]}\n  A: {ans_snip}")
    full_context_str = "\n".join(transcript_lines) or "No prior turns."

    next_prompt = f"""Generate the next adaptive question for this AI Project Deep-Dive technical defence.

Project Evidence Context:
{_build_project_context(sub)}

Conversation Transcript So Far:
{full_context_str}

Target Area: {next_area}
Target Competency: {next_comp}
Adaptive Action: {action_label}
Previous Question: "{q.question_text}"
Candidate Answer: "{resp.answer_text}"
Previous Assessment: content={c_score}/4, contradictions={ai_eval.contradictions}, improvement_areas={ai_eval.improvement_areas}

Already Asked (DO NOT REPEAT):
{chr(10).join('- ' + x[:140] for x in asked_qs[-15:])}

Ask ONE sharp, realistic, grounded question referencing actual project files, frameworks, endpoints, or candidate claims where available.
"""
    try:
        gen_q: AIDeepDiveQuestion = gemini_service.generate_structured(
            role="interviewer",
            user_prompt=next_prompt,
            response_model=AIDeepDiveQuestion,
            temperature=0.35,
        )
    except GeminiServiceError as exc:
        db.commit()  # Preserve assessment even if next-question generation fails
        raise HTTPException(status_code=exc.status_code, detail=str(exc)) from exc

    nq = DeepDiveQuestion(
        submission_id=sub.id,
        sequence_number=q.sequence_number + 1,
        area=next_area,
        competency=next_comp,
        question_text=gen_q.question_text,
        evidence_file_ref=gen_q.evidence_file_ref,
        adaptive_action=action_label,
        adaptive_rationale=gen_q.adaptive_rationale or ai_eval.adaptive_rationale,
        is_followup=is_fu,
    )
    db.add(nq)
    if next_area not in areas_covered:
        areas_covered.append(next_area)
    asked_qs.append(nq.question_text)
    state["areas_covered"] = areas_covered
    state["asked_questions"] = asked_qs
    state["followup_streak"] = fu_streak
    sub.adaptive_state = state

    db.commit()
    db.refresh(nq)
    db.refresh(assess)

    return {
        "response_id": resp.id,
        "assessment": _serialize_dd_assessment(assess),
        "interview_completed": False,
        "next_question": _serialize_dd_question(nq),
    }


def complete_deep_dive_interview(db: Session, submission_id: str) -> DeepDiveEvaluationSchedule:
    """Complete the project interview and persist a scheduled delayed evaluation (7-14 days configurable)."""
    sub = db.query(ProjectSubmission).filter(ProjectSubmission.id == submission_id).first()
    if not sub:
        raise HTTPException(status_code=404, detail="Project submission not found.")

    existing_sched = (
        db.query(DeepDiveEvaluationSchedule)
        .filter(DeepDiveEvaluationSchedule.submission_id == submission_id)
        .first()
    )
    if existing_sched:
        return existing_sched

    now = _utcnow()
    settings = get_settings()
    review_days = settings.deep_dive_default_review_days
    expected = now + timedelta(days=review_days)

    sub.status = "Pending Evaluation"
    sub.interview_completed_at = now

    sched = DeepDiveEvaluationSchedule(
        submission_id=sub.id,
        submission_date=sub.submitted_at or now,
        review_start_date=now,
        expected_result_date=expected,
        review_window_days=review_days,
        status="Pending Evaluation",
        evaluation_type="Automated AI Evaluation",
        human_verified=False,
    )
    db.add(sched)
    db.commit()
    db.refresh(sched)
    return sched


def generate_deep_dive_report(
    db: Session,
    submission_id: str,
    *,
    triggered_by: str = "Scheduled Evaluation Job",
    human_verified: bool = False,
) -> DeepDiveReport:
    """Generate the final Project Deep-Dive assessment report from stored DB evidence."""
    sub = db.query(ProjectSubmission).filter(ProjectSubmission.id == submission_id).first()
    if not sub:
        raise HTTPException(status_code=404, detail="Project submission not found.")

    existing_rep = db.query(DeepDiveReport).filter(DeepDiveReport.submission_id == submission_id).first()
    if existing_rep:
        return existing_rep

    sched = db.query(DeepDiveEvaluationSchedule).filter(DeepDiveEvaluationSchedule.submission_id == submission_id).first()
    if sched:
        sched.status = "Evaluation In Progress"
        sched.triggered_by = triggered_by
    sub.status = "Evaluation In Progress"
    db.flush()

    assessments = (
        db.query(DeepDiveAssessment)
        .filter(DeepDiveAssessment.submission_id == submission_id)
        .all()
    )
    if not assessments:
        if sched:
            sched.status = "Pending Evaluation"
            sched.last_error = "No evaluated responses recorded."
        db.commit()
        raise HTTPException(status_code=400, detail="No project interview assessments available to generate a report.")

    avg_c = round(sum(a.content_score for a in assessments) / len(assessments), 2)
    avg_m = round(sum(a.communication_score for a in assessments) / len(assessments), 2)
    overall_10 = round((((avg_c * 0.78) + (avg_m * 0.22)) / 4.0) * 10.0, 1)
    overall_label = (
        "Strong Project Ownership" if overall_10 >= 8.0
        else "Competent Demonstration" if overall_10 >= 6.0
        else "Developing Understanding" if overall_10 >= 4.0
        else "Insufficient Evidence"
    )

    comp_scores: Dict[str, List[DeepDiveAssessment]] = {}
    for a in assessments:
        comp_scores.setdefault(a.competency, []).append(a)

    comp_breakdown = []
    for comp, items in comp_scores.items():
        c_avg = round(sum(i.content_score for i in items) / len(items), 2)
        lvl, lbl = score_to_bars(c_avg)
        comp_breakdown.append({
            "competency": comp,
            "score_bars": c_avg,
            "bars_level": lvl,
            "bars_label": lbl,
            "evidence_quotes": list(dict.fromkeys([q for i in items for q in (i.evidence_quotes or [])]))[:4],
            "project_refs": list(dict.fromkeys([r for i in items for r in (i.project_evidence_refs or [])]))[:4],
            "strengths": list(dict.fromkeys([s for i in items for s in (i.strengths or [])]))[:4],
            "improvement_areas": list(dict.fromkeys([x for i in items for x in (i.improvement_areas or [])]))[:4],
            "contradictions": list(dict.fromkeys([x for i in items for x in (i.contradictions or [])]))[:3],
            "confidence": items[0].confidence_level,
        })

    profile = sub.analysis_profile or {}
    eval_type = "Human-Verified AI Evaluation" if human_verified else "Automated AI Evaluation (No Human Verification)"
    payload = {
        "project_title": sub.project_title,
        "project_overview": profile.get("project_overview") or sub.project_description,
        "technologies_identified": profile.get("verified_technologies") or (sub.static_inventory or {}).get("languages") or [],
        "unverified_claims": profile.get("unverified_claims") or [],
        "architecture_summary": profile.get("architecture_summary") or "",
        "overall_score_10": overall_10,
        "overall_label": overall_label,
        "content_score_bars": avg_c,
        "communication_score_bars": avg_m,
        "evaluation_type": eval_type,
        "human_verified": human_verified,
        "triggered_by": triggered_by,
        "competency_breakdown": comp_breakdown,
        "strengths": list(dict.fromkeys([s for a in assessments for s in (a.strengths or [])]))[:8],
        "weaknesses_and_improvements": list(dict.fromkeys([x for a in assessments for x in (a.improvement_areas or [])]))[:8],
        "contradictions_noted": list(dict.fromkeys([x for a in assessments for x in (a.contradictions or [])]))[:6],
        "analysis_limitations": sub.analysis_limitations or [],
    }

    report = DeepDiveReport(
        submission_id=sub.id,
        overall_score_10=overall_10,
        overall_label=overall_label,
        evaluation_type=eval_type,
        human_verified=human_verified,
        report_payload=payload,
    )
    db.add(report)
    db.flush()
    report.pdf_path = _render_deep_dive_pdf(db, sub, report)

    now = _utcnow()
    sub.status = "Final Report Generated"
    if sched:
        sched.status = "Final Report Generated"
        sched.evaluation_type = eval_type
        sched.human_verified = human_verified
        sched.completed_at = now

    db.commit()
    db.refresh(report)
    return report


def process_due_evaluations(db: Session) -> int:
    """Process any scheduled delayed evaluations whose expected_result_date has arrived."""
    now = _utcnow()
    due = (
        db.query(DeepDiveEvaluationSchedule)
        .filter(
            DeepDiveEvaluationSchedule.status == "Pending Evaluation",
            DeepDiveEvaluationSchedule.expected_result_date <= now,
        )
        .all()
    )
    processed = 0
    for sched in due:
        try:
            generate_deep_dive_report(db, sched.submission_id, triggered_by="Scheduled Evaluation Job")
            processed += 1
        except Exception as exc:
            logger.warning("Scheduled evaluation failed for %s: %s", sched.submission_id, exc)
            sched.last_error = str(exc)[:300]
            db.commit()
    return processed


def _render_deep_dive_pdf(db: Session, sub: ProjectSubmission, report: DeepDiveReport) -> str:
    settings = get_settings()
    pdf_file = settings.report_dir / f"vervue_deep_dive_{sub.id}.pdf"
    cand = db.query(Candidate).filter(Candidate.id == sub.candidate_id).first()
    d = report.report_payload or {}

    doc = SimpleDocTemplate(str(pdf_file), pagesize=A4, leftMargin=1.8 * cm, rightMargin=1.8 * cm, topMargin=1.8 * cm, bottomMargin=1.8 * cm)
    styles = getSampleStyleSheet()
    h1 = ParagraphStyle("DH1", parent=styles["Heading1"], fontSize=18, textColor=colors.HexColor("#18181B"), spaceAfter=4)
    h2 = ParagraphStyle("DH2", parent=styles["Heading2"], fontSize=12, textColor=colors.HexColor("#5B21B6"), spaceBefore=10, spaceAfter=4)
    body = ParagraphStyle("DB", parent=styles["Normal"], fontSize=9, leading=12.5, spaceAfter=3)

    def _p(txt: str) -> str:
        return xml_escape(str(txt or ""))

    story = [
        Paragraph("VERVUE — AI Project Deep-Dive Report", h1),
        Paragraph(_p(f"Candidate: {cand.full_name if cand else 'Candidate'} | Project: {sub.project_title} | Evaluation: {d.get('evaluation_type', '')}"), body),
        Spacer(1, 6),
        Table(
            [
                ["Overall Project Score", "Content (BARS)", "Communication (BARS)", "Rating"],
                [f"{d.get('overall_score_10', 0):.1f}/10", f"{d.get('content_score_bars', 0):.2f}/4", f"{d.get('communication_score_bars', 0):.2f}/4", d.get("overall_label", "")],
            ],
            colWidths=[4.2 * cm, 3.8 * cm, 4.3 * cm, 5.0 * cm],
            style=TableStyle([
                ("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#F3EFFE")),
                ("FONTNAME", (0, 0), (-1, 0), "Helvetica-Bold"),
                ("GRID", (0, 0), (-1, -1), 0.5, colors.HexColor("#EAE6DF")),
                ("ALIGN", (0, 0), (-1, -1), "CENTER"),
                ("TOPPADDING", (0, 0), (-1, -1), 6),
                ("BOTTOMPADDING", (0, 0), (-1, -1), 6),
            ]),
        ),
        Paragraph("Project Overview", h2),
        Paragraph(_p(d.get("project_overview", "")), body),
        Paragraph("Technologies Verified", h2),
        Paragraph(_p(", ".join(d.get("technologies_identified") or []) or "None verified"), body),
        Paragraph("Competency Breakdown", h2),
    ]
    for c in d.get("competency_breakdown") or []:
        story.append(Paragraph(_p(f"• {c['competency']}: {c['score_bars']:.2f}/4 (L{c['bars_level']} — {c['bars_label']}, Confidence: {c['confidence']})"), body))
        for q_txt in (c.get("evidence_quotes") or [])[:2]:
            story.append(Paragraph(_p(f'    Evidence: "{q_txt}"'), body))
    if d.get("strengths"):
        story.append(Paragraph("Key Strengths", h2))
        for s in d["strengths"]:
            story.append(Paragraph(f"• {_p(s)}", body))
    if d.get("weaknesses_and_improvements"):
        story.append(Paragraph("Improvement Areas", h2))
        for w in d["weaknesses_and_improvements"]:
            story.append(Paragraph(f"• {_p(w)}", body))
    if d.get("contradictions_noted"):
        story.append(Paragraph("Evidence Discrepancies Noted", h2))
        for cn in d["contradictions_noted"]:
            story.append(Paragraph(f"• {_p(cn)}", body))
    doc.build(story)
    return str(pdf_file)


def _serialize_dd_question(q: DeepDiveQuestion) -> Dict:
    return {
        "id": q.id,
        "submission_id": q.submission_id,
        "sequence_number": q.sequence_number,
        "area": q.area,
        "competency": q.competency,
        "question_text": q.question_text,
        "evidence_file_ref": q.evidence_file_ref,
        "adaptive_action": q.adaptive_action,
        "adaptive_rationale": q.adaptive_rationale,
        "is_followup": q.is_followup,
    }


def _serialize_dd_assessment(a: DeepDiveAssessment) -> Dict:
    return {
        "id": a.id,
        "question_id": a.question_id,
        "competency": a.competency,
        "content_score": a.content_score,
        "communication_score": a.communication_score,
        "bars_level": a.bars_level,
        "bars_label": a.bars_label,
        "evidence_quotes": a.evidence_quotes,
        "project_evidence_refs": a.project_evidence_refs,
        "strengths": a.strengths,
        "improvement_areas": a.improvement_areas,
        "contradictions": a.contradictions,
        "confidence_level": a.confidence_level,
        "adaptive_action_chosen": a.adaptive_action_chosen,
        "adaptive_rationale": a.adaptive_rationale,
    }


def _serialize_schedule(s: DeepDiveEvaluationSchedule) -> Dict:
    status_code = "PENDING_EVALUATION" if s.status == "Pending Evaluation" else s.status.upper().replace(" ", "_")
    return {
        "submission_id": s.submission_id,
        "submission_date": s.submission_date.isoformat() if s.submission_date else None,
        "review_start_date": s.review_start_date.isoformat() if s.review_start_date else None,
        "expected_result_date": s.expected_result_date.isoformat() if s.expected_result_date else None,
        "review_window_days": s.review_window_days,
        "status": s.status,
        "status_code": status_code,
        "evaluation_type": s.evaluation_type,
        "human_verified": s.human_verified,
        "triggered_by": s.triggered_by,
        "completed_at": s.completed_at.isoformat() if s.completed_at else None,
    }
