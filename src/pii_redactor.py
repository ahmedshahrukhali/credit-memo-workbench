"""Pre-prompt PII redactor protecting sensitive borrower identifiers before LLM calls."""

from __future__ import annotations

import re
from dataclasses import dataclass, field

from .models import DocumentPage


@dataclass(frozen=True)
class RedactionResult:
    """Sanitized text plus deterministic counts by PII category."""

    sanitized_text: str
    total_redactions: int
    counts_by_type: dict[str, int] = field(default_factory=dict)


# Ordered carefully so account IDs and phone numbers are masked before 9-digit SIN checks,
# and dollar amounts / dates / ratios are never altered.
_PII_PATTERNS: list[tuple[str, re.Pattern[str], str]] = [
    (
        "EMAIL",
        re.compile(r"\b[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}\b"),
        "<REDACTED_EMAIL>",
    ),
    (
        "ACCOUNT",
        re.compile(
            r"\b(?:ACCT-\d{4,10}|\d{5}-\d{3}-\d{7}|Account\s*#?\s*[A-Z0-9-]{4,14})\b",
            re.IGNORECASE,
        ),
        "<REDACTED_ACCOUNT>",
    ),
    (
        "PHONE",
        re.compile(
            r"(?<!\d)(?:\+?1[-.\s])?(?:\(\d{3}\)[-.\s]?|\b\d{3}[-.\s])\d{3}[-.\s]\d{4}\b"
        ),
        "<REDACTED_PHONE>",
    ),
    (
        "CA_SIN",
        re.compile(r"(?<!\$)(?<!\d)\b\d{3}[-\s]\d{3}[-\s]\d{3}\b(?!\d)"),
        "<REDACTED_SIN>",
    ),
]


def redact_text(text: str) -> RedactionResult:
    """Mask Canadian SINs, account numbers, phone numbers, and emails in plain text."""
    sanitized = text
    counts: dict[str, int] = {}
    total = 0

    for label, pattern, replacement in _PII_PATTERNS:
        sanitized, count = pattern.subn(replacement, sanitized)
        if count > 0:
            counts[label] = counts.get(label, 0) + count
            total += count

    return RedactionResult(
        sanitized_text=sanitized,
        total_redactions=total,
        counts_by_type=counts,
    )


def redact_pages(pages: list[DocumentPage]) -> tuple[list[DocumentPage], int, dict[str, int]]:
    """Redact PII across all document pages while preserving page numbers and sections."""
    sanitized_pages: list[DocumentPage] = []
    total = 0
    breakdown: dict[str, int] = {}

    for page in pages:
        result = redact_text(page.text)
        sanitized_pages.append(
            DocumentPage(
                page_num=page.page_num,
                section=page.section,
                text=result.sanitized_text,
            )
        )
        total += result.total_redactions
        for key, count in result.counts_by_type.items():
            breakdown[key] = breakdown.get(key, 0) + count

    return sanitized_pages, total, breakdown
