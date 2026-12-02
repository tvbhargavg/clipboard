"""Content classification, hashing, preview formatting, and privacy checks."""

from __future__ import annotations

import hashlib
import re

from .models import ContentType

URL_RE = re.compile(
    r"^(?:https?://|ftp://|www\.)[^\s/$.?#].[^\s]*$",
    re.IGNORECASE,
)

CODE_PATTERNS = (
    re.compile(r"^\s*#!/"),
    re.compile(r"^\s*(?:import|from\s+\S+\s+import|export\s+(?:default|const|function|class)|package\s+\S+)", re.MULTILINE),
    re.compile(r"^\s*(?:def|async\s+def|class|function|const|let|var|fn|pub\s+fn|struct|interface)\s+\w+", re.MULTILINE),
    re.compile(r"^\s*(?:SELECT|INSERT\s+INTO|UPDATE\s+\w+\s+SET|DELETE\s+FROM|CREATE\s+TABLE)\b", re.IGNORECASE | re.MULTILINE),
    re.compile(r"^\s*<(?:/?[a-zA-Z][a-zA-Z0-9-]*(?:\s+[^>]*)?>|!DOCTYPE\b)"),
    re.compile(r"[;{}]\s*$", re.MULTILINE),
)

SENSITIVE_MIME_HINTS = (
    "x-kde-passwordmanagerhint",
    "application/x-keepass",
)


def compute_text_hash(text: str) -> str:
    """Return SHA-256 hex digest of UTF-8 text."""
    return hashlib.sha256(text.encode("utf-8", errors="replace")).hexdigest()


def compute_bytes_hash(data: bytes) -> str:
    """Return SHA-256 hex digest of raw bytes."""
    return hashlib.sha256(data).hexdigest()


def is_sensitive_source(
    source_app: str | None,
    mime_types: list[str] | tuple[str, ...] | None,
    excluded_apps: list[str],
) -> bool:
    """Return True if clipboard payload comes from a password manager or secret hint."""
    if mime_types:
        lowered_mimes = {m.strip().lower() for m in mime_types if m}
        for hint in SENSITIVE_MIME_HINTS:
            if hint in lowered_mimes:
                return True

    if source_app:
        lowered_app = source_app.strip().lower()
        if lowered_app:
            for pattern in excluded_apps:
                p = pattern.strip().lower()
                if p and (p == lowered_app or p in lowered_app):
                    return True
    return False


def classify_text(text: str) -> ContentType:
    """Classify plain text into URL, CODE, or TEXT."""
    stripped = text.strip()
    if not stripped:
        return ContentType.TEXT

    if "\n" not in stripped and len(stripped) <= 2048 and URL_RE.match(stripped):
        return ContentType.URL

    if (stripped.startswith("{") and stripped.endswith("}")) or (
        stripped.startswith("[") and stripped.endswith("]") and ":" in stripped
    ):
        return ContentType.CODE

    matches = 0
    for pattern in CODE_PATTERNS:
        if pattern.search(stripped):
            matches += 1
            if matches >= 2 or (pattern is CODE_PATTERNS[0]) or (pattern is CODE_PATTERNS[3]):
                return ContentType.CODE

    lines = stripped.splitlines()
    if len(lines) >= 2:
        indented = sum(1 for ln in lines if ln.startswith(("    ", "\t")))
        if indented >= 2 and any(ch in stripped for ch in ("(", ")", "{", "}", "=", "=>", "->")):
            return ContentType.CODE

    return ContentType.TEXT


def make_preview_text(text: str, max_chars: int = 240, max_lines: int = 4) -> str:
    """Create a compact single/multi-line preview string without mutating stored text."""
    normalized = text.replace("\r\n", "\n").replace("\r", "\n").strip()
    if not normalized:
        return "(Empty text)"

    lines = normalized.splitlines()
    truncated = False
    if len(lines) > max_lines:
        lines = lines[:max_lines]
        truncated = True

    joined = "\n".join(line.rstrip() for line in lines)
    if len(joined) > max_chars:
        joined = joined[: max_chars - 1].rstrip()
        truncated = True

    if truncated and not joined.endswith("…"):
        joined += "…"
    return joined
