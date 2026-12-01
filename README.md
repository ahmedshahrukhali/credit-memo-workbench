# Credit-Memo-Workbench

A commercial lending document-extraction, covenant-verification, and credit-memo drafting workbench built for regulated banking workflows (**OSFI E-23** model risk, auditability, and human oversight).

Commercial credit analysts routinely review 50–150 page borrower packages (annual financial statements, MD&A, and credit agreements) to draft underwriting memos and verify financial covenants. **Credit-Memo-Workbench** separates **LLM-assisted document extraction** from **deterministic financial calculations**, pairing every figure with exact page citations, PII redaction, an immutable audit trail, and a mandatory **Credit Officer approval gate** before export.

---

## Architecture

```mermaid
flowchart TD
    A[Borrower Package: Financial PDFs / SEDAR+ / EDGAR] --> B[PII Redaction & Document Parser<br/>Docling / PyMuPDF + Regex Masking]
    B --> C[Hybrid Retrieval Index<br/>Qdrant Vectors + BM25 Lexical]
    C --> D[Structured Extraction Agent<br/>Azure OpenAI / Claude / Open-Weight via Pydantic]
    D --> E[Citation Grounding Verifier<br/>Exact Page + Quote Span Check & Abstention]
    E --> F[Deterministic Covenant & Ratio Engine<br/>Python Math Only -- Zero LLM Arithmetic]
    F --> G[Credit Memo Drafter<br/>Executive Summary, Risks & Covenant Table]
    G --> H{Credit Officer HITL Gate<br/>Approve / Revise / Reject}
    H --> I[Immutable SHA-256 Audit Log & OpenTelemetry Traces<br/>Prompt Hash, Model ID, Sources, Latency, Token Cost]
```

---

## Design Principles (Why This Isn't "Chat With a PDF")

1. **LLM Extracts, Deterministic Python Calculates:** The model extracts typed financial line items (`Revenue`, `Adjusted EBITDA`, `Total Debt`, `Interest Expense`, `Cash & Equivalents`) and covenant clauses into strict Pydantic schemas. All financial ratios (**Debt / EBITDA**, **Interest Coverage**, **DSCR**, **Minimum Liquidity**) and breach/warning headroom checks run in deterministic, unit-tested Python.
2. **Citation Grounding & Explicit Abstention:** Every extracted number and drafted claim requires a verifiable `(document_id, page_number, quote_span)` citation. If a line item or covenant clause is missing or ambiguous, the system returns `NOT_FOUND` and flags it for analyst review rather than guessing.
3. **Model Risk & Privacy Controls (OSFI E-23 Aligned):**
   - **Pre-Prompt PII Masking:** Redacts Canadian SINs, account numbers, phone numbers, and emails before external model calls.
   - **Mandatory Human-in-the-Loop (HITL) Gate:** Draft credit memos stay in `PENDING_REVIEW` until a Credit Officer approves, edits, or rejects each section.
   - **Append-Only Audit Ledger:** Logs SHA-256 receipts capturing document hashes, prompt template hash, model version, token cost, latency, and reviewer decision.
4. **Quantitative Evaluation Harness:** Automated golden benchmark over real public corporate filings evaluating extraction accuracy, citation grounding rate, unanswerable refusal rate, covenant verdict accuracy, latency, and cost across model backends.

---

## Core Capabilities

| Layer | Responsibility | Implementation |
|---|---|---|
| **Ingestion & Privacy** | Parse multi-page financial PDFs & tables; redact PII before LLM calls | `Docling` / `PyMuPDF`, deterministic PII sanitizer |
| **Retrieval** | Locate income statement, balance sheet, and covenant sections | `Qdrant` (in-memory/container) + lexical BM25 hybrid search |
| **Extraction & Drafting** | Extract typed financial metrics + draft structured memo sections | Provider-agnostic adapter (`Azure OpenAI`, `Anthropic Claude`, `OpenAI`, offline mock for CI) |
| **Verification & Math** | Verify page/quote citations; compute leverage, coverage & headroom | Pure Python `covenant_engine.py` + `citation_verifier.py` |
| **Governance & Observability** | HITL approve/edit/reject workflow, SHA-256 audit ledger, tracing | `FastAPI`, SQLite/PostgreSQL store, `OpenTelemetry` |
| **Evaluation Harness** | Benchmark extraction EM, citation grounding, abstention & latency | `eval/run_eval.py` against golden public-filing test cases |

---

## API & Review Workbench

| Endpoint | Method | Purpose |
|---|---|---|
| `/` | `GET` | Credit Officer Review Workbench UI (upload/select filing, inspect citations, approve/reject memo) |
| `/health` | `GET` | Liveness and configured provider/version telemetry |
| `/api/v1/filings/ingest` | `POST` | Ingest a borrower text/JSON package, redact PII, chunk, and index |
| `/api/v1/filings/upload` | `POST` | Upload a borrower PDF/TXT/JSON package, parse pages, redact PII, and index |
| `/api/v1/memos/generate` | `POST` | Extract financials, run deterministic covenant checks, verify citations, and create a `PENDING_REVIEW` draft |
| `/api/v1/memos/{memo_id}` | `GET` | Retrieve draft memo, covenant headroom table, and page-level citations |
| `/api/v1/memos/{memo_id}/review` | `POST` | Submit Credit Officer decision (`APPROVED`, `REVISED`, `REJECTED`) with reviewer notes |
| `/api/v1/memos/{memo_id}/export` | `GET` | Export finalized Markdown credit memo (blocked with `409 Conflict` until `APPROVED`) |
| `/api/v1/audit-log` | `GET` | Inspect append-only SHA-256 audit receipts (model ID, prompt hash, cost, latency, verdict) |

---

## Evaluation Benchmarks

The evaluation harness (`eval/run_eval.py`) runs against a **44-case golden dataset** spanning **6 borrower packages** — 4 canonical scenarios (`acme_industrial_fy2025`, `maple_logistics_fy2025`, `northstar_energy_fy2025`, `borealis_retail_fy2025`) plus **2 multi-page SEC EDGAR FY2024 Form 10-K packages** (`cpkc_fy2024_10k` and `enbridge_fy2024_10k`), including 8 intentionally missing/unanswerable abstention cases:

| Metric | Target | Offline Deterministic (`LLM_PROVIDER=mock`) | Live LLM (`gemini:gemini-flash-lite-latest`) |
|---|---|---|---|
| **Financial Field Exact Match (<= 0.5% tol.)** | >= 95% | **100.0%** (22/22) | **100.0%** (22/22) |
| **Citation Grounding Rate (Verified Quotes)** | 100% | **100.0%** (50/50) | **100.0%** (50/50) |
| **Unanswerable / Missing-Clause Abstention F1** | >= 95% | **100.0%** (P=100.0%, R=100.0%) | **100.0%** (P=100.0%, R=100.0%) |
| **Deterministic Covenant Verdict Accuracy** | 100% | **100.0%** (14/14) | **100.0%** (14/14) |
| **End-to-End Memo Latency (p50 / p95)** | < 12s / < 25s | **44.39 ms / 52.20 ms** | **4,846.78 ms / 9,585.10 ms** |
| **Estimated Cost per Credit Memo** | < \$0.05 | **\$0.0000** | **\$0.0006** |
| **SHA-256 Audit Chain Integrity** | Valid | **PASS** | **PASS** |

Full reproducible JSON reports: [`eval/latest_report.json`](./eval/latest_report.json) (`mock`) and [`eval/latest_report_gemini.json`](./eval/latest_report_gemini.json) (`gemini`).

### Real-World Filing Stress Tests (CPKC & Enbridge FY2024 10-K)
- **Comparative Multi-Year Column Grounding:** `citation_verifier.py` binds pipe-delimited table rows (`FY2024 | FY2023 | FY2022`) to the target `fiscal_period` header column so citing a prior-year figure is automatically rejected as `UNVERIFIED`.
- **Accounting Parentheses & Mixed Scales:** Outflow lines formatted in accounting parentheses such as `(801.0)` and `(2,825.0)` verify cleanly, and mixed-scale schedules (`CAD Thousands` for Enbridge Note 18 revolver liquidity `11,200,000` vs. `CAD Millions` elsewhere) normalize deterministically via `Decimal` math (`$13,003.0M` total liquidity).
- **Distractor Filtering & Retry Hardening:** Top-K RRF hybrid retrieval filters out non-financial Risk Factors, Legal Proceedings, and Accounting Policy pages before LLM extraction, while live provider adapters strip markdown fences and retry transient `429`/`5xx` responses with exponential backoff.

---

## Quickstart

```bash
git clone https://github.com/ahmedshahrukhali/credit-memo-workbench.git
cd credit-memo-workbench
pip install -r requirements.txt

# Run unit & integration tests (offline deterministic mode, no API key required)
pytest -v

# Run evaluation harness
python eval/run_eval.py

# Launch FastAPI server + Credit Officer Review UI
uvicorn src.main:app --host 0.0.0.0 --port 8000 --reload
```

### Containerized Run

```bash
docker build -t credit-memo-workbench .
docker run -p 8000:8000 -e LLM_PROVIDER=mock credit-memo-workbench
```

---

## Roadmap & Implementation Spec

See [AGENT_HANDOFF.md](./AGENT_HANDOFF.md) for the complete module layout, Pydantic contracts, deterministic covenant formulas, reusable reference patterns, and test/eval acceptance criteria.

---

## Author

**Ahmed S Ali** — Applied AI & Software Engineer (Toronto, ON)  
Microsoft Certified: Azure AI Engineer Associate | AWS Certified Solutions Architect – Associate  
[GitHub](https://github.com/ahmedshahrukhali) | [LinkedIn](https://linkedin.com/in/ahmedshahrukhali) | [Portfolio](https://ahmedshahrukhali.github.io)
