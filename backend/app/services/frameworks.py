"""Structured assessment frameworks, dynamic subdomains, and BARS anchors."""

from __future__ import annotations

from typing import Dict, List

SUBDOMAINS_BY_CATEGORY: Dict[str, List[str]] = {
    "HR": [
        "Competency-Based Interviewing (CBI)",
        "STAR / STAR-L Behavioural",
        "Situational Interviewing",
        "Strengths-Based Assessment",
        "Culture & Values Alignment",
    ],
    "Technical": [
        "AI & Machine Learning",
        "Applied AI & LLM Engineering",
        "Coding & DSA",
        "Software Engineering",
        "System Design & Scalability",
        "MLOps",
        "Data Engineering",
        "Cloud & DevOps",
    ],
    "Managerial": [
        "Leadership & CCAR",
        "Team Performance & Delegation",
        "Stakeholder Management",
        "Strategic Decision-Making",
        "Conflict & Change Management",
        "Situational Role-play",
    ],
    "Academic": [
        "Research Proposal Defence",
        "Research Methodology Assessment",
        "Holistic Academic Review",
        "Academic Readiness Assessment",
        "Research Vision / Chalk Talk",
    ],
}

ACADEMIC_LEVELS: List[str] = [
    "Coursework Master's",
    "Research Master's",
    "PhD",
    "Postdoctoral",
    "Faculty / Research Scientist",
]

EXPERIENCE_LEVELS: List[str] = ["Entry-Level", "Intermediate", "Senior"]
INTERVIEW_MODES: List[str] = ["Voice-to-Voice", "Text-Based"]
SUPPORTED_LANGUAGES: List[Dict[str, str]] = [
    {"code": "en-US", "label": "English (US)"},
    {"code": "en-GB", "label": "English (UK)"},
    {"code": "en-IN", "label": "English (India)"},
]

# Structured competencies per category/subdomain (ensures comparable coverage)
COMPETENCIES_MAP: Dict[str, List[str]] = {
    "HR": [
        "Communication & Responsiveness",
        "Teamwork & Individual Contribution",
        "Problem-Solving & Adaptability",
        "Accountability & Ownership",
        "Conflict Resolution",
        "Decision-Making & Learning Agility",
        "Self-Awareness & Leadership Potential",
    ],
    "Technical:Coding & DSA": [
        "Problem Understanding & Requirements",
        "Algorithm & Data Structure Selection",
        "Correctness & Edge Cases",
        "Time & Space Complexity Analysis",
        "Testing & Debugging Strategy",
    ],
    "Technical:Software Engineering": [
        "OOP & Software Design",
        "DBMS & Data Modeling",
        "APIs, OS & Computer Networks",
        "Debugging & Reliability",
        "System Design & Scalability",
    ],
    "Technical:AI & Machine Learning": [
        "ML Fundamentals & Bias-Variance",
        "Mathematics, Statistics & Evaluation",
        "Data Preprocessing & Feature Engineering",
        "Model Training, Optimization & Overfitting",
        "Production Deployment & Drift Monitoring",
    ],
    "Technical:Applied AI & LLM Engineering": [
        "Prompt Engineering & Grounding",
        "Embeddings & Vector Databases",
        "RAG Architecture & Retrieval Quality",
        "Fine-Tuning vs. RAG Trade-offs",
        "AI Agents & LLM Evaluation",
    ],
    "Technical": [
        "Core Technical Foundations",
        "Practical Implementation & Architecture",
        "Problem-Solving & Debugging",
        "Trade-offs, Optimization & Scalability",
        "Verification & Edge Cases",
    ],
    "Managerial": [
        "Leadership & Influence",
        "Delegation & Team Performance",
        "Decision-Making & Strategy",
        "Conflict & Stakeholder Management",
        "Accountability & Resource Management",
    ],
    "Academic": [
        "Subject Knowledge & Foundations",
        "Critical Thinking & Research Gaps",
        "Research Methodology & Rigor",
        "Feasibility, Originality & Ethics",
        "Ability to Defend Research Decisions",
    ],
}

BARS_LEVELS: Dict[int, str] = {
    1: "Insufficient Evidence",
    2: "Basic / Partially Demonstrated",
    3: "Competent",
    4: "Strong and Detailed",
}

BARS_ANCHORS: Dict[str, Dict[int, str]] = {
    "Entry-Level": {
        1: "Provides vague, incorrect, or unsupported statements with no verifiable concept or example.",
        2: "Shows emerging familiarity with core concepts; partially explains reasoning with minor gaps.",
        3: "Correctly explains foundational concepts and connects them to coursework, projects, or structured examples.",
        4: "Demonstrates strong clarity, accurate reasoning, edge-case awareness, and proactive learning depth.",
    },
    "Intermediate": {
        1: "Unable to accurately explain core principles or provides conflicting/misconceived reasoning.",
        2: "Covers high-level ideas accurately but misses practical implementation details or trade-offs.",
        3: "Demonstrates solid practical understanding, clear trade-off reasoning, and verifiable evidence.",
        4: "Provides deep, structured, production-aware reasoning with concrete metrics, risks, and alternatives.",
    },
    "Senior": {
        1: "Fails to demonstrate strategic or technical depth expected for autonomous ownership.",
        2: "Addresses routine aspects competently but lacks architectural trade-offs, scalability, or failure analysis.",
        3: "Demonstrates end-to-end ownership, strong trade-off evaluation, and measurable real-world outcomes.",
        4: "Exhibits exceptional rigor, systems-level thinking, counterfactual resilience, and clear leadership evidence.",
    },
}

ADAPTIVE_ACTION_LABELS: Dict[str, str] = {
    "probe_deeper": "Depth Probing",
    "increase_difficulty": "Difficulty Escalation",
    "reduce_difficulty": "Foundational Verification",
    "verify_claim": "Resume Claim Verification",
    "ask_example": "Practical Example Probe",
    "present_scenario": "Scenario Challenge",
    "challenge_assumption": "Counterfactual Challenge",
    "explore_missing": "Missing Concept Probe",
    "move_competency": "Competency Transition",
    "warmup": "Warm-Up",
}


def get_competencies_for_session(category: str, subdomain: str) -> List[str]:
    key = f"{category}:{subdomain}"
    if key in COMPETENCIES_MAP:
        return list(COMPETENCIES_MAP[key])
    return list(COMPETENCIES_MAP.get(category, COMPETENCIES_MAP["Technical"]))


def score_to_bars(score: float) -> tuple[int, str]:
    """Deterministically map a numeric score (0.0–4.0) to BARS level (1–4)."""
    if score < 1.5:
        return 1, BARS_LEVELS[1]
    if score < 2.5:
        return 2, BARS_LEVELS[2]
    if score < 3.4:
        return 3, BARS_LEVELS[3]
    return 4, BARS_LEVELS[4]


def get_bars_anchor_text(experience_level: str) -> str:
    anchors = BARS_ANCHORS.get(experience_level, BARS_ANCHORS["Intermediate"])
    return "\n".join(f"Level {lvl} ({BARS_LEVELS[lvl]}): {desc}" for lvl, desc in anchors.items())
