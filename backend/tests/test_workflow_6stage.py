"""Acceptance test for the 6-stage VERVUE workflow, 7-day lock & Demo Mode isolation."""

from __future__ import annotations

import os
import sys
from datetime import datetime, timezone
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

BACKEND_DIR = Path(__file__).resolve().parent.parent
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

TEST_DB = BACKEND_DIR / "test_workflow.db"
os.environ["DATABASE_URL"] = f"sqlite:///{TEST_DB.as_posix()}"
os.environ["ADMIN_EVAL_TOKEN"] = "test-admin-eval-token"

from app.config import get_settings
from app.database import Base, SessionLocal, engine, init_db
from app.main import app
from app.models.candidate import Candidate
from app.models.deep_dive import ProjectSubmission
from app.models.interview import InterviewSession
from app.models.project_assessment import ProjectAssessmentSession


@pytest.fixture(autouse=True)
def reset_db():
    Base.metadata.drop_all(bind=engine)
    init_db()
    yield
    Base.metadata.drop_all(bind=engine)


def test_six_stage_order_waiting_lock_and_demo_isolation():
    client = TestClient(app)
    db = SessionLocal()

    cand = Candidate(full_name="Real Candidate")
    db.add(cand)
    db.commit()
    cid = cand.id

    # Verify exact 6-stage order
    st = client.get(f"/api/workflow/status/{cid}").json()
    assert [s["name"] for s in st["stages"]] == [
        "Configure Interview",
        "Resume Analysis",
        "Live Interview Room",
        "Project Deep-Dive",
        "Unfamiliar Project",
        "Final Results",
    ]
    assert st["stages"][5]["unlocked"] is False

    # Cannot start 7-day wait before Session 4 (Project Deep-Dive) is done
    r_premature = client.post("/api/workflow/complete-stage-5", json={"candidate_id": cid})
    assert r_premature.status_code == 403

    # Complete 3 Live Room rounds + Session 4 (Project Deep-Dive) + Session 5 (Unfamiliar Project)
    ivs = []
    for cat in ("HR", "Technical", "Managerial"):
        iv = InterviewSession(
            candidate_id=cid, category=cat, experience_level="Intermediate",
            target_role="Applied AI Engineer", subdomain="AI & Machine Learning",
            status="completed", completed_at=datetime.now(timezone.utc),
        )
        db.add(iv); db.flush()
        ivs.append(iv)
    db.add(ProjectSubmission(
        candidate_id=cid, project_title="My RAG App", status="Project Interview Completed",
    ))
    db.add(ProjectAssessmentSession(
        interview_id=ivs[0].id, project_slug="quickcart", status="completed",
    ))
    db.commit()

    # Now complete Stage 5 -> starts 7-day waiting period & locks Stage 6
    s5 = client.post("/api/workflow/complete-stage-5", json={"candidate_id": cid, "review_days": 7})
    assert s5.status_code == 200
    assert s5.json()["overall_status"] == "PENDING_FINAL_EVALUATION"
    assert "completed all your interview stages" in s5.json()["waiting_title"].lower()
    assert s5.json()["stages"][5]["unlocked"] is False

    # Real candidate CANNOT access Session 6 while pending
    locked = client.get(f"/api/workflow/final-results/{cid}")
    assert locked.status_code == 403

    # Demo Mode simulation works independently and NEVER unlocks the real candidate
    demo = client.post("/api/workflow/demo/simulate-completion")
    assert demo.status_code == 200
    assert demo.json()["result_label"] == "SAMPLE DEMO RESULT"
    assert demo.json()["is_sample_demo"] is True

    # Real candidate is STILL locked
    still_locked = client.get(f"/api/workflow/final-results/{cid}")
    assert still_locked.status_code == 403

    # Admin early finalize unlocks real candidate
    settings = get_settings()
    fin = client.post("/api/workflow/admin/finalize-now", json={
        "candidate_id": cid, "admin_token": settings.admin_eval_token,
    })
    assert fin.status_code == 200
    assert fin.json()["stages"][5]["unlocked"] is True

    # Frontend HTML contains exact stage labels and demo button
    html = (BACKEND_DIR.parent / "vervue_ai.html").read_text(encoding="utf-8")
    for label in ("4. Existing Project Adaptability", "5. Unfamiliar Project", "6. Final Results", "Simulate Evaluation Completion (Demo Only)"):
        assert label in html

    db.close()
