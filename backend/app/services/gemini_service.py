"""Dedicated backend Gemini service using the official google-genai SDK.

Security & reliability guarantees:
- API key read strictly from backend environment variable GEMINI_API_KEY.
- Model name configurable via GEMINI_MODEL (default: gemini-3.5-flash-lite).
- Separate system instructions for each agent role.
- Enforces structured JSON output via response_mime_type + response_schema.
- Handles configuration errors, schema errors, HTTP API errors, empty responses,
  token limits, malformed JSON, and Pydantic validation errors separately.
- Detailed server-side logging that NEVER exposes API keys.
- Safely normalizes missing optional null values without ever inventing evidence or scores.
"""

from __future__ import annotations

import json
import logging
import time
from typing import Any, Type, TypeVar

from google import genai
from google.genai import errors as genai_errors
from google.genai import types
from pydantic import BaseModel, ValidationError

from app.config import get_settings

logger = logging.getLogger(__name__)
T = TypeVar("T", bound=BaseModel)


class GeminiServiceError(RuntimeError):
    """Raised when Gemini is unconfigured, times out, fails, or returns invalid structured output."""

    def __init__(self, message: str, status_code: int = 502) -> None:
        super().__init__(message)
        self.status_code = status_code


SYSTEM_INSTRUCTIONS = {
    "resume_analyser": (
        "You are VERVUE's AI Resume Analyser. Extract structured factual evidence from the candidate's resume. "
        "Classify every skill in evidence_matrix strictly as one of: "
        "'Listed Skill', 'Project Evidence', 'Experience Evidence', or 'Certification Evidence'. "
        "For job description matching, classify each requirement as 'Direct Match', 'Related Match', or 'Not Established'. "
        "IMPORTANT: Absence of a skill from a resume does NOT prove the candidate lacks that skill. "
        "Do not invent projects, metrics, or credentials not present in the resume text. Return ONLY valid JSON matching the requested schema."
    ),
    "interviewer": (
        "You are VERVUE, a realistic, respectful, and incisive adaptive interviewer. "
        "Your core principle is: Conversationally flexible, assessment-wise structured. "
        "Generate ONE clear, focused interview question tailored to the candidate's category, role, subdomain, experience level, "
        "resume claims, job description, and current adaptive action. "
        "Never repeat questions already asked. Do not reveal expected answers or rubric hints inside the question text. "
        "Do not penalize entry-level candidates for lacking formal management experience. Return ONLY valid JSON."
    ),
    "response_evaluator": (
        "You are VERVUE's Response Evaluator applying ORCE (Observe, Record, Classify, Evaluate) and BARS (0–4 numeric scale). "
        "Evaluate CONTENT dimensions strictly on accuracy, completeness, depth, practical application, reasoning, and supporting evidence. "
        "Evaluate COMMUNICATION dimensions independently (organisation, logical flow, clarity, conciseness, technical communication, responsiveness). "
        "Do NOT confuse answer length with correctness. Do NOT reward verbosity. Do NOT penalize concise, accurate answers. "
        "Never penalize accent, regional language influence, or nervousness. "
        "CRITICAL: Every quote in observed_evidence MUST be copied VERBATIM from the candidate's actual response text. "
        "Never invent or paraphrase quotes as verbatim evidence. If evidence is absent, return an empty list or score accordingly (0.0 is valid). "
        "Return ONLY valid JSON."
    ),
    "project_assessor": (
        "You are VERVUE's unfamiliar-project assessment evaluator. Assess only evidence in the "
        "candidate's current answer against the displayed task and role-level expectations. "
        "Rate technical reasoning and communication separately on 0–4 BARS scales; concise, "
        "correct answers are not penalized for being brief. Candidate code may be unexecuted: "
        "never claim that code works, tests pass, or runtime behavior was observed unless an "
        "explicit verified result is provided. Every observed_evidence item must be an exact "
        "substring copied from the candidate explanation. Do not reveal hidden tests or expected "
        "solutions. Return ONLY valid JSON."
    ),
    "feedback_generator": (
        "You are VERVUE's Assessment & Feedback Synthesiser. Produce specific, actionable, evidence-grounded feedback "
        "based strictly on the stored interview assessments and verified candidate quotes. "
        "Do not invent quotes, achievements, or generic boilerplate unrelated to the candidate's actual responses. "
        "Clearly state evidence limitations and confidence level. Return ONLY valid JSON."
    ),
}


def _strip_code_fences(raw: str) -> str:
    text = raw.strip()
    if text.startswith("```"):
        lines = text.splitlines()
        if len(lines) >= 2:
            # Drop opening ```json / ``` and optional closing ```
            end = -1 if lines[-1].strip().startswith("```") else len(lines)
            text = "\n".join(lines[1:end]).strip()
    return text


def _normalize_null_optionals(data: Any, model_cls: Type[BaseModel]) -> Any:
    """Drop explicit null values ONLY for fields that have safe schema defaults.

    This NEVER invents scores, quotes, or evidence—required numeric fields remain
    strictly validated so missing scores still raise ValidationError.
    """
    if not isinstance(data, dict):
        return data
    cleaned = dict(data)
    for field_name, field_info in model_cls.model_fields.items():
        if field_name in cleaned and cleaned[field_name] is None:
            has_default = not field_info.is_required()
            if has_default:
                cleaned.pop(field_name)
    return cleaned


def _format_validation_errors(exc: ValidationError) -> str:
    parts = []
    for err in exc.errors()[:6]:
        loc = ".".join(str(x) for x in err.get("loc", ()))
        parts.append(f"{loc}: {err.get('msg')}")
    return "; ".join(parts)


def _redact_secret(text: str, secret: str) -> str:
    if not secret:
        return text
    return text.replace(secret, "[REDACTED]")


class GeminiService:
    """Hardened wrapper around the official google-genai client."""

    def __init__(self) -> None:
        self.settings = get_settings()
        self._client: genai.Client | None = None

    def _get_client(self) -> genai.Client:
        if not self.settings.is_gemini_configured:
            raise GeminiServiceError(
                "GEMINI_API_KEY is not configured on the backend. Add it to backend/.env and restart the server.",
                status_code=503,
            )
        if self._client is None:
            http_options = types.HttpOptions(timeout=self.settings.gemini_timeout_seconds * 1000)
            self._client = genai.Client(api_key=self.settings.gemini_api_key, http_options=http_options)
        return self._client

    def generate_structured(
        self,
        *,
        role: str,
        user_prompt: str,
        response_model: Type[T],
        temperature: float = 0.2,
    ) -> T:
        """Call Gemini with enforced JSON schema and validate strictly with Pydantic."""
        client = self._get_client()
        system_instruction = SYSTEM_INSTRUCTIONS.get(role, SYSTEM_INSTRUCTIONS["interviewer"])
        model_name = self.settings.gemini_model
        max_retries = max(0, self.settings.gemini_max_retries)
        max_output_tokens = 4096

        last_error_msg = ""
        last_status = 502

        for attempt in range(max_retries + 1):
            try:
                config = types.GenerateContentConfig(
                    system_instruction=system_instruction,
                    temperature=temperature,
                    max_output_tokens=max_output_tokens,
                    response_mime_type="application/json",
                    response_schema=response_model,
                )
                response = client.models.generate_content(
                    model=model_name,
                    contents=user_prompt,
                    config=config,
                )

                # Inspect candidate finish reason before parsing
                candidates = getattr(response, "candidates", None) or []
                finish_reason = str(candidates[0].finish_reason) if candidates else "UNKNOWN"
                raw_text = (getattr(response, "text", None) or "").strip()

                if "MAX_TOKENS" in finish_reason:
                    last_error_msg = f"Gemini output truncated due to token limit ({finish_reason}) for {response_model.__name__}."
                    logger.warning("Gemini [%s/%s] attempt %d truncated (%s). Increasing max_output_tokens.", role, model_name, attempt + 1, finish_reason)
                    max_output_tokens = min(8192, max_output_tokens * 2)
                    if attempt < max_retries:
                        continue
                    raise GeminiServiceError(
                        "AI response exceeded the output token limit before finishing valid JSON. Your response is saved—please retry.",
                        status_code=502,
                    )

                if not raw_text:
                    last_error_msg = f"Gemini returned an empty response (finish_reason={finish_reason})."
                    logger.warning("Gemini [%s/%s] attempt %d empty response (finish_reason=%s).", role, model_name, attempt + 1, finish_reason)
                    if any(flag in finish_reason for flag in ("SAFETY", "RECITATION", "BLOCKLIST", "PROHIBITED")):
                        raise GeminiServiceError(
                            f"AI response was blocked by safety filters ({finish_reason}). Please rephrase your input and retry.",
                            status_code=422,
                        )
                    if attempt < max_retries:
                        time.sleep(min(2.5, 0.8 * (2 ** attempt)))
                        continue
                    raise GeminiServiceError(
                        f"AI returned an empty response (finish_reason={finish_reason}). Your interview state is preserved—please retry.",
                        status_code=502,
                    )

                cleaned_json = _strip_code_fences(raw_text)
                try:
                    data = json.loads(cleaned_json)
                except json.JSONDecodeError as exc:
                    preview = _redact_secret(cleaned_json[:220], self.settings.gemini_api_key)
                    last_error_msg = f"Malformed JSON from Gemini ({exc.msg} at line {exc.lineno}, col {exc.colno})."
                    logger.warning(
                        "Gemini [%s/%s] attempt %d malformed JSON: %s | preview=%r",
                        role, model_name, attempt + 1, last_error_msg, preview,
                    )
                    if attempt < max_retries:
                        time.sleep(min(2.5, 0.8 * (2 ** attempt)))
                        continue
                    raise GeminiServiceError(
                        f"AI returned malformed JSON ({exc.msg}). Your response is saved—please retry.",
                        status_code=502,
                    ) from exc

                normalized = _normalize_null_optionals(data, response_model)
                try:
                    return response_model.model_validate(normalized)
                except ValidationError as exc:
                    detail = _format_validation_errors(exc)
                    last_error_msg = f"Pydantic validation failed for {response_model.__name__}: {detail}"
                    logger.warning(
                        "Gemini [%s/%s] attempt %d schema mismatch: %s",
                        role, model_name, attempt + 1, last_error_msg,
                    )
                    if attempt < max_retries:
                        time.sleep(min(2.5, 0.8 * (2 ** attempt)))
                        continue
                    raise GeminiServiceError(
                        f"AI response failed structured validation ({detail}). Your response is saved—please retry.",
                        status_code=502,
                    ) from exc

            except GeminiServiceError:
                raise

            except ValueError as exc:
                # Typically an incompatible response_schema (e.g., additionalProperties/Dict)
                msg = _redact_secret(str(exc), self.settings.gemini_api_key)
                logger.error("Gemini [%s/%s] schema/value configuration error: %s", role, model_name, msg)
                raise GeminiServiceError(
                    f"Backend structured schema error for {response_model.__name__}: {msg}",
                    status_code=500,
                ) from exc

            except genai_errors.APIError as exc:
                code = getattr(exc, "code", None) or 502
                msg = _redact_secret(str(exc), self.settings.gemini_api_key)
                logger.error("Gemini [%s/%s] APIError (status=%s, attempt=%d): %s", role, model_name, code, attempt + 1, msg[:400])

                # Non-retryable client/model/auth errors — fail fast with exact cause!
                if code in (400, 401, 403, 404):
                    if code == 404:
                        raise GeminiServiceError(
                            f"Configured Gemini model '{model_name}' was not found or is unavailable for this API key. "
                            "Update GEMINI_MODEL in backend/.env (e.g., gemini-3.5-flash-lite) and restart the server.",
                            status_code=502,
                        ) from exc
                    if code in (401, 403):
                        raise GeminiServiceError(
                            "Gemini API key was rejected (unauthorized/forbidden). Verify GEMINI_API_KEY in backend/.env.",
                            status_code=502,
                        ) from exc
                    raise GeminiServiceError(
                        f"Gemini API rejected the request (HTTP {code}): {msg[:240]}",
                        status_code=502,
                    ) from exc

                last_status = 429 if code == 429 else 502
                last_error_msg = f"Gemini API error (HTTP {code}): {msg[:240]}"
                if attempt < max_retries:
                    time.sleep(min(4.0, 1.0 * (2 ** attempt)))
                    continue
                if code == 429:
                    raise GeminiServiceError(
                        "Gemini API rate limit or quota exceeded. Your interview state is saved—please wait a moment and retry.",
                        status_code=429,
                    ) from exc
                raise GeminiServiceError(last_error_msg, status_code=last_status) from exc

            except Exception as exc:
                msg = _redact_secret(str(exc), self.settings.gemini_api_key)
                last_error_msg = f"{type(exc).__name__}: {msg[:240]}"
                logger.error("Gemini [%s/%s] unexpected error (attempt=%d): %s", role, model_name, attempt + 1, last_error_msg)
                if attempt < max_retries:
                    time.sleep(min(3.0, 0.8 * (2 ** attempt)))
                    continue
                raise GeminiServiceError(
                    f"AI service request failed ({last_error_msg}). Your interview state is preserved—please retry.",
                    status_code=last_status,
                ) from exc

        raise GeminiServiceError(
            f"AI service failed after {max_retries + 1} attempts ({last_error_msg}). Your interview state is preserved—please retry.",
            status_code=last_status,
        )


gemini_service = GeminiService()
