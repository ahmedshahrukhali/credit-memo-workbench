"""FastAPI application and service orchestration for Credit-Memo-Workbench."""

from __future__ import annotations

import json
import time
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI, File, Form, HTTPException, UploadFile
from fastapi.responses import HTMLResponse, PlainTextResponse

from .citation_verifier import verify_all
from .config import Settings, get_settings
from .covenant_engine import evaluate_covenants
from .dashboard_html import DASHBOARD_HTML
from .extractor import extract_structured_package
from .governance import GovernanceStore
from .llm_client import PROMPT_SHA256, build_llm_client
from .memo_drafter import draft_credit_memo, render_memo_markdown
from .models import (
    AuditLogResponse,
    CreditMemoDraft,
    DocumentPage,
    GenerateMemoRequest,
    HealthResponse,
    IngestedDocument,
    IngestRequest,
    IngestResponse,
    ReviewDecisionRequest,
    SampleFilingInfo,
)
from .parser import (
    build_ingested_document,
    chunk_document,
    load_sample_filing,
    parse_pdf_bytes,
    parse_text_document,
)
from .retriever import HybridRetriever
from .telemetry import configure_telemetry, traced_stage

_DEFAULT_SAMPLES_DIR = Path(__file__).resolve().parent.parent / "data" / "sample_filings"


class WorkbenchService:
    """Orchestrates document ingestion, hybrid indexing, extraction, verification, and HITL."""

    def __init__(
        self,
        settings: Settings | None = None,
        samples_dir: Path | None = None,
    ) -> None:
        self.settings = settings or get_settings()
        configure_telemetry(
            service_name=self.settings.otel_service_name,
            exporter_mode=self.settings.otel_exporter,
        )
        self.retriever = HybridRetriever(qdrant_url=self.settings.qdrant_url)
        self.llm_client = build_llm_client(self.settings)
        self.governance = GovernanceStore(self.settings.audit_db_path)
        self.documents: dict[str, IngestedDocument] = {}
        self.sample_doc_ids: list[str] = []

        target_samples = samples_dir if samples_dir is not None else _DEFAULT_SAMPLES_DIR
        if target_samples.exists():
            self._load_sample_filings(target_samples)

    def _load_sample_filings(self, samples_dir: Path) -> None:
        for path in sorted(samples_dir.glob("*.json")):
            doc = load_sample_filing(path)
            self._register_document(doc)
            self.sample_doc_ids.append(doc.doc_id)

    def _register_document(self, doc: IngestedDocument) -> int:
        with traced_stage("ingest", {"doc_id": doc.doc_id, "pages": len(doc.pages)}):
            chunks = chunk_document(doc)
            self.retriever.index_chunks(doc.doc_id, chunks)
            self.documents[doc.doc_id] = doc
            return len(chunks)

    def list_samples(self) -> list[SampleFilingInfo]:
        return [
            SampleFilingInfo(
                doc_id=doc.doc_id,
                borrower_name=doc.borrower_name,
                industry=doc.industry,
                jurisdiction=doc.jurisdiction,
                fiscal_period=doc.fiscal_period,
                page_count=len(doc.pages),
                pii_redactions_count=doc.pii_redactions_count,
            )
            for doc_id in self.sample_doc_ids
            if (doc := self.documents.get(doc_id)) is not None
        ]

    def ingest_payload(self, req: IngestRequest) -> IngestResponse:
        if req.pages:
            raw_bytes = json.dumps([p.model_dump() for p in req.pages]).encode("utf-8")
            doc = build_ingested_document(
                doc_id=req.doc_id,
                borrower_name=req.borrower_name,
                pages=req.pages,
                raw_bytes=raw_bytes,
                fiscal_period=req.fiscal_period,
                currency=req.currency,
                industry=req.industry,
                jurisdiction=req.jurisdiction,
            )
        elif req.text is not None:
            doc = parse_text_document(
                text=req.text,
                doc_id=req.doc_id,
                borrower_name=req.borrower_name,
                fiscal_period=req.fiscal_period,
                currency=req.currency,
                industry=req.industry,
                jurisdiction=req.jurisdiction,
            )
        else:
            raise ValueError("Provide either 'text' or 'pages' to ingest a filing")

        chunk_count = self._register_document(doc)
        return IngestResponse(
            doc_id=doc.doc_id,
            borrower_name=doc.borrower_name,
            fiscal_period=doc.fiscal_period,
            page_count=len(doc.pages),
            chunk_count=chunk_count,
            doc_sha256=doc.doc_sha256,
            pii_redactions_count=doc.pii_redactions_count,
            pii_breakdown=doc.pii_breakdown,
        )

    def ingest_uploaded_file(
        self,
        *,
        filename: str,
        content: bytes,
        doc_id: str,
        borrower_name: str,
        fiscal_period: str = "FY2025",
    ) -> IngestResponse:
        lower = filename.lower()
        if lower.endswith(".pdf") or content.startswith(b"%PDF"):
            doc = parse_pdf_bytes(
                data=content,
                doc_id=doc_id,
                borrower_name=borrower_name,
                fiscal_period=fiscal_period,
            )
        elif lower.endswith(".json"):
            payload = json.loads(content.decode("utf-8"))
            pages = [DocumentPage.model_validate(p) for p in payload.get("pages", [])]
            doc = build_ingested_document(
                doc_id=doc_id or str(payload.get("doc_id", "uploaded_doc")),
                borrower_name=borrower_name or str(payload.get("borrower_name", "Unknown")),
                pages=pages,
                raw_bytes=content,
                fiscal_period=fiscal_period or str(payload.get("fiscal_period", "FY2025")),
            )
        else:
            doc = parse_text_document(
                text=content.decode("utf-8", errors="replace"),
                doc_id=doc_id,
                borrower_name=borrower_name,
                fiscal_period=fiscal_period,
            )

        chunk_count = self._register_document(doc)
        return IngestResponse(
            doc_id=doc.doc_id,
            borrower_name=doc.borrower_name,
            fiscal_period=doc.fiscal_period,
            page_count=len(doc.pages),
            chunk_count=chunk_count,
            doc_sha256=doc.doc_sha256,
            pii_redactions_count=doc.pii_redactions_count,
            pii_breakdown=doc.pii_breakdown,
        )

    def generate_memo(self, doc_id: str) -> CreditMemoDraft:
        doc = self.documents.get(doc_id)
        if doc is None:
            raise KeyError(f"Document '{doc_id}' is not ingested")

        pipeline_start = time.perf_counter()
        bundle = extract_structured_package(doc, self.retriever, self.llm_client)

        with traced_stage("verify", {"doc_id": doc_id}):
            verified_metrics, verified_covenants = verify_all(
                bundle.metrics, bundle.covenants, doc
            )

        with traced_stage("covenant_eval", {"doc_id": doc_id, "rules": len(verified_covenants)}):
            covenant_results = evaluate_covenants(verified_covenants, verified_metrics)

        draft = draft_credit_memo(
            doc=doc,
            metrics=verified_metrics,
            covenant_rules=verified_covenants,
            covenant_results=covenant_results,
            llm_client=self.llm_client,
        )
        total_latency_ms = round((time.perf_counter() - pipeline_start) * 1000.0, 3)

        saved_memo, _ = self.governance.save_draft(
            draft,
            doc_sha256=doc.doc_sha256,
            prompt_sha256=PROMPT_SHA256,
            model_id=bundle.model_id,
            prompt_tokens=bundle.prompt_tokens,
            completion_tokens=bundle.completion_tokens,
            estimated_cost_usd=bundle.estimated_cost_usd,
            latency_ms=total_latency_ms,
        )
        return saved_memo


def create_app(settings: Settings | None = None) -> FastAPI:
    """Create and configure the FastAPI application instance."""
    resolved_settings = settings or get_settings()
    service = WorkbenchService(settings=resolved_settings)

    @asynccontextmanager
    async def lifespan(app_instance: FastAPI):
        app_instance.state.service = service
        yield

    application = FastAPI(
        title="Credit-Memo-Workbench",
        version=resolved_settings.app_version,
        description=(
            "OSFI E-23 aligned commercial lending document extraction, citation verification, "
            "deterministic covenant engine, and Credit Officer HITL workbench."
        ),
        lifespan=lifespan,
    )
    application.state.service = service

    def _svc() -> WorkbenchService:
        return application.state.service

    @application.get("/", response_class=HTMLResponse)
    def workbench_ui() -> HTMLResponse:
        return HTMLResponse(content=DASHBOARD_HTML)

    @application.get("/health", response_model=HealthResponse)
    def health() -> HealthResponse:
        svc = _svc()
        chain_valid, _, _ = svc.governance.audit_log.verify_chain()
        return HealthResponse(
            status="ok",
            version=svc.settings.app_version,
            llm_provider=svc.llm_client.model_id,
            qdrant_mode=svc.retriever.mode,
            audit_chain_valid=chain_valid,
            ingested_documents=len(svc.documents),
        )

    @application.get("/api/v1/filings/samples", response_model=list[SampleFilingInfo])
    def list_sample_filings() -> list[SampleFilingInfo]:
        return _svc().list_samples()

    @application.get("/api/v1/filings/{doc_id}/pages/{page_num}", response_model=DocumentPage)
    def get_filing_page(doc_id: str, page_num: int) -> DocumentPage:
        doc = _svc().documents.get(doc_id)
        if doc is None:
            raise HTTPException(status_code=404, detail=f"Document '{doc_id}' not found")
        page = next((p for p in doc.pages if p.page_num == page_num), None)
        if page is None:
            raise HTTPException(
                status_code=404,
                detail=f"Page {page_num} not found in '{doc_id}'",
            )
        return page

    @application.post("/api/v1/filings/ingest", response_model=IngestResponse)
    def ingest_filing(req: IngestRequest) -> IngestResponse:
        try:
            return _svc().ingest_payload(req)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    @application.post("/api/v1/filings/upload", response_model=IngestResponse)
    async def upload_filing(
        doc_id: str = Form(...),
        borrower_name: str = Form(...),
        fiscal_period: str = Form("FY2025"),
        file: UploadFile = File(...),
    ) -> IngestResponse:
        content = await file.read()
        if not content:
            raise HTTPException(status_code=400, detail="Uploaded file is empty")
        try:
            return _svc().ingest_uploaded_file(
                filename=file.filename or "upload.txt",
                content=content,
                doc_id=doc_id,
                borrower_name=borrower_name,
                fiscal_period=fiscal_period,
            )
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    @application.post("/api/v1/memos/generate", response_model=CreditMemoDraft)
    def generate_memo(req: GenerateMemoRequest) -> CreditMemoDraft:
        try:
            return _svc().generate_memo(req.doc_id)
        except KeyError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc

    @application.get("/api/v1/memos", response_model=list[CreditMemoDraft])
    def list_memos() -> list[CreditMemoDraft]:
        return _svc().governance.list_memos()

    @application.get("/api/v1/memos/{memo_id}", response_model=CreditMemoDraft)
    def get_memo(memo_id: str) -> CreditMemoDraft:
        memo = _svc().governance.get_memo(memo_id)
        if memo is None:
            raise HTTPException(status_code=404, detail=f"Memo '{memo_id}' not found")
        return memo

    @application.post("/api/v1/memos/{memo_id}/review", response_model=CreditMemoDraft)
    def review_memo(memo_id: str, req: ReviewDecisionRequest) -> CreditMemoDraft:
        try:
            updated, _ = _svc().governance.submit_review(
                memo_id,
                decision=req.decision,
                reviewer_id=req.reviewer_id,
                reviewer_notes=req.reviewer_notes,
            )
            return updated
        except KeyError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        except ValueError as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from exc

    @application.get("/api/v1/memos/{memo_id}/export", response_class=PlainTextResponse)
    def export_memo(memo_id: str) -> PlainTextResponse:
        svc = _svc()
        memo = svc.governance.get_memo(memo_id)
        if memo is None:
            raise HTTPException(status_code=404, detail=f"Memo '{memo_id}' not found")
        if not svc.governance.can_export(memo):
            raise HTTPException(
                status_code=409,
                detail=(
                    f"Memo '{memo_id}' is '{memo.review_status}'; Credit Officer APPROVED "
                    "sign-off is required before export."
                ),
            )
        return PlainTextResponse(content=render_memo_markdown(memo), media_type="text/markdown")

    @application.get("/api/v1/audit-log", response_model=AuditLogResponse)
    def get_audit_log() -> AuditLogResponse:
        audit_store = _svc().governance.audit_log
        records = audit_store.list_records()
        chain_valid, broken_idx, total = audit_store.verify_chain()
        return AuditLogResponse(
            chain_valid=chain_valid,
            broken_at_index=broken_idx,
            total_records=total,
            records=records,
        )

    return application


app = create_app()
