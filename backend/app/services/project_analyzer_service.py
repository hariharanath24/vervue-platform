"""Safe static project analyzer (NO code execution, zip-slip protected, strict size caps)."""

from __future__ import annotations

import logging
import re
import zipfile
from pathlib import Path
from typing import Dict, List, Tuple
from urllib.parse import urlparse

import httpx
import pymupdf
from docx import Document

from app.schemas.deep_dive import AIProjectAnalysisProfile
from app.services.gemini_service import GeminiServiceError, gemini_service

logger = logging.getLogger(__name__)

IGNORED_DIRS = {
    ".git", "node_modules", "__pycache__", ".venv", "venv", "dist", "build",
    ".next", ".pytest_cache", ".mypy_cache", "coverage", ".idea", ".vscode",
}
TEXT_EXTS = {
    ".py", ".js", ".ts", ".tsx", ".jsx", ".java", ".go", ".rs", ".cpp", ".c", ".h",
    ".cs", ".php", ".rb", ".sql", ".html", ".css", ".scss", ".json", ".yaml", ".yml",
    ".toml", ".ini", ".cfg", ".md", ".txt", ".sh", ".env.example", "dockerfile",
}
LANG_BY_EXT = {
    ".py": "Python", ".js": "JavaScript", ".ts": "TypeScript", ".tsx": "TypeScript (React)",
    ".jsx": "JavaScript (React)", ".java": "Java", ".go": "Go", ".rs": "Rust",
    ".cpp": "C++", ".c": "C", ".cs": "C#", ".php": "PHP", ".rb": "Ruby",
    ".sql": "SQL", ".html": "HTML", ".css": "CSS",
}
MAX_FILE_READ_BYTES = 180_000
MAX_FILES_INDEXED = 200
MAX_SNIPPET_TOTAL_CHARS = 28_000
ALLOWED_UPLOAD_EXTS = {
    ".zip", ".pdf", ".docx", ".txt", ".md", ".py", ".js", ".ts", ".tsx", ".jsx",
    ".java", ".go", ".rs", ".sql", ".html", ".css", ".json", ".yaml", ".yml",
    ".png", ".jpg", ".jpeg", ".webp",
}


def _is_ignored(rel_path: str) -> bool:
    parts = Path(rel_path).parts
    return any(p.lower() in IGNORED_DIRS for p in parts)


def _detect_signals(path: str, text: str) -> Dict[str, List[str]]:
    """Lightweight static pattern detection across 16 analysis categories."""
    low = text.lower()
    signals: Dict[str, List[str]] = {
        "frameworks": [],
        "api_endpoints": [],
        "database_clues": [],
        "auth_security": [],
        "error_validation": [],
        "tests": [],
    }
    for kw, label in [
        ("fastapi", "FastAPI"), ("flask", "Flask"), ("django", "Django"),
        ("express", "Express.js"), ("react", "React"), ("next", "Next.js"),
        ("vue", "Vue.js"), ("sqlalchemy", "SQLAlchemy"), ("mongoose", "Mongoose/MongoDB"),
        ("prisma", "Prisma"), ("pytorch", "PyTorch"), ("tensorflow", "TensorFlow"),
        ("scikit-learn", "Scikit-Learn"), ("langchain", "LangChain"),
        ("tailwindcss", "Tailwind CSS"), ("pydantic", "Pydantic"),
    ]:
        if kw in low:
            signals["frameworks"].append(label)

    for m in re.findall(r'@(?:app|router)\.(?:get|post|put|delete|patch)\(\s*["\']([^"\']+)', text):
        signals["api_endpoints"].append(m)
    for m in re.findall(r'(?:app|router)\.(?:get|post|put|delete)\(\s*["\']([^"\']+)', text):
        signals["api_endpoints"].append(m)

    for kw, label in [
        ("create table", "SQL DDL"), ("__tablename__", "ORM Table"), ("sqlite", "SQLite"),
        ("postgresql", "PostgreSQL"), ("postgres", "PostgreSQL"), ("mongodb", "MongoDB"),
        ("redis", "Redis"), ("mysql", "MySQL"), ("pinecone", "Pinecone"), ("faiss", "FAISS"),
    ]:
        if kw in low:
            signals["database_clues"].append(label)

    for kw, label in [
        ("jwt", "JWT"), ("oauth", "OAuth"), ("bcrypt", "Password hashing (bcrypt)"),
        ("password", "Credential handling"), ("cors", "CORS"), ("authorization", "Authorization header"),
        ("x-api-key", "API key header"), ("csrf", "CSRF"), ("sanitize", "Input sanitization"),
    ]:
        if kw in low:
            signals["auth_security"].append(label)

    for kw, label in [
        ("try:", "try/except"), ("try {", "try/catch"), ("httpexception", "HTTPException"),
        ("validationerror", "ValidationError"), ("model_validate", "Schema validation"),
    ]:
        if kw in low:
            signals["error_validation"].append(label)

    if "test" in Path(path).name.lower() or "pytest" in low or "describe(" in low:
        signals["tests"].append(path)

    return signals


def _extract_doc_text(file_path: Path) -> str:
    ext = file_path.suffix.lower()
    try:
        if ext == ".pdf":
            with pymupdf.open(str(file_path)) as doc:
                return "\n".join(p.get_text("text") for p in doc)[:12000]
        if ext == ".docx":
            d = Document(str(file_path))
            return "\n".join(p.text for p in d.paragraphs if p.text.strip())[:12000]
        return file_path.read_text(encoding="utf-8", errors="replace")[:12000]
    except Exception as exc:
        logger.warning("Doc extraction failed for %s: %s", file_path.name, type(exc).__name__)
        return ""


def _fetch_public_github_summary(github_url: str) -> Tuple[str, List[str], List[str]]:
    """Safely fetch public GitHub repo metadata, file tree & README via GitHub REST API (no clone/exec)."""
    limitations: List[str] = []
    files: List[str] = []
    readme_text = ""

    parsed = urlparse(github_url.strip())
    if parsed.scheme not in ("https", "http") or "github.com" not in parsed.netloc.lower():
        return "", [], ["Invalid GitHub repository URL format."]

    parts = [p for p in parsed.path.strip("/").split("/") if p]
    if len(parts) < 2:
        return "", [], ["GitHub URL must include owner and repository name."]
    owner, repo = parts[0], parts[1].removesuffix(".git")

    headers = {"Accept": "application/vnd.github+json", "User-Agent": "VERVUE-Static-Analyzer"}
    try:
        with httpx.Client(timeout=12.0, headers=headers) as client:
            r_repo = client.get(f"https://api.github.com/repos/{owner}/{repo}")
            if r_repo.status_code != 200:
                limitations.append(f"GitHub repository metadata unavailable (HTTP {r_repo.status_code}).")
                return "", [], limitations
            meta = r_repo.json()
            default_branch = meta.get("default_branch", "main")

            r_tree = client.get(f"https://api.github.com/repos/{owner}/{repo}/git/trees/{default_branch}?recursive=1")
            if r_tree.status_code == 200:
                tree = r_tree.json().get("tree", [])
                files = [item["path"] for item in tree if item.get("type") == "blob" and not _is_ignored(item["path"])][:MAX_FILES_INDEXED]

            r_readme = client.get(f"https://api.github.com/repos/{owner}/{repo}/readme")
            if r_readme.status_code == 200:
                import base64
                b64 = r_readme.json().get("content", "")
                if b64:
                    readme_text = base64.b64decode(b64).decode("utf-8", errors="replace")[:8000]
            else:
                limitations.append("No README found in the GitHub repository.")

            limitations.append("GitHub analysis inspected public file tree and README only; full source code review requires uploading a ZIP.")
    except Exception as exc:
        limitations.append(f"Could not reach GitHub API ({type(exc).__name__}).")

    return readme_text, files, limitations


def inspect_project_files(
    *,
    stored_files: List[dict],
    github_url: str | None = None,
) -> Tuple[dict, str, List[str]]:
    """Safely inspect uploaded ZIP/code/docs and optional GitHub URL statically.

    NEVER executes any uploaded code or scripts. Protects against zip-slip path traversal.
    """
    file_tree: List[str] = []
    languages: set[str] = set()
    frameworks: set[str] = set()
    endpoints: List[str] = []
    db_clues: set[str] = set()
    auth_clues: set[str] = set()
    error_clues: set[str] = set()
    test_files: List[str] = []
    snippets: List[str] = []
    limitations: List[str] = []
    total_chars = 0

    def _add_snippet(label: str, text: str) -> None:
        nonlocal total_chars
        if total_chars >= MAX_SNIPPET_TOTAL_CHARS or not text.strip():
            return
        budget = min(3000, MAX_SNIPPET_TOTAL_CHARS - total_chars)
        chunk = text.strip()[:budget]
        snippets.append(f"--- FILE: {label} ---\n{chunk}")
        total_chars += len(chunk)

    for info in stored_files:
        fpath = Path(info["stored_path"])
        orig = info.get("filename", fpath.name)
        ext = fpath.suffix.lower()
        if not fpath.exists():
            limitations.append(f"Uploaded file missing on disk: {orig}")
            continue

        if ext == ".zip":
            try:
                with zipfile.ZipFile(str(fpath), "r") as zf:
                    for member in zf.infolist()[:400]:
                        if member.is_dir():
                            continue
                        name = member.filename.replace("\\", "/")
                        # Zip-slip protection
                        if name.startswith("/") or ".." in Path(name).parts or _is_ignored(name):
                            continue
                        if len(file_tree) < MAX_FILES_INDEXED:
                            file_tree.append(name)
                        m_ext = Path(name).suffix.lower()
                        if m_ext in LANG_BY_EXT:
                            languages.add(LANG_BY_EXT[m_ext])
                        if member.file_size > MAX_FILE_READ_BYTES:
                            continue
                        if m_ext in TEXT_EXTS or Path(name).name.lower() in ("dockerfile", "readme", "readme.md", "requirements.txt", "package.json"):
                            raw = zf.read(member).decode("utf-8", errors="replace")
                            sig = _detect_signals(name, raw)
                            frameworks.update(sig["frameworks"])
                            endpoints.extend(sig["api_endpoints"])
                            db_clues.update(sig["database_clues"])
                            auth_clues.update(sig["auth_security"])
                            error_clues.update(sig["error_validation"])
                            test_files.extend(sig["tests"])
                            # Prioritize README, entrypoints, APIs, models
                            low_n = Path(name).name.lower()
                            if any(k in low_n for k in ("readme", "main", "app", "api", "route", "model", "schema", "server", "index", "requirements", "package.json")):
                                _add_snippet(name, raw)
                            elif total_chars < MAX_SNIPPET_TOTAL_CHARS // 2:
                                _add_snippet(name, raw)
            except zipfile.BadZipFile:
                limitations.append(f"ZIP archive '{orig}' is corrupted or unreadable.")
        elif ext in (".pdf", ".docx"):
            file_tree.append(orig)
            txt = _extract_doc_text(fpath)
            if txt:
                _add_snippet(orig, txt)
            else:
                limitations.append(f"Could not extract text from documentation '{orig}'.")
        elif ext in (".png", ".jpg", ".jpeg", ".webp"):
            file_tree.append(orig)
            limitations.append(f"Image file '{orig}' recorded as supporting visual; text-only static analysis does not parse image pixels.")
        else:
            file_tree.append(orig)
            if ext in LANG_BY_EXT:
                languages.add(LANG_BY_EXT[ext])
            raw = _extract_doc_text(fpath)
            sig = _detect_signals(orig, raw)
            frameworks.update(sig["frameworks"])
            endpoints.extend(sig["api_endpoints"])
            db_clues.update(sig["database_clues"])
            auth_clues.update(sig["auth_security"])
            error_clues.update(sig["error_validation"])
            test_files.extend(sig["tests"])
            _add_snippet(orig, raw)

    if github_url:
        readme_text, gh_files, gh_limits = _fetch_public_github_summary(github_url)
        limitations.extend(gh_limits)
        for gf in gh_files:
            if gf not in file_tree and len(file_tree) < MAX_FILES_INDEXED:
                file_tree.append(gf)
            g_ext = Path(gf).suffix.lower()
            if g_ext in LANG_BY_EXT:
                languages.add(LANG_BY_EXT[g_ext])
        if readme_text:
            _add_snippet("GitHub README", readme_text)

    if not file_tree:
        limitations.append("No analyzable source or documentation files were found; interview will probe candidate claims and request clarification.")

    inventory = {
        "file_count": len(file_tree),
        "file_tree": file_tree[:120],
        "languages": sorted(languages),
        "frameworks_detected": sorted(frameworks),
        "api_endpoints_detected": list(dict.fromkeys(endpoints))[:25],
        "database_clues": sorted(db_clues),
        "auth_security_clues": sorted(auth_clues),
        "error_handling_clues": sorted(error_clues),
        "test_files": list(dict.fromkeys(test_files))[:15],
    }
    return inventory, "\n\n".join(snippets), limitations


def build_ai_project_profile(
    *,
    metadata: dict,
    inventory: dict,
    snippets_text: str,
    limitations: List[str],
) -> AIProjectAnalysisProfile:
    """Use Gemini to build a grounded, evidence-referenced project profile (never invents missing code)."""
    prompt = f"""Analyze this submitted candidate project STRICTLY from the static file inventory and code/documentation excerpts below.

Candidate-Submitted Metadata (CLAIMS — must be verified against actual files!):
- Title: {metadata.get('project_title')}
- Description: {metadata.get('project_description')}
- Claimed Technologies: {', '.join(metadata.get('technologies_claimed') or []) or 'None listed'}
- Individual Role: {metadata.get('individual_role')}
- Team Size: {metadata.get('team_size', 1)}
- Main Features Claimed: {', '.join(metadata.get('main_features') or []) or 'None listed'}
- Challenges Stated: {metadata.get('challenges_faced')}
- Duration: {metadata.get('project_duration')}

Static File Inventory:
- Total indexed files: {inventory.get('file_count', 0)}
- Languages detected: {', '.join(inventory.get('languages') or []) or 'None'}
- Frameworks detected: {', '.join(inventory.get('frameworks_detected') or []) or 'None'}
- API endpoints detected: {', '.join(inventory.get('api_endpoints_detected') or []) or 'None'}
- Database clues: {', '.join(inventory.get('database_clues') or []) or 'None'}
- Auth/Security clues: {', '.join(inventory.get('auth_security_clues') or []) or 'None'}
- Error/Validation clues: {', '.join(inventory.get('error_handling_clues') or []) or 'None'}
- Test files: {', '.join(inventory.get('test_files') or []) or 'None'}
- Folder/File Tree: {', '.join(inventory.get('file_tree', [])[:60])}

Static Analysis Limitations:
{'; '.join(limitations) or 'None'}

File Excerpts:
{snippets_text[:22000] or 'No readable text excerpts available.'}

Rules:
1. Do NOT assume a technology or feature exists just because the candidate claimed it. Separate verified_technologies from unverified_claims.
2. Link every observation in evidence_references to an actual file_path from the inventory above.
3. Explicitly include any limitations in analysis_limitations instead of inventing implementation details.
4. Identify potential_weaknesses and areas_requiring_clarification for the technical project defence interview.
"""
    try:
        profile = gemini_service.generate_structured(
            role="resume_analyser",
            user_prompt=prompt,
            response_model=AIProjectAnalysisProfile,
            temperature=0.1,
        )
        # Always carry forward static limitations
        combined_limits = list(dict.fromkeys(list(limitations) + list(profile.analysis_limitations or [])))
        profile.analysis_limitations = combined_limits
        return profile
    except GeminiServiceError:
        raise
