"""ORCE + BARS Deterministic Assessment Engine with strict evidence verification."""

from __future__ import annotations

from collections import defaultdict
from typing import Dict, List

from sqlalchemy.orm import Session

from app.models.assessment import CompetencyAssessment, QuestionAssessment
from app.models.question import InterviewQuestion
from app.models.response import CandidateResponse
from app.schemas.assessment import AIResponseEvaluation
from app.services.frameworks import score_to_bars
from app.utils.evidence_validator import filter_verified_quotes
from app.utils.validators import clamp_score

# Deterministic weights for content dimensions (sum = 1.0)
CONTENT_WEIGHTS: Dict[str, float] = {
    "relevance": 0.10,
    "technical_accuracy": 0.25,
    "completeness": 0.15,
    "clarity": 0.08,
    "depth_of_understanding": 0.15,
    "practical_application": 0.12,
    "problem_solving_reasoning": 0.10,
    "supporting_evidence": 0.05,
}

# Deterministic weights for communication dimensions (sum = 1.0)
COMM_WEIGHTS: Dict[str, float] = {
    "answer_organisation": 0.20,
    "logical_flow": 0.20,
    "explanation_clarity": 0.25,
    "conciseness": 0.10,
    "technical_communication": 0.15,
    "responsiveness": 0.10,
}

# Final overall 10-point score weights (content vs communication kept separate)
OVERALL_CONTENT_WEIGHT = 0.75
OVERALL_COMM_WEIGHT = 0.25


def compute_weighted_score(raw_dims: Dict[str, float], weights: Dict[str, float]) -> float:
    """Deterministically compute weighted average in [0.0, 4.0], preserving valid 0.0 values."""
    weighted_sum = 0.0
    total_weight = 0.0
    for key, w in weights.items():
        val = clamp_score(raw_dims.get(key), low=0.0, high=4.0)
        if val is None:
            continue
        weighted_sum += val * w
        total_weight += w
    if total_weight <= 0.0:
        return 0.0
    return round(weighted_sum / total_weight, 2)


def build_and_store_assessment(
    db: Session,
    *,
    interview_id: str,
    question: InterviewQuestion,
    response: CandidateResponse,
    ai_eval: AIResponseEvaluation,
    adaptive_action_chosen: str,
    adaptive_rationale: str,
    evaluation_source: str = "gemini",
) -> QuestionAssessment:
    """Validate, verify quotes against transcript, score deterministically, and persist."""
    raw_content = ai_eval.dimension_scores.model_dump()
    raw_comm = ai_eval.communication_dimensions.model_dump()

    # Clamp every individual dimension safely without turning 0.0 into a default
    clamped_content = {k: clamp_score(v, 0.0, 4.0) for k, v in raw_content.items()}
    clamped_comm = {k: clamp_score(v, 0.0, 4.0) for k, v in raw_comm.items()}

    content_score = compute_weighted_score(clamped_content, CONTENT_WEIGHTS)
    communication_score = compute_weighted_score(clamped_comm, COMM_WEIGHTS)

    bars_level, bars_label = score_to_bars(content_score)

    # Evidence verification: ensure cited quotes genuinely exist in candidate's transcript
    verified_quotes, unverified_quotes = filter_verified_quotes(
        ai_eval.observed_evidence,
        response.answer_text,
    )

    assessment = QuestionAssessment(
        interview_id=interview_id,
        question_id=question.id,
        response_id=response.id,
        competency=question.competency,
        is_warmup=question.is_warmup,
        excluded_from_scoring=bool(question.is_warmup),
        content_score=content_score,
        communication_score=communication_score,
        bars_level=bars_level,
        bars_label=bars_label,
        dimension_scores=clamped_content,
        communication_dimensions=clamped_comm,
        observed_evidence=verified_quotes,
        unverified_quotes_filtered=unverified_quotes,
        correct_concepts=list(ai_eval.correct_concepts or []),
        incorrect_concepts=list(ai_eval.incorrect_concepts or []),
        missing_concepts=list(ai_eval.missing_concepts or []),
        misconceptions=list(ai_eval.misconceptions or []),
        unsupported_claims=list(ai_eval.unsupported_claims or []),
        strong_reasoning=list(ai_eval.strong_reasoning or []),
        weak_reasoning=list(ai_eval.weak_reasoning or []),
        evidence_of_practical_understanding=ai_eval.evidence_of_practical_understanding or "",
        improvement_tip=ai_eval.improvement_tip or "",
        adaptive_action_chosen=adaptive_action_chosen,
        adaptive_rationale=adaptive_rationale,
        evaluation_source=evaluation_source,
    )
    db.add(assessment)
    db.flush()
    return assessment


def aggregate_interview_assessments(db: Session, interview_id: str) -> Dict:
    """Deterministically aggregate all non-warmup question assessments into competency & overall scores."""
    all_assessments: List[QuestionAssessment] = (
        db.query(QuestionAssessment)
        .filter(QuestionAssessment.interview_id == interview_id)
        .all()
    )

    warmup_excluded = [a for a in all_assessments if a.excluded_from_scoring or a.is_warmup]
    scored = [a for a in all_assessments if not (a.excluded_from_scoring or a.is_warmup)]

    # Clear old competency aggregates so recalculation is idempotent
    db.query(CompetencyAssessment).filter(CompetencyAssessment.interview_id == interview_id).delete()

    if not scored:
        return {
            "overall_score_10": 0.0,
            "overall_label": "Insufficient Evidence",
            "content_score_bars": 0.0,
            "communication_score_bars": 0.0,
            "questions_evaluated": 0,
            "warmup_excluded_count": len(warmup_excluded),
            "competencies": [],
        }

    # Group by competency
    by_comp: Dict[str, List[QuestionAssessment]] = defaultdict(list)
    for a in scored:
        by_comp[a.competency].append(a)

    comp_rows: List[CompetencyAssessment] = []
    for comp, items in by_comp.items():
        avg_c = round(sum(i.content_score for i in items) / len(items), 2)
        avg_m = round(sum(i.communication_score for i in items) / len(items), 2)
        lvl, lbl = score_to_bars(avg_c)
        ev: List[str] = []
        miss: List[str] = []
        for i in items:
            ev.extend(i.observed_evidence)
            miss.extend(i.missing_concepts)
        # Preserve order while deduplicating
        ev_dedup = list(dict.fromkeys(ev))[:6]
        miss_dedup = list(dict.fromkeys(miss))[:6]
        confidence = "High" if len(items) >= 2 and ev_dedup else ("Moderate" if ev_dedup else "Low")

        row = CompetencyAssessment(
            interview_id=interview_id,
            competency=comp,
            questions_evaluated=len(items),
            average_content_score=avg_c,
            average_communication_score=avg_m,
            bars_level=lvl,
            bars_label=lbl,
            evidence_summary=ev_dedup,
            missing_concepts=miss_dedup,
            confidence=confidence,
        )
        db.add(row)
        comp_rows.append(row)

    avg_content = round(sum(a.content_score for a in scored) / len(scored), 2)
    avg_comm = round(sum(a.communication_score for a in scored) / len(scored), 2)
    overall_10 = round(
        (((avg_content * OVERALL_CONTENT_WEIGHT) + (avg_comm * OVERALL_COMM_WEIGHT)) / 4.0) * 10.0,
        1,
    )

    if overall_10 >= 8.0:
        label = "Strong Demonstration"
    elif overall_10 >= 6.0:
        label = "Competent Demonstration"
    elif overall_10 >= 4.0:
        label = "Developing / Partial Evidence"
    else:
        label = "Insufficient Evidence"

    db.flush()

    return {
        "overall_score_10": overall_10,
        "overall_label": label,
        "content_score_bars": avg_content,
        "communication_score_bars": avg_comm,
        "questions_evaluated": len(scored),
        "warmup_excluded_count": len(warmup_excluded),
        "competencies": [
            {
                "id": r.id,
                "competency": r.competency,
                "questions_evaluated": r.questions_evaluated,
                "average_content_score": r.average_content_score,
                "average_communication_score": r.average_communication_score,
                "bars_level": r.bars_level,
                "bars_label": r.bars_label,
                "evidence_summary": r.evidence_summary,
                "missing_concepts": r.missing_concepts,
                "confidence": r.confidence,
            }
            for r in comp_rows
        ],
    }
