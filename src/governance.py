"""Mandatory Credit Officer HITL approval gate and SQLite memo persistence."""

from __future__ import annotations

import hashlib
import sqlite3
from contextlib import contextmanager
from pathlib import Path
from typing import Iterator, Literal, Optional

from .audit_log import AuditLogStore
from .models import AuditRecord, CreditMemoDraft

_ALLOWED_TRANSITIONS: dict[str, set[str]] = {
    "PENDING_REVIEW": {"APPROVED", "REVISED", "REJECTED"},
    "REVISED": {"APPROVED", "REVISED", "REJECTED"},
    "APPROVED": set(),
    "REJECTED": set(),
}


class GovernanceStore:
    """Manages credit memo persistence, HITL state transitions, and linked audit records."""

    def __init__(self, db_path: str | Path) -> None:
        self.db_path = str(db_path)
        self.audit_log = AuditLogStore(self.db_path)
        self._init_db()

    @contextmanager
    def _connect(self) -> Iterator[sqlite3.Connection]:
        conn = sqlite3.connect(self.db_path)
        conn.row_factory = sqlite3.Row
        try:
            yield conn
        finally:
            conn.close()

    def _init_db(self) -> None:
        with self._connect() as conn:
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS credit_memos (
                    memo_id TEXT PRIMARY KEY,
                    doc_id TEXT NOT NULL,
                    doc_sha256 TEXT NOT NULL,
                    review_status TEXT NOT NULL,
                    created_at TEXT NOT NULL,
                    payload_json TEXT NOT NULL
                )
                """
            )
            conn.commit()

    def save_draft(
        self,
        memo: CreditMemoDraft,
        *,
        doc_sha256: str,
        prompt_sha256: str,
        model_id: str,
        prompt_tokens: int,
        completion_tokens: int,
        estimated_cost_usd: float,
        latency_ms: float,
    ) -> tuple[CreditMemoDraft, AuditRecord]:
        """Persist a new PENDING_REVIEW draft and append a MEMO_GENERATED audit record."""
        enforced = memo.model_copy(update={"review_status": "PENDING_REVIEW"})
        with self._connect() as conn:
            conn.execute(
                """
                INSERT INTO credit_memos (
                    memo_id, doc_id, doc_sha256, review_status, created_at, payload_json
                ) VALUES (?, ?, ?, ?, ?, ?)
                """,
                (
                    enforced.memo_id,
                    enforced.doc_id,
                    doc_sha256,
                    enforced.review_status,
                    enforced.created_at.isoformat(),
                    enforced.model_dump_json(),
                ),
            )
            conn.commit()

        audit_rec = self.audit_log.append_record(
            memo_id=enforced.memo_id,
            event_type="MEMO_GENERATED",
            doc_sha256=doc_sha256,
            prompt_sha256=prompt_sha256,
            model_id=model_id,
            prompt_tokens=prompt_tokens,
            completion_tokens=completion_tokens,
            estimated_cost_usd=estimated_cost_usd,
            latency_ms=latency_ms,
        )
        return enforced, audit_rec

    def get_memo(self, memo_id: str) -> Optional[CreditMemoDraft]:
        """Load a CreditMemoDraft by memo_id, or return None if not found."""
        with self._connect() as conn:
            row = conn.execute(
                "SELECT payload_json FROM credit_memos WHERE memo_id = ?",
                (memo_id,),
            ).fetchone()
        if row is None:
            return None
        return CreditMemoDraft.model_validate_json(row["payload_json"])

    def list_memos(self) -> list[CreditMemoDraft]:
        """List all persisted credit memos newest-first."""
        with self._connect() as conn:
            rows = conn.execute(
                "SELECT payload_json FROM credit_memos ORDER BY created_at DESC"
            ).fetchall()
        return [CreditMemoDraft.model_validate_json(row["payload_json"]) for row in rows]

    def submit_review(
        self,
        memo_id: str,
        *,
        decision: Literal["APPROVED", "REVISED", "REJECTED"],
        reviewer_id: str,
        reviewer_notes: str = "",
    ) -> tuple[CreditMemoDraft, AuditRecord]:
        """Apply a Credit Officer HITL transition and log a cryptographic audit receipt."""
        with self._connect() as conn:
            row = conn.execute(
                "SELECT doc_sha256, payload_json FROM credit_memos WHERE memo_id = ?",
                (memo_id,),
            ).fetchone()
            if row is None:
                raise KeyError(f"Credit memo '{memo_id}' not found")

            current = CreditMemoDraft.model_validate_json(row["payload_json"])
            allowed = _ALLOWED_TRANSITIONS.get(current.review_status, set())
            if decision not in allowed:
                raise ValueError(
                    f"Invalid review transition from '{current.review_status}' to '{decision}'"
                )

            updated = current.model_copy(
                update={
                    "review_status": decision,
                    "reviewed_by": reviewer_id.strip(),
                    "reviewer_notes": reviewer_notes.strip(),
                }
            )
            conn.execute(
                """
                UPDATE credit_memos
                SET review_status = ?, payload_json = ?
                WHERE memo_id = ?
                """,
                (updated.review_status, updated.model_dump_json(), memo_id),
            )
            conn.commit()
            doc_sha256 = str(row["doc_sha256"])

        decision_hash = hashlib.sha256(
            f"{memo_id}|{decision}|{reviewer_id}|{reviewer_notes}".encode("utf-8")
        ).hexdigest()
        audit_rec = self.audit_log.append_record(
            memo_id=memo_id,
            event_type=f"MEMO_REVIEW_{decision}",
            doc_sha256=doc_sha256,
            prompt_sha256=decision_hash,
            model_id=f"hitl:{reviewer_id.strip()}",
            prompt_tokens=0,
            completion_tokens=0,
            estimated_cost_usd=0.0,
            latency_ms=0.0,
        )
        return updated, audit_rec

    @staticmethod
    def can_export(memo: CreditMemoDraft) -> bool:
        """Memos may only be exported after explicit Credit Officer APPROVED sign-off."""
        return memo.review_status == "APPROVED"
