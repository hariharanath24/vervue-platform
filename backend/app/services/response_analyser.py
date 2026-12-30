"""Response Analysis Engine evaluating answers independently on content & communication."""

from __future__ import annotations

from app.models.interview import InterviewSession
from app.models.question import InterviewQuestion
from app.schemas.assessment import AIResponseEvaluation
from app.services.frameworks import get_bars_anchor_text
from app.services.gemini_service import gemini_service


def analyze_candidate_response(
    *,
    session: InterviewSession,
    question: InterviewQuestion,
    answer_text: str,
    recent_history: list[dict],
) -> AIResponseEvaluation:
    """Evaluate a candidate's response against the actual question and competency framework."""
    bars_anchors = get_bars_anchor_text(session.experience_level)

    history_snippet = ""
    if recent_history:
        formatted = []
        for turn in recent_history[-3:]:
            formatted.append(
                f"- Q ({turn.get('competency', '')}): {turn.get('question', '')[:180]}\n"
                f"  A: {turn.get('answer', '')[:240]}"
            )
        history_snippet = "\n".join(formatted)

    academic_note = (
        f"\nAcademic Level: {session.academic_level}" if session.academic_level else ""
    )
    entry_level_note = (
        "\nIMPORTANT: Candidate is Entry-Level. Do NOT penalize lack of formal management experience."
        if session.experience_level == "Entry-Level"
        else ""
    )

    prompt = f"""Evaluate the candidate's response strictly using ORCE (Observe, Record, Classify, Evaluate) and BARS (0.0–4.0 scale).

Interview Context:
- Category: {session.category}
- Subdomain: {session.subdomain}
- Target Role: {session.target_role}
- Experience Level: {session.experience_level}{academic_note}
- Current Competency: {question.competency}
- Current Difficulty: {question.difficulty}
- Is Warm-Up Question: {question.is_warmup}{entry_level_note}

BARS Anchors for {session.experience_level}:
{bars_anchors}

Recent Conversation Context:
{history_snippet or "None (first question)."}

Question Asked:
"{question.question_text}"

Expected Core Concepts (reference only):
{question.expected_concepts or "Evaluate based on industry standards for the role and level."}

Candidate's Actual Response:
"{answer_text}"

Instructions:
1. Score each of the 8 CONTENT dimensions (0.0 to 4.0): relevance, technical_accuracy, completeness, clarity, depth_of_understanding, practical_application, problem_solving_reasoning, supporting_evidence.
   - 0.0 is valid if completely irrelevant, wrong, or blank of substance.
   - Do NOT confuse length with correctness. A concise, accurate answer deserves a high score.
2. Score each of the 6 COMMUNICATION dimensions independently (0.0 to 4.0): answer_organisation, logical_flow, explanation_clarity, conciseness, technical_communication, responsiveness.
   - Never penalize accent, regional phrasing, or nervousness.
3. observed_evidence: Copy 1 to 3 SHORT exact VERBATIM quotes directly from the candidate's actual response above. If none support a claim, leave empty.
4. Identify correct_concepts, incorrect_concepts, missing_concepts, misconceptions, unsupported_claims, strong_reasoning, weak_reasoning, evidence_of_practical_understanding.
5. Recommend the best next adaptive action from:
   probe_deeper | increase_difficulty | reduce_difficulty | verify_claim | ask_example | present_scenario | challenge_assumption | explore_missing | move_competency
   with a concise adaptive_rationale explaining why.
"""

    return gemini_service.generate_structured(
        role="response_evaluator",
        user_prompt=prompt,
        response_model=AIResponseEvaluation,
        temperature=0.1,
    )
