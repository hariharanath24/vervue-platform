"""Unified Evidence-Based Candidate Intelligence Engine.

Combines evidence from ALL assessment modes:
1. Live Adaptive Interviews (InterviewSession / QuestionAssessment)
2. Existing Project Adaptability & Engineering Challenge (ProjectAssessmentSession)
3. Candidate Project Deep-Dive (ProjectSubmission / DeepDiveAssessment / DeepDiveReport)

Internal math uses probabilistic log-odds evidence updating (kept strictly internal).
STRICT TERMINOLOGY RULE:
User-facing API responses, report payloads, PDFs, and UI copy must NEVER contain
the restricted statistical words forbidden by the specification.
"""

from __future__ import annotations

import math
from datetime import datetime, timezone
from typing import Dict, List, Optional, Tuple

from fastapi import HTTPException
from reportlab.lib import colors
from reportlab.lib.pagesizes import A4
from reportlab.lib.styles import ParagraphStyle, getSampleStyleSheet
from reportlab.lib.units import cm
from reportlab.platypus import Paragraph, SimpleDocTemplate, Spacer, Table, TableStyle
from sqlalchemy.orm import Session
from xml.sax.saxutils import escape as xml_escape

from app.config import get_settings
from app.models.assessment import QuestionAssessment
from app.models.candidate import Candidate
from app.models.deep_dive import DeepDiveAssessment, ProjectSubmission
from app.models.intelligence import CandidateIntelligenceReport
from app.models.interview import InterviewSession
from app.models.project_assessment import ProjectAssessmentSession
from app.schemas.intelligence import RoleCompetencyBenchmarkInput

# Internal math constants (provisional calibration assumptions when historical data is unavailable)
_BASE_LOG_ODDS = 0.0  # Neutral 50% starting point before evidence (internal only)
_MIN_LOG_ODDS = -3.4   # ~3% floor
_MAX_LOG_ODDS = 3.4    # ~97% ceiling
_MANDATORY_PASS_PCT = 55.0


def _sigmoid(x: float) -> float:
    return 1.0 / (1.0 + math.exp(-x))


def _update_internal_estimate(evidence_points: List[Dict]) -> Tuple[Optional[float], List[Dict]]:
    """Deterministic internal log-odds evidence updater.

    Accounts for:
    - Evidence strength (score mapped around neutral threshold 2.5/4.0)
    - Source reliability weight
    - Contradiction dampening
    - Correlation deduplication (repeat signals from the same mode get diminishing weight)
    """
    if not evidence_points:
        return None, []

    log_odds = _BASE_LOG_ODDS
    seen_mode_counts: Dict[str, int] = {}
    trace: List[Dict] = []

    for pt in evidence_points:
        mode = pt["mode"]
        seen_mode_counts[mode] = seen_mode_counts.get(mode, 0) + 1
        # Diminishing weight for correlated repeated observations from the same assessment mode
        corr_factor = 1.0 / math.sqrt(seen_mode_counts[mode])

        score_0_4 = max(0.0, min(4.0, float(pt["score_0_4"])))
        reliability = max(0.2, min(1.0, float(pt.get("reliability", 0.8))))
        contradiction_penalty = 0.85 if pt.get("contradiction") else 1.0

        # Centered around 2.35/4 (company proficiency bar)
        delta = (score_0_4 - 2.35) * 0.95 * reliability * corr_factor * contradiction_penalty
        log_odds = max(_MIN_LOG_ODDS, min(_MAX_LOG_ODDS, log_odds + delta))
        trace.append({
            "mode": mode,
            "score_0_4": round(score_0_4, 2),
            "corr_factor": round(corr_factor, 3),
            "delta": round(delta, 3),
            "running_pct": round(_sigmoid(log_odds) * 100.0, 1),
        })

    prob_pct = round(_sigmoid(log_odds) * 100.0, 1)
    return prob_pct, trace


def _default_benchmarks(target_role: str, job_description: str = "") -> List[Dict]:
    """Role-specific competency benchmarks with weights deterministically totaling 100%."""
    jd = (job_description or "").lower()
    role = (target_role or "").lower()

    if "manager" in role or "lead" in role:
        raw = [
            ("Leadership & Team Delivery", "Advanced", 25.0, True),
            ("Technical & Architecture Judgment", "Intermediate", 20.0, True),
            ("Decision-Making & Strategy", "Advanced", 20.0, False),
            ("Project Ownership & Execution", "Advanced", 20.0, True),
            ("Communication & Stakeholder Alignment", "Advanced", 15.0, False),
        ]
    elif "ai" in role or "ml" in role or "rag" in jd or "machine learning" in jd:
        raw = [
            ("Core AI/ML & Technical Knowledge", "Intermediate", 25.0, True),
            ("Architecture & System Design", "Intermediate", 20.0, True),
            ("Project Ownership & Implementation", "Intermediate", 20.0, True),
            ("Debugging & Adaptability", "Intermediate", 20.0, False),
            ("Communication & Reasoning", "Intermediate", 15.0, False),
        ]
    else:
        raw = [
            ("Technical Knowledge & Foundations", "Intermediate", 25.0, True),
            ("Architecture & Code Comprehension", "Intermediate", 20.0, True),
            ("Problem-Solving & Engineering Execution", "Intermediate", 20.0, True),
            ("Project Ownership & Implementation", "Intermediate", 20.0, False),
            ("Communication & Clarity", "Intermediate", 15.0, False),
        ]

    return [
        {"skill_name": s, "required_proficiency": r, "weight_pct": w, "mandatory": m}
        for s, r, w, m in raw
    ]


def _normalize_benchmarks(custom: Optional[List[RoleCompetencyBenchmarkInput]], target_role: str, jd: str) -> List[Dict]:
    if not custom:
        return _default_benchmarks(target_role, jd)
    total_w = sum(b.weight_pct for b in custom)
    if total_w <= 0:
        raise HTTPException(status_code=400, detail="Competency weights must sum to a positive value.")
    normalized = []
    running = 0.0
    for i, b in enumerate(custom):
        if i == len(custom) - 1:
            w = round(100.0 - running, 2)
        else:
            w = round((b.weight_pct / total_w) * 100.0, 2)
            running += w
        normalized.append({
            "skill_name": b.skill_name.strip(),
            "required_proficiency": b.required_proficiency,
            "weight_pct": w,
            "mandatory": b.mandatory,
        })
    return normalized


def _map_to_skill(skill_name: str, source_text: str) -> bool:
    """Keyword-grounded mapping from assessment competency text to benchmark skill."""
    s_low = skill_name.lower()
    t_low = (source_text or "").lower()
    clusters = {
        "technical": ["technical", "ml", "ai", "dsa", "algorithm", "software", "dbms", "api", "foundations", "knowledge", "stack", "security", "research", "subject"],
        "architecture": ["architecture", "system", "design", "scalab", "comprehension", "code", "module"],
        "ownership": ["ownership", "project", "contribution", "implementation", "practical", "execution", "delivery"],
        "debug": ["debug", "adapt", "problem", "solving", "edge", "testing", "error", "modify", "improve"],
        "communication": ["communication", "clarity", "stakeholder", "reasoning", "leadership", "conflict", "decision", "strategy", "teamwork"],
    }
    for _k, words in clusters.items():
        if any(w in s_low for w in words) and any(w in t_low for w in words):
            return True
    # Fallback direct token overlap
    s_tokens = {w for w in s_low.replace("/", " ").replace("&", " ").split() if len(w) > 3}
    return any(tok in t_low for tok in s_tokens)


def _proficiency_label(pct: Optional[float]) -> str:
    if pct is None:
        return "Insufficient Evidence"
    if pct >= 80.0:
        return "Advanced"
    if pct >= 62.0:
        return "Proficient"
    if pct >= 42.0:
        return "Developing"
    return "Below Target"


def _as_utc_datetime(value) -> Optional[datetime]:
    if isinstance(value, str):
        try:
            value = datetime.fromisoformat(value)
        except ValueError:
            return None
    if not isinstance(value, datetime):
        return None
    return value.replace(tzinfo=timezone.utc) if value.tzinfo is None else value.astimezone(timezone.utc)


def build_candidate_intelligence_report(
    db: Session,
    *,
    candidate_id: str,
    target_role: str,
    job_description: str = "",
    benchmarks_input: Optional[List[RoleCompetencyBenchmarkInput]] = None,
    eligibility_threshold_pct: float = 68.0,
) -> CandidateIntelligenceReport:
    """Aggregate real evidence across all three assessment modes into one decision-oriented report."""
    candidate = db.query(Candidate).filter(Candidate.id == candidate_id).first()
    if not candidate:
        raise HTTPException(status_code=404, detail="Candidate not found.")

    benchmarks = _normalize_benchmarks(benchmarks_input, target_role, job_description)

    # Collect evidence from ALL 3 assessment modes
    evidence_pool: List[Dict] = []
    assessment_dates: List[datetime] = []
    mode_summaries = {
        "Candidate Project Deep-Dive": {"completed": False, "evidence_count": 0, "summary": "No evaluated evidence available.", "scores": [], "evidence": []},
        "Existing Project Adaptability": {"completed": False, "evidence_count": 0, "summary": "No upload-based adaptability evidence recorded.", "scores": [], "evidence": [], "source_note": ""},
        "Live Adaptive Interviews & Engineering Challenge": {"completed": False, "evidence_count": 0, "summary": "No evaluated evidence available.", "scores": [], "evidence": []},
    }

    # Mode 1: Candidate Project Deep-Dive
    dd_subs = db.query(ProjectSubmission).filter(ProjectSubmission.candidate_id == candidate_id).all()
    for sub in dd_subs:
        dd_items = db.query(DeepDiveAssessment).filter(DeepDiveAssessment.submission_id == sub.id).all()
        if dd_items:
            mode_summaries["Candidate Project Deep-Dive"]["completed"] = True
        for a in dd_items:
            mode_summaries["Candidate Project Deep-Dive"]["evidence_count"] += 1
            mode_summaries["Candidate Project Deep-Dive"]["scores"].append(a.content_score)
            if assessment_date := _as_utc_datetime(a.created_at):
                assessment_dates.append(assessment_date)
            dd_evidence = (
                a.evidence_quotes[0] if a.evidence_quotes
                else f"Repository evidence: {a.project_evidence_refs[0]}" if a.project_evidence_refs
                else f"{a.competency} evaluated in uploaded project '{sub.project_title}'."
            )
            mode_summaries["Candidate Project Deep-Dive"]["evidence"].append(f"{sub.project_title}: {dd_evidence}")
            evidence_pool.append({
                "mode": "Candidate Project Deep-Dive",
                "competency": a.competency,
                "score_0_4": a.content_score,
                "reliability": 0.90,
                "contradiction": bool(a.contradictions),
                "evidence_text": dd_evidence,
                "strengths": a.strengths or [],
                "gaps": a.improvement_areas or [],
            })

    # Mode 2 & 3: Live Adaptive Interviews + Existing Project Adaptability
    interviews = db.query(InterviewSession).filter(InterviewSession.candidate_id == candidate_id).all()
    for iv in interviews:
        q_items = (
            db.query(QuestionAssessment)
            .filter(
                QuestionAssessment.interview_id == iv.id,
                QuestionAssessment.excluded_from_scoring.is_(False),
            )
            .all()
        )
        if q_items:
            mode_summaries["Live Adaptive Interviews & Engineering Challenge"]["completed"] = True
        for qa in q_items:
            mode_summaries["Live Adaptive Interviews & Engineering Challenge"]["evidence_count"] += 1
            mode_summaries["Live Adaptive Interviews & Engineering Challenge"]["scores"].append(qa.content_score)
            if assessment_date := _as_utc_datetime(qa.created_at):
                assessment_dates.append(assessment_date)
            live_evidence = (
                qa.observed_evidence[0] if qa.observed_evidence
                else qa.evidence_of_practical_understanding
                or (qa.correct_concepts[0] if qa.correct_concepts else "")
            )
            if live_evidence:
                mode_summaries["Live Adaptive Interviews & Engineering Challenge"]["evidence"].append(live_evidence)
            evidence_pool.append({
                "mode": "Live Adaptive Interviews & Engineering Challenge",
                "competency": qa.competency,
                "score_0_4": qa.content_score,
                "reliability": 0.82,
                "contradiction": bool(qa.misconceptions),
                "evidence_text": live_evidence or f"Assessed in {iv.category} round ({qa.competency}).",
                "strengths": qa.strong_reasoning or qa.correct_concepts or [],
                "gaps": qa.missing_concepts or qa.weak_reasoning or [],
            })
            # Separate communication evidence
            evidence_pool.append({
                "mode": "Live Adaptive Interviews & Engineering Challenge",
                "competency": "Communication & Clarity",
                "score_0_4": qa.communication_score,
                "reliability": 0.78,
                "contradiction": False,
                "evidence_text": "",
                "strengths": [],
                "gaps": [],
            })

        # Existing Project Adaptability sessions linked to this interview
        pa_sessions = db.query(ProjectAssessmentSession).filter(ProjectAssessmentSession.interview_id == iv.id).all()
        for pa in pa_sessions:
            state = pa.assessment_state or {}
            turns = state.get("responses") or state.get("turns") or state.get("evaluations") or []
            if turns or pa.status == "completed":
                mode_summaries["Existing Project Adaptability"]["completed"] = True
            for t in turns:
                sc = next(
                    (t.get(key) for key in ("reasoning_score", "score", "content_score") if t.get(key) is not None),
                    None,
                )
                if sc is None:
                    continue
                val = float(sc)
                # Normalize 0-10 scale to 0-4 if needed
                if val > 4.0:
                    val = round((val / 10.0) * 4.0, 2)
                mode_summaries["Existing Project Adaptability"]["evidence_count"] += 1
                mode_summaries["Existing Project Adaptability"]["scores"].append(val)
                mode_summaries["Existing Project Adaptability"]["source_note"] = (
                    f"source: {pa.project_slug} codebase (not candidate upload)"
                )
                if assessment_date := _as_utc_datetime(t.get("submitted_at")):
                    assessment_dates.append(assessment_date)
                elif assessment_date := _as_utc_datetime(pa.completed_at):
                    assessment_dates.append(assessment_date)
                pa_observations = t.get("observed_evidence") or []
                pa_evidence = (
                    pa_observations[0] if isinstance(pa_observations, list) and pa_observations
                    else (t.get("demonstrated_competencies") or [None])[0]
                    or t.get("summary") or t.get("feedback") or t.get("rationale")
                    or "Completed an unfamiliar codebase adaptability task."
                )
                mode_summaries["Existing Project Adaptability"]["evidence"].append(f"{pa.project_slug}: {pa_evidence}")
                evidence_pool.append({
                    "mode": "Existing Project Adaptability",
                    "competency": t.get("competency") or "Architecture & Code Comprehension Debugging Adaptability",
                    "score_0_4": val,
                    "reliability": 0.92,
                    "contradiction": False,
                    "evidence_text": str(pa_evidence)[:160],
                    "strengths": [],
                    "gaps": [],
                })

    # Summarize modes
    for m_name, m_data in mode_summaries.items():
        evidence = list(dict.fromkeys(str(item).strip() for item in m_data["evidence"] if str(item).strip()))
        if m_data["evidence_count"]:
            lead = f"{m_data['evidence_count']} assessed response(s)"
            if m_data.get("source_note"):
                lead += f"; {m_data['source_note']}"
            if evidence:
                observation = " ".join(evidence[0].split())
                max_observation = 72 if m_data.get("source_note") else 112
                if len(observation) > max_observation:
                    observation = observation[: max_observation - 3].rsplit(" ", 1)[0] + "..."
                m_data["summary"] = f"{lead}; evidence: {observation}"
            else:
                m_data["summary"] = f"{lead}; no concise evidence note recorded."
        del m_data["scores"]
        del m_data["evidence"]

    # Map evidence to role-specific competencies & compute proficiency probabilities
    skill_results: List[Dict] = []
    internal_trace_map: Dict[str, List[Dict]] = {}
    weighted_sum = 0.0
    covered_weight = 0.0
    mandatory_failures: List[str] = []
    critical_gaps: List[str] = []
    missing_skills: List[str] = []
    all_strengths: List[str] = []
    contradiction_count = 0

    for bm in benchmarks:
        s_name = bm["skill_name"]
        weight = bm["weight_pct"]
        matched = [ev for ev in evidence_pool if _map_to_skill(s_name, ev["competency"])]
        if any(e.get("contradiction") for e in matched):
            contradiction_count += 1

        prob_pct, trace = _update_internal_estimate(matched)
        internal_trace_map[s_name] = trace

        if prob_pct is None:
            missing_skills.append(s_name)
            ev_summary = "Insufficient evidence across completed assessments."
            demonstrated = "Insufficient Evidence"
        else:
            covered_weight += weight
            weighted_sum += (weight / 100.0) * prob_pct
            demonstrated = _proficiency_label(prob_pct)
            ev_summary = "; ".join(dict.fromkeys(e["evidence_text"] for e in matched if e["evidence_text"]))[:220]
            if bm["mandatory"] and prob_pct < _MANDATORY_PASS_PCT:
                mandatory_failures.append(f"{s_name} ({prob_pct:.1f}%)")
            elif prob_pct < 50.0:
                critical_gaps.append(f"{s_name} ({prob_pct:.1f}%)")
            for e in matched:
                all_strengths.extend(e.get("strengths") or [])

        skill_results.append({
            "skill_name": s_name,
            "required_proficiency": bm["required_proficiency"],
            "weight_pct": weight,
            "mandatory": bm["mandatory"],
            "demonstrated_proficiency": demonstrated,
            "proficiency_probability_pct": prob_pct,  # None when insufficient evidence
            "display_probability": f"{prob_pct:.1f}%" if prob_pct is not None else "Insufficient Evidence",
            "evidence_count": len(matched),
            "supporting_evidence": ev_summary,
        })

    # Overall Role Fit % = transparent sum(weight * probability). Missing evidence contributes 0 (never inflated).
    overall_role_fit_pct = round(weighted_sum, 1)
    assessment_date = max(assessment_dates).date().isoformat() if assessment_dates else None
    is_provisional = covered_weight < 75.0 or contradiction_count > 0 or len(missing_skills) > 0
    mandatory_failed = len(mandatory_failures) > 0

    # Eligibility Decision (never confuses insufficient evidence with lack of ability)
    if mandatory_failed:
        decision = "Does Not Meet Expectations"
        explanation = f"Mandatory competency threshold not met: {', '.join(mandatory_failures)}."
    elif covered_weight < 50.0:
        decision = "Further Evaluation Required"
        explanation = f"Insufficient evidence coverage ({covered_weight:.0f}% of role weight assessed). Complete remaining assessment modes before making a final hiring decision."
    elif overall_role_fit_pct >= eligibility_threshold_pct and not is_provisional:
        decision = "Meets Expectations"
        explanation = f"Overall Role Fit ({overall_role_fit_pct:.1f}%) meets the {eligibility_threshold_pct:.0f}% benchmark with no mandatory competency failures."
    elif overall_role_fit_pct >= eligibility_threshold_pct and is_provisional:
        decision = "Further Evaluation Required"
        explanation = f"Provisional Role Fit ({overall_role_fit_pct:.1f}%) is promising, but key areas lack complete or consistent evidence ({', '.join(missing_skills) or 'contradictions flagged'})."
    elif overall_role_fit_pct >= 50.0:
        decision = "Further Evaluation Required"
        explanation = f"Overall Role Fit ({overall_role_fit_pct:.1f}%) is below the {eligibility_threshold_pct:.0f}% target; targeted follow-up recommended."
    else:
        decision = "Does Not Meet Expectations"
        explanation = f"Overall Role Fit ({overall_role_fit_pct:.1f}%) falls substantially below role expectations across assessed competencies."

    # Unique differentiating factor (ONLY when supported by strong evidence >= 80%)
    top_strong = [s for s in skill_results if s["proficiency_probability_pct"] is not None and s["proficiency_probability_pct"] >= 80.0]
    if top_strong:
        best = max(top_strong, key=lambda x: x["proficiency_probability_pct"])
        differentiator = f"Demonstrates standout verified strength in {best['skill_name']} ({best['display_probability']})."
    else:
        differentiator = "No standout differentiating factor established from current evidence."

    strengths_dedup = list(dict.fromkeys(all_strengths))[:6]
    if not strengths_dedup:
        strengths_dedup = [f"{s['skill_name']} ({s['display_probability']})" for s in skill_results if (s["proficiency_probability_pct"] or 0) >= 65.0][:4]

    recruiter_payload = {
        "candidate": {"id": candidate.id, "full_name": candidate.full_name, "email": candidate.email},
        "job_role": target_role,
        "assessment_date": assessment_date,
        "overall_role_fit_pct": overall_role_fit_pct,
        "is_provisional": is_provisional,
        "evidence_coverage_pct": round(covered_weight, 1),
        "eligibility_decision": decision,
        "decision_explanation": explanation,
        "mandatory_failure_flagged": mandatory_failed,
        "mandatory_failures": mandatory_failures,
        "skill_assessments": skill_results,
        "key_strengths": strengths_dedup,
        "critical_skill_gaps": critical_gaps,
        "missing_evidence": missing_skills,
        "assessment_mode_findings": mode_summaries,
        "differentiating_factor": differentiator,
        "final_recommendation": (
            "Advance to next recruitment stage." if decision == "Meets Expectations"
            else "Schedule targeted follow-up to resolve missing or conflicting evidence." if decision == "Further Evaluation Required"
            else "Do not advance for this role based on verified competency gaps."
        ),
        "calibration_note": "Estimates use provisional role calibration assumptions until historical hiring benchmark data is supplied.",
        "generated_at": datetime.now(timezone.utc).isoformat(),
    }

    report = CandidateIntelligenceReport(
        candidate_id=candidate.id,
        target_role=target_role,
        job_description=job_description,
        overall_role_fit_pct=overall_role_fit_pct,
        eligibility_decision=decision,
        decision_explanation=explanation,
        is_provisional=is_provisional,
        mandatory_failure_flagged=mandatory_failed,
        benchmark_config=benchmarks,
        skill_assessments=skill_results,
        report_payload=recruiter_payload,
        internal_calc_trace=internal_trace_map,
    )
    db.add(report)
    db.flush()
    report.pdf_path = _render_recruiter_pdf(report, db=db)
    db.commit()
    db.refresh(report)
    return report


def _render_recruiter_pdf(report: CandidateIntelligenceReport, db: Optional[Session] = None) -> str:
    """Render a strictly ONE-PAGE A4 executive recruiter PDF report using ReportLab."""
    settings = get_settings()
    pdf_file = settings.report_dir / f"vervue_recruiter_fit_{report.id}.pdf"
    d = report.report_payload or {}
    cand = d.get("candidate", {})

    # Optional real peer percentile (ONLY if comparable candidates exist for the same role)
    percentile_info: Optional[Tuple[int, int]] = None
    if db is not None:
        peers = (
            db.query(CandidateIntelligenceReport)
            .filter(CandidateIntelligenceReport.target_role == report.target_role)
            .order_by(CandidateIntelligenceReport.generated_at.asc())
            .all()
        )
        # Keep latest report per distinct candidate
        latest_by_cand: Dict[str, float] = {}
        for p_rep in peers:
            latest_by_cand[p_rep.candidate_id] = float(p_rep.overall_role_fit_pct)
        pool_size = len(latest_by_cand)
        if pool_size >= 2 and report.candidate_id in latest_by_cand:
            my_score = float(report.overall_role_fit_pct)
            below_or_eq = sum(1 for sc in latest_by_cand.values() if sc <= my_score)
            pct_rank = int(round((below_or_eq / pool_size) * 100))
            percentile_info = (pct_rank, pool_size)

    # Compact A4 margins for crisp one-page fit
    doc = SimpleDocTemplate(
        str(pdf_file),
        pagesize=A4,
        leftMargin=1.35 * cm,
        rightMargin=1.35 * cm,
        topMargin=1.1 * cm,
        bottomMargin=1.0 * cm,
        title=f"VERVUE Candidate Intelligence Report — {cand.get('full_name', 'Candidate')}",
    )
    page_w = A4[0] - 2.7 * cm  # ~18.3 cm usable width

    styles = getSampleStyleSheet()
    s_brand = ParagraphStyle("SB", parent=styles["Normal"], fontSize=14, fontName="Helvetica-Bold", textColor=colors.HexColor("#18181B"), leading=16)
    s_brand_sub = ParagraphStyle("SBS", parent=styles["Normal"], fontSize=7.5, textColor=colors.HexColor("#5B21B6"), leading=9)
    s_meta = ParagraphStyle("SM", parent=styles["Normal"], fontSize=8.5, textColor=colors.HexColor("#52525B"), alignment=2, leading=11)
    s_hero_lbl = ParagraphStyle("SHL", parent=styles["Normal"], fontSize=8, fontName="Helvetica-Bold", textColor=colors.HexColor("#5B21B6"), alignment=1, spaceAfter=2)
    s_hero_val = ParagraphStyle("SHV", parent=styles["Normal"], fontSize=28, fontName="Helvetica-Bold", textColor=colors.HexColor("#18181B"), alignment=1, leading=32)
    s_elig = ParagraphStyle("SE", parent=styles["Normal"], fontSize=10, fontName="Helvetica-Bold", textColor=colors.HexColor("#065F46"), alignment=1, leading=13)
    s_elig_sub = ParagraphStyle("SES", parent=styles["Normal"], fontSize=8, textColor=colors.HexColor("#52525B"), alignment=1, leading=10.5)
    s_sec = ParagraphStyle("SSEC", parent=styles["Normal"], fontSize=9, fontName="Helvetica-Bold", textColor=colors.HexColor("#5B21B6"), spaceBefore=7, spaceAfter=3)
    s_cell = ParagraphStyle("SC", parent=styles["Normal"], fontSize=7.8, textColor=colors.HexColor("#18181B"), leading=10)
    s_cell_b = ParagraphStyle("SCB", parent=s_cell, fontName="Helvetica-Bold")
    s_cell_m = ParagraphStyle("SCM", parent=s_cell, textColor=colors.HexColor("#52525B"), fontSize=7.4)
    s_rec_h = ParagraphStyle("SRH", parent=styles["Normal"], fontSize=9.5, fontName="Helvetica-Bold", textColor=colors.white, leading=12)
    s_rec_b = ParagraphStyle("SRB", parent=styles["Normal"], fontSize=8, textColor=colors.HexColor("#E4E4E7"), leading=10.5)

    def _p(txt: str, limit: int = 240) -> str:
        s = str(txt or "").strip()
        if len(s) > limit:
            s = s[: limit - 1].rstrip() + "…"
        return xml_escape(s)

    def _lvl_code(label: str) -> str:
        return {
            "Foundational": "L1",
            "Developing": "L2",
            "Below Target": "L1",
            "Intermediate": "L2-L3",
            "Proficient": "L3",
            "Advanced": "L4",
            "Expert": "L4",
            "Insufficient Evidence": "Insufficient Evidence",
        }.get(label, label[:10])

    def _ordinal(value: int) -> str:
        if 10 <= value % 100 <= 20:
            suffix = "th"
        else:
            suffix = {1: "st", 2: "nd", 3: "rd"}.get(value % 10, "th")
        return f"{value}{suffix}"

    # 1. HEADER
    header_tbl = Table(
        [[
            [Paragraph("VERVUE", s_brand), Paragraph("UNIFIED CANDIDATE INTELLIGENCE", s_brand_sub)],
            Paragraph(
                f"<b>{_p(cand.get('full_name', 'Candidate'), 48)}</b><br/>"
                f"Applied Role: {_p(d.get('job_role', ''), 50)}<br/>"
                f"Date: {_p(d.get('assessment_date') or 'Not recorded', 20)}",
                s_meta,
            ),
        ]],
        colWidths=[page_w * 0.45, page_w * 0.55],
    )
    header_tbl.setStyle(TableStyle([
        ("VALIGN", (0, 0), (-1, -1), "MIDDLE"),
        ("LINEBELOW", (0, 0), (-1, 0), 1.2, colors.HexColor("#EAE6DF")),
        ("BOTTOMPADDING", (0, 0), (-1, 0), 6),
        ("LEFTPADDING", (0, 0), (-1, -1), 0),
        ("RIGHTPADDING", (0, 0), (-1, -1), 0),
    ]))

    # 2. CENTRAL METRIC — OVERALL ROLE FIT
    fit_pct = float(d.get("overall_role_fit_pct", 0.0))
    elig = d.get("eligibility_decision", "Further Evaluation Required")
    elig_color = (
        "#065F46" if elig == "Meets Expectations"
        else "#9A3412" if elig == "Further Evaluation Required"
        else "#991B1B"
    )
    s_elig_dyn = ParagraphStyle("SE_DYN", parent=s_elig, textColor=colors.HexColor(elig_color))

    hero_tbl = Table(
        [[
            [
                Paragraph("OVERALL ROLE FIT", s_hero_lbl),
                Paragraph(f"{fit_pct:.0f}%", s_hero_val),
                Paragraph(f"Eligibility: {_p(elig, 40)}", s_elig_dyn),
                Paragraph(_p(d.get("decision_explanation", ""), 140), s_elig_sub),
            ]
        ]],
        colWidths=[page_w],
    )
    hero_tbl.setStyle(TableStyle([
        ("BACKGROUND", (0, 0), (-1, -1), colors.HexColor("#F3EFFE")),
        ("BOX", (0, 0), (-1, -1), 0.8, colors.HexColor("#DDD6FE")),
        ("TOPPADDING", (0, 0), (-1, -1), 10),
        ("BOTTOMPADDING", (0, 0), (-1, -1), 10),
        ("LEFTPADDING", (0, 0), (-1, -1), 12),
        ("RIGHTPADDING", (0, 0), (-1, -1), 12),
    ]))

    # 3. SKILL-WISE PROFICIENCY TABLE (Competency | Required | Demonstrated | Probability)
    skill_rows = [[
        Paragraph("<b>Competency (* Mandatory)</b>", s_cell_b),
        Paragraph("<b>Required</b>", s_cell_b),
        Paragraph("<b>Demonstrated</b>", s_cell_b),
        Paragraph("<b>Probability</b>", s_cell_b),
    ]]
    for s in (d.get("skill_assessments") or []):
        name_txt = _p(s.get("skill_name", ""), 48) + (" *" if s.get("mandatory") else "")
        req_txt = _lvl_code(s.get("required_proficiency", ""))
        dem_txt = _lvl_code(s.get("demonstrated_proficiency", ""))
        prob_txt = _p(s.get("display_probability", "Insufficient Evidence"), 24)
        skill_rows.append([
            Paragraph(name_txt, s_cell),
            Paragraph(req_txt, s_cell),
            Paragraph(dem_txt, s_cell),
            Paragraph(f"<b>{prob_txt}</b>", s_cell),
        ])
    skill_tbl = Table(
        skill_rows,
        colWidths=[page_w * 0.48, page_w * 0.14, page_w * 0.18, page_w * 0.20],
    )
    skill_tbl.setStyle(TableStyle([
        ("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#FAF9F6")),
        ("LINEBELOW", (0, 0), (-1, 0), 0.8, colors.HexColor("#D6D1C7")),
        ("LINEBELOW", (0, 1), (-1, -1), 0.4, colors.HexColor("#EAE6DF")),
        ("VALIGN", (0, 0), (-1, -1), "MIDDLE"),
        ("TOPPADDING", (0, 0), (-1, -1), 4.5),
        ("BOTTOMPADDING", (0, 0), (-1, -1), 4.5),
        ("LEFTPADDING", (0, 0), (-1, -1), 5),
        ("RIGHTPADDING", (0, 0), (-1, -1), 5),
    ]))

    # 4. STRENGTHS & CRITICAL GAPS (Side-by-side)
    strengths = []
    demonstrated_skills = sorted(
        (
            s for s in (d.get("skill_assessments") or [])
            if s.get("proficiency_probability_pct") is not None
            and s.get("proficiency_probability_pct") >= 65.0
            and s.get("supporting_evidence")
        ),
        key=lambda s: s["proficiency_probability_pct"],
        reverse=True,
    )
    for skill in demonstrated_skills[:2]:
        evidence = " ".join(str(skill["supporting_evidence"]).split())
        if len(evidence) > 102:
            evidence = evidence[:99].rsplit(" ", 1)[0] + "..."
        strengths.append(
            f"{skill['skill_name']} ({skill['display_probability']}): {evidence}"
        )
    gaps = list(d.get("mandatory_failures") or []) + list(d.get("critical_skill_gaps") or [])
    for ms in (d.get("missing_evidence") or [])[:2]:
        gaps.append(f"Missing evidence: {ms}")
    gaps = gaps[:4]

    str_lines = "<br/>".join(f"- {_p(x, 150)}" for x in strengths) or "- No evidence-backed strength established yet."
    gap_lines = "<br/>".join(f"- {_p(x, 78)}" for x in gaps) or "- No critical gaps flagged."

    sg_tbl = Table(
        [
            [
                Paragraph("<b>STRENGTHS</b>", ParagraphStyle("STH", parent=s_cell_b, textColor=colors.HexColor("#065F46"))),
                Paragraph("<b>CRITICAL GAPS &amp; MISSING EVIDENCE</b>", ParagraphStyle("GTH", parent=s_cell_b, textColor=colors.HexColor("#9A3412"))),
            ],
            [Paragraph(str_lines, s_cell), Paragraph(gap_lines, s_cell)],
        ],
        colWidths=[page_w * 0.50 - 3, page_w * 0.50 - 3],
    )
    sg_tbl.setStyle(TableStyle([
        ("BACKGROUND", (0, 0), (0, -1), colors.HexColor("#ECFDF5")),
        ("BACKGROUND", (1, 0), (1, -1), colors.HexColor("#FFF3E8")),
        ("BOX", (0, 0), (0, -1), 0.5, colors.HexColor("#A7F3D0")),
        ("BOX", (1, 0), (1, -1), 0.5, colors.HexColor("#FED7AA")),
        ("VALIGN", (0, 0), (-1, -1), "TOP"),
        ("TOPPADDING", (0, 0), (-1, -1), 5),
        ("BOTTOMPADDING", (0, 0), (-1, -1), 5),
        ("LEFTPADDING", (0, 0), (-1, -1), 7),
        ("RIGHTPADDING", (0, 0), (-1, -1), 7),
    ]))

    # 5. ASSESSMENT EVIDENCE (3 concise rows)
    modes = d.get("assessment_mode_findings") or {}
    ev_rows = [
        [Paragraph("<b>Live Room</b>", s_cell_b), Paragraph(_p((modes.get("Live Adaptive Interviews & Engineering Challenge") or {}).get("summary", "No evaluated evidence available."), 175), s_cell)],
        [Paragraph("<b>Project Deep-Dive</b>", s_cell_b), Paragraph(_p((modes.get("Candidate Project Deep-Dive") or {}).get("summary", "No evaluated evidence available."), 175), s_cell)],
        [Paragraph("<b>Existing Project Adaptability</b>", s_cell_b), Paragraph(_p((modes.get("Existing Project Adaptability") or {}).get("summary", "No evaluated evidence available."), 175), s_cell)],
    ]
    ev_tbl = Table(ev_rows, colWidths=[page_w * 0.30, page_w * 0.70])
    ev_tbl.setStyle(TableStyle([
        ("LINEBELOW", (0, 0), (-1, -2), 0.4, colors.HexColor("#EAE6DF")),
        ("BOX", (0, 0), (-1, -1), 0.5, colors.HexColor("#EAE6DF")),
        ("BACKGROUND", (0, 0), (0, -1), colors.HexColor("#FAF9F6")),
        ("VALIGN", (0, 0), (-1, -1), "MIDDLE"),
        ("TOPPADDING", (0, 0), (-1, -1), 4.5),
        ("BOTTOMPADDING", (0, 0), (-1, -1), 4.5),
        ("LEFTPADDING", (0, 0), (-1, -1), 6),
        ("RIGHTPADDING", (0, 0), (-1, -1), 6),
    ]))

    # 7. RECRUITER RECOMMENDATION
    rec_label = (
        "Recommend for Next Stage" if elig == "Meets Expectations"
        else "Further Evaluation Required" if elig == "Further Evaluation Required"
        else "Not Recommended"
    )
    rec_tbl = Table(
        [[
            [
                Paragraph(f"RECOMMENDATION: {rec_label.upper()}", s_rec_h),
                Paragraph(_p(d.get("decision_explanation") or d.get("final_recommendation", ""), 180), s_rec_b),
            ]
        ]],
        colWidths=[page_w],
    )
    rec_tbl.setStyle(TableStyle([
        ("BACKGROUND", (0, 0), (-1, -1), colors.HexColor("#18181B")),
        ("TOPPADDING", (0, 0), (-1, -1), 8),
        ("BOTTOMPADDING", (0, 0), (-1, -1), 8),
        ("LEFTPADDING", (0, 0), (-1, -1), 11),
        ("RIGHTPADDING", (0, 0), (-1, -1), 11),
    ]))

    story = [
        header_tbl,
        Spacer(1, 9),
        hero_tbl,
        Paragraph("Skill-Wise Proficiency", s_sec),
        skill_tbl,
        Spacer(1, 8),
        sg_tbl,
        Paragraph("Assessment Evidence Summary", s_sec),
        ev_tbl,
    ]

    # Candidate percentile is omitted entirely when a comparable peer pool is unavailable.
    if percentile_info is not None:
        pct_rank, pool_sz = percentile_info
        story.append(Paragraph(
            f"<b>Candidate Percentile:</b> {_ordinal(pct_rank)} (comparison pool: {pool_sz} candidates for {_p(d.get('job_role', ''), 50)})",
            s_cell,
        ))

    story.append(Spacer(1, 9))
    story.append(rec_tbl)
    story.append(Spacer(1, 4))
    story.append(Paragraph(
        _p(
            f"Evidence coverage: {Number_or_int(d.get('evidence_coverage_pct', 0))}% of role weight. "
            f"{d.get('calibration_note', '')}",
            240,
        ),
        s_cell_m,
    ))

    doc.build(story)
    return str(pdf_file)


def Number_or_int(val) -> int:
    try:
        return int(round(float(val)))
    except (TypeError, ValueError):
        return 0
