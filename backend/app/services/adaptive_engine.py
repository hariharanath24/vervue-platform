"""Backend-controlled Adaptive Interview Engine.

Core principle: Conversationally flexible, assessment-wise structured.
- Backend controls interview state, question limits, time limits, follow-up limits, and competency coverage.
- Gemini generates and interprets conversational content; it does NOT independently control the interview process.
"""

from __future__ import annotations

from typing import Dict, List, Optional, Tuple

from app.models.assessment import QuestionAssessment
from app.models.interview import InterviewSession
from app.models.question import InterviewQuestion
from app.models.resume import ExtractedProfile
from app.schemas.question import AIGeneratedQuestion
from app.services.frameworks import ADAPTIVE_ACTION_LABELS, get_competencies_for_session
from app.services.gemini_service import gemini_service

DIFFICULTY_LADDER = ["Foundational", "Entry-Level", "Intermediate", "Advanced", "Senior / Hard"]
MAX_FOLLOWUPS_PER_TOPIC = 2


def init_adaptive_state(
    *,
    category: str,
    subdomain: str,
    experience_level: str,
    duration_minutes: int,
    question_limit: int,
    profile: Optional[ExtractedProfile],
) -> Dict:
    """Create the initial backend-owned adaptive interview state."""
    planned_competencies = get_competencies_for_session(category, subdomain)
    claims_to_verify = list(profile.claims_to_verify or []) if profile else []
    start_diff = {
        "Entry-Level": "Entry-Level",
        "Intermediate": "Intermediate",
        "Senior": "Advanced",
    }.get(experience_level, "Intermediate")

    return {
        "category": category,
        "subdomain": subdomain,
        "experience_level": experience_level,
        "planned_competencies": planned_competencies,
        "competency_coverage": {c: 0 for c in planned_competencies},
        "current_competency": "Warm-Up & Background",
        "current_topic": "Introduction & Recent Project",
        "current_difficulty": start_diff,
        "followup_count_on_current": 0,
        "max_followups_per_topic": MAX_FOLLOWUPS_PER_TOPIC,
        "questions_asked_count": 0,
        "question_limit": question_limit,
        "remaining_seconds": duration_minutes * 60,
        "demonstrated_knowledge": [],
        "missing_concepts": [],
        "misconceptions": [],
        "topics_requiring_verification": claims_to_verify[:6],
        "questions_already_asked": [],
        "last_action": "warmup",
    }


def _step_difficulty(current: str, delta: int) -> str:
    try:
        idx = DIFFICULTY_LADDER.index(current)
    except ValueError:
        idx = 2  # Intermediate
    new_idx = max(0, min(len(DIFFICULTY_LADDER) - 1, idx + delta))
    return DIFFICULTY_LADDER[new_idx]


def decide_next_step(
    *,
    state: Dict,
    last_question: InterviewQuestion,
    last_assessment: QuestionAssessment,
    recommended_action: str,
) -> Tuple[str, str, str, bool]:
    """Deterministically decide (action_key, next_competency, next_difficulty, is_followup).

    Respects:
    - Warm-up transition directly into planned competencies.
    - Max 2 follow-ups per core topic to preserve comparable competency coverage.
    - Score-driven difficulty escalation or foundational fallback.
    - Resume claim verification queue.
    """
    planned: List[str] = state.get("planned_competencies") or ["Core Competency"]
    coverage: Dict[str, int] = state.get("competency_coverage") or {}
    followups = int(state.get("followup_count_on_current", 0))
    max_fu = int(state.get("max_followups_per_topic", MAX_FOLLOWUPS_PER_TOPIC))
    current_diff = state.get("current_difficulty", "Intermediate")
    verify_queue: List[str] = list(state.get("topics_requiring_verification") or [])

    def _next_uncovered_competency() -> str:
        # Pick the competency with the fewest questions asked so coverage stays comparable
        return min(planned, key=lambda c: coverage.get(c, 0))

    # After warm-up, move into the first core competency (or verify a key resume claim)
    if last_question.is_warmup:
        next_comp = planned[0]
        if verify_queue:
            return "verify_claim", next_comp, current_diff, False
        return "present_scenario", next_comp, current_diff, False

    score = last_assessment.content_score
    has_misconception = len(last_assessment.misconceptions) > 0
    has_missing = len(last_assessment.missing_concepts) > 0
    has_unsupported = len(last_assessment.unsupported_claims) > 0

    # Enforce follow-up limit to ensure broad, comparable competency coverage
    remaining_questions = max(
        0, int(state.get("question_limit", 6)) - int(state.get("questions_asked_count", 0))
    )
    uncovered_count = sum(1 for c in planned if coverage.get(c, 0) == 0)

    if followups >= max_fu or (remaining_questions <= uncovered_count and uncovered_count > 0):
        next_comp = _next_uncovered_competency()
        next_diff = _step_difficulty(current_diff, 1 if score >= 3.3 else (-1 if score < 1.8 else 0))
        action = "verify_claim" if verify_queue and coverage.get(next_comp, 0) == 0 else "move_competency"
        return action, next_comp, next_diff, False

    # Otherwise adapt intelligently within the current competency
    if score >= 3.3:
        action = "challenge_assumption" if recommended_action == "challenge_assumption" else "increase_difficulty"
        return action, last_question.competency, _step_difficulty(current_diff, 1), True

    if has_misconception or score < 1.8:
        return "reduce_difficulty", last_question.competency, _step_difficulty(current_diff, -1), True

    if has_unsupported and verify_queue:
        return "verify_claim", last_question.competency, current_diff, True

    if has_missing:
        return "explore_missing", last_question.competency, current_diff, True

    if recommended_action in ("ask_example", "present_scenario", "probe_deeper"):
        return recommended_action, last_question.competency, current_diff, True

    return "probe_deeper", last_question.competency, current_diff, True


def update_state_after_assessment(
    state: Dict,
    *,
    question: InterviewQuestion,
    assessment: QuestionAssessment,
    next_action: str,
    next_competency: str,
    next_difficulty: str,
    is_followup: bool,
    elapsed_seconds: int,
    duration_minutes: int,
) -> Dict:
    """Update and return a new copy of adaptive_state (safe for SQLAlchemy JSON mutation)."""
    updated = dict(state)
    updated["coverage_snapshot"] = None

    cov = dict(updated.get("competency_coverage") or {})
    if not question.is_warmup:
        cov[question.competency] = cov.get(question.competency, 0) + 1
    updated["competency_coverage"] = cov

    # Accumulate knowledge profile without unbounded growth
    demo = list(updated.get("demonstrated_knowledge") or [])
    demo.extend(assessment.correct_concepts)
    updated["demonstrated_knowledge"] = list(dict.fromkeys(demo))[-20:]

    miss = list(updated.get("missing_concepts") or [])
    miss.extend(assessment.missing_concepts)
    updated["missing_concepts"] = list(dict.fromkeys(miss))[-20:]

    misc = list(updated.get("misconceptions") or [])
    misc.extend(assessment.misconceptions)
    updated["misconceptions"] = list(dict.fromkeys(misc))[-15:]

    # Track follow-up count
    if is_followup:
        updated["followup_count_on_current"] = int(updated.get("followup_count_on_current", 0)) + 1
    else:
        updated["followup_count_on_current"] = 0

    # Consume verification topic when we issue a verify_claim action
    if next_action == "verify_claim" and updated.get("topics_requiring_verification"):
        vq = list(updated["topics_requiring_verification"])
        vq.pop(0)
        updated["topics_requiring_verification"] = vq

    updated["current_competency"] = next_competency
    updated["current_difficulty"] = next_difficulty
    updated["last_action"] = next_action
    updated["remaining_seconds"] = max(0, duration_minutes * 60 - elapsed_seconds)
    return updated


def build_profile_context(profile: Optional[ExtractedProfile]) -> str:
    """Compact candidate profile context so prompts stay efficient and grounded."""
    if not profile:
        return "No resume uploaded."

    skills = ", ".join((profile.skills or [])[:20]) or "None listed"
    projects = []
    for p in (profile.projects or [])[:4]:
        if isinstance(p, dict):
            title = p.get("title", "Untitled")
            tech = ", ".join(p.get("technologies", [])[:6])
            impl = (p.get("implementation") or p.get("objective") or "")[:180]
            projects.append(f"  - {title} [{tech}]: {impl}")
    proj_block = "\n".join(projects) or "  - None extracted"
    claims = "; ".join((profile.claims_to_verify or [])[:5]) or "None flagged"
    return (
        f"Candidate Name: {profile.full_name}\n"
        f"Skills: {skills}\n"
        f"Projects:\n{proj_block}\n"
        f"Claims Requiring Verification: {claims}"
    )


def generate_next_question(
    *,
    session: InterviewSession,
    profile: Optional[ExtractedProfile],
    state: Dict,
    action_key: str,
    target_competency: str,
    target_difficulty: str,
    recent_history: List[Dict],
    last_assessment_summary: str = "",
) -> AIGeneratedQuestion:
    """Generate the next context-aware, non-repeating adaptive question via Gemini."""
    action_label = ADAPTIVE_ACTION_LABELS.get(action_key, action_key)
    asked_list = state.get("questions_already_asked") or []
    asked_block = "\n".join(f"  - {q[:160]}" for q in asked_list[-10:]) or "  - None yet"

    history_block = "\n".join(
        f"  Q ({h['competency']}): {h['question'][:180]}\n  A: {h['answer'][:220]}"
        for h in recent_history[-3:]
    ) or "  None yet."

    verify_next = ""
    if action_key == "verify_claim" and state.get("topics_requiring_verification"):
        verify_next = f"\nSpecific Resume Claim to Verify: {state['topics_requiring_verification'][0]}"

    academic_note = f"\nAcademic Level: {session.academic_level}" if session.academic_level else ""

    prompt = f"""Generate the next single interview question for this adaptive interview.

Interview Configuration:
- Category: {session.category}
- Subdomain: {session.subdomain}
- Target Role: {session.target_role}
- Experience Level: {session.experience_level}{academic_note}
- Preferred Language: {session.language}
- Job Description: {(session.job_description or 'None provided.')[:800]}

Candidate Profile:
{build_profile_context(profile)}

Adaptive Engine Directive (MANDATORY — obey this decision):
- Adaptive Action: {action_label} ({action_key})
- Target Competency: {target_competency}
- Target Difficulty: {target_difficulty}{verify_next}

Current State Evidence:
- Demonstrated Knowledge: {', '.join(state.get('demonstrated_knowledge', [])[-8:]) or 'None yet'}
- Missing Concepts: {', '.join(state.get('missing_concepts', [])[-8:]) or 'None yet'}
- Misconceptions Observed: {', '.join(state.get('misconceptions', [])[-6:]) or 'None yet'}
- Last Assessment Summary: {last_assessment_summary or 'First core question.'}

Recent Conversation History:
{history_block}

Questions Already Asked (DO NOT REPEAT):
{asked_block}

Requirements:
1. Ask ONE crisp, natural, realistic interview question aligned with {action_label}.
2. Choose an appropriate question_type (Resume-based, Project-based, Conceptual, Technical, Practical implementation, Problem-solving, Scenario-based, Skill verification, Counterfactual, Follow-up).
3. Provide a concise adaptive_rationale (1 sentence) explaining why this question was chosen.
4. Provide expected_concepts (brief comma-separated rubric concepts for backend evaluation — never shown to candidate).
"""

    q = gemini_service.generate_structured(
        role="interviewer",
        user_prompt=prompt,
        response_model=AIGeneratedQuestion,
        temperature=0.35,
    )
    # Enforce backend-chosen competency, difficulty & adaptive action label
    q.competency = target_competency
    q.difficulty = target_difficulty
    q.adaptive_action = action_label
    return q
