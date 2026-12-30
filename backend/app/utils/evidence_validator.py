"""Evidence verification helpers to prevent fabricated candidate quotations."""

from __future__ import annotations

import re
from typing import List, Tuple

TOKEN_RE = re.compile(r"[a-z0-9']+")


def _normalize(text: str) -> str:
    return " ".join(TOKEN_RE.findall((text or "").lower()))


def verify_quote_in_transcript(quote: str, transcript: str, min_overlap: float = 0.72) -> Tuple[bool, str]:
    """Check whether a cited evidence quote is genuinely grounded in the transcript.

    Returns (is_verified, safe_quote).
    - Exact normalized substring match -> verified.
    - High token overlap (to tolerate minor punctuation/ellipsis) -> verified.
    - Otherwise -> unverified, returning a clear marker rather than inventing speech.
    """
    q_clean = (quote or "").strip().strip('"').strip("'")
    t_clean = (transcript or "").strip()

    if not q_clean or not t_clean:
        return False, "Insufficient evidence in candidate response."

    norm_q = _normalize(q_clean)
    norm_t = _normalize(t_clean)
    if not norm_q or not norm_t:
        return False, "Insufficient evidence in candidate response."

    if norm_q in norm_t:
        return True, q_clean

    q_tokens = norm_q.split()
    t_tokens_set = set(norm_t.split())
    if len(q_tokens) <= 2:
        return (all(tok in t_tokens_set for tok in q_tokens), q_clean if all(tok in t_tokens_set for tok in q_tokens) else "Insufficient evidence in candidate response.")

    matched = sum(1 for tok in q_tokens if tok in t_tokens_set)
    ratio = matched / max(1, len(q_tokens))
    if ratio >= min_overlap:
        return True, q_clean

    return False, "Evidence quote could not be verbatim-verified against transcript."


def filter_verified_quotes(quotes: List[str], transcript: str) -> Tuple[List[str], List[str]]:
    """Split AI-cited quotes into verified and unverified lists."""
    verified: List[str] = []
    unverified: List[str] = []
    for q in quotes or []:
        ok, cleaned = verify_quote_in_transcript(q, transcript)
        if ok:
            verified.append(cleaned)
        elif q and q.strip():
            unverified.append(q.strip())
    return verified, unverified
