"""End-to-end FastAPI integration tests across ingest, PDF upload, generate, review, and audit."""

from __future__ import annotations

from pathlib import Path

import pymupdf
from fastapi.testclient import TestClient

from src.config import Settings
from src.main import create_app


def _make_client(tmp_path: Path) -> TestClient:
    settings = Settings(
        llm_provider="mock",
        audit_db_path=str(tmp_path / "e2e_test.db"),
        otel_exporter="memory",
    )
    app = create_app(settings=settings)
    return TestClient(app)


def _build_sample_pdf_bytes() -> bytes:
    pdf = pymupdf.open()
    page1 = pdf.new_page()
    page1.insert_text(
        (72, 72),
        (
            "HURON METALS INC. — FY2025 CREDIT PACKAGE\n"
            "CFO Contact: cfo@huronmetals.ca | 416-555-0122\n"
            "Facility Account: ACCT-112233\n"
            "Revenue: $200.0M\n"
            "Adjusted EBITDA: $40.0M\n"
            "Total Debt: $100.0M\n"
            "Interest Expense: $8.0M\n"
            "Capital Expenditures: $6.0M\n"
            "Cash Taxes: $4.0M\n"
            "Scheduled Principal Repayment: $7.0M\n"
            "Cash and Cash Equivalents: $18.0M\n"
            "Undrawn Revolving Credit Availability: $22.0M\n"
        ),
    )
    page2 = pdf.new_page()
    page2.insert_text(
        (72, 72),
        (
            "CREDIT AGREEMENT COVENANTS\n"
            "1. Total Leverage Ratio: <= 3.50x.\n"
            "2. Interest Coverage Ratio: >= 3.00x.\n"
            "3. Debt Service Coverage Ratio (DSCR): >= 1.25x.\n"
            "4. Minimum Liquidity: >= $25.0M.\n"
        ),
    )
    data = pdf.tobytes()
    pdf.close()
    return data


def test_health_ui_and_samples(tmp_path: Path) -> None:
    client = _make_client(tmp_path)

    health = client.get("/health")
    assert health.status_code == 200
    body = health.json()
    assert body["status"] == "ok"
    assert body["audit_chain_valid"] is True
    assert body["ingested_documents"] >= 4

    home = client.get("/")
    assert home.status_code == 200
    assert "Credit-Memo-Workbench" in home.text
    assert "Credit Officer Approval Gate" in home.text

    samples = client.get("/api/v1/filings/samples").json()
    doc_ids = {s["doc_id"] for s in samples}
    assert {
        "acme_industrial_fy2025",
        "maple_logistics_fy2025",
        "northstar_energy_fy2025",
        "borealis_retail_fy2025",
        "cpkc_fy2024_10k",
        "enbridge_fy2024_10k",
    }.issubset(doc_ids)


def test_e2e_sample_filings_covenants_and_hitl_export(tmp_path: Path) -> None:
    client = _make_client(tmp_path)

    # 1. Healthy borrower -> all PASS
    acme = client.post("/api/v1/memos/generate", json={"doc_id": "acme_industrial_fy2025"})
    assert acme.status_code == 200
    acme_memo = acme.json()
    assert acme_memo["review_status"] == "PENDING_REVIEW"
    assert acme_memo["pii_redactions_count"] >= 4
    assert all(c["status"] == "PASS" for c in acme_memo["covenant_results"])

    # Cannot export before APPROVED
    pre_export = client.get(f"/api/v1/memos/{acme_memo['memo_id']}/export")
    assert pre_export.status_code == 409

    # Approve via HITL gate -> export succeeds
    review = client.post(
        f"/api/v1/memos/{acme_memo['memo_id']}/review",
        json={
            "decision": "APPROVED",
            "reviewer_id": "officer.chen@bank.ca",
            "reviewer_notes": "Clean compliance package.",
        },
    )
    assert review.status_code == 200
    assert review.json()["review_status"] == "APPROVED"

    exported = client.get(f"/api/v1/memos/{acme_memo['memo_id']}/export")
    assert exported.status_code == 200
    assert "Acme Industrial Manufacturing Inc." in exported.text

    # 2. Tight-headroom borrower -> WARNINGs
    maple = client.post("/api/v1/memos/generate", json={"doc_id": "maple_logistics_fy2025"}).json()
    maple_statuses = {c["metric_key"]: c["status"] for c in maple["covenant_results"]}
    assert maple_statuses["leverage_ratio"] == "WARNING"
    assert maple_statuses["min_liquidity"] == "PASS"

    # 3. Distressed borrower -> BREACHes
    north = client.post("/api/v1/memos/generate", json={"doc_id": "northstar_energy_fy2025"}).json()
    north_statuses = {c["metric_key"]: c["status"] for c in north["covenant_results"]}
    assert north_statuses["leverage_ratio"] == "BREACH"
    assert north_statuses["dscr"] == "BREACH"

    # 4. Incomplete borrower -> NOT_FOUND abstention & INSUFFICIENT_DATA
    borealis = client.post("/api/v1/memos/generate", json={"doc_id": "borealis_retail_fy2025"}).json()
    borealis_statuses = {c["metric_key"]: c["status"] for c in borealis["covenant_results"]}
    assert borealis_statuses["dscr"] == "INSUFFICIENT_DATA"
    assert borealis_statuses["min_liquidity"] == "INSUFFICIENT_DATA"

    # Verify append-only SHA-256 audit ledger integrity
    audit = client.get("/api/v1/audit-log")
    assert audit.status_code == 200
    audit_body = audit.json()
    assert audit_body["chain_valid"] is True
    assert audit_body["total_records"] == 5


def test_ingest_text_and_upload_pdf_pipeline(tmp_path: Path) -> None:
    client = _make_client(tmp_path)

    # JSON text ingest with PII
    ing = client.post(
        "/api/v1/filings/ingest",
        json={
            "doc_id": "custom_text_fy2025",
            "borrower_name": "Cedar Timber Co.",
            "text": (
                "--- PAGE 1 ---\n"
                "Contact: treasury@cedartimber.ca | 416-555-0199\n"
                "Revenue: $120.0M\nAdjusted EBITDA: $24.0M\nTotal Debt: $60.0M\n"
                "--- PAGE 2 ---\n"
                "Total Leverage Ratio: <= 3.50x."
            ),
        },
    )
    assert ing.status_code == 200
    assert ing.json()["pii_redactions_count"] == 2
    memo_text = client.post("/api/v1/memos/generate", json={"doc_id": "custom_text_fy2025"})
    assert memo_text.status_code == 200
    assert memo_text.json()["covenant_results"][0]["status"] == "PASS"

    # Multipart PDF upload
    pdf_bytes = _build_sample_pdf_bytes()
    up = client.post(
        "/api/v1/filings/upload",
        data={
            "doc_id": "huron_pdf_fy2025",
            "borrower_name": "Huron Metals Inc.",
            "fiscal_period": "FY2025",
        },
        files={"file": ("huron_fy2025.pdf", pdf_bytes, "application/pdf")},
    )
    assert up.status_code == 200
    up_body = up.json()
    assert up_body["page_count"] == 2
    assert up_body["pii_redactions_count"] == 3

    pdf_memo = client.post("/api/v1/memos/generate", json={"doc_id": "huron_pdf_fy2025"})
    assert pdf_memo.status_code == 200
    assert all(c["status"] == "PASS" for c in pdf_memo.json()["covenant_results"])


def test_sec_edgar_10k_multi_year_and_mixed_scale_e2e(tmp_path: Path) -> None:
    client = _make_client(tmp_path)

    # CPKC 10-K: multi-year comparative tables + accounting parentheses + DSCR BREACH
    cpkc = client.post("/api/v1/memos/generate", json={"doc_id": "cpkc_fy2024_10k"})
    assert cpkc.status_code == 200
    cpkc_body = cpkc.json()
    cpkc_metrics = {m["name"]: m for m in cpkc_body["extracted_metrics"]}
    assert cpkc_metrics["revenue"]["value"] == 14546.0
    assert cpkc_metrics["interest_expense"]["value"] == 801.0
    assert cpkc_metrics["interest_expense"]["status"] == "VERIFIED"
    cpkc_covs = {c["metric_key"]: c for c in cpkc_body["covenant_results"]}
    assert cpkc_covs["leverage_ratio"]["status"] == "WARNING"
    assert cpkc_covs["interest_coverage"]["status"] == "PASS"
    assert cpkc_covs["dscr"]["status"] == "BREACH"

    # Enbridge 10-K: Note 18 in CAD Thousands (11,200,000) -> $13,003.0M liquidity PASS
    enb = client.post("/api/v1/memos/generate", json={"doc_id": "enbridge_fy2024_10k"})
    assert enb.status_code == 200
    enb_body = enb.json()
    enb_metrics = {m["name"]: m for m in enb_body["extracted_metrics"]}
    assert enb_metrics["undrawn_revolver_availability"]["unit_scale"] == "THOUSANDS"
    assert enb_metrics["undrawn_revolver_availability"]["value"] == 11200000.0
    enb_covs = {c["metric_key"]: c for c in enb_body["covenant_results"]}
    assert enb_covs["leverage_ratio"]["status"] == "WARNING"
    assert enb_covs["min_liquidity"]["computed_value"] == 13003.0
    assert enb_covs["min_liquidity"]["status"] == "PASS"
    assert enb_covs["dscr"]["status"] == "BREACH"
