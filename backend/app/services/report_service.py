"""Comprehensive Final Report generation and ReportLab PDF export."""

from __future__ import annotations

import logging
from datetime import datetime, timezone
from pathlib import Path
from typing import Dict, List

from fastapi import HTTPException
from reportlab.lib import colors
from reportlab.lib.pagesizes import A4
from reportlab.lib.styles import ParagraphStyle, getSampleStyleSheet
from reportlab.lib.units import cm
from reportlab.platypus import (
    Paragraph,
    Preformatted,
    SimpleDocTemplate,
    Spacer,
    Table,
    TableStyle,
)
from sqlalchemy.orm import Session
from xml.sax.saxutils import escape as xml_escape

from app.config import get_settings
from app.models.assessment import QuestionAssessment
from app.models.candidate import Candidate
from app.models.interview import InterviewSession
from app.models.project_assessment import ProjectAssessmentSession
from app.models.question import InterviewQuestion
from app.models.report import FinalReport
from app.models.resume import ExtractedProfile
from app.schemas.report import AIFeedbackSummary
from app.services.assessment_engine import aggregate_interview_assessments
from app.services.gemini_service import GeminiServiceError, gemini_service
from app.services.project_assessment_service import build_assessment_report

logger = logging.getLogger(__name__)


def _safe_p(text: str) -> str:
    return xml_escape(str(text or "")).replace("\n", "<br/>")


def generate_final_report(db: Session, interview_id: str, force_refresh: bool = False) -> FinalReport:
    """Build deterministic aggregated report from stored DB records and generate ReportLab PDF."""
    session = db.query(InterviewSession).filter(InterviewSession.id == interview_id).first()
    if not session:
        raise HTTPException(status_code=404, detail="Interview session not found.")

    project_session = (
        db.query(ProjectAssessmentSession)
        .filter(ProjectAssessmentSession.interview_id == interview_id)
        .first()
    )
    existing = db.query(FinalReport).filter(FinalReport.interview_id == interview_id).first()
    if existing and not force_refresh:
        project_changed = bool(
            project_session
            and existing.report_payload.get("project_assessment")
            != build_assessment_report(project_session)
        )
        if project_changed:
            force_refresh = True
        elif not existing.pdf_path or not Path(existing.pdf_path).exists():
            existing.pdf_path = _render_pdf_report(existing)
            db.commit()
            db.refresh(existing)
            return existing
        else:
            return existing

    # Mark completed if user ended interview explicitly
    if session.status != "completed":
        session.status = "completed"
        session.completed_at = datetime.now(timezone.utc)
        db.flush()

    agg = aggregate_interview_assessments(db, interview_id)
    if agg["questions_evaluated"] == 0:
        # Check if there are only warm-up questions answered
        if agg["warmup_excluded_count"] > 0:
            raise HTTPException(
                status_code=400,
                detail="Only the warm-up question was answered. Warm-up questions are excluded from scoring—answer at least one core question to generate a report.",
            )
        raise HTTPException(
            status_code=400,
            detail="No evaluated responses found for this interview yet.",
        )

    candidate = db.query(Candidate).filter(Candidate.id == session.candidate_id).first()
    profile = (
        db.query(ExtractedProfile).filter(ExtractedProfile.id == session.profile_id).first()
        if session.profile_id
        else None
    )

    questions = (
        db.query(InterviewQuestion)
        .filter(InterviewQuestion.interview_id == interview_id)
        .order_by(InterviewQuestion.sequence_number)
        .all()
    )

    question_details: List[Dict] = []
    all_strengths: List[str] = []
    all_weaknesses: List[str] = []
    all_missing: List[str] = []
    all_misconceptions: List[str] = []
    all_tips: List[str] = []

    for q in questions:
        a: QuestionAssessment | None = q.assessment
        if not a:
            continue
        question_details.append(
            {
                "sequence_number": q.sequence_number,
                "is_warmup": q.is_warmup,
                "excluded_from_scoring": a.excluded_from_scoring,
                "competency": q.competency,
                "difficulty": q.difficulty,
                "adaptive_action": q.adaptive_action,
                "question_text": q.question_text,
                "answer_text": q.response.answer_text if q.response else "",
                "content_score": a.content_score,
                "communication_score": a.communication_score,
                "bars_level": a.bars_level,
                "bars_label": a.bars_label,
                "dimension_scores": a.dimension_scores,
                "communication_dimensions": a.communication_dimensions,
                "observed_evidence": a.observed_evidence,
                "unverified_quotes_filtered": a.unverified_quotes_filtered,
                "correct_concepts": a.correct_concepts,
                "incorrect_concepts": a.incorrect_concepts,
                "missing_concepts": a.missing_concepts,
                "misconceptions": a.misconceptions,
                "unsupported_claims": a.unsupported_claims,
                "strong_reasoning": a.strong_reasoning,
                "weak_reasoning": a.weak_reasoning,
                "evidence_of_practical_understanding": a.evidence_of_practical_understanding,
                "improvement_tip": a.improvement_tip,
                "adaptive_rationale": a.adaptive_rationale,
            }
        )
        if not a.excluded_from_scoring:
            all_strengths.extend(a.strong_reasoning or a.correct_concepts)
            all_weaknesses.extend(a.weak_reasoning or a.incorrect_concepts)
            all_missing.extend(a.missing_concepts)
            all_misconceptions.extend(a.misconceptions)
            if a.improvement_tip:
                all_tips.append(a.improvement_tip)

    # Deduplicate deterministically
    strengths_dedup = list(dict.fromkeys(all_strengths))[:8]
    weaknesses_dedup = list(dict.fromkeys(all_weaknesses))[:8]
    missing_dedup = list(dict.fromkeys(all_missing))[:10]
    misconceptions_dedup = list(dict.fromkeys(all_misconceptions))[:8]
    tips_dedup = list(dict.fromkeys(all_tips))[:8]

    # Optional Gemini narrative synthesis strictly grounded in stored records
    ai_narrative = ""
    learning_suggestions: List[str] = []
    confidence_notes = (
        f"Based on {agg['questions_evaluated']} scored question(s) "
        f"({agg['warmup_excluded_count']} warm-up excluded). "
        + ("Moderate-to-high confidence." if agg["questions_evaluated"] >= 4 else "Limited sample size; treat as directional evidence.")
    )

    try:
        synth_prompt = f"""Synthesize a concise, specific, evidence-based final interview feedback summary from the stored DB evaluation records below.

Candidate: {candidate.full_name if candidate else 'Candidate'}
Role: {session.target_role} ({session.experience_level}, {session.category} / {session.subdomain})
Overall Score (deterministic backend calculation): {agg['overall_score_10']} / 10 ({agg['overall_label']})
Content Score (BARS 0–4): {agg['content_score_bars']}
Communication Score (BARS 0–4): {agg['communication_score_bars']}
Questions Evaluated: {agg['questions_evaluated']} (Warm-up excluded: {agg['warmup_excluded_count']})

Observed Strengths: {strengths_dedup}
Observed Weaknesses: {weaknesses_dedup}
Missing Concepts: {missing_dedup}
Misconceptions: {misconceptions_dedup}
Question-Level Tips: {tips_dedup}
"""
        synth: AIFeedbackSummary = gemini_service.generate_structured(
            role="feedback_generator",
            user_prompt=synth_prompt,
            response_model=AIFeedbackSummary,
            temperature=0.2,
        )
        ai_narrative = synth.overall_assessment
        if synth.demonstrated_strengths:
            strengths_dedup = synth.demonstrated_strengths[:8]
        if synth.weak_areas:
            weaknesses_dedup = synth.weak_areas[:8]
        if synth.improvement_recommendations:
            tips_dedup = synth.improvement_recommendations[:8]
        learning_suggestions = synth.learning_suggestions[:8]
        if synth.confidence_notes:
            confidence_notes = synth.confidence_notes
    except GeminiServiceError as exc:
        logger.info("Skipping AI narrative synthesis (%s); using deterministic DB summary.", exc)
        ai_narrative = (
            f"Candidate completed {agg['questions_evaluated']} scored question(s) for "
            f"{session.target_role} ({session.experience_level}), achieving a deterministic overall score "
            f"of {agg['overall_score_10']}/10 ({agg['overall_label']}). "
            f"Domain content averaged {agg['content_score_bars']}/4 and communication clarity averaged {agg['communication_score_bars']}/4."
        )

    project_assessment = (
        build_assessment_report(project_session) if project_session else None
    )
    project_summary = ""
    if project_assessment:
        project_summary = (
            f"Unfamiliar Project Assessment: {project_assessment['challenges_attempted']} "
            f"challenge(s) attempted; code execution unavailable, so implementation "
            "correctness remains unverified."
        )

    payload = {
        "candidate": {
            "id": candidate.id if candidate else session.candidate_id,
            "full_name": candidate.full_name if candidate else "Candidate",
            "email": candidate.email if candidate else None,
        },
        "interview": {
            "id": session.id,
            "category": session.category,
            "subdomain": session.subdomain,
            "target_role": session.target_role,
            "experience_level": session.experience_level,
            "mode": session.mode,
            "language": session.language,
            "elapsed_seconds": session.elapsed_seconds,
            "completed_at": session.completed_at.isoformat() if session.completed_at else datetime.now(timezone.utc).isoformat(),
        },
        "scores": {
            "overall_score_10": agg["overall_score_10"],
            "overall_label": agg["overall_label"],
            "content_score_bars": agg["content_score_bars"],
            "communication_score_bars": agg["communication_score_bars"],
            "questions_evaluated": agg["questions_evaluated"],
            "warmup_excluded_count": agg["warmup_excluded_count"],
        },
        "competencies": agg["competencies"],
        "overall_assessment": ai_narrative,
        "demonstrated_strengths": strengths_dedup,
        "weak_areas": weaknesses_dedup,
        "missing_concepts": missing_dedup,
        "misconceptions": misconceptions_dedup,
        "improvement_recommendations": tips_dedup,
        "learning_suggestions": learning_suggestions or [f"Review core fundamentals around: {m}" for m in missing_dedup[:5]],
        "resume_claim_verification": {
            "claims_flagged": list(profile.claims_to_verify or []) if profile else [],
            "unsupported_skills": list(profile.unsupported_skills or []) if profile else [],
            "note": "Absence of a skill from a resume does not prove lack of capability.",
        },
        "confidence_and_limitations": confidence_notes,
        "project_assessment": project_assessment,
        "project_assessment_executive_summary": project_summary,
        "questions": question_details,
    }

    if existing:
        existing.overall_score_10 = agg["overall_score_10"]
        existing.overall_label = agg["overall_label"]
        existing.content_score_bars = agg["content_score_bars"]
        existing.communication_score_bars = agg["communication_score_bars"]
        existing.questions_evaluated = agg["questions_evaluated"]
        existing.warmup_excluded_count = agg["warmup_excluded_count"]
        existing.summary_narrative = ai_narrative
        existing.report_payload = payload
        existing.generated_at = datetime.now(timezone.utc)
        report = existing
    else:
        report = FinalReport(
            interview_id=session.id,
            overall_score_10=agg["overall_score_10"],
            overall_label=agg["overall_label"],
            content_score_bars=agg["content_score_bars"],
            communication_score_bars=agg["communication_score_bars"],
            questions_evaluated=agg["questions_evaluated"],
            warmup_excluded_count=agg["warmup_excluded_count"],
            summary_narrative=ai_narrative,
            report_payload=payload,
        )
        db.add(report)

    db.flush()
    report.pdf_path = _render_pdf_report(report)
    db.commit()
    db.refresh(report)
    return report


def _render_pdf_report(report: FinalReport) -> str:
    """Generate a clean, structured, downloadable PDF report using ReportLab."""
    settings = get_settings()
    pdf_file = settings.report_dir / f"vervue_report_{report.interview_id}.pdf"

    data = report.report_payload or {}
    cand = data.get("candidate", {})
    iv = data.get("interview", {})
    scores = data.get("scores", {})
    comps = data.get("competencies", [])
    questions = data.get("questions", [])

    doc = SimpleDocTemplate(
        str(pdf_file),
        pagesize=A4,
        leftMargin=1.8 * cm,
        rightMargin=1.8 * cm,
        topMargin=1.8 * cm,
        bottomMargin=1.8 * cm,
        title=f"VERVUE Interview Report — {cand.get('full_name', 'Candidate')}",
    )

    styles = getSampleStyleSheet()
    title_style = ParagraphStyle(
        "VTitle", parent=styles["Heading1"], fontSize=20, textColor=colors.HexColor("#18181B"), spaceAfter=4
    )
    sub_style = ParagraphStyle(
        "VSub", parent=styles["Normal"], fontSize=10, textColor=colors.HexColor("#52525B"), spaceAfter=12
    )
    h2_style = ParagraphStyle(
        "VH2", parent=styles["Heading2"], fontSize=13, textColor=colors.HexColor("#5B21B6"), spaceBefore=12, spaceAfter=6
    )
    body_style = ParagraphStyle(
        "VBody", parent=styles["Normal"], fontSize=9.2, leading=13, textColor=colors.HexColor("#18181B"), spaceAfter=4
    )
    small_style = ParagraphStyle(
        "VSmall", parent=styles["Normal"], fontSize=8.3, leading=11.5, textColor=colors.HexColor("#52525B"), spaceAfter=3
    )

    story = []
    story.append(Paragraph("VERVUE — Evidence-Based Interview Report", title_style))
    story.append(
        Paragraph(
            _safe_p(
                f"Candidate: {cand.get('full_name', 'Candidate')} | "
                f"Role: {iv.get('target_role', '')} ({iv.get('experience_level', '')}) | "
                f"Track: {iv.get('category', '')} / {iv.get('subdomain', '')} | "
                f"Date: {str(iv.get('completed_at', ''))[:10]}"
            ),
            sub_style,
        )
    )

    # KPI Summary Table
    kpi_table = Table(
        [
            ["Overall Score", "Content (BARS)", "Communication (BARS)", "Evaluated Questions"],
            [
                f"{scores.get('overall_score_10', 0):.1f} / 10\n{scores.get('overall_label', '')}",
                f"{scores.get('content_score_bars', 0):.2f} / 4.0",
                f"{scores.get('communication_score_bars', 0):.2f} / 4.0",
                f"{scores.get('questions_evaluated', 0)} scored\n({scores.get('warmup_excluded_count', 0)} warm-up excluded)",
            ],
        ],
        colWidths=[4.5 * cm, 4.1 * cm, 4.5 * cm, 4.2 * cm],
    )
    kpi_table.setStyle(
        TableStyle(
            [
                ("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#F3EFFE")),
                ("TEXTCOLOR", (0, 0), (-1, 0), colors.HexColor("#5B21B6")),
                ("FONTNAME", (0, 0), (-1, 0), "Helvetica-Bold"),
                ("FONTSIZE", (0, 0), (-1, 0), 8.5),
                ("FONTSIZE", (0, 1), (-1, 1), 10),
                ("FONTNAME", (0, 1), (-1, 1), "Helvetica-Bold"),
                ("ALIGN", (0, 0), (-1, -1), "CENTER"),
                ("VALIGN", (0, 0), (-1, -1), "MIDDLE"),
                ("GRID", (0, 0), (-1, -1), 0.5, colors.HexColor("#EAE6DF")),
                ("TOPPADDING", (0, 0), (-1, -1), 7),
                ("BOTTOMPADDING", (0, 0), (-1, -1), 7),
            ]
        )
    )
    story.append(kpi_table)
    story.append(Spacer(1, 8))

    # Executive Summary
    story.append(Paragraph("Overall Assessment", h2_style))
    story.append(Paragraph(_safe_p(data.get("overall_assessment", "")), body_style))

    # Competency Table
    if comps:
        story.append(Paragraph("Competency-Wise BARS Breakdown", h2_style))
        rows = [["Competency", "Qs", "Content", "Comm.", "BARS Level", "Confidence"]]
        for c in comps:
            rows.append(
                [
                    Paragraph(_safe_p(c.get("competency", "")), small_style),
                    str(c.get("questions_evaluated", 0)),
                    f"{c.get('average_content_score', 0):.2f}/4",
                    f"{c.get('average_communication_score', 0):.2f}/4",
                    f"L{c.get('bars_level', 1)} — {c.get('bars_label', '')}",
                    c.get("confidence", "Low"),
                ]
            )
        ct = Table(rows, colWidths=[6.0 * cm, 1.0 * cm, 2.0 * cm, 2.0 * cm, 4.3 * cm, 2.0 * cm])
        ct.setStyle(
            TableStyle(
                [
                    ("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#ECFDF5")),
                    ("TEXTCOLOR", (0, 0), (-1, 0), colors.HexColor("#065F46")),
                    ("FONTNAME", (0, 0), (-1, 0), "Helvetica-Bold"),
                    ("FONTSIZE", (0, 0), (-1, -1), 8),
                    ("GRID", (0, 0), (-1, -1), 0.4, colors.HexColor("#EAE6DF")),
                    ("VALIGN", (0, 0), (-1, -1), "MIDDLE"),
                    ("TOPPADDING", (0, 0), (-1, -1), 4),
                    ("BOTTOMPADDING", (0, 0), (-1, -1), 4),
                ]
            )
        )
        story.append(ct)

    # Strengths / Weaknesses / Recommendations
    for heading, key in [
        ("Demonstrated Strengths", "demonstrated_strengths"),
        ("Weak Areas & Gaps", "weak_areas"),
        ("Missing Concepts to Revise", "missing_concepts"),
        ("Improvement Recommendations", "improvement_recommendations"),
    ]:
        items = data.get(key) or []
        if items:
            story.append(Paragraph(heading, h2_style))
            for item in items:
                story.append(Paragraph(f"• {_safe_p(item)}", body_style))

    project_assessment = data.get("project_assessment")
    if project_assessment:
        story.append(Paragraph("Unfamiliar Project Readiness", h2_style))
        story.append(Paragraph(_safe_p(project_assessment.get("overall_readiness_note", "")), body_style))
        story.append(
            Paragraph(
                _safe_p(
                    f"Project: {project_assessment.get('project', 'QuickCart')} | "
                    f"Challenges attempted: {project_assessment.get('challenges_attempted', 0)} | "
                    f"Completed: {project_assessment.get('challenges_completed', 0)} | "
                    f"Partially completed: {project_assessment.get('partially_completed', 0)} | "
                    f"Code challenges unverified: {project_assessment.get('code_challenges_unverified', 0)} | "
                    "Failed tests: Not available (code was not executed)"
                ),
                body_style,
            )
        )
        for competency, score in (project_assessment.get("competencies") or {}).items():
            score_text = f"{score:.2f}/4" if isinstance(score, (int, float)) else "Not verified"
            story.append(Paragraph(f"• {_safe_p(competency.replace('_', ' ').title())}: {score_text}", body_style))
        for observation in project_assessment.get("key_observations") or []:
            story.append(Paragraph(f"• Evidence: {_safe_p(observation)}", small_style))
        for gap in project_assessment.get("development_areas") or []:
            story.append(Paragraph(f"• Development area: {_safe_p(gap)}", small_style))
        code_style = ParagraphStyle(
            "ProjectCode",
            parent=small_style,
            fontName="Courier",
            fontSize=7.2,
            leading=9,
            backColor=colors.HexColor("#F4F2F9"),
            borderPadding=5,
        )
        for response in project_assessment.get("responses") or []:
            story.append(
                Paragraph(
                    _safe_p(
                        f"{response.get('category', '')} | "
                        f"Reasoning: {response.get('reasoning_score', 0):.2f}/4 | "
                        f"Communication: {response.get('communication_score', 0):.2f}/4"
                    ),
                    ParagraphStyle("ProjectEvidence", parent=body_style, fontName="Helvetica-Bold"),
                )
            )
            story.append(
                Paragraph(
                    f"<b>Candidate explanation:</b> {_safe_p(response.get('explanation', ''))}",
                    small_style,
                )
            )
            if response.get("submitted_code"):
                code = str(response["submitted_code"])[:2000]
                if len(str(response["submitted_code"])) > 2000:
                    code += "\n# truncated in PDF; full submission remains in the detailed report payload"
                story.append(Paragraph("<b>Submitted code (not executed):</b>", small_style))
                story.append(Preformatted(xml_escape(code), code_style, maxLineLength=100))

    # Question-Level Assessment & Verified Evidence
    story.append(Paragraph("Question-Level ORCE Evidence Breakdown", h2_style))
    for q in questions:
        tag = " (Warm-Up — Excluded from Score)" if q.get("excluded_from_scoring") else ""
        story.append(
            Paragraph(
                _safe_p(
                    f"Q{q.get('sequence_number')}: {q.get('competency')}{tag} | "
                    f"Action: {q.get('adaptive_action')} | "
                    f"Content: {q.get('content_score', 0):.2f}/4 | Comm: {q.get('communication_score', 0):.2f}/4"
                ),
                ParagraphStyle("QH", parent=body_style, fontName="Helvetica-Bold", spaceBefore=6),
            )
        )
        story.append(Paragraph(f"<b>Question:</b> {_safe_p(q.get('question_text', ''))}", small_style))
        ev_list = q.get("observed_evidence") or []
        ev_text = "; ".join(f'"{e}"' for e in ev_list) if ev_list else "Insufficient verbatim evidence recorded."
        story.append(Paragraph(f"<b>Verified Transcript Evidence:</b> {_safe_p(ev_text)}", small_style))
        if q.get("improvement_tip"):
            story.append(Paragraph(f"<b>Tip:</b> {_safe_p(q.get('improvement_tip'))}", small_style))

    story.append(Spacer(1, 10))
    story.append(
        Paragraph(
            _safe_p(f"Confidence & Limitations: {data.get('confidence_and_limitations', '')}"),
            small_style,
        )
    )
    story.append(
        Paragraph(
            "Privacy Note: Optional local webcam framing checks run strictly in-browser and never affect interview scores.",
            small_style,
        )
    )

    doc.build(story)
    return str(pdf_file)
