"""Unit tests for HITL approval state transitions and SHA-256 audit chain integrity."""

from __future__ import annotations

import sqlite3
from pathlib import Path

import pytest

from src.governance import GovernanceStore
from src.models import CreditMemoDraft


def _draft(memo_id: str = "MEMO-TEST01") -> CreditMemoDraft:
    return CreditMemoDraft(
        memo_id=memo_id,
        borrower_name="Test Borrower Inc.",
        doc_id="test_doc",
        executive_summary="Summary text.",
    )


def test_hitl_transitions_and_export_gate(tmp_path: Path) -> None:
    db_path = tmp_path / "gov.db"
    store = GovernanceStore(db_path)

    saved, _ = store.save_draft(
        _draft("MEMO-1"),
        doc_sha256="d" * 64,
        prompt_sha256="p" * 64,
        model_id="mock",
        prompt_tokens=100,
        completion_tokens=50,
        estimated_cost_usd=0.0,
        latency_ms=12.5,
    )
    assert saved.review_status == "PENDING_REVIEW"
    assert store.can_export(saved) is False

    revised, _ = store.submit_review(
        "MEMO-1",
        decision="REVISED",
        reviewer_id="officer.a",
        reviewer_notes="Clarify liquidity note",
    )
    assert revised.review_status == "REVISED"
    assert store.can_export(revised) is False

    approved, _ = store.submit_review(
        "MEMO-1",
        decision="APPROVED",
        reviewer_id="officer.a",
        reviewer_notes="Approved with standard conditions",
    )
    assert approved.review_status == "APPROVED"
    assert store.can_export(approved) is True

    with pytest.raises(ValueError, match="Invalid review transition"):
        store.submit_review("MEMO-1", decision="REJECTED", reviewer_id="officer.b")

    chain_valid, broken_idx, total = store.audit_log.verify_chain()
    assert chain_valid is True
    assert broken_idx is None
    assert total == 3


def test_sha256_chain_detects_tampering(tmp_path: Path) -> None:
    db_path = tmp_path / "tamper.db"
    store = GovernanceStore(db_path)

    store.save_draft(
        _draft("MEMO-2"),
        doc_sha256="a" * 64,
        prompt_sha256="b" * 64,
        model_id="mock",
        prompt_tokens=10,
        completion_tokens=10,
        estimated_cost_usd=0.0,
        latency_ms=5.0,
    )
    store.submit_review("MEMO-2", decision="REJECTED", reviewer_id="officer.c")

    valid_before, _, _ = store.audit_log.verify_chain()
    assert valid_before is True

    # Simulate direct SQLite tampering on the first audit record
    with sqlite3.connect(str(db_path)) as conn:
        conn.execute("UPDATE audit_records SET model_id = 'tampered-model' WHERE id = 1")
        conn.commit()

    valid_after, broken_idx, _ = store.audit_log.verify_chain()
    assert valid_after is False
    assert broken_idx == 0
