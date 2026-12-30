# VERVUE — AI-Powered Adaptive Interviewer

> **Conversationally flexible, assessment-wise structured.**
> Core innovation: **Evidence-Driven Adaptive Interview Intelligence.**

VERVUE transforms the supplied `vervue_ai.html` frontend into a full-stack, SQLite-persisted, AI-powered adaptive interview platform powered by **FastAPI**, **SQLAlchemy**, **Google Gemini (`google-genai`)**, **PyMuPDF**, **python-docx**, **ReportLab**, **Web Speech API**, and optional **MediaPipe** local webcam framing assistance.

---

## Architecture Overview

```
AI-Interviewer/
├── vervue_ai.html                   # Preserved visual design, upgraded to call /api/* securely
├── README.md
└── backend/
    ├── requirements.txt
    ├── .env.example                 # Copy to .env and set GEMINI_API_KEY
    ├── app/
    │   ├── main.py                  # FastAPI app, CORS, security headers, static frontend serving
    │   ├── config.py                # Env-driven settings (GEMINI_API_KEY, GEMINI_MODEL, DB URL)
    │   ├── database.py              # Modular SQLAlchemy engine (SQLite now, PostgreSQL-ready)
    │   ├── models/                  # Candidate, Resume, ExtractedProfile, InterviewSession,
    │   │                            # InterviewQuestion, CandidateResponse, QuestionAssessment,
    │   │                            # CompetencyAssessment, FinalReport
    │   ├── schemas/                 # Strict Pydantic validation for API & Gemini JSON outputs
    │   ├── api/                     # candidates, resumes, interviews, responses, assessments, reports
    │   ├── services/
    │   │   ├── frameworks.py        # HR, Technical, Managerial, Academic frameworks & BARS anchors
    │   │   ├── gemini_service.py    # Official google-genai wrapper (retries, timeouts, no fake fallbacks)
    │   │   ├── resume_service.py    # PyMuPDF / python-docx / TXT parsing & AI Skill-Evidence Matrix
    │   │   ├── adaptive_engine.py   # Backend-owned state machine, follow-up limits, branching
    │   │   ├── response_analyser.py # 8 content + 6 independent communication dimensions
    │   │   ├── assessment_engine.py # ORCE + BARS deterministic scoring & quote verification
    │   │   ├── interview_service.py # End-to-end interview lifecycle orchestration
    │   │   └── report_service.py    # Aggregated report & ReportLab PDF generation
    │   └── utils/
    │       ├── validators.py        # Upload validation, sanitization, safe score clamping
    │       └── evidence_validator.py # Transcript quote verification (prevents invented quotes)
    └── tests/
        └── test_backend.py          # Automated tests covering Tests A, B, C, F, and G
```

---

## Quick Start

The Unfamiliar Project Assessment is integrated into the existing interview flow. Its QuickCart project lives under `backend/app/assessment_projects/quickcart/`; assessment persistence, snippet selection, scoring, and API routes are in the existing backend. No candidate code runs in the FastAPI process.

### 1. Install Dependencies
```powershell
cd backend
python -m pip install -r requirements.txt
```

### 2. Configure Environment Variables
Copy `backend/.env.example` to `backend/.env` and set your **Gemini API key**:
```powershell
Copy-Item .env.example .env
# Edit backend/.env and set:
# GEMINI_API_KEY=your_real_gemini_api_key
# GEMINI_MODEL=gemini-2.5-flash
```
> **Security:** The Gemini API key lives **exclusively** in `backend/.env` and is never exposed to the browser.

### 3. Run the Platform
```powershell
cd backend
uvicorn app.main:app --host 127.0.0.1 --port 8000 --reload
```
Open **http://127.0.0.1:8000** in your browser.
Interactive API docs are available at **http://127.0.0.1:8000/docs**.

---

## Key REST API Endpoints

| Method | Endpoint | Purpose |
|--------|----------|---------|
| `GET` | `/api/health` | Backend health & Gemini config status (no secrets) |
| `GET` | `/api/interviews/config` | Dynamic subdomains, categories, academic levels, modes |
| `POST` | `/api/resumes/upload` | Upload & extract PDF/DOCX/TXT/MD resume + AI profile |
| `POST` | `/api/resumes/analyze-text` | Analyze pasted resume text + persist profile |
| `PUT` | `/api/resumes/profiles/{id}` | Save candidate review/edits to extracted profile |
| `POST` | `/api/candidates` / `GET` | Create and retrieve candidates |
| `POST` | `/api/interviews` | Create configured interview session |
| `POST` | `/api/interviews/{id}/start` | Start session & generate warm-up question |
| `POST` | `/api/interviews/{id}/responses` | Persist answer, run ORCE/BARS evaluation, adapt next question |
| `GET` | `/api/interviews/{id}/state` | Retrieve full adaptive state & transcript |
| `GET` | `/api/interviews/{id}/assessments` | Question-level & competency-level assessments |
| `POST` | `/api/interviews/{id}/report` | Deterministically aggregate scores & generate report |
| `GET` | `/api/interviews/{id}/report/pdf` | Download genuine **ReportLab PDF** matching DB records |
| `GET` | `/api/project-assessment/projects` | List role-relevant unfamiliar projects and execution availability |
| `POST` | `/api/project-assessment/start` | Start or resume the enabled assessment for an interview |
| `GET` | `/api/project-assessment/challenge/{session_id}` | Retrieve only the current selected snippet and challenge |
| `POST` | `/api/project-assessment/answer` | Evaluate an explanation and adapt the next challenge |
| `POST` | `/api/project-assessment/submit` | Save an implementation submission for explanation-based review |
| `POST` | `/api/project-assessment/run-code` | Explicitly reports unavailable until an isolated runner is configured |
| `GET` | `/api/project-assessment/report/{session_id}` | Retrieve evidence and competency coverage for the project assessment |

---

## Running Automated Tests

```powershell
cd backend
python -m pytest tests/test_backend.py -v
```

---

## Vercel Frontend Deployment

The frontend is a static HTML application. Set the Vercel project root to the
repository root, choose **Other** as the framework preset, and leave the build
command and output directory empty. `vercel.json` serves `vervue_ai.html` at `/`.

Configure `VERVUE_API_BASE_URL` as a Vercel environment variable with the HTTPS
origin of the separately hosted FastAPI backend. The frontend reads it at runtime
from `/api/config.js`; no API credentials are placed in browser code. Configure the
backend's `CORS_ORIGINS` with the exact Vercel production and preview origins used.

The FastAPI backend is not suitable for Vercel Functions as-is: it uses SQLite by
default, local filesystem uploads and PDF reports, and an in-process delayed
evaluation worker. Production requires a persistent PostgreSQL database and durable
upload/report storage on a long-running backend host. The current API also lacks
application-level authentication for candidate records, so do not expose it publicly
until access control is implemented and verified.

Never commit `backend/.env`, database files, uploaded projects, or generated reports.

---

## Completed Features

- Real **PDF (PyMuPDF)**, **DOCX (python-docx)**, and **TXT/MD** resume extraction with file type, corruption, and size validation.
- Editable candidate profile with **Skill-Evidence Matrix** (`Listed Skill`, `Project Evidence`, `Experience Evidence`, `Certification Evidence`) and JD matching (`Direct Match`, `Related Match`, `Not Established`).
- Backend-controlled **Adaptive Interview Engine** tracking competency coverage, follow-up limits, difficulty ladder, misconceptions, missing concepts, and verification queue.
- **ORCE + BARS** deterministic weighted scoring (`0.0–4.0` preserved without converting valid `0.0` to defaults), warm-up exclusion, and separate Content vs. Communication scores.
- **Anti-hallucination Evidence Validator** checking cited quotes against the actual candidate transcript.
- **SQLite persistence** with SQLAlchemy ORM (PostgreSQL-ready via `DATABASE_URL`).
- **ReportLab PDF report** download matching database records.
- **Hardened frontend**: zero API keys in browser, zero silent word-count fallback scoring, XSS-safe `esc()` rendering, dynamic category-based subdomains, academic level selector, safe retry on AI error.
- **Voice controls**: stops TTS before opening mic, mute/unmute toggle, silence timeout, cleanup on navigation.
- **Optional local webcam framing**: device selector, MediaPipe Tasks Vision Face Detector (with Canvas fallback), disconnection handling, 100% local, never affects scores.
- **Unfamiliar Project Assessment**: optional interview phase with a persisted six-category QuickCart assessment, actual curated code snippets, adaptive follow-ups/difficulty, separate reasoning and communication scores, verified explanation quotes, and detailed report evidence.

## Limitations & Unverified Integrations

- **Live Gemini API calls**: a key is configured locally, but live end-to-end Gemini generation has not been verified against Google's servers; backend integration tests use mocked Pydantic-validated responses. Configure the production key directly in the backend host's environment settings.
- **Physical microphone / webcam hardware**: Browser permission flows and MediaPipe face detection depend on user hardware/browser support (Chromium-based browsers recommended for Web Speech API).
- **Frontend build toolchain**: Node.js / npm is not installed on this machine, so the provided `vervue_ai.html` (Tailwind CDN + vanilla JS) was preserved and upgraded directly rather than migrating to a Vite/React build pipeline.
- **Isolated candidate-code execution**: no sandbox/container execution service is configured. The Run Code endpoint explicitly returns HTTP 503; candidate code is stored as unexecuted evidence, no tests are represented as passed, and implementation/readiness scores that require execution remain unscored. Configure a separate restricted execution service before enabling code runs.
