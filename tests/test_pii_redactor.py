"""Unit tests for pre-prompt PII redaction hygiene."""

from __future__ import annotations

from src.pii_redactor import redact_text


def test_redacts_sin_accounts_emails_and_phones() -> None:
    raw = (
        "CFO: Jane Doe (jane.doe@borrowercorp.ca | (416) 555-0192)\n"
        "Facility Account: ACCT-998120 | Transit: 00123-001-7745120\n"
        "Director SIN: 412-889-301 | Alt Phone: 647-555-0144"
    )
    res = redact_text(raw)
    assert "jane.doe@borrowercorp.ca" not in res.sanitized_text
    assert "416" not in res.sanitized_text
    assert "647-555-0144" not in res.sanitized_text
    assert "ACCT-998120" not in res.sanitized_text
    assert "00123-001-7745120" not in res.sanitized_text
    assert "412-889-301" not in res.sanitized_text

    assert "<REDACTED_EMAIL>" in res.sanitized_text
    assert "<REDACTED_ACCOUNT>" in res.sanitized_text
    assert "<REDACTED_PHONE>" in res.sanitized_text
    assert "<REDACTED_SIN>" in res.sanitized_text
    assert res.total_redactions == 6


def test_financial_figures_ratios_and_dates_are_never_redacted() -> None:
    financial_text = (
        "Fiscal Year Ended: December 31, 2025\n"
        "Revenue: $485.0M | Total Debt: $1,250,000 | Adjusted EBITDA: $92.0M\n"
        "Total Leverage Ratio: <= 3.50x | Interest Coverage: >= 3.00x"
    )
    res = redact_text(financial_text)
    assert res.total_redactions == 0
    assert res.sanitized_text == financial_text
