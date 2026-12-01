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
| `/api/v1/filings/ingest` | `POST` | Ingest a borrower PDF/text package, redact PII, chunk, and index |
| `/api/v1/memos/generate` | `POST` | Extract financials, run deterministic covenant checks, verify citations, and create a `PENDING_REVIEW` draft |
| `/api/v1/memos/{memo_id}` | `GET` | Retrieve draft memo, covenant headroom table, and page-level citations |
| `/api/v1/memos/{memo_id}/review` | `POST` | Submit Credit Officer decision (`APPROVED`, `REVISED`, `REJECTED`) with reviewer notes |
| `/api/v1/audit-log` | `GET` | Inspect append-only SHA-256 audit receipts (model ID, prompt hash, cost, latency, verdict) |

---

## Evaluation Benchmarks

The evaluation harness (`eval/run_eval.py`) runs against a golden dataset of real public financial filing excerpts (including intentionally missing/unanswerable cases to test abstention):

| Metric | Target | Measured (Run `py eval/run_eval.py`) |
|---|---|---|
| **Financial Field Exact Match (<= 0.5% tol.)** | >= 95% | *Populated by eval harness* |
| **Citation Grounding Rate (Verified Quotes)** | 100% | *Populated by eval harness* |
| **Unanswerable / Missing-Clause Abstention F1** | >= 95% | *Populated by eval harness* |
| **Deterministic Covenant Verdict Accuracy** | 100% | *Populated by eval harness* |
| **End-to-End Memo Latency (p50 / p95)** | < 12s / < 25s | *Populated by eval harness* |
| **Estimated Cost per Credit Memo** | < \$0.05 | *Populated by eval harness* |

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
