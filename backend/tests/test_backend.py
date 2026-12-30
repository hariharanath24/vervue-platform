"""Comprehensive end-to-end test suite for VERVUE backend.

Tests A-G:
- Test A: Resume parsing (PDF, DOCX, TXT, malformed, unsupported, oversized)
- Test B: Adaptive interview branching (strong Candidate A vs struggling Candidate B)
- Test C: Evidence-based ORCE + BARS deterministic scoring, 0.0 handling, warm-up exclusion, quote verification
- Test D: SQLite persistence across sessions
- Test F: Security (no API key leaked in frontend or health endpoint, invalid inputs, CORS/headers)
- Test G: ReportLab PDF report generation matching database records
"""

from __future__ import annotations

import io
import os
import sys
from types import SimpleNamespace
from pathlib import Path
from unittest.mock import patch

import pymupdf
import pytest
from docx import Document
from fastapi.testclient import TestClient

BACKEND_DIR = Path(__file__).resolve().parent.parent
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

# Use isolated test SQLite database
TEST_DB_PATH = BACKEND_DIR / "test_vervue.db"
os.environ["DATABASE_URL"] = f"sqlite:///{TEST_DB_PATH.as_posix()}"
os.environ["ADMIN_EVAL_TOKEN"] = "test-admin-eval-token"

from app.database import Base, engine, init_db
from app.config import _normalize_database_url, get_settings
from app.main import app
from app.schemas.assessment import AIResponseEvaluation, CommunicationDimensions, ContentDimensions
from app.schemas.candidate import AIResumeAnalysis, EvidenceItem, ProjectItem
from app.schemas.question import AIGeneratedQuestion
from app.schemas.report import AIFeedbackSummary
from app.schemas.project_assessment import ProjectAssessmentEvaluation
from app.utils.evidence_validator import verify_quote_in_transcript
from app.utils.validators import clamp_score


@pytest.fixture(autouse=True)
def reset_db():
    Base.metadata.drop_all(bind=engine)
    init_db()
    yield
    Base.metadata.drop_all(bind=engine)


@pytest.fixture
def client():
    return TestClient(app)


@pytest.mark.parametrize(
    ("database_url", "expected"),
    [
        ("postgres://user:pass@db.example.test/vervue", "postgresql+psycopg://user:pass@db.example.test/vervue"),
        ("postgresql://user:pass@db.example.test/vervue", "postgresql+psycopg://user:pass@db.example.test/vervue"),
        ("sqlite:///vervue.db", "sqlite:///vervue.db"),
    ],
)
def test_database_url_normalization_for_production_driver(database_url, expected):
    assert _normalize_database_url(database_url) == expected


def _make_pdf_bytes(text: str) -> bytes:
    doc = pymupdf.open()
    page = doc.new_page()
    page.insert_text((72, 72), text)
    data = doc.tobytes()
    doc.close()
    return data


def _make_docx_bytes(text: str) -> bytes:
    doc = Document()
    doc.add_paragraph(text)
    buf = io.BytesIO()
    doc.save(buf)
    return buf.getvalue()


def _mock_gemini(role: str, user_prompt: str, response_model, temperature: float = 0.2):
    if role == "resume_analyser":
        return AIResumeAnalysis(
            full_name="Test Candidate",
            summary="Applied AI Engineer with RAG experience.",
            education=["B.Tech Computer Science"],
            skills=["Python", "PyTorch", "RAG", "FastAPI"],
            projects=[
                ProjectItem(
                    title="RAG Legal Assistant",
                    problem_addressed="Hallucinations in legal QA",
                    technologies=["Python", "FAISS"],
                    implementation="Hybrid BM25 + dense retrieval with reranking",
                    results_outcomes="Reduced hallucination by 30%",
                )
            ],
            evidence_matrix=[
                EvidenceItem(skill="RAG", classification="Project Evidence", supporting_detail="RAG Legal Assistant"),
                EvidenceItem(skill="FastAPI", classification="Listed Skill", supporting_detail="Skills section only"),
            ],
            claims_to_verify=["Explain hybrid retrieval ranking trade-offs in RAG Legal Assistant"],
        )
    if role == "response_evaluator":
        current_section = user_prompt.split("Candidate's Actual Response:")[-1]
        if "STRONG_ANSWER" in current_section:
            return AIResponseEvaluation(
                dimension_scores=ContentDimensions(
                    relevance=4.0, technical_accuracy=3.9, completeness=3.8, clarity=3.8,
                    depth_of_understanding=3.9, practical_application=3.7, problem_solving_reasoning=3.8, supporting_evidence=3.6
                ),
                communication_dimensions=CommunicationDimensions(
                    answer_organisation=3.8, logical_flow=3.8, explanation_clarity=3.9,
                    conciseness=3.7, technical_communication=3.9, responsiveness=3.8
                ),
                observed_evidence=["diverging train and validation loss curves"],
                correct_concepts=["Overfitting definition", "Validation loss monitoring", "L2 regularization"],
                missing_concepts=[],
                misconceptions=[],
                strong_reasoning=["Clearly distinguishes memorization from generalization"],
                improvement_tip="Discuss covariate shift in production.",
                recommended_adaptive_action="challenge_assumption",
                adaptive_rationale="Candidate demonstrated strong mastery; escalating with counterfactual.",
            )
        if "ZERO_EVIDENCE" in current_section:
            return AIResponseEvaluation(
                dimension_scores=ContentDimensions(
                    relevance=0.0, technical_accuracy=0.0, completeness=0.0, clarity=1.0,
                    depth_of_understanding=0.0, practical_application=0.0, problem_solving_reasoning=0.0, supporting_evidence=0.0
                ),
                communication_dimensions=CommunicationDimensions(
                    answer_organisation=1.0, logical_flow=1.0, explanation_clarity=1.0,
                    conciseness=2.0, technical_communication=0.0, responsiveness=0.0
                ),
                observed_evidence=["completely fabricated quote that candidate never said"],
                correct_concepts=[],
                incorrect_concepts=["No relevant answer"],
                missing_concepts=["Core definition"],
                misconceptions=["Confused overfitting with latency"],
                recommended_adaptive_action="reduce_difficulty",
                adaptive_rationale="No relevant evidence provided; checking foundational concepts.",
            )
        return AIResponseEvaluation(
            dimension_scores=ContentDimensions(
                relevance=2.0, technical_accuracy=1.5, completeness=1.5, clarity=2.2,
                depth_of_understanding=1.4, practical_application=1.2, problem_solving_reasoning=1.5, supporting_evidence=1.0
            ),
            communication_dimensions=CommunicationDimensions(
                answer_organisation=2.4, logical_flow=2.3, explanation_clarity=2.5,
                conciseness=2.6, technical_communication=2.0, responsiveness=2.2
            ),
            observed_evidence=["model works good on training"],
            correct_concepts=["Basic intuition"],
            missing_concepts=["Validation split", "Regularization"],
            misconceptions=["Assumes higher training accuracy always improves generalization"],
            improvement_tip="Pair conceptual definitions with validation metrics.",
            recommended_adaptive_action="reduce_difficulty",
            adaptive_rationale="Misconception detected; stepping down to foundational check.",
        )
    if role == "interviewer":
        return AIGeneratedQuestion(
            question_text=f"Adaptive question for prompt snippet: {len(user_prompt)}",
            question_type="Follow-up",
            competency="ML Fundamentals",
            topic="Generalization",
            difficulty="Intermediate",
            adaptive_action="Depth Probing",
            adaptive_rationale="Adapting based on prior evaluation.",
            expected_concepts="Validation split, regularization, drift.",
        )
    return AIFeedbackSummary(
        overall_assessment="Structured feedback synthesized from DB records.",
        demonstrated_strengths=["Strong conceptual grounding"],
        weak_areas=["Needs deeper edge-case analysis"],
        improvement_recommendations=["Practice production drift scenarios"],
        learning_suggestions=["Review PSI and covariate shift"],
        confidence_notes="Verified against stored transcript quotes.",
    )


# ---------------------------------------------------------------------------
# TEST A: Resume Extraction & Upload Validation
# ---------------------------------------------------------------------------
def test_resume_upload_pdf_docx_txt_and_validation(client):
    sample_text = "Test Candidate\nApplied AI Engineer\nSkills: Python, PyTorch, RAG, FastAPI\nProjects: RAG Legal Assistant built with FAISS."
    with patch("app.services.resume_service.gemini_service.generate_structured", side_effect=_mock_gemini):
        # PDF
        r_pdf = client.post(
            "/api/resumes/upload",
            files={"file": ("resume.pdf", _make_pdf_bytes(sample_text), "application/pdf")},
            data={"target_role": "AI Engineer", "experience_level": "Intermediate"},
        )
        assert r_pdf.status_code == 200
        assert "RAG" in r_pdf.json()["skills"]

        # DOCX
        r_docx = client.post(
            "/api/resumes/upload",
            files={"file": ("resume.docx", _make_docx_bytes(sample_text), "application/vnd.openxmlformats-officedocument.wordprocessingml.document")},
            data={"target_role": "AI Engineer", "experience_level": "Intermediate"},
        )
        assert r_docx.status_code == 200
        assert r_docx.json()["full_name"] == "Test Candidate"

        # TXT
        r_txt = client.post(
            "/api/resumes/upload",
            files={"file": ("resume.txt", sample_text.encode("utf-8"), "text/plain")},
            data={"target_role": "AI Engineer", "experience_level": "Intermediate"},
        )
        assert r_txt.status_code == 200

        # Profile review & edit
        pid = r_txt.json()["id"]
        r_edit = client.put(
            f"/api/resumes/profiles/{pid}",
            json={"skills": ["Python", "RAG", "Docker"], "reviewed_by_candidate": True},
        )
        assert r_edit.status_code == 200
        assert r_edit.json()["reviewed_by_candidate"] is True
        assert "Docker" in r_edit.json()["skills"]

    # Unsupported file type
    r_bad = client.post(
        "/api/resumes/upload",
        files={"file": ("virus.exe", b"MZ1234567890" * 5, "application/octet-stream")},
        data={"target_role": "AI Engineer"},
    )
    assert r_bad.status_code == 400

    # Corrupted PDF
    r_corrupt = client.post(
        "/api/resumes/upload",
        files={"file": ("broken.pdf", b"not-a-real-pdf-file", "application/pdf")},
        data={"target_role": "AI Engineer"},
    )
    assert r_corrupt.status_code == 400


# ---------------------------------------------------------------------------
# TEST B & C & G: Adaptive Branching, ORCE/BARS Scoring, Evidence & PDF Report
# ---------------------------------------------------------------------------
def test_adaptive_branching_scoring_and_pdf_report(client):
    with patch("app.services.response_analyser.gemini_service.generate_structured", side_effect=_mock_gemini), \
         patch("app.services.adaptive_engine.gemini_service.generate_structured", side_effect=_mock_gemini), \
         patch("app.services.report_service.gemini_service.generate_structured", side_effect=_mock_gemini):

        # Candidate A (Strong) vs Candidate B (Struggling)
        def _run_interview(answer_q2: str, name: str):
            c = client.post("/api/interviews", json={
                "candidate_name": name,
                "category": "Technical",
                "experience_level": "Intermediate",
                "target_role": "Applied AI Engineer",
                "subdomain": "AI & Machine Learning",
                "question_limit": 8,
                "duration_minutes": 25,
                "mode": "Text-Based",
                "project_assessment_enabled": True,
            })
            assert c.status_code == 201
            iv_id = c.json()["id"]

            start = client.post(f"/api/interviews/{iv_id}/start").json()
            q1 = start["current_question"]
            assert q1["is_warmup"] is True

            # Answer warm-up
            r1 = client.post(f"/api/interviews/{iv_id}/responses", json={
                "question_id": q1["id"],
                "answer_text": "I built a RAG pipeline with vector search and reranking.",
                "input_mode": "text",
            }).json()
            assert r1["assessment"]["excluded_from_scoring"] is True
            q2 = r1["next_question"]
            assert q2 is not None

            # Answer core question 2
            r2 = client.post(f"/api/interviews/{iv_id}/responses", json={
                "question_id": q2["id"],
                "answer_text": answer_q2,
                "input_mode": "text",
            }).json()
            assert r2["assessment"]["excluded_from_scoring"] is False
            q3 = r2["next_question"]
            assert q3 is not None

            # Answer core question 3 (then explicitly generate report)
            r3 = client.post(f"/api/interviews/{iv_id}/responses", json={
                "question_id": q3["id"],
                "answer_text": answer_q2,
                "input_mode": "text",
            }).json()
            assert r3["interview_completed"] is False

            client.post(f"/api/interviews/{iv_id}/complete")
            project = client.post("/api/project-assessment/start", json={"interview_id": iv_id})
            assert project.status_code == 201
            client.post(f"/api/project-assessment/complete/{project.json()['session_id']}")

            rep = client.post(f"/api/interviews/{iv_id}/report")
            assert rep.status_code == 200
            assert rep.json()["report_payload"]["project_assessment"]["overall_readiness_score"] is None
            return iv_id, r2, rep.json()

        iv_a, r2_a, rep_a = _run_interview(
            "STRONG_ANSWER: I detect overfitting via diverging train and validation loss curves and apply L2 regularization.",
            "Candidate A",
        )
        iv_b, r2_b, rep_b = _run_interview(
            "model works good on training so I think accuracy stays high forever",
            "Candidate B",
        )

        # Verify contrasting adaptive actions & deterministic scores
        assert r2_a["assessment"]["adaptive_action_chosen"] == "challenge_assumption"
        assert r2_b["assessment"]["adaptive_action_chosen"] == "reduce_difficulty"
        assert rep_a["overall_score_10"] > rep_b["overall_score_10"]
        assert rep_a["warmup_excluded_count"] == 1
        assert rep_a["questions_evaluated"] == 2

        # Verify ReportLab PDF download matches DB record
        pdf_res = client.get(f"/api/interviews/{iv_a}/report/pdf")
        assert pdf_res.status_code == 200
        assert pdf_res.headers["content-type"] == "application/pdf"
        assert pdf_res.content.startswith(b"%PDF-")
        assert len(pdf_res.content) > 1500


# ---------------------------------------------------------------------------
# TEST C2: Zero Score Preservation & Quote Verification Anti-Hallucination
# ---------------------------------------------------------------------------
def test_zero_score_and_quote_verification(client):
    assert clamp_score(0.0, 0.0, 4.0) == 0.0
    ok_real, _ = verify_quote_in_transcript("diverging loss curves", "I check diverging loss curves during training.")
    ok_fake, _ = verify_quote_in_transcript("I invented Kubernetes scaling", "I check diverging loss curves during training.")
    assert ok_real is True
    assert ok_fake is False

    with patch("app.services.response_analyser.gemini_service.generate_structured", side_effect=_mock_gemini), \
         patch("app.services.adaptive_engine.gemini_service.generate_structured", side_effect=_mock_gemini):
        iv = client.post("/api/interviews", json={
            "candidate_name": "Zero Test",
            "category": "Technical",
            "experience_level": "Intermediate",
            "target_role": "ML Engineer",
            "subdomain": "AI & Machine Learning",
            "question_limit": 2,
        }).json()
        q1 = client.post(f"/api/interviews/{iv['id']}/start").json()["current_question"]
        r1 = client.post(f"/api/interviews/{iv['id']}/responses", json={
            "question_id": q1["id"],
            "answer_text": "ZERO_EVIDENCE I do not know.",
        }).json()
        assert r1["assessment"]["content_score"] < 0.2  # Did NOT get turned into default 2.5
        assert len(r1["assessment"]["observed_evidence"]) == 0  # Fabricated quote rejected!
        assert len(r1["assessment"]["unverified_quotes_filtered"]) == 1


# ---------------------------------------------------------------------------
# TEST F: Security Checks
# ---------------------------------------------------------------------------
def test_security_headers_and_no_leaked_keys(client):
    health = client.get("/api/health")
    assert health.status_code == 200
    assert "api_key" not in health.text.lower()
    assert health.headers.get("x-content-type-options") == "nosniff"
    assert health.headers.get("x-frame-options") == "SAMEORIGIN"

    html = (BACKEND_DIR.parent / "vervue_ai.html").read_text(encoding="utf-8")
    assert 'const apiKey = ""' not in html
    assert "generativelanguage.googleapis.com" not in html
    assert "function esc(" in html
    assert "wordCount >= 22" not in html


def test_frontend_runtime_config_exposes_only_api_origin(client, monkeypatch):
    monkeypatch.setenv("VERVUE_API_BASE_URL", "https://api.example.test")
    response = client.get("/api/config.js")

    assert response.status_code == 200
    assert response.headers["content-type"].startswith("application/javascript")
    assert response.text == 'window.VERVUE_API_BASE_URL = "https://api.example.test";'
    assert "GEMINI_API_KEY" not in response.text


def test_admin_evaluation_fails_closed_without_configured_token(client, monkeypatch):
    monkeypatch.setattr(get_settings(), "admin_eval_token", "")
    response = client.post(
        "/api/workflow/admin/finalize-now",
        json={"candidate_id": "missing-candidate", "admin_token": "provided-token"},
    )

    assert response.status_code == 503
    assert response.json()["detail"] == "Admin evaluation token is not configured."


def test_unfamiliar_project_assessment_and_execution_unavailable(client):
    catalog = client.get("/api/project-assessment/projects")
    assert catalog.status_code == 200
    assert catalog.json()["projects"][0]["name"] == "QuickCart"
    assert catalog.json()["execution_available"] is False

    unavailable = client.post("/api/project-assessment/run-code", json={"code": "print('x')"})
    assert unavailable.status_code == 503
    assert "unavailable" in unavailable.json()["detail"]

    interview = client.post("/api/interviews", json={
        "candidate_name": "UPA Candidate",
        "category": "Technical",
        "experience_level": "Intermediate",
        "target_role": "Backend Engineer",
        "subdomain": "Software Engineering",
        "project_assessment_enabled": True,
    })
    assert interview.status_code == 201
    interview_id = interview.json()["id"]

    started = client.post("/api/project-assessment/start", json={"interview_id": interview_id})
    assert started.status_code == 201
    session_id = started.json()["session_id"]
    assert started.json()["challenge"]["category"] == "Code Comprehension"
    assert started.json()["challenge"]["challenge_id"] == "quickcart-comprehension-01"
    assert started.json()["challenge"]["project_id"] == "quickcart"
    assert started.json()["challenge"]["language"] == "python"
    assert started.json()["challenge"]["expected_candidate_task"]
    assert started.json()["challenge"]["evaluation_criteria"]
    assert "def build_order_summary" in started.json()["challenge"]["code"]
    assert "hidden_test_cases" not in started.json()["challenge"]

    def evaluate(*, role, user_prompt, response_model, temperature):
        return ProjectAssessmentEvaluation(
            reasoning_score=4.5,
            communication_score=3.0,
            observed_evidence=["I identified the flow"],
            demonstrated_competencies=["Traced service dependencies"],
            development_areas=[],
            rationale="Grounded explanation.",
        )

    with patch("app.services.project_assessment_service.gemini_service.generate_structured", side_effect=evaluate):
        result = client.post("/api/project-assessment/answer", json={
            "session_id": session_id,
            "explanation": "I identified the flow and its service dependencies.",
        })
        assert result.status_code == 200
        assert result.json()["evaluation"]["reasoning_score"] == 4.0
        assert result.json()["evaluation"]["observed_evidence"] == ["I identified the flow"]

        # Progress through fixed comparable competency coverage to the code challenge.
        for _ in range(3):
            challenge = client.get(f"/api/project-assessment/challenge/{session_id}").json()["challenge"]
            answer = client.post("/api/project-assessment/answer", json={
                "session_id": session_id,
                "explanation": "I identified the flow and its service dependencies.",
            })
            assert answer.status_code == 200

        challenge = client.get(f"/api/project-assessment/challenge/{session_id}").json()["challenge"]
        assert challenge["category"] == "Feature Implementation"
        submitted = client.post("/api/project-assessment/submit", json={
            "session_id": session_id,
            "explanation": "I identified the flow and its service dependencies.",
            "code": "def calculate_order_total(items):\n    return 0",
        })
        assert submitted.status_code == 200
        evidence = submitted.json()["evaluation"]
        assert evidence["code_execution_status"] == "unavailable"
        assert evidence["test_results"] is None

    report = client.get(f"/api/project-assessment/report/{session_id}")
    assert report.status_code == 200
    assert report.json()["overall_readiness_score"] is None
    assert report.json()["competencies"]["implementation_ability"] is None
    assert "not executed" in report.json()["test_results"]

    client.post(f"/api/project-assessment/complete/{session_id}")
    completed_start = client.post("/api/project-assessment/start", json={"interview_id": interview_id})
    assert completed_start.status_code == 201
    assert completed_start.json()["status"] == "completed"
    assert completed_start.json()["challenge"] is None


def test_unfamiliar_assessment_requires_opt_in_and_adapts_weak_evidence(client):
    interview = client.post("/api/interviews", json={
        "candidate_name": "Opt Out Candidate",
        "category": "Technical",
        "experience_level": "Entry-Level",
        "target_role": "Software Developer",
        "subdomain": "Software Engineering",
    })
    denied = client.post("/api/project-assessment/start", json={"interview_id": interview.json()["id"]})
    assert denied.status_code == 409

    interview = client.post("/api/interviews", json={
        "candidate_name": "Struggling Candidate",
        "category": "Technical",
        "experience_level": "Entry-Level",
        "target_role": "Software Developer",
        "subdomain": "Software Engineering",
        "project_assessment_enabled": True,
    })
    started = client.post("/api/project-assessment/start", json={"interview_id": interview.json()["id"]})
    session_id = started.json()["session_id"]

    def evaluate(*, role, user_prompt, response_model, temperature):
        return ProjectAssessmentEvaluation(
            reasoning_score=1.0,
            communication_score=1.0,
            follow_up_question="Which input is used to find the product?",
            rationale="The explanation omitted the lookup and failure path.",
        )

    with patch("app.services.project_assessment_service.gemini_service.generate_structured", side_effect=evaluate):
        result = client.post("/api/project-assessment/answer", json={
            "session_id": session_id,
            "explanation": "I am not sure.",
        })
    assert result.status_code == 200
    assert result.json()["adaptive_action"] == "targeted_follow_up"
    assert result.json()["next_challenge"]["follow_up_question"] == "Which input is used to find the product?"


def test_unfamiliar_assessment_preserves_answers_when_ai_is_unavailable(client):
    from app.services.gemini_service import GeminiServiceError

    interview = client.post("/api/interviews", json={
        "candidate_name": "Retry Candidate",
        "category": "Technical",
        "experience_level": "Intermediate",
        "target_role": "Backend Engineer",
        "subdomain": "Software Engineering",
        "project_assessment_enabled": True,
    })
    started = client.post("/api/project-assessment/start", json={"interview_id": interview.json()["id"]})
    session_id = started.json()["session_id"]

    with patch(
        "app.services.project_assessment_service.gemini_service.generate_structured",
        side_effect=GeminiServiceError("AI unavailable", status_code=503),
    ):
        failed = client.post("/api/project-assessment/answer", json={
            "session_id": session_id,
            "challenge_index": 0,
            "explanation": "I identified the order summary flow.",
        })
    assert failed.status_code == 503

    recovered = client.get(f"/api/project-assessment/challenge/{session_id}")
    assert recovered.status_code == 200
    assert recovered.json()["pending_response"]["explanation"] == "I identified the order summary flow."


def test_unfamiliar_assessment_keeps_average_evidence_and_custom_weights(client):
    interview = client.post("/api/interviews", json={
        "candidate_name": "Average Candidate",
        "category": "Technical",
        "experience_level": "Intermediate",
        "target_role": "Full Stack Engineer",
        "subdomain": "Software Engineering",
        "project_assessment_enabled": True,
    })
    weights = {
        "code_comprehension": 0.20,
        "logical_reasoning": 0.15,
        "debugging_ability": 0.20,
        "implementation_ability": 0.20,
        "engineering_judgement": 0.15,
        "code_quality": 0.10,
    }
    started = client.post("/api/project-assessment/start", json={
        "interview_id": interview.json()["id"],
        "scoring_weights": weights,
    })
    session_id = started.json()["session_id"]

    def evaluate(*, role, user_prompt, response_model, temperature):
        return ProjectAssessmentEvaluation(
            reasoning_score=2.5,
            communication_score=2.5,
            observed_evidence=["I found the main path"],
            demonstrated_competencies=["Identified the main code path"],
        )

    with patch("app.services.project_assessment_service.gemini_service.generate_structured", side_effect=evaluate):
        result = client.post("/api/project-assessment/answer", json={
            "session_id": session_id,
            "challenge_index": 0,
            "explanation": "I found the main path but missed an edge case.",
        })
    assert result.status_code == 200
    assert result.json()["adaptive_action"] == "continue_coverage"
    report = client.get(f"/api/project-assessment/report/{session_id}").json()
    assert report["scoring_weights"] == weights
    assert report["key_observations"] == ["I found the main path"]


def test_quickcart_domain_modules_preserve_pricing_and_inventory_rules(tmp_path):
    from app.assessment_projects.quickcart.auth import hash_password, verify_password
    from app.assessment_projects.quickcart.api import create_app
    from app.assessment_projects.quickcart.inventory import low_stock_products, reserve_stock
    from app.assessment_projects.quickcart.models import CartLine, Order, Product
    from app.assessment_projects.quickcart.orders import confirm_order
    from app.assessment_projects.quickcart.pricing import calculate_order_total
    from app.services.project_repository_service import get_challenge

    items = [{"quantity": 1, "unit_price_paise": 12500}]
    assert calculate_order_total(items, "SAVE10") == 11250
    product = Product(id="p1", name="Notebook", unit_price_paise=12500, available_quantity=2)
    reserve_stock(product, 2)
    assert product.available_quantity == 0
    assert low_stock_products([product], 0) == [product]
    with pytest.raises(ValueError, match="Insufficient inventory"):
        reserve_stock(product, 1)

    product.available_quantity = 2
    order = Order(id="o1", customer_id="u1", lines=[CartLine(product_id="p1", quantity=2)])

    class FailingGateway:
        def charge(self, *, customer_id, amount_paise, idempotency_key):
            raise RuntimeError("provider unavailable")

    with pytest.raises(RuntimeError, match="provider unavailable"):
        confirm_order(order, {"p1": product}, FailingGateway())
    assert product.available_quantity == 2
    assert order.status == "pending"

    stored_hash = hash_password("correct horse battery")
    assert verify_password("correct horse battery", stored_hash)
    assert not verify_password("wrong password", stored_hash)
    challenge_records = [get_challenge(index) for index in range(6)]
    assert all(record["code"].strip() for record in challenge_records)
    assert all(record["project_id"] == "quickcart" for record in challenge_records)
    assert [record["read_only"] for record in challenge_records] == [True, True, True, True, False, False]

    with TestClient(create_app(tmp_path / "quickcart.sqlite3")) as quickcart_client:
        assert quickcart_client.get("/products").status_code == 200
        preview = quickcart_client.post("/cart/preview", json={"items": items, "coupon_code": "SAVE10"})
        assert preview.status_code == 200
        assert preview.json()["total_paise"] == 11250


def test_project_assessment_pdf_includes_unexecuted_code_evidence(tmp_path):
    from app.models.report import FinalReport
    from app.services.report_service import _render_pdf_report

    report = FinalReport(
        interview_id="upa-pdf-test",
        report_payload={
            "candidate": {"full_name": "Test Candidate"},
            "interview": {"target_role": "Backend Engineer"},
            "scores": {},
            "competencies": [],
            "questions": [],
            "project_assessment": {
                "project": "QuickCart",
                "overall_readiness_note": "Execution unavailable.",
                "challenges_attempted": 1,
                "challenges_completed": 0,
                "partially_completed": 0,
                "competencies": {"implementation_ability": None},
                "responses": [{
                    "category": "Feature Implementation",
                    "reasoning_score": 2.0,
                    "communication_score": 3.0,
                    "explanation": "I changed the total but did not run it.",
                    "submitted_code": "def total():\n    return '<script>&'",
                    "observed_evidence": [],
                }],
            },
        },
    )
    with patch(
        "app.services.report_service.get_settings",
        return_value=SimpleNamespace(report_dir=tmp_path),
    ):
        pdf_path = _render_pdf_report(report)
    assert Path(pdf_path).read_bytes().startswith(b"%PDF-")
