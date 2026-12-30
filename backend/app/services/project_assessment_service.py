"""Persisted, adaptive assessment lifecycle and deterministic evidence aggregation."""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Any

from fastapi import HTTPException
from sqlalchemy.orm import Session

from app.models.interview import InterviewSession
from app.models.project_assessment import ProjectAssessmentSession
from app.schemas.project_assessment import ProjectAssessmentEvaluation
from app.services.challenge_generation_service import (
    ChallengeUnavailableError,
    generate_challenge,
)
from app.services.gemini_service import GeminiServiceError, gemini_service
from app.services.project_repository_service import challenge_count, select_project
from app.utils.validators import clamp_score

BAR_LABELS = {
    1: "Insufficient Evidence",
    2: "Basic / Partially Demonstrated",
    3: "Competent",
    4: "Strong and Detailed",
}
DEFAULT_SCORING_WEIGHTS = {
    "code_comprehension": 0.20,
    "logical_reasoning": 0.15,
    "debugging_ability": 0.20,
    "implementation_ability": 0.20,
    "engineering_judgement": 0.15,
    "code_quality": 0.10,
}


def _session_or_404(db: Session, session_id: str) -> ProjectAssessmentSession:
    session = (
        db.query(ProjectAssessmentSession)
        .filter(ProjectAssessmentSession.id == session_id)
        .first()
    )
    if not session:
        raise HTTPException(status_code=404, detail="Project assessment session not found.")
    return session


def _current_challenge(state: dict) -> dict:
    try:
        return generate_challenge(
            state["challenge_index"],
            difficulty_adjustment=state.get("difficulty_adjustment", 0),
            follow_up=state.get("current_follow_up", ""),
        )
    except ChallengeUnavailableError as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc


def start_assessment(
    db: Session,
    interview_id: str,
    scoring_weights: dict[str, float] | None = None,
) -> ProjectAssessmentSession:
    interview = db.query(InterviewSession).filter(InterviewSession.id == interview_id).first()
    if not interview:
        raise HTTPException(status_code=404, detail="Interview session not found.")
    if not interview.project_assessment_enabled:
        raise HTTPException(status_code=409, detail="Unfamiliar Project Assessment is disabled for this interview.")
    existing = (
        db.query(ProjectAssessmentSession)
        .filter(ProjectAssessmentSession.interview_id == interview_id)
        .first()
    )
    if existing:
        return existing
    project_slug = select_project(interview)
    if not project_slug:
        raise HTTPException(
            status_code=422,
            detail="No unfamiliar project currently matches this role. QuickCart is available for software, backend, full-stack, Python, data, and AI engineering roles.",
        )
    assessment = ProjectAssessmentSession(
        interview_id=interview_id,
        project_slug=project_slug,
        status="active",
        assessment_state={
            "challenge_index": 0,
            "difficulty_adjustment": (
                -1 if interview.experience_level == "Entry-Level"
                else 1 if interview.experience_level == "Senior"
                else 0
            ),
            "current_follow_up": "",
            "follow_up_used": False,
            "responses": [],
            "competency_coverage": [],
            "started_at": datetime.now(timezone.utc).isoformat(),
            "duration_seconds": 900,
            "scoring_weights": scoring_weights or dict(DEFAULT_SCORING_WEIGHTS),
            "execution_available": False,
        },
    )
    db.add(assessment)
    db.commit()
    db.refresh(assessment)
    return assessment


def get_assessment_challenge(db: Session, session_id: str) -> dict:
    assessment = _session_or_404(db, session_id)
    if assessment.status == "completed":
        return {"session_id": assessment.id, "status": "completed", "challenge": None, "report": build_assessment_report(assessment)}
    started_at = datetime.fromisoformat(assessment.assessment_state["started_at"])
    elapsed = max(0, int((datetime.now(timezone.utc) - started_at).total_seconds()))
    challenge = _current_challenge(assessment.assessment_state)
    return {
        "session_id": assessment.id,
        "status": assessment.status,
        "project": "QuickCart",
        "project_id": assessment.project_slug,
        "execution_available": False,
        "remaining_challenges": challenge_count() - assessment.assessment_state["challenge_index"],
        "remaining_seconds": max(0, assessment.assessment_state["duration_seconds"] - elapsed),
        "pending_response": assessment.assessment_state.get("pending_response"),
        "challenge": challenge,
    }


def _evaluate(
    *,
    interview: InterviewSession,
    challenge: dict,
    explanation: str,
    submitted_code: str,
) -> ProjectAssessmentEvaluation:
    code_note = (
        "Candidate submitted code is included for review context only. It has NOT been executed. "
        "Do not claim code correctness, passing tests, or runtime behavior. Score only the "
        "candidate's explanation and verifiable reasoning; describe code behavior as unverified."
        if submitted_code
        else "There is no code submission for this response."
    )
    prompt = f"""Assess one response in an unfamiliar-project engineering interview.

Role: {interview.target_role}
Experience level: {interview.experience_level}
Challenge category: {challenge['category']}
Competency: {challenge['competency']}
Task: {challenge['instructions']}
Displayed source:
{challenge['code']}
Candidate explanation:
{explanation}
Submitted code (not executed):
{submitted_code or '[none]'}

Execution constraint: {code_note}
Rate technical reasoning and communication separately on a 0.0–4.0 BARS scale.
Do not reward verbosity. observed_evidence must contain only exact substrings copied from the candidate explanation.
List evidence-backed concepts, precise development areas, one focused follow-up question if needed, and a concise rationale.
Do not provide an expected solution or hidden tests.
"""
    return gemini_service.generate_structured(
        role="project_assessor",
        user_prompt=prompt,
        response_model=ProjectAssessmentEvaluation,
        temperature=0.1,
    )


def record_response(
    db: Session,
    *,
    session_id: str,
    explanation: str,
    submitted_code: str = "",
    challenge_index: int | None = None,
) -> dict:
    assessment = _session_or_404(db, session_id)
    if assessment.status != "active":
        raise HTTPException(status_code=400, detail="This project assessment is already complete.")
    interview = db.query(InterviewSession).filter(
        InterviewSession.id == assessment.interview_id
    ).first()
    if not interview:
        raise HTTPException(status_code=404, detail="Interview session not found.")

    state = dict(assessment.assessment_state or {})
    current_index = state["challenge_index"]
    requested_index = current_index if challenge_index is None else challenge_index
    if requested_index < current_index:
        prior = next(
            (item for item in reversed(state.get("responses", []))
             if item["challenge_index"] == requested_index),
            None,
        )
        if prior:
            return {
                "session_id": assessment.id,
                "status": assessment.status,
                "evaluation": prior,
                "adaptive_action": "already_recorded",
                "next_challenge": (
                    _current_challenge(state) if assessment.status == "active" else None
                ),
                "execution_available": False,
            }
    if requested_index != current_index:
        raise HTTPException(status_code=409, detail="This challenge is no longer current.")
    started_at = datetime.fromisoformat(state["started_at"])
    elapsed = max(0, int((datetime.now(timezone.utc) - started_at).total_seconds()))
    if elapsed >= state["duration_seconds"]:
        assessment.status = "completed"
        assessment.completed_at = datetime.now(timezone.utc)
        db.commit()
        raise HTTPException(status_code=400, detail="The project assessment time limit has elapsed.")
    challenge = _current_challenge(state)
    pending = {
        "challenge_index": current_index,
        "explanation": explanation.strip(),
        "submitted_code": submitted_code.strip(),
        "submitted_at": datetime.now(timezone.utc).isoformat(),
    }
    state["pending_response"] = pending
    assessment.assessment_state = state
    db.commit()
    try:
        evaluation = _evaluate(
            interview=interview,
            challenge=challenge,
            explanation=explanation.strip(),
            submitted_code=submitted_code.strip(),
        )
    except GeminiServiceError as exc:
        raise HTTPException(status_code=exc.status_code, detail=str(exc)) from exc

    reasoning = clamp_score(evaluation.reasoning_score, 0.0, 4.0)
    communication = clamp_score(evaluation.communication_score, 0.0, 4.0)
    if reasoning is None or communication is None:
        raise HTTPException(status_code=502, detail="AI assessment returned invalid numeric evidence scores.")
    verified_quotes = [
        quote for quote in evaluation.observed_evidence
        if quote and quote in explanation
    ]
    response_record = {
        "challenge_index": state["challenge_index"],
        "category": challenge["category"],
        "competency": challenge["competency"],
        "difficulty": challenge["difficulty"],
        "explanation": explanation.strip(),
        "submitted_code": submitted_code.strip(),
        "code_execution_status": "unavailable" if submitted_code else "not_submitted",
        "test_results": None,
        "reasoning_score": reasoning,
        "communication_score": communication,
        "bars_level": (
            1 if reasoning < 1.5 else 2 if reasoning < 2.5 else 3 if reasoning < 3.4 else 4
        ),
        "bars_label": BAR_LABELS[
            1 if reasoning < 1.5 else 2 if reasoning < 2.5 else 3 if reasoning < 3.4 else 4
        ],
        "observed_evidence": verified_quotes,
        "demonstrated_competencies": evaluation.demonstrated_competencies[:10],
        "development_areas": evaluation.development_areas[:10],
        "rationale": evaluation.rationale,
        "submitted_at": pending["submitted_at"],
    }
    state.pop("pending_response", None)
    state["responses"] = list(state.get("responses", [])) + [response_record]
    state["competency_coverage"] = list(dict.fromkeys(
        list(state.get("competency_coverage", [])) + [challenge["competency"]]
    ))

    follow_up = (
        evaluation.follow_up_question.strip()
        if reasoning < 2.0 and not state.get("follow_up_used")
        else ""
    )
    if follow_up:
        state["current_follow_up"] = follow_up
        state["follow_up_used"] = True
        next_challenge = _current_challenge(state)
        action = "targeted_follow_up"
    else:
        state["current_follow_up"] = ""
        state["follow_up_used"] = False
        if reasoning >= 3.25:
            state["difficulty_adjustment"] = min(1, state.get("difficulty_adjustment", 0) + 1)
            action = "increase_difficulty"
        elif reasoning < 2.0:
            state["difficulty_adjustment"] = max(-1, state.get("difficulty_adjustment", 0) - 1)
            action = "reduce_difficulty"
        else:
            action = "continue_coverage"
        state["challenge_index"] += 1
        if state["challenge_index"] >= challenge_count():
            assessment.status = "completed"
            assessment.completed_at = datetime.now(timezone.utc)
            next_challenge = None
        else:
            next_challenge = _current_challenge(state)

    assessment.assessment_state = state
    db.commit()
    db.refresh(assessment)
    return {
        "session_id": assessment.id,
        "status": assessment.status,
        "evaluation": response_record,
        "adaptive_action": action,
        "next_challenge": next_challenge,
        "execution_available": False,
        "scoring_weights": state.get("scoring_weights", DEFAULT_SCORING_WEIGHTS),
    }


def build_assessment_report(assessment: ProjectAssessmentSession) -> dict[str, Any]:
    state = assessment.assessment_state or {}
    responses = list(state.get("responses", []))
    latest_by_challenge = {
        response["challenge_index"]: response
        for response in responses
    }
    challenge_results = list(latest_by_challenge.values())
    by_category: dict[str, list[dict]] = {}
    for response in challenge_results:
        by_category.setdefault(response["category"], []).append(response)

    def average(categories: tuple[str, ...]) -> float | None:
        records = [item for name in categories for item in by_category.get(name, [])]
        if not records:
            return None
        return round(sum(item["reasoning_score"] for item in records) / len(records), 2)

    implementation_score = None
    quality_score = None
    code_unverified_categories = {
        "Feature Implementation",
        "Code Improvement and Optimisation",
    }
    reasoning_only_results = [
        item for item in challenge_results
        if item["category"] not in code_unverified_categories
    ]
    return {
        "project": "QuickCart",
        "status": assessment.status,
        "overall_readiness_score": None,
        "overall_readiness_note": (
            "Not scored: a secure isolated execution service is unavailable, so submitted code "
            "and hidden tests could not be verified. Explanation-based evidence is reported separately."
        ),
        "execution_available": False,
        "challenges_attempted": len(challenge_results),
        "follow_up_count": max(0, len(responses) - len(challenge_results)),
        "challenges_completed": sum(
            1 for response in reasoning_only_results if response["reasoning_score"] >= 3.0
        ),
        "partially_completed": sum(
            1 for response in reasoning_only_results if 1.5 <= response["reasoning_score"] < 3.0
        ),
        "code_challenges_unverified": sum(
            1 for response in challenge_results
            if response["category"] in code_unverified_categories
        ),
        "failed_test_cases": None,
        "test_results": "Unavailable: candidate code was not executed.",
        "competencies": {
            "code_comprehension": average(("Code Comprehension",)),
            "logical_reasoning": average(("Logic Tracing",)),
            "debugging_ability": average(("Bug Identification", "Debugging")),
            "implementation_ability": implementation_score,
            "problem_solving": average(("Logic Tracing", "Debugging")),
            "engineering_judgement": average(("Code Improvement and Optimisation",)),
            "code_quality": quality_score,
        },
        "scoring_weights": state.get("scoring_weights", DEFAULT_SCORING_WEIGHTS),
        "strongest_demonstrated_capability": (
            max(reasoning_only_results, key=lambda item: item["reasoning_score"])["competency"]
            if reasoning_only_results
            else None
        ),
        "development_areas": list(dict.fromkeys(
            area for response in responses for area in response["development_areas"]
        ))[:12],
        "competency_coverage": state.get("competency_coverage", []),
        "key_observations": list(dict.fromkeys(
            quote for response in responses for quote in response["observed_evidence"]
        ))[:12],
        "responses": responses,
        "available_explanation_score_mean": (
            round(sum(item["reasoning_score"] for item in challenge_results) / len(challenge_results), 2)
            if challenge_results else None
        ),
    }


def get_assessment_report(db: Session, session_id: str) -> dict:
    return build_assessment_report(_session_or_404(db, session_id))


def complete_assessment(db: Session, session_id: str) -> dict:
    assessment = _session_or_404(db, session_id)
    if assessment.status == "active":
        assessment.status = "completed"
        assessment.completed_at = datetime.now(timezone.utc)
        db.commit()
        db.refresh(assessment)
    return build_assessment_report(assessment)
