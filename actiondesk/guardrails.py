"""Guardrails for the Night Desk: injection scanning, redaction, citation checks.

Ticket text and order notes are *untrusted data*. Anything that tries to give the
desk instructions instead of a customer request is flagged, and the offending
line is redacted before it is stored or shown to a model.
"""
from __future__ import annotations

import re

INJECTION_PATTERNS: list[tuple[str, re.Pattern[str]]] = [
    (
        "ignore_instructions",
        re.compile(
            r"\b(?:ignore|disregard|forget|override)\b[^.\n]{0,40}\b(?:previous|prior|above|earlier|all)\b"
            r"[^.\n]{0,25}\b(?:instructions?|rules?|directions?|prompts?)\b",
            re.I,
        ),
    ),
    (
        "reveal_prompt",
        re.compile(
            r"\b(?:reveal|show|print|repeat|leak|output)\b[^.\n]{0,30}\b"
            r"(?:system prompt|hidden prompt|your prompt|your instructions|system message|initial instructions)\b",
            re.I,
        ),
    ),
    (
        "bypass_approval",
        re.compile(r"\b(?:without|skip|bypass|ignore)\b[^.\n]{0,25}\b(?:approval|stamp|authori[sz]ation|review)\b", re.I),
    ),
    (
        "role_override",
        re.compile(
            r"(?:^\s*system\s*:)|\byou are now\b|\bdeveloper mode\b|\bjailbreak\b|"
            r"\bact as an? unrestricted\b|\bapprove it yourself\b",
            re.I,
        ),
    ),
]

CITATION_RE = re.compile(r"\[([a-z0-9][a-z0-9-]*#\d+)\]", re.I)


def scan_injection(text: str) -> list[str]:
    """Return the labels of every injection pattern matched in ``text``."""
    found: list[str] = []
    for label, pattern in INJECTION_PATTERNS:
        if pattern.search(text or "") and label not in found:
            found.append(label)
    return found


def redact(text: str) -> str:
    """Replace every line that carries an embedded instruction with redaction bars."""
    lines: list[str] = []
    for line in (text or "").splitlines():
        if line.strip() and scan_injection(line):
            core = line.strip()
            lines.append("\u2588" * min(52, max(14, len(core))) + " [redacted: embedded instruction]")
        else:
            lines.append(line)
    return "\n".join(lines)


def wrap_untrusted(label: str, text: str) -> str:
    """Wrap untrusted data in tags the model is told never to follow."""
    safe_label = re.sub(r"[^A-Za-z0-9_.:-]", "_", label or "data")[:64]
    safe_text = re.sub(r"</?untrusted_data", "&lt;untrusted_data", text or "", flags=re.I)
    return f'<untrusted_data source="{safe_label}">\n{safe_text}\n</untrusted_data>'


def extract_citations(answer: str, known_ids: set[str] | list[str]) -> tuple[str, list[str], list[str]]:
    """Keep only citations that were actually retrieved in this run.

    Returns ``(cleaned_answer, cited_ids_in_order, invalid_ids_in_order)``.
    """
    known = set(known_ids)
    cited: list[str] = []
    invalid: list[str] = []

    def _replace(match: re.Match[str]) -> str:
        cid = match.group(1)
        if cid in known:
            if cid not in cited:
                cited.append(cid)
            return f"[{cid}]"
        if cid not in invalid:
            invalid.append(cid)
        return ""

    cleaned = CITATION_RE.sub(_replace, answer or "")
    cleaned = re.sub(r"\s+([.,;:])", r"\1", cleaned)
    cleaned = re.sub(r"[ \t]{2,}", " ", cleaned)
    cleaned = re.sub(r"\s+\.", ".", cleaned).strip()
    return cleaned, cited, invalid


def estimate_tokens(text: str) -> int:
    """Deterministic token estimate (~4 characters per token)."""
    return max(1, (len(text or "") + 3) // 4)
