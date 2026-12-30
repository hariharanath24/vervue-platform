"""Interview lifecycle orchestration service."""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Dict, List, Optional

from fastapi import HTTPException
from sqlalchemy.orm import Session

from app.models.assessment import QuestionAssessment
from app.models.candidate import Candidate
from app.models.interview import InterviewSession
from app.models.question import InterviewQuestion
from app.models.response import CandidateResponse
from app.models.resume import ExtractedProfile
from app.schemas.interview import InterviewCreateRequest
from app.schemas.response import ResponseSubmitRequest
from app.services.adaptive_engine import (
    decide_next_step,
    generate_next_question,
    init_adaptive_state,
    update_state_after_assessment,
)
from app.services.assessment_engine import build_and_store_assessment
from app.services.gemini_service import GeminiServiceError
from app.services.response_analyser import analyze_candidate_response


def create_interview_session(db: Session, payload: InterviewCreateRequest) -> InterviewSession:
    """Create a validated Candidate (if needed) and InterviewSession with initial adaptive state."""
    candidate: Optional[Candidate] = None
    profile: Optional[ExtractedProfile] = None

    if payload.profile_id:
        profile = db.query(ExtractedProfile).filter(ExtractedProfile.id == payload.profile_id).first()
        if not profile:
            raise HTTPException(status_code=404, detail="Referenced candidate profile not found.")
        candidate = db.query(Candidate).filter(Candidate.id == profile.candidate_id).first()

    if not candidate and payload.candidate_id:
        candidate = db.query(Candidate).filter(Candidate.id == payload.candidate_id).first()
        if not candidate:
            raise HTTPException(status_code=404, detail="Referenced candidate not found.")

    if not candidate:
        candidate = Candidate(
            full_name=payload.candidate_name.strip() or "Candidate",
            email=payload.candidate_email,
        )
        db.add(candidate)
        db.flush()

    state = init_adaptive_state(
        category=payload.category,
        subdomain=payload.subdomain,
        experience_level=payload.experience_level,
        duration_minutes=payload.duration_minutes,
        question_limit=payload.question_limit,
        profile=profile,
    )

    session = InterviewSession(
        candidate_id=candidate.id,
        profile_id=profile.id if profile else None,
        category=payload.category,
        experience_level=payload.experience_level,
        target_role=payload.target_role.strip(),
        subdomain=payload.subdomain.strip(),
        language=payload.language,
        duration_minutes=payload.duration_minutes,
        question_limit=payload.question_limit,
        mode=payload.mode,
        webcam_enabled_preference=payload.webcam_enabled_preference,
        job_description=payload.job_description.strip(),
        academic_level=payload.academic_level,
        project_assessment_enabled=payload.project_assessment_enabled,
        status="created",
        adaptive_state=state,
    )
    db.add(session)
    db.commit()
    db.refresh(session)
    return session


def _build_recent_history(db: Session, interview_id: str) -> List[Dict]:
    questions = (
        db.query(InterviewQuestion)
        .filter(InterviewQuestion.interview_id == interview_id)
        .order_by(InterviewQuestion.sequence_number)
        .all()
    )
    history: List[Dict] = []
    for q in questions:
        if q.response:
            history.append(
                {
                    "question": q.question_text,
                    "answer": q.response.answer_text,
                    "competency": q.competency,
                    "difficulty": q.difficulty,
                    "action": q.adaptive_action,
                }
            )
    return history


def start_interview_session(db: Session, interview_id: str) -> tuple[InterviewSession, InterviewQuestion]:
    """Start an interview session and generate its warm-up opening question."""
    session = db.query(InterviewSession).filter(InterviewSession.id == interview_id).first()
    if not session:
        raise HTTPException(status_code=404, detail="Interview session not found.")

    # Idempotent if already started and has a first question
    existing_q = (
        db.query(InterviewQuestion)
        .filter(InterviewQuestion.interview_id == interview_id)
        .order_by(InterviewQuestion.sequence_number)
        .first()
    )
    if existing_q:
        return session, existing_q

    profile = (
        db.query(ExtractedProfile).filter(ExtractedProfile.id == session.profile_id).first()
        if session.profile_id
        else None
    )

    candidate_greeting = (
        f"Welcome, {profile.full_name.split()[0]}!"
        if profile and profile.full_name and profile.full_name.lower() != "candidate"
        else "Welcome to VERVUE!"
    )

    project_hook = ""
    if profile and profile.projects:
        first_proj = profile.projects[0]
        if isinstance(first_proj, dict) and first_proj.get("title"):
            project_hook = f" I noticed your work on '{first_proj['title']}'—feel free to share that or another recent highlight."

    warmup_text = (
        f"{candidate_greeting} To warm up for your {session.experience_level} {session.category} interview "
        f"for {session.target_role} ({session.subdomain}), could you briefly introduce yourself and walk me "
        f"through a recent project, problem, or achievement you are most proud of?{project_hook}"
    )

    warmup_q = InterviewQuestion(
        interview_id=session.id,
        sequence_number=1,
        is_warmup=True,
        is_followup=False,
        question_text=warmup_text,
        question_type="Warm-Up",
        competency="Warm-Up & Background",
        topic="Introduction & Background",
        difficulty=session.experience_level,
        adaptive_action="Warm-Up",
        adaptive_rationale="Opening warm-up question to establish comfort and context. Excluded from final scored assessment.",
        expected_concepts="Clear overview of relevant background, project objective, and personal contribution.",
    )
    db.add(warmup_q)

    state = dict(session.adaptive_state or {})
    asked = list(state.get("questions_already_asked") or [])
    asked.append(warmup_text)
    state["questions_already_asked"] = asked
    state["questions_asked_count"] = 1
    session.adaptive_state = state
    session.status = "active"
    session.started_at = datetime.now(timezone.utc)

    db.commit()
    db.refresh(session)
    db.refresh(warmup_q)
    return session, warmup_q


def submit_and_adapt(
    db: Session,
    *,
    interview_id: str,
    payload: ResponseSubmitRequest,
) -> Dict:
    """Persist response, evaluate via Gemini ORCE/BARS, update state, and generate next adaptive question.

    If Gemini fails, preserves the saved response safely and raises an explicit HTTP error
    so the candidate can retry without losing their work.
    """
    session = db.query(InterviewSession).filter(InterviewSession.id == interview_id).first()
    if not session:
        raise HTTPException(status_code=404, detail="Interview session not found.")
    if session.status == "completed":
        raise HTTPException(status_code=400, detail="This interview session is already completed.")

    question = (
        db.query(InterviewQuestion)
        .filter(InterviewQuestion.id == payload.question_id, InterviewQuestion.interview_id == interview_id)
        .first()
    )
    if not question:
        raise HTTPException(status_code=404, detail="Question not found in this interview session.")

    # Save or retrieve existing response (safe retry support if Gemini previously failed)
    response = (
        db.query(CandidateResponse)
        .filter(CandidateResponse.question_id == question.id)
        .first()
    )
    if response is None:
        response = CandidateResponse(
            interview_id=session.id,
            question_id=question.id,
            answer_text=payload.answer_text.strip(),
            input_mode=payload.input_mode,
            response_duration_seconds=payload.response_duration_seconds,
            voice_metadata=payload.voice_metadata or {},
        )
        db.add(response)
        db.flush()
    else:
        response.answer_text = payload.answer_text.strip()
        response.input_mode = payload.input_mode
        db.flush()

    if payload.elapsed_seconds is not None:
        session.elapsed_seconds = max(session.elapsed_seconds, payload.elapsed_seconds)
    db.commit()  # Persist response BEFORE calling AI so user input is never lost on AI error!

    # If assessment already exists for this response, return idempotently
    existing_assessment = (
        db.query(QuestionAssessment)
        .filter(QuestionAssessment.response_id == response.id)
        .first()
    )
    if existing_assessment:
        next_q = (
            db.query(InterviewQuestion)
            .filter(
                InterviewQuestion.interview_id == session.id,
                InterviewQuestion.sequence_number == question.sequence_number + 1,
            )
            .first()
        )
        return {
            "response_id": response.id,
            "assessment": existing_assessment,
            "interview_completed": session.status == "completed",
            "next_question": _serialize_question(next_q) if next_q else None,
            "adaptive_state": session.adaptive_state,
        }

    recent_history = _build_recent_history(db, session.id)
    profile = (
        db.query(ExtractedProfile).filter(ExtractedProfile.id == session.profile_id).first()
        if session.profile_id
        else None
    )

    # 1. Analyze response via Gemini
    try:
        ai_eval = analyze_candidate_response(
            session=session,
            question=question,
            answer_text=response.answer_text,
            recent_history=[h for h in recent_history if h["question"] != question.question_text],
        )
    except GeminiServiceError as exc:
        raise HTTPException(status_code=exc.status_code, detail=str(exc)) from exc

    # 2. Decide next adaptive step deterministically
    state = dict(session.adaptive_state or {})
    next_action_key, next_comp, next_diff, is_followup = decide_next_step(
        state=state,
        last_question=question,
        last_assessment=_TempScoreProxy(ai_eval),
        recommended_action=ai_eval.recommended_adaptive_action,
    )

    # Check whether interview reached question limit or time limit
    reached_limit = question.sequence_number >= session.question_limit
    reached_time = session.elapsed_seconds >= session.duration_minutes * 60

    # 3. Store validated, evidence-verified QuestionAssessment
    assessment = build_and_store_assessment(
        db,
        interview_id=session.id,
        question=question,
        response=response,
        ai_eval=ai_eval,
        adaptive_action_chosen=next_action_key,
        adaptive_rationale=ai_eval.adaptive_rationale,
        evaluation_source="gemini",
    )

    # Recompute exact deterministic decision using persisted QuestionAssessment
    next_action_key, next_comp, next_diff, is_followup = decide_next_step(
        state=state,
        last_question=question,
        last_assessment=assessment,
        recommended_action=ai_eval.recommended_adaptive_action,
    )
    assessment.adaptive_action_chosen = next_action_key

    # 4. Update adaptive state
    updated_state = update_state_after_assessment(
        state,
        question=question,
        assessment=assessment,
        next_action=next_action_key,
        next_competency=next_comp,
        next_difficulty=next_diff,
        is_followup=is_followup,
        elapsed_seconds=session.elapsed_seconds,
        duration_minutes=session.duration_minutes,
    )

    next_question_obj: Optional[InterviewQuestion] = None
    if reached_limit or reached_time:
        session.status = "completed"
        session.completed_at = datetime.now(timezone.utc)
        session.adaptive_state = updated_state
        db.commit()
        db.refresh(assessment)
        return {
            "response_id": response.id,
            "assessment": assessment,
            "interview_completed": True,
            "next_question": None,
            "adaptive_state": updated_state,
        }

    # 5. Generate next adaptive question via Gemini
    last_summary = (
        f"Content score: {assessment.content_score}/4 ({assessment.bars_label}). "
        f"Missing: {', '.join(assessment.missing_concepts[:4]) or 'None'}. "
        f"Misconceptions: {', '.join(assessment.misconceptions[:3]) or 'None'}."
    )
    try:
        gen_q = generate_next_question(
            session=session,
            profile=profile,
            state=updated_state,
            action_key=next_action_key,
            target_competency=next_comp,
            target_difficulty=next_diff,
            recent_history=recent_history,
            last_assessment_summary=last_summary,
        )
    except GeminiServiceError as exc:
        # Commit assessment & state even if next-question generation failed so user can retry safely
        session.adaptive_state = updated_state
        db.commit()
        raise HTTPException(status_code=exc.status_code, detail=str(exc)) from exc

    next_question_obj = InterviewQuestion(
        interview_id=session.id,
        sequence_number=question.sequence_number + 1,
        is_warmup=False,
        is_followup=is_followup,
        parent_question_id=question.id if is_followup else None,
        question_text=gen_q.question_text,
        question_type=gen_q.question_type,
        competency=gen_q.competency,
        topic=gen_q.topic or gen_q.competency,
        difficulty=gen_q.difficulty,
        adaptive_action=gen_q.adaptive_action,
        adaptive_rationale=gen_q.adaptive_rationale,
        expected_concepts=gen_q.expected_concepts,
    )
    db.add(next_question_obj)

    asked = list(updated_state.get("questions_already_asked") or [])
    asked.append(gen_q.question_text)
    updated_state["questions_already_asked"] = asked
    updated_state["questions_asked_count"] = next_question_obj.sequence_number
    updated_state["current_topic"] = next_question_obj.topic
    session.adaptive_state = updated_state

    db.commit()
    db.refresh(assessment)
    db.refresh(next_question_obj)

    return {
        "response_id": response.id,
        "assessment": assessment,
        "interview_completed": False,
        "next_question": _serialize_question(next_question_obj),
        "adaptive_state": updated_state,
    }


def _serialize_question(q: InterviewQuestion) -> Dict:
    return {
        "id": q.id,
        "interview_id": q.interview_id,
        "sequence_number": q.sequence_number,
        "is_warmup": q.is_warmup,
        "is_followup": q.is_followup,
        "parent_question_id": q.parent_question_id,
        "question_text": q.question_text,
        "question_type": q.question_type,
        "competency": q.competency,
        "topic": q.topic,
        "difficulty": q.difficulty,
        "adaptive_action": q.adaptive_action,
        "adaptive_rationale": q.adaptive_rationale,
        "created_at": q.created_at.isoformat() if q.created_at else None,
    }


class _TempScoreProxy:
    """Minimal proxy so decide_next_step can inspect signals before flush if needed."""

    def __init__(self, ai_eval) -> None:
        from app.services.assessment_engine import CONTENT_WEIGHTS, compute_weighted_score

        self.content_score = compute_weighted_score(ai_eval.dimension_scores.model_dump(), CONTENT_WEIGHTS)
        self.misconceptions = list(ai_eval.misconceptions or [])
        self.missing_concepts = list(ai_eval.missing_concepts or [])
        self.unsupported_claims = list(ai_eval.unsupported_claims or [])
