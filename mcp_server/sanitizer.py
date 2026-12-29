"""Sensitive data sanitizer & context trimmer for AIOps tool outputs."""

from __future__ import annotations

import re
from typing import Tuple

REDACTION_PATTERNS: list[tuple[str, re.Pattern[str], str]] = [
    (
        "private_key",
        re.compile(
            r"-----BEGIN [A-Z ]*PRIVATE KEY-----[\s\S]*?-----END [A-Z ]*PRIVATE KEY-----",
            re.MULTILINE,
        ),
        "[REDACTED_PRIVATE_KEY]",
    ),
    (
        "bearer_token",
        re.compile(r"(Authorization\s*:\s*Bearer\s+)[^\s\"',;]+", re.IGNORECASE),
        r"\1[REDACTED_TOKEN]",
    ),
    (
        "sk_key",
        re.compile(r"\bsk-[A-Za-z0-9_\-]{8,}\b"),
        "[REDACTED_API_KEY]",
    ),
    (
        "kv_secret",
        re.compile(
            r"(\b(?:password|passwd|pwd|db_password|secret|api_key|apikey|access_token|token)\s*[=:]\s*)([^\s\"',;]+)",
            re.IGNORECASE,
        ),
        r"\1[REDACTED]",
    ),
    (
        "cookie_header",
        re.compile(r"(Cookie\s*:\s*)[^\r\n]+", re.IGNORECASE),
        r"\1[REDACTED_COOKIE]",
    ),
]


def sanitize_text(text: str) -> Tuple[str, int]:
    """Redact credentials/secrets from raw logs before sending context to any LLM.

    Returns:
        (sanitized_text, redaction_count)
    """
    if not text:
        return "", 0

    redacted = text
    total_hits = 0
    for _, pattern, replacement in REDACTION_PATTERNS:
        redacted, count = pattern.subn(replacement, redacted)
        total_hits += count
    return redacted, total_hits


def truncate_text(text: str, max_chars: int = 1200) -> str:
    """Keep the most informative tail when raw tool output exceeds context budget."""
    if not text or len(text) <= max_chars:
        return text
    head_notice = f"...[truncated {len(text) - max_chars} chars for context budget]...\n"
    keep = max(100, max_chars - len(head_notice))
    return head_notice + text[-keep:]
