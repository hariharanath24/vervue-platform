"""Comprehensive tests for AI Project Deep-Dive, Delayed Evaluation & Unified Candidate Intelligence Engine."""

from __future__ import annotations

import io
import os
import sys
import zipfile
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest.mock import patch

import pymupdf
import pytest
from fastapi.testclient import TestClient

BACKEND_DIR = Path(__file__).resolve().parent.parent
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

TEST_DB_PATH = BACKEND_DIR / "test_dd_intel.db"
os.environ["DATABASE_URL"] = f"sqlite:///{TEST_DB_PATH.as_posix()}"
os.environ["ADMIN_EVAL_TOKEN"] = "test-admin-eval-token"

from app.config import get_settings
from app.database import Base, SessionLocal, engine, init_db
from app.main import app
from app.models.assessment import QuestionAssessment
from app.models.candidate import Candidate
from app.models.deep_dive import DeepDiveEvaluationSchedule
from app.models.interview import InterviewSession
from app.models.project_assessment import ProjectAssessmentSession
from app.models.question import InterviewQuestion
from app.models.response import CandidateResponse
from app.schemas.deep_dive import (
    AIDeepDiveEvaluation,
    AIDeepDiveQuestion,
    AIProjectAnalysisProfile,
    ProjectEvidenceRef,
    ProjectModuleItem,
)
from app.services.deep_dive_service import process_due_evaluations

FORBIDDEN_TERMS = ("bayesian", "bayes", "prior", "likelihood", "posterior")


@pytest.fixture(autouse=True)
def reset_db():
    Base.metadata.drop_all(bind=engine)
    init_db()
    yield
    Base.metadata.drop_all(bind=engine)


@pytest.fixture
def client():
    return TestClient(app)


def _make_sample_zip() -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as zf:
        zf.writestr("README.md", "# SmartTask API\nBuilt with FastAPI and SQLite for task tracking.")
        zf.writestr("app/main.py", "from fastapi import FastAPI\napp = FastAPI()\n@app.get('/tasks')\ndef list_tasks():\n    try:\n        return []\n    except Exception:\n        return []\n")
        zf.writestr("../evil_path.py", "print('should be ignored by zip-slip guard')")
    return buf.getvalue()


def _create_completed_round(db, candidate_id: str, category: str, content_score: float, comm_score: float = 3.5, competency: str = "Technical Knowledge & Foundations", misconception: bool = False):
    iv = InterviewSession(
        candidate_id=candidate_id,
        category=category,
        experience_level="Intermediate",
        target_role="Applied AI Engineer",
        subdomain="AI & Machine Learning",
        status="completed",
        completed_at=datetime.now(timezone.utc),
    )
    db.add(iv)
    db.flush()
    q = InterviewQuestion(
        interview_id=iv.id,
        sequence_number=2,
        is_warmup=False,
        question_text=f"Explain {competency}",
        competency=competency,
    )
    db.add(q)
    db.flush()
    r = CandidateResponse(
        interview_id=iv.id,
        question_id=q.id,
        answer_text="Detailed candidate response explaining architecture, trade-offs, and debugging steps.",
    )
    db.add(r)
    db.flush()
    qa = QuestionAssessment(
        interview_id=iv.id,
        question_id=q.id,
        response_id=r.id,
        competency=competency,
        is_warmup=False,
        excluded_from_scoring=False,
        content_score=content_score,
        communication_score=comm_score,
        bars_level=3 if content_score >= 2.5 else 2,
        bars_label="Competent" if content_score >= 2.5 else "Basic",
        observed_evidence=["Detailed candidate response"],
        correct_concepts=["Architecture clarity"] if content_score >= 2.5 else [],
        missing_concepts=["Edge cases"] if content_score < 2.5 else [],
        misconceptions=["Confused caching with locking"] if misconception else [],
    )
    db.add(qa)
    db.commit()
    return iv


def _mock_dd_gemini(role: str, user_prompt: str, response_model, temperature: float = 0.2):
    if response_model is AIProjectAnalysisProfile:
        return AIProjectAnalysisProfile(
            project_overview="Task tracking API built with FastAPI.",
            technical_stack=["Python", "FastAPI", "SQLite"],
            architecture_summary="Single-service REST API exposing /tasks.",
            major_modules=[ProjectModuleItem(name="app/main.py", purpose="REST endpoint handler", evidence_files=["app/main.py"])],
            verified_technologies=["FastAPI", "Python"],
            unverified_claims=["Kubernetes autoscaling"],
            evidence_references=[ProjectEvidenceRef(file_path="app/main.py", observation="Defines GET /tasks with try/except", category="API")],
            areas_requiring_clarification=["Why no persistence layer is wired yet"],
        )
    if response_model is AIDeepDiveQuestion:
        return AIDeepDiveQuestion(
            area="A. Project Understanding",
            competency="Project understanding",
            question_text="In app/main.py, your /tasks route returns an empty list inside try/except. How would you wire SQLite persistence?",
            evidence_file_ref="app/main.py",
            adaptive_action="Initial Probe",
            adaptive_rationale="Grounded directly in submitted app/main.py.",
        )
    return AIDeepDiveEvaluation(
        content_score=3.6,
        communication_score=3.7,
        evidence_quotes=["SQLite session dependency"],
        project_evidence_refs=["app/main.py"],
        strengths=["Clear understanding of FastAPI dependency injection"],
        improvement_areas=["Add integration tests for database errors"],
        contradictions=[],
        confidence_level="High",
        recommended_action="probe_deeper",
        adaptive_rationale="Strong answer; exploring error handling next.",
    )


def _assert_no_forbidden_terms(text: str, context: str):
    low = text.lower()
    for term in FORBIDDEN_TERMS:
        assert term not in low, f"Forbidden term '{term}' leaked in {context}!"


def test_deep_dive_unlock_zip_interview_and_delayed_evaluation(client):
    db = SessionLocal()
    cand = Candidate(full_name="Deep Dive Tester")
    db.add(cand)
    db.commit()
    cid = cand.id

    # Locked before 3 completed rounds
    st0 = client.get(f"/api/project-deep-dive/unlock-status/{cid}").json()
    assert st0["unlocked"] is False
    r_locked = client.post(
        "/api/project-deep-dive/submit",
        data={"candidate_id": cid, "project_title": "SmartTask"},
        files=[("files", ("proj.zip", _make_sample_zip(), "application/zip"))],
    )
    assert r_locked.status_code == 403

    # Complete 3 live interview rounds
    for cat in ("HR", "Technical", "Managerial"):
        _create_completed_round(db, cid, cat, content_score=3.4)

    st3 = client.get(f"/api/project-deep-dive/unlock-status/{cid}").json()
    assert st3["unlocked"] is True
    assert "completed all three interview rounds" in st3["message"].lower()

    # Upload invalid file -> 400
    r_bad = client.post(
        "/api/project-deep-dive/submit",
        data={"candidate_id": cid, "project_title": "Bad"},
        files=[("files", ("malware.exe", b"MZ1234", "application/octet-stream"))],
    )
    assert r_bad.status_code == 400

    # Valid ZIP upload
    r_sub = client.post(
        "/api/project-deep-dive/submit",
        data={
            "candidate_id": cid,
            "project_title": "SmartTask API",
            "project_description": "REST API for tasks",
            "technologies_claimed": "FastAPI, Kubernetes",
            "individual_role": "Backend Lead",
            "team_size": 2,
            "question_limit": 2,
        },
        files=[("files", ("smarttask.zip", _make_sample_zip(), "application/zip"))],
    )
    assert r_sub.status_code == 201
    sub_id = r_sub.json()["id"]

    with patch("app.services.project_analyzer_service.gemini_service.generate_structured", side_effect=_mock_dd_gemini), \
         patch("app.services.deep_dive_service.gemini_service.generate_structured", side_effect=_mock_dd_gemini):
        # Analyze project (verifies zip-slip path was ignored)
        an = client.post(f"/api/project-deep-dive/{sub_id}/analyze")
        assert an.status_code == 200
        tree = an.json()["static_inventory"]["file_tree"]
        assert "app/main.py" in tree
        assert all("evil_path" not in p for p in tree)
        assert "Kubernetes autoscaling" in an.json()["analysis_profile"]["unverified_claims"]

        # Start & answer 2 questions -> completes into Pending Evaluation
        s = client.post(f"/api/project-deep-dive/{sub_id}/start-interview").json()
        q1 = s["current_question"]
        ans1 = client.post(f"/api/project-deep-dive/{sub_id}/respond", json={
            "question_id": q1["id"],
            "answer_text": "I would add a SQLite session dependency in FastAPI with proper rollback handling.",
        }).json()
        assert ans1["interview_completed"] is False
        q2 = ans1["next_question"]
        ans2 = client.post(f"/api/project-deep-dive/{sub_id}/respond", json={
            "question_id": q2["id"],
            "answer_text": "I would inject SQLite session dependency and return structured HTTP 500 errors on failures.",
        }).json()
        assert ans2["interview_completed"] is True
        assert "submitted for evaluation" in ans2["completion_message"].lower()

        # Verify delayed schedule persisted & unauthorized admin token rejected
        status_res = client.get(f"/api/project-deep-dive/{sub_id}/status").json()
        assert status_res["status"] == "Pending Evaluation"
        assert status_res["report_available"] is False

        bad_admin = client.post(f"/api/project-deep-dive/{sub_id}/admin/evaluate-now", json={"admin_token": "wrong-token"})
        assert bad_admin.status_code == 403

        # Make schedule due and run background processor (simulates restart + scheduled job)
        sched = db.query(DeepDiveEvaluationSchedule).filter(DeepDiveEvaluationSchedule.submission_id == sub_id).first()
        sched.expected_result_date = datetime.now(timezone.utc) - timedelta(minutes=5)
        db.commit()
        processed = process_due_evaluations(db)
        assert processed == 1

        rep = client.get(f"/api/project-deep-dive/{sub_id}/report")
        assert rep.status_code == 200
        assert rep.json()["human_verified"] is False
        assert "Automated AI Evaluation" in rep.json()["evaluation_type"]

        pdf_res = client.get(f"/api/project-deep-dive/{sub_id}/report/pdf")
        assert pdf_res.status_code == 200
        assert pdf_res.content.startswith(b"%PDF-")

    db.close()


def test_unified_intelligence_four_scenarios_and_terminology_audit(client):
    db = SessionLocal()

    # Scenario 1: Strong candidate with consistent evidence across all competencies
    c1 = Candidate(full_name="Strong Candidate")
    db.add(c1); db.flush()
    first_round = _create_completed_round(db, c1.id, "Technical", 3.8, 3.8, "Core AI/ML & Technical Knowledge")
    _create_completed_round(db, c1.id, "Technical", 3.7, 3.7, "Architecture & System Design")
    _create_completed_round(db, c1.id, "Technical", 3.8, 3.6, "Project Ownership & Implementation")
    _create_completed_round(db, c1.id, "Technical", 3.6, 3.7, "Debugging & Adaptability")
    db.add(ProjectAssessmentSession(
        interview_id=first_round.id,
        project_slug="quickcart",
        status="completed",
        assessment_state={"responses": [{
            "reasoning_score": 3.7,
            "competency": "Architecture & Code Comprehension",
            "observed_evidence": ["Candidate traced the request through the cart and inventory modules."],
            "submitted_at": datetime.now(timezone.utc).isoformat(),
        }]},
    ))
    db.commit()

    r1 = client.post("/api/intelligence/evaluate", json={
        "candidate_id": c1.id,
        "target_role": "Applied AI Engineer",
        "eligibility_threshold_pct": 68.0,
    })
    assert r1.status_code == 201
    d1 = r1.json()
    assert d1["eligibility_decision"] == "Meets Expectations"
    assert d1["overall_role_fit_pct"] >= 68.0
    assert "Detailed candidate response" in d1["report_payload"]["assessment_mode_findings"]["Live Adaptive Interviews & Engineering Challenge"]["summary"]
    assert "Candidate traced the request" in d1["report_payload"]["assessment_mode_findings"]["Existing Project Adaptability"]["summary"]
    assert "not candidate upload" in d1["report_payload"]["assessment_mode_findings"]["Existing Project Adaptability"]["summary"]
    _assert_no_forbidden_terms(r1.text, "Scenario 1 API response")

    # Audit generated PDF: STRICTLY ONE A4 page, required sections, zero forbidden terms
    pdf1 = client.get(f"/api/intelligence/reports/{d1['id']}/pdf")
    assert pdf1.status_code == 200
    with pymupdf.open(stream=pdf1.content, filetype="pdf") as pdoc:
        assert len(pdoc) == 1, f"Expected strictly 1 page, got {len(pdoc)}"
        rect = pdoc[0].rect
        assert abs(rect.width - 595.28) < 2 and abs(rect.height - 841.89) < 2
        pdf_text = pdoc[0].get_text("text")
    assert "OVERALL ROLE FIT" in pdf_text
    assert "Skill-Wise Proficiency" in pdf_text
    assert "STRENGTHS" in pdf_text
    assert "CRITICAL GAPS" in pdf_text
    assert "Date:" in pdf_text
    assert "Detailed candidate response" in pdf_text
    assert "Candidate traced the request" in pdf_text
    assert "L2-L3" in pdf_text
    assert "OVERALL ROLE FIT:" not in pdf_text
    assert "of role weight. Estimates use provisional role calibration assumptions" in pdf_text
    assert "Candidate Percentile" not in pdf_text  # Only 1 candidate so far -> omitted!
    assert "RECOMMENDATION:" in pdf_text
    _assert_no_forbidden_terms(pdf_text, "Scenario 1 PDF")

    # Scenario 2: Strong theory, weak practical performance
    c2 = Candidate(full_name="Theory Heavy Candidate")
    db.add(c2); db.flush()
    _create_completed_round(db, c2.id, "Technical", 3.8, 3.5, "Core AI/ML & Technical Knowledge")
    _create_completed_round(db, c2.id, "Technical", 1.2, 2.5, "Project Ownership & Implementation")
    _create_completed_round(db, c2.id, "Technical", 1.3, 2.5, "Debugging & Adaptability")
    r2 = client.post("/api/intelligence/evaluate", json={"candidate_id": c2.id, "target_role": "Applied AI Engineer"})
    d2 = r2.json()
    assert d2["overall_role_fit_pct"] < d1["overall_role_fit_pct"]
    assert d2["eligibility_decision"] != "Meets Expectations"
    pdf2 = client.get(f"/api/intelligence/reports/{d2['id']}/pdf")
    assert pdf2.status_code == 200
    with pymupdf.open(stream=pdf2.content, filetype="pdf") as pdoc:
        assert len(pdoc) == 1
        pdf_text2 = pdoc[0].get_text("text")
    assert "Candidate Percentile:" in pdf_text2
    assert "comparison pool: 2 candidates" in pdf_text2

    # Scenario 3: High overall score but failure in a MANDATORY competency
    c3 = Candidate(full_name="Mandatory Fail Candidate")
    db.add(c3); db.flush()
    _create_completed_round(db, c3.id, "Technical", 3.9, 3.9, "Core AI/ML & Technical Knowledge")
    _create_completed_round(db, c3.id, "Technical", 0.5, 3.0, "Architecture & System Design")
    _create_completed_round(db, c3.id, "Technical", 3.9, 3.8, "Project Ownership & Implementation")
    _create_completed_round(db, c3.id, "Technical", 3.8, 3.8, "Debugging & Adaptability")
    r3 = client.post("/api/intelligence/evaluate", json={"candidate_id": c3.id, "target_role": "Applied AI Engineer"})
    d3 = r3.json()
    assert d3["mandatory_failure_flagged"] is True
    assert d3["eligibility_decision"] == "Does Not Meet Expectations"

    # Scenario 4: Insufficient evidence
    c4 = Candidate(full_name="Sparse Evidence Candidate")
    db.add(c4); db.flush(); db.commit()
    r4 = client.post("/api/intelligence/evaluate", json={"candidate_id": c4.id, "target_role": "Applied AI Engineer"})
    d4 = r4.json()
    assert d4["is_provisional"] is True
    assert d4["eligibility_decision"] == "Further Evaluation Required"
    assert d4["overall_role_fit_pct"] == 0.0
    for sk in d4["report_payload"]["skill_assessments"]:
        assert sk["display_probability"] == "Insufficient Evidence"
    _assert_no_forbidden_terms(r4.text, "Scenario 4 API response")

    # All role competencies remain visible and evidence absence is explicit.
    c5 = Candidate(full_name="Custom Role Candidate")
    db.add(c5)
    db.commit()
    skill_names = [f"Custom Competency {index}" for index in range(1, 8)]
    r5 = client.post("/api/intelligence/evaluate", json={
        "candidate_id": c5.id,
        "target_role": "Custom Engineer",
        "benchmarks": [
            {
                "skill_name": skill,
                "required_proficiency": "Intermediate",
                "weight_pct": 100 / len(skill_names),
                "mandatory": index == 1,
            }
            for index, skill in enumerate(skill_names)
        ],
    })
    assert r5.status_code == 201
    pdf5 = client.get(f"/api/intelligence/reports/{r5.json()['id']}/pdf")
    assert pdf5.status_code == 200
    with pymupdf.open(stream=pdf5.content, filetype="pdf") as pdoc:
        assert len(pdoc) == 1
        pdf_text5 = pdoc[0].get_text("text")
    for skill in skill_names:
        assert skill in pdf_text5
    assert "Insufficient Evidence" in pdf_text5

    db.close()
