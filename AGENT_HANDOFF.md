# AGENT_HANDOFF.md — Build Specification for `credit-memo-workbench`

> **Purpose:** Complete, unambiguous engineering spec so the next coding agent can build, test, benchmark, and push `credit-memo-workbench` cleanly in a single focused sprint (1–2 days). Target audience for code/README/demo review: **BMO Capital Markets & Commercial Banking AI Engineering** (and Canadian Big-5 bank AI teams generally).

---

## 1. Non-Negotiable Engineering Principles

1. **Zero LLM Arithmetic:** LLMs ONLY extract typed values (`Decimal` / `float` with units & scale like `"CAD_MILLIONS"`) and draft narrative prose. Every ratio and covenant check MUST run in pure deterministic Python (`src/covenant_engine.py`).
2. **Hard Citation Grounding & Abstention:** Every extracted financial metric and covenant rule must include `(doc_id, page_num, quote_span)`. `src/citation_verifier.py` must verify that `quote_span` (normalized whitespace/case) and the extracted numeric figure actually appear on `page_num` of the ingested document. Unverified extractions are downgraded to `UNVERIFIED` or rejected; missing fields return `status="NOT_FOUND"`.
3. **Offline-First + Real-Provider Ready:** Must work **100% offline with zero API keys** (`LLM_PROVIDER=mock` / deterministic fixture extractor) so `pytest` and GitHub Actions CI pass cleanly and reviewers can run `docker run` immediately—AND support live `azure_openai`, `openai`, and `anthropic` via clean `.env` config.
4. **OSFI E-23 Model Risk & Privacy Hygiene:**
   - Pre-prompt PII redaction (`src/pii_redactor.py`: Canadian SIN, account numbers, email, phone).
   - Mandatory Human-in-the-Loop (HITL) review gate (`PENDING_REVIEW` -> `APPROVED | REVISED | REJECTED`) before memo export (`src/governance.py`).
   - Append-only SHA-256 audit ledger (`src/audit_log.py`) storing `doc_sha256`, `prompt_sha256`, `model_id`, `token_usage`, `latency_ms`, `verdict`, and `reviewer_id`.
   - OpenTelemetry spans across ingest, retrieve, extract, verify, covenant-eval, and draft stages.
5. **No Fake Benchmarks:** Once built, run `eval/run_eval.py` against the committed public-filing golden dataset (both deterministic offline mode and at least one real LLM run if keys are configured) and replace the placeholder rows in `README.md` with **real measured numbers** (clearly labeling the model/mode used).

---

## 2. Reusable Local Reference Patterns (Sibling Workspace Repos)

Inspect these existing repos in `c:\Users\ahmed\Desktop\JobHunt Antigravity\projects\` for style/pattern consistency (adapt cleanly, do not create broken cross-repo imports):
- `projects/enterprise-copilot-governor/src/governance_gate.py` & `models.py` & `dashboard_html.py` — HITL gate, SHA-256 audit receipts, FastAPI single-page UI pattern.
- `projects/llm-guardrail-proxy/src/proxy.py` — PII detection/masking pattern (Canadian SIN, account numbers).
- `projects/colpali-doc-intelligence/src/pipeline.py` — financial PDF/table parsing & structured Pydantic extraction patterns.
- `projects/graphrag-aero/eval/metrics.py` — clean evaluation harness reporting pattern.

---

## 3. Target Repository Structure

```text
credit-memo-workbench/
├── .github/
│   └── workflows/
│       └── ci.yml                 # Ruff lint + pytest + eval smoke check
├── data/
│   └── sample_filings/            # 3-5 clean public-filing fixtures (annual report / credit agreement excerpts with explicit page markers)
│       ├── acme_industrial_fy2025.json
│       ├── maple_logistics_fy2025.json
│       └── northstar_energy_fy2025.json
├── eval/
│   ├── golden_dataset.json        # 25-30 labeled test cases (extraction, citations, covenant checks, + 5 intentionally missing/unanswerable cases)
│   └── run_eval.py                # CLI runner printing Markdown table + JSON report
├── src/
│   ├── __init__.py
│   ├── config.py                  # Pydantic Settings (LLM_PROVIDER, AZURE_OPENAI_*, ANTHROPIC_*, QDRANT_URL, etc.)
│   ├── models.py                  # All Pydantic v2 schemas (see Section 4)
│   ├── pii_redactor.py            # Pre-prompt PII sanitizer (SIN, account IDs, emails, phones)
│   ├── parser.py                  # PDF (Docling / PyMuPDF fallback) + structured JSON page loader with table-aware chunking
│   ├── retriever.py               # Hybrid retriever (Qdrant in-memory/remote + BM25 lexical fusion)
│   ├── llm_client.py              # Clean provider abstraction: MockExtractor, AzureOpenAIClient, OpenAIClient, AnthropicClient
│   ├── extractor.py               # Structured financial & covenant clause extraction with retry/schema enforcement
│   ├── citation_verifier.py       # Deterministic page + quote_span + numeric verification & abstention checks
│   ├── covenant_engine.py         # Pure Python deterministic ratio calculations + breach/warning/pass headroom
│   ├── memo_drafter.py            # Assembles executive credit memo draft + flags unverified/missing items
│   ├── governance.py              # HITL approval workflow + SHA-256 append-only SQLite audit log
│   ├── telemetry.py               # OpenTelemetry tracing setup (console/OTLP exporter)
│   ├── dashboard_html.py          # Clean, responsive single-page Credit Officer Review Workbench UI
│   └── main.py                    # FastAPI app wiring all endpoints + UI
├── tests/
│   ├── test_covenant_engine.py    # 100% branch coverage on ratios, edge cases (zero/negative EBITDA, missing fields)
│   ├── test_citation_verifier.py  # Exact match, hallucinated number rejection, missing field abstention
│   ├── test_pii_redactor.py       # Canadian SIN, account numbers, email/phone masking
│   ├── test_governance.py         # HITL state transitions + SHA-256 chain integrity
│   └── test_api_e2e.py            # FastAPI TestClient end-to-end ingest -> generate -> review -> audit-log
├── Dockerfile
├── LICENSE
├── README.md
├── AGENT_HANDOFF.md
├── pyproject.toml
├── pytest.ini
└── requirements.txt
```

---

## 4. Core Pydantic Data Contracts (`src/models.py`)

Implement strict Pydantic v2 models:
- `Citation`: `doc_id: str`, `page_num: int`, `quote_span: str`, `verified: bool = False`
- `ExtractedMetric`: `name: str`, `value: Optional[float]`, `currency: str = "CAD"`, `unit_scale: Literal["UNITS", "THOUSANDS", "MILLIONS"] = "MILLIONS"`, `fiscal_period: str`, `status: Literal["VERIFIED", "UNVERIFIED", "NOT_FOUND"]`, `citation: Optional[Citation]`
- `CovenantRule`: `name: str`, `metric_key: Literal["leverage_ratio", "interest_coverage", "dscr", "min_liquidity"]`, `operator: Literal["<=", ">="]`, `threshold: float`, `warning_buffer_pct: float = 0.10`, `citation: Optional[Citation]`
- `CovenantEvaluation`: `rule_name: str`, `metric_key: str`, `computed_value: Optional[float]`, `threshold: float`, `operator: str`, `headroom: Optional[float]`, `headroom_pct: Optional[float]`, `status: Literal["PASS", "WARNING", "BREACH", "INSUFFICIENT_DATA"]`, `formula_trace: str`
- `CreditMemoDraft`: `memo_id: str`, `borrower_name: str`, `doc_id: str`, `review_status: Literal["PENDING_REVIEW", "APPROVED", "REVISED", "REJECTED"]`, `executive_summary: str`, `extracted_metrics: list[ExtractedMetric]`, `covenant_results: list[CovenantEvaluation]`, `key_risks: list[str]`, `missing_or_flagged_items: list[str]`, `pii_redactions_count: int`, `created_at: datetime`, `reviewed_by: Optional[str]`, `reviewer_notes: Optional[str]`
- `AuditRecord`: `audit_id: str`, `memo_id: str`, `event_type: str`, `doc_sha256: str`, `prompt_sha256: str`, `model_id: str`, `prompt_tokens: int`, `completion_tokens: int`, `estimated_cost_usd: float`, `latency_ms: float`, `payload_sha256: str`, `prev_hash: str`, `timestamp: datetime`

---

## 5. Deterministic Covenant Engine Formulas (`src/covenant_engine.py`)

All math MUST be pure Python (use `Decimal` or strict `round(..., 4)` with safe zero-division guards):
1. **Total Leverage Ratio (`leverage_ratio`, typically `<= 3.5x`):** `total_debt / adjusted_ebitda` (if `adjusted_ebitda <= 0`, return `status="BREACH"` with explicit trace `"Non-positive EBITDA"`).
2. **Interest Coverage Ratio (`interest_coverage`, typically `>= 3.0x`):** `adjusted_ebitda / interest_expense` (if `interest_expense == 0`, return `PASS` with `"Zero interest expense"` trace).
3. **Debt Service Coverage Ratio (`dscr`, typically `>= 1.25x`):** `(adjusted_ebitda - capex - cash_taxes) / (interest_expense + scheduled_principal_repayment)`.
4. **Minimum Liquidity (`min_liquidity`, typically `>= $25M`):** `cash_and_equivalents + undrawn_revolver_availability`.
5. **Headroom & Warning Band:**
   - For `<= threshold`: `headroom = threshold - computed_value`. If `headroom < 0` -> `BREACH`; else if `headroom / threshold <= warning_buffer_pct` -> `WARNING`; else -> `PASS`.
   - For `>= threshold`: `headroom = computed_value - threshold`. If `headroom < 0` -> `BREACH`; else if `headroom / threshold <= warning_buffer_pct` -> `WARNING`; else -> `PASS`.
   - If any required input metric is `NOT_FOUND` or `UNVERIFIED`, return `INSUFFICIENT_DATA` (never guess or substitute `0`!).

---

## 6. Evaluation Harness Spec (`eval/run_eval.py`)

Build `eval/golden_dataset.json` with **25–30 realistic cases** spanning the committed sample filings (including healthy borrower, tight-headroom WARNING borrower, BREACH borrower, and **5 intentionally unanswerable / missing-clause cases**):
- **Field Extraction Accuracy:** Exact match within `0.5%` relative tolerance for numeric fields.
- **Citation Grounding Rate:** `%` of non-null extractions whose quote & number verify verbatim on the cited page.
- **Abstention F1:** Precision/Recall/F1 on returning `NOT_FOUND` when a metric or covenant is genuinely absent from the filing.
- **Covenant Verdict Accuracy:** `%` exact match across `PASS` / `WARNING` / `BREACH` / `INSUFFICIENT_DATA`.
- **Latency & Cost Telemetry:** `p50` / `p95` ms and estimated cost per memo.

---

## 7. Credit Officer Review UI (`src/dashboard_html.py`)

Keep it crisp, institutional (clean banking slate/navy palette, zero clutter), served directly at `/` by FastAPI:
- **Left Panel:** Select a sample borrower filing (or upload a PDF/TXT), run extraction & covenant check with 1 click, inspect PII redaction count.
- **Center Panel:** Executive Credit Memo Draft + **Covenant Headroom Table** (green `PASS`, amber `WARNING`, red `BREACH`, gray `INSUFFICIENT_DATA`) + clickable citations showing exact page number and verbatim source quote.
- **Right Panel:** **Credit Officer Approval Gate** (reviewer name, notes, Approve / Request Revision / Reject buttons) + live **SHA-256 Audit Ledger** table.

---

## 8. Definition of Done (Before Pushing Final Commit)

- [ ] `pytest -v` passes 100% cleanly offline (`LLM_PROVIDER=mock`).
- [ ] `python eval/run_eval.py` executes cleanly and outputs real metrics; `README.md` benchmark table updated with actual measured results and mode/model label.
- [ ] FastAPI server launches cleanly (`uvicorn src.main:app`), `/` renders cleanly with working end-to-end Approve/Reject flow and audit ledger.
- [ ] `Dockerfile` builds and runs cleanly; `.github/workflows/ci.yml` passes green on GitHub Actions.
- [ ] Clean commit history pushed to `origin main` (`https://github.com/ahmedshahrukhali/credit-memo-workbench`).
