"""Append-only SHA-256 hash-chained SQLite audit ledger for OSFI E-23 compliance."""

from __future__ import annotations

import hashlib
import json
import sqlite3
import uuid
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path
from typing import Iterator, Optional

from .models import AuditRecord

GENESIS_HASH = "0" * 64


def compute_payload_hash(
    *,
    audit_id: str,
    memo_id: str,
    event_type: str,
    doc_sha256: str,
    prompt_sha256: str,
    model_id: str,
    prompt_tokens: int,
    completion_tokens: int,
    estimated_cost_usd: float,
    latency_ms: float,
    prev_hash: str,
    timestamp_iso: str,
) -> str:
    """Compute canonical SHA-256 digest over all audit payload fields and prev_hash."""
    canonical = json.dumps(
        {
            "audit_id": audit_id,
            "memo_id": memo_id,
            "event_type": event_type,
            "doc_sha256": doc_sha256,
            "prompt_sha256": prompt_sha256,
            "model_id": model_id,
            "prompt_tokens": int(prompt_tokens),
            "completion_tokens": int(completion_tokens),
            "estimated_cost_usd": round(float(estimated_cost_usd), 8),
            "latency_ms": round(float(latency_ms), 4),
            "prev_hash": prev_hash,
            "timestamp": timestamp_iso,
        },
        sort_keys=True,
        separators=(",", ":"),
    )
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


class AuditLogStore:
    """SQLite-backed append-only SHA-256 hash-chained audit ledger."""

    def __init__(self, db_path: str | Path) -> None:
        self.db_path = str(db_path)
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
                CREATE TABLE IF NOT EXISTS audit_records (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    audit_id TEXT NOT NULL UNIQUE,
                    memo_id TEXT NOT NULL,
                    event_type TEXT NOT NULL,
                    doc_sha256 TEXT NOT NULL,
                    prompt_sha256 TEXT NOT NULL,
                    model_id TEXT NOT NULL,
                    prompt_tokens INTEGER NOT NULL,
                    completion_tokens INTEGER NOT NULL,
                    estimated_cost_usd REAL NOT NULL,
                    latency_ms REAL NOT NULL,
                    payload_sha256 TEXT NOT NULL,
                    prev_hash TEXT NOT NULL,
                    timestamp TEXT NOT NULL
                )
                """
            )
            conn.commit()

    def append_record(
        self,
        *,
        memo_id: str,
        event_type: str,
        doc_sha256: str,
        prompt_sha256: str,
        model_id: str,
        prompt_tokens: int = 0,
        completion_tokens: int = 0,
        estimated_cost_usd: float = 0.0,
        latency_ms: float = 0.0,
    ) -> AuditRecord:
        """Append a new tamper-evident audit entry linked to the previous record hash."""
        now = datetime.now(timezone.utc)
        timestamp_iso = now.isoformat()
        audit_id = f"AUD-{uuid.uuid4().hex[:10].upper()}"

        with self._connect() as conn:
            row = conn.execute(
                "SELECT payload_sha256 FROM audit_records ORDER BY id DESC LIMIT 1"
            ).fetchone()
            prev_hash = str(row["payload_sha256"]) if row is not None else GENESIS_HASH

            payload_sha256 = compute_payload_hash(
                audit_id=audit_id,
                memo_id=memo_id,
                event_type=event_type,
                doc_sha256=doc_sha256,
                prompt_sha256=prompt_sha256,
                model_id=model_id,
                prompt_tokens=prompt_tokens,
                completion_tokens=completion_tokens,
                estimated_cost_usd=estimated_cost_usd,
                latency_ms=latency_ms,
                prev_hash=prev_hash,
                timestamp_iso=timestamp_iso,
            )

            conn.execute(
                """
                INSERT INTO audit_records (
                    audit_id, memo_id, event_type, doc_sha256, prompt_sha256,
                    model_id, prompt_tokens, completion_tokens, estimated_cost_usd,
                    latency_ms, payload_sha256, prev_hash, timestamp
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    audit_id,
                    memo_id,
                    event_type,
                    doc_sha256,
                    prompt_sha256,
                    model_id,
                    int(prompt_tokens),
                    int(completion_tokens),
                    round(float(estimated_cost_usd), 8),
                    round(float(latency_ms), 4),
                    payload_sha256,
                    prev_hash,
                    timestamp_iso,
                ),
            )
            conn.commit()

        return AuditRecord(
            audit_id=audit_id,
            memo_id=memo_id,
            event_type=event_type,
            doc_sha256=doc_sha256,
            prompt_sha256=prompt_sha256,
            model_id=model_id,
            prompt_tokens=prompt_tokens,
            completion_tokens=completion_tokens,
            estimated_cost_usd=round(float(estimated_cost_usd), 8),
            latency_ms=round(float(latency_ms), 4),
            payload_sha256=payload_sha256,
            prev_hash=prev_hash,
            timestamp=now,
        )

    def list_records(self, memo_id: Optional[str] = None) -> list[AuditRecord]:
        """Return ordered audit records, optionally filtered by memo_id."""
        with self._connect() as conn:
            if memo_id:
                rows = conn.execute(
                    "SELECT * FROM audit_records WHERE memo_id = ? ORDER BY id ASC",
                    (memo_id,),
                ).fetchall()
            else:
                rows = conn.execute("SELECT * FROM audit_records ORDER BY id ASC").fetchall()

        return [
            AuditRecord(
                audit_id=row["audit_id"],
                memo_id=row["memo_id"],
                event_type=row["event_type"],
                doc_sha256=row["doc_sha256"],
                prompt_sha256=row["prompt_sha256"],
                model_id=row["model_id"],
                prompt_tokens=int(row["prompt_tokens"]),
                completion_tokens=int(row["completion_tokens"]),
                estimated_cost_usd=float(row["estimated_cost_usd"]),
                latency_ms=float(row["latency_ms"]),
                payload_sha256=row["payload_sha256"],
                prev_hash=row["prev_hash"],
                timestamp=datetime.fromisoformat(row["timestamp"]),
            )
            for row in rows
        ]

    def verify_chain(self) -> tuple[bool, Optional[int], int]:
        """Recompute every SHA-256 digest and verify prev_hash linkage across the full ledger."""
        records = self.list_records()
        expected_prev = GENESIS_HASH

        for idx, rec in enumerate(records):
            if rec.prev_hash != expected_prev:
                return False, idx, len(records)

            expected_payload = compute_payload_hash(
                audit_id=rec.audit_id,
                memo_id=rec.memo_id,
                event_type=rec.event_type,
                doc_sha256=rec.doc_sha256,
                prompt_sha256=rec.prompt_sha256,
                model_id=rec.model_id,
                prompt_tokens=rec.prompt_tokens,
                completion_tokens=rec.completion_tokens,
                estimated_cost_usd=rec.estimated_cost_usd,
                latency_ms=rec.latency_ms,
                prev_hash=rec.prev_hash,
                timestamp_iso=rec.timestamp.isoformat(),
            )
            if rec.payload_sha256 != expected_payload:
                return False, idx, len(records)

            expected_prev = rec.payload_sha256

        return True, None, len(records)
