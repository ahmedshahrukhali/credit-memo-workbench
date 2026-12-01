"""Strict Pydantic v2 data contracts for Credit-Memo-Workbench."""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Literal, Optional

from pydantic import BaseModel, Field


class Citation(BaseModel):
    """Exact page-level source reference backing an extracted figure or rule."""

    doc_id: str
    page_num: int = Field(..., ge=1)
    quote_span: str
    verified: bool = False


class ExtractedMetric(BaseModel):
    """Structured financial metric extracted from a borrower filing."""

    name: str
    value: Optional[float] = None
    currency: str = "CAD"
    unit_scale: Literal["UNITS", "THOUSANDS", "MILLIONS"] = "MILLIONS"
    fiscal_period: str = "FY2025"
    status: Literal["VERIFIED", "UNVERIFIED", "NOT_FOUND"]
    citation: Optional[Citation] = None


class CovenantRule(BaseModel):
    """Quantitative maintenance covenant extracted from a credit agreement."""

    name: str
    metric_key: Literal["leverage_ratio", "interest_coverage", "dscr", "min_liquidity"]
    operator: Literal["<=", ">="]
    threshold: float
    warning_buffer_pct: float = Field(default=0.10, ge=0.0, le=0.50)
    citation: Optional[Citation] = None


class CovenantEvaluation(BaseModel):
    """Deterministic Python evaluation result for a single financial covenant."""

    rule_name: str
    metric_key: str
    computed_value: Optional[float] = None
    threshold: float
    operator: str
    headroom: Optional[float] = None
    headroom_pct: Optional[float] = None
    status: Literal["PASS", "WARNING", "BREACH", "INSUFFICIENT_DATA"]
    formula_trace: str


class CreditMemoDraft(BaseModel):
    """Credit underwriting memo subject to mandatory Credit Officer HITL review."""

    memo_id: str
    borrower_name: str
    doc_id: str
    review_status: Literal["PENDING_REVIEW", "APPROVED", "REVISED", "REJECTED"] = "PENDING_REVIEW"
    executive_summary: str
    extracted_metrics: list[ExtractedMetric] = Field(default_factory=list)
    covenant_results: list[CovenantEvaluation] = Field(default_factory=list)
    key_risks: list[str] = Field(default_factory=list)
    missing_or_flagged_items: list[str] = Field(default_factory=list)
    pii_redactions_count: int = 0
    created_at: datetime = Field(default_factory=lambda: datetime.now(timezone.utc))
    reviewed_by: Optional[str] = None
    reviewer_notes: Optional[str] = None


class AuditRecord(BaseModel):
    """Append-only SHA-256 hash-chained audit record for OSFI E-23 compliance."""

    audit_id: str
    memo_id: str
    event_type: str
    doc_sha256: str
    prompt_sha256: str
    model_id: str
    prompt_tokens: int = 0
    completion_tokens: int = 0
    estimated_cost_usd: float = 0.0
    latency_ms: float = 0.0
    payload_sha256: str
    prev_hash: str
    timestamp: datetime = Field(default_factory=lambda: datetime.now(timezone.utc))


class DocumentPage(BaseModel):
    """Single sanitized page of an ingested borrower document."""

    page_num: int = Field(..., ge=1)
    section: str = "Document Body"
    text: str


class IngestedDocument(BaseModel):
    """Normalized, PII-redacted borrower package ready for indexing and extraction."""

    doc_id: str
    borrower_name: str
    industry: str = "Commercial Borrower"
    jurisdiction: str = "Canada"
    currency: str = "CAD"
    fiscal_period: str = "FY2025"
    doc_sha256: str
    pii_redactions_count: int = 0
    pii_breakdown: dict[str, int] = Field(default_factory=dict)
    pages: list[DocumentPage] = Field(default_factory=list)


class DocumentChunk(BaseModel):
    """Table-aware retrieval chunk tied to an exact page number."""

    chunk_id: str
    doc_id: str
    page_num: int = Field(..., ge=1)
    section: str
    text: str


class IngestRequest(BaseModel):
    """JSON payload to ingest a raw text or page-structured borrower package."""

    doc_id: str
    borrower_name: str
    fiscal_period: str = "FY2025"
    currency: str = "CAD"
    industry: str = "Commercial Borrower"
    jurisdiction: str = "Canada"
    text: Optional[str] = None
    pages: Optional[list[DocumentPage]] = None


class IngestResponse(BaseModel):
    """Response returned after document ingestion, PII redaction, and indexing."""

    doc_id: str
    borrower_name: str
    fiscal_period: str
    page_count: int
    chunk_count: int
    doc_sha256: str
    pii_redactions_count: int
    pii_breakdown: dict[str, int]


class GenerateMemoRequest(BaseModel):
    """Request to extract financials, verify citations, check covenants, and draft memo."""

    doc_id: str


class ReviewDecisionRequest(BaseModel):
    """Credit Officer HITL review decision payload."""

    decision: Literal["APPROVED", "REVISED", "REJECTED"]
    reviewer_id: str = Field(..., min_length=1)
    reviewer_notes: str = ""


class SampleFilingInfo(BaseModel):
    """Metadata summary for a pre-loaded borrower filing."""

    doc_id: str
    borrower_name: str
    industry: str
    jurisdiction: str
    fiscal_period: str
    page_count: int
    pii_redactions_count: int


class HealthResponse(BaseModel):
    """Service liveness and configuration telemetry."""

    status: str
    version: str
    llm_provider: str
    qdrant_mode: str
    audit_chain_valid: bool
    ingested_documents: int


class AuditLogResponse(BaseModel):
    """Append-only audit ledger payload with cryptographic chain verification status."""

    chain_valid: bool
    broken_at_index: Optional[int] = None
    total_records: int
    records: list[AuditRecord] = Field(default_factory=list)
