"""Provider-agnostic LLM extraction & drafting clients (offline mock + Azure/OpenAI/Anthropic/Gemini)."""

from __future__ import annotations

import hashlib
import json
import re
import time
from dataclasses import dataclass
from typing import Any, Protocol

import httpx

from .config import Settings
from .models import (
    Citation,
    CovenantEvaluation,
    CovenantRule,
    DocumentChunk,
    ExtractedMetric,
    IngestedDocument,
)

PROMPT_TEMPLATE_VERSION = "cmw-extract-v1.1"
EXTRACTION_PROMPT_TEMPLATE = """You are a commercial credit analyst extraction engine.
Given sanitized borrower filing excerpts, extract ONLY explicitly stated financial metrics and covenant rules for the requested target fiscal_period.

Rules:
1. NEVER calculate ratios, combine lines, or substitute 0 for missing items. If a metric is absent, return status="NOT_FOUND", value=null, citation=null.
2. In multi-year comparative tables (e.g. "Line Item | FY2024 | FY2023 | FY2022"), select ONLY the column matching the target fiscal_period.
3. For expense/outflow items shown in accounting parentheses like (801.0) or (2,825.0), extract a positive magnitude (801.0, 2825.0).
4. Set unit_scale to "THOUSANDS" when the table/schedule header states Thousands; otherwise "MILLIONS".
5. Every non-null metric and covenant rule MUST include citation: {"doc_id": ..., "page_num": <int>, "quote_span": "<exact verbatim single line from that page>"}.

Return ONLY valid JSON matching:
{
  "metrics": [
    {
      "name": "<one of the canonical metric names>",
      "value": <float or null>,
      "currency": "CAD",
      "unit_scale": "MILLIONS" | "THOUSANDS" | "UNITS",
      "fiscal_period": "<target fiscal_period>",
      "status": "UNVERIFIED" | "NOT_FOUND",
      "citation": {"doc_id": "<doc_id>", "page_num": <int>, "quote_span": "<exact line>"} | null
    }
  ],
  "covenants": [
    {
      "name": "<covenant title>",
      "metric_key": "leverage_ratio" | "interest_coverage" | "dscr" | "min_liquidity",
      "operator": "<=" | ">=",
      "threshold": <float>,
      "warning_buffer_pct": 0.10,
      "citation": {"doc_id": "<doc_id>", "page_num": <int>, "quote_span": "<exact line>"}
    }
  ]
}"""

PROMPT_SHA256 = hashlib.sha256(
    f"{PROMPT_TEMPLATE_VERSION}\n{EXTRACTION_PROMPT_TEMPLATE}".encode("utf-8")
).hexdigest()

CANONICAL_METRIC_NAMES: tuple[str, ...] = (
    "revenue",
    "adjusted_ebitda",
    "total_debt",
    "interest_expense",
    "capex",
    "cash_taxes",
    "scheduled_principal_repayment",
    "cash_and_equivalents",
    "undrawn_revolver_availability",
)

_YEAR_RE = re.compile(r"(?<!\d)(20\d{2})(?!\d)")
_PIPE_CELL_NUM_RE = re.compile(
    r"\(?-?\$?\d[\d,]*(?:\.\d+)?\)?\s*(M|MM|million|K|thousand)?",
    re.IGNORECASE,
)

_METRIC_LABEL_PATTERNS: dict[str, re.Pattern[str]] = {
    "revenue": re.compile(r"^(?:total\s+|consolidated\s+)?revenues?\b", re.IGNORECASE),
    "adjusted_ebitda": re.compile(r"^(?:adjusted\s+ebitda|ebitda)\b", re.IGNORECASE),
    "total_debt": re.compile(r"^(?:total\s+(?:funded\s+)?debt)\b", re.IGNORECASE),
    "interest_expense": re.compile(r"^(?:net\s+)?interest\s+expense\b", re.IGNORECASE),
    "capex": re.compile(r"^(?:capital\s+expenditures|capex)\b", re.IGNORECASE),
    "cash_taxes": re.compile(r"^(?:cash\s+taxes|income\s+taxes\s+paid)\b", re.IGNORECASE),
    "scheduled_principal_repayment": re.compile(
        r"^(?:scheduled\s+(?:principal|debt)\s+repayment|principal\s+amortization)\b",
        re.IGNORECASE,
    ),
    "cash_and_equivalents": re.compile(
        r"^(?:cash\s+(?:and|&)\s+cash\s+equivalents)\b",
        re.IGNORECASE,
    ),
    "undrawn_revolver_availability": re.compile(
        r"^(?:undrawn\s+revolv(?:ing\s+credit|er)\s+availability|available\s+revolving\s+credit)\b",
        re.IGNORECASE,
    ),
}

_METRIC_INLINE_PATTERNS: dict[str, re.Pattern[str]] = {
    name: re.compile(
        pat.pattern + r".*?(\$?-?\d[\d,]*(?:\.\d+)?)\s*(M|MM|million|K|thousand)?",
        re.IGNORECASE,
    )
    for name, pat in _METRIC_LABEL_PATTERNS.items()
}

_COVENANT_SPECS: list[tuple[str, str, re.Pattern[str], str]] = [
    (
        "Total Leverage Ratio",
        "leverage_ratio",
        re.compile(
            r"total\s+leverage\s+ratio.*?(<=|>=|maximum|exceed|not\s+exceed).*?(\$?\d[\d,]*(?:\.\d+)?)x?",
            re.IGNORECASE,
        ),
        "<=",
    ),
    (
        "Interest Coverage Ratio",
        "interest_coverage",
        re.compile(
            r"interest\s+coverage\s+ratio.*?(>=|<=|minimum|less\s+than).*?(\$?\d[\d,]*(?:\.\d+)?)x?",
            re.IGNORECASE,
        ),
        ">=",
    ),
    (
        "Debt Service Coverage Ratio (DSCR)",
        "dscr",
        re.compile(
            r"(?:debt\s+service\s+coverage\s+ratio|dscr).*?(>=|<=|minimum|less\s+than).*?(\$?\d[\d,]*(?:\.\d+)?)x?",
            re.IGNORECASE,
        ),
        ">=",
    ),
    (
        "Minimum Liquidity",
        "min_liquidity",
        re.compile(
            r"minimum\s+liquidity.*?(>=|<=|minimum|fall\s+below).*?(\$?\d[\d,]*(?:\.\d+)?)\s*(?:M|MM|million)?",
            re.IGNORECASE,
        ),
        ">=",
    ),
]


@dataclass
class ExtractionBundle:
    """Extraction output paired with provenance and token/cost telemetry."""

    metrics: list[ExtractedMetric]
    covenants: list[CovenantRule]
    model_id: str
    prompt_tokens: int
    completion_tokens: int
    estimated_cost_usd: float
    latency_ms: float


@dataclass
class DraftNarrative:
    """Drafted executive summary and risk bullets produced from verified state."""

    executive_summary: str
    key_risks: list[str]
    model_id: str
    prompt_tokens: int
    completion_tokens: int
    estimated_cost_usd: float


class LLMClient(Protocol):
    """Protocol implemented by deterministic mock and live LLM provider clients."""

    model_id: str

    def extract_financials(
        self,
        doc: IngestedDocument,
        chunks: list[DocumentChunk],
    ) -> ExtractionBundle: ...

    def draft_narrative(
        self,
        doc: IngestedDocument,
        metrics: list[ExtractedMetric],
        covenant_results: list[CovenantEvaluation],
        missing_items: list[str],
    ) -> DraftNarrative: ...


def extract_json_payload(raw_text: str) -> dict[str, Any]:
    """Strip markdown code fences/prose around JSON and parse into a dict."""
    cleaned = raw_text.strip()
    fence_match = re.search(r"```(?:json)?\s*(.*?)\s*```", cleaned, re.DOTALL | re.IGNORECASE)
    if fence_match:
        cleaned = fence_match.group(1).strip()

    try:
        parsed = json.loads(cleaned)
        if isinstance(parsed, dict):
            return parsed
    except json.JSONDecodeError:
        pass

    start = cleaned.find("{")
    end = cleaned.rfind("}")
    if start != -1 and end > start:
        parsed = json.loads(cleaned[start : end + 1])
        if isinstance(parsed, dict):
            return parsed

    raise ValueError("Response did not contain a valid JSON object")


def _parse_numeric_token(raw_num: str, *, unwrap_parens: bool = True) -> float:
    cleaned = raw_num.strip()
    is_paren = cleaned.startswith("(") and cleaned.endswith(")")
    cleaned = cleaned.strip("()").replace("$", "").replace(",", "").strip()
    val = float(cleaned)
    if is_paren and not unwrap_parens:
        return -abs(val)
    return abs(val) if is_paren else val


def _infer_scale(suffix: str | None, context_text: str) -> str:
    if suffix:
        low = suffix.lower()
        if low in {"k", "thousand"}:
            return "THOUSANDS"
        if low in {"m", "mm", "million"}:
            return "MILLIONS"
    lowered = context_text.lower()
    if "thousands" in lowered and "millions" not in lowered:
        return "THOUSANDS"
    return "MILLIONS"


def _estimate_cost(model_id: str, prompt_tokens: int, completion_tokens: int) -> float:
    if model_id.startswith("mock"):
        return 0.0
    if model_id.startswith("gemini:"):
        # Gemini Flash-Lite blended rate ($0.075 / 1M input, $0.30 / 1M output)
        return round((prompt_tokens * 0.000000075) + (completion_tokens * 0.0000003), 6)
    # Conservative default blended rate ($0.50 / 1M input, $1.50 / 1M output)
    return round((prompt_tokens * 0.0000005) + (completion_tokens * 0.0000015), 6)


_RETRYABLE_STATUS_CODES: frozenset[int] = frozenset({429, 500, 502, 503, 504})


def _post_with_retry(
    url: str,
    *,
    headers: dict[str, str],
    payload: dict[str, Any],
    timeout: float = 45.0,
    max_attempts: int = 4,
) -> httpx.Response:
    """POST JSON payload with bounded exponential backoff on transient 429/5xx errors."""
    last_exc: Exception | None = None
    for attempt in range(max_attempts):
        try:
            resp = httpx.post(url, headers=headers, json=payload, timeout=timeout)
            resp.raise_for_status()
            return resp
        except httpx.HTTPStatusError as exc:
            last_exc = exc
            if exc.response is None or exc.response.status_code not in _RETRYABLE_STATUS_CODES:
                raise
        except httpx.TransportError as exc:
            last_exc = exc
        if attempt + 1 < max_attempts:
            time.sleep(1.5 * (2**attempt))
    assert last_exc is not None
    raise last_exc


class MockExtractorClient:
    """Deterministic offline extractor scanning retrieved chunks directly with zero API keys."""

    def __init__(self) -> None:
        self.model_id = "mock-deterministic-extractor-v1"

    @staticmethod
    def _resolve_target_column(
        lines: list[str],
        target_year: str | None,
    ) -> dict[int, int]:
        """Map each pipe-table row index to the column index matching target_year."""
        row_col_map: dict[int, int] = {}
        active_col_idx: int | None = None
        for idx, raw_line in enumerate(lines):
            if "|" not in raw_line:
                continue
            cells = [cell.strip() for cell in raw_line.split("|")]
            year_cells = [cell for cell in cells if _YEAR_RE.search(cell)]
            if len(year_cells) >= 2:
                active_col_idx = 1
                if target_year:
                    for col_idx, cell in enumerate(cells):
                        m = _YEAR_RE.search(cell)
                        if m and m.group(1) == target_year:
                            active_col_idx = col_idx
                            break
            elif active_col_idx is not None:
                row_col_map[idx] = active_col_idx
        return row_col_map

    def extract_financials(
        self,
        doc: IngestedDocument,
        chunks: list[DocumentChunk],
    ) -> ExtractionBundle:
        start = time.perf_counter()
        found_metrics: dict[str, ExtractedMetric] = {}
        found_covenants: dict[str, CovenantRule] = {}

        year_match = _YEAR_RE.search(doc.fiscal_period)
        target_year = year_match.group(1) if year_match else None

        ordered_chunks = sorted(chunks, key=lambda c: (c.page_num, c.chunk_id))
        for chunk in ordered_chunks:
            lines = chunk.text.splitlines()
            table_cols = self._resolve_target_column(lines, target_year)

            for line_idx, raw_line in enumerate(lines):
                line = raw_line.strip()
                if not line:
                    continue

                if "|" in line:
                    if line_idx in table_cols:
                        cells = [c.strip() for c in line.split("|")]
                        label_cell = cells[0]
                        col_idx = table_cols[line_idx]
                        if col_idx < len(cells):
                            value_cell = cells[col_idx]
                            for metric_name, label_pat in _METRIC_LABEL_PATTERNS.items():
                                if metric_name in found_metrics:
                                    continue
                                if label_pat.search(label_cell):
                                    num_match = _PIPE_CELL_NUM_RE.search(value_cell)
                                    if num_match:
                                        value = _parse_numeric_token(num_match.group(0))
                                        unit_scale = _infer_scale(num_match.group(1), chunk.text)
                                        found_metrics[metric_name] = ExtractedMetric(
                                            name=metric_name,
                                            value=value,
                                            currency=doc.currency,
                                            unit_scale=unit_scale,  # type: ignore[arg-type]
                                            fiscal_period=doc.fiscal_period,
                                            status="UNVERIFIED",
                                            citation=Citation(
                                                doc_id=doc.doc_id,
                                                page_num=chunk.page_num,
                                                quote_span=line,
                                                verified=False,
                                            ),
                                        )
                    continue

                for metric_name, pattern in _METRIC_INLINE_PATTERNS.items():
                    if metric_name in found_metrics:
                        continue
                    match = pattern.search(line)
                    if match:
                        value = _parse_numeric_token(match.group(1))
                        unit_scale = _infer_scale(match.group(2), chunk.text)
                        found_metrics[metric_name] = ExtractedMetric(
                            name=metric_name,
                            value=value,
                            currency=doc.currency,
                            unit_scale=unit_scale,  # type: ignore[arg-type]
                            fiscal_period=doc.fiscal_period,
                            status="UNVERIFIED",
                            citation=Citation(
                                doc_id=doc.doc_id,
                                page_num=chunk.page_num,
                                quote_span=line,
                                verified=False,
                            ),
                        )

                for rule_name, metric_key, pattern, default_op in _COVENANT_SPECS:
                    if metric_key in found_covenants:
                        continue
                    match = pattern.search(line)
                    if match:
                        op_token = match.group(1).strip()
                        operator = op_token if op_token in {"<=", ">="} else default_op
                        threshold = _parse_numeric_token(match.group(2))
                        found_covenants[metric_key] = CovenantRule(
                            name=rule_name,
                            metric_key=metric_key,  # type: ignore[arg-type]
                            operator=operator,  # type: ignore[arg-type]
                            threshold=threshold,
                            warning_buffer_pct=0.10,
                            citation=Citation(
                                doc_id=doc.doc_id,
                                page_num=chunk.page_num,
                                quote_span=line,
                                verified=False,
                            ),
                        )

        metrics = [
            found_metrics.get(
                name,
                ExtractedMetric(
                    name=name,
                    value=None,
                    currency=doc.currency,
                    unit_scale="MILLIONS",
                    fiscal_period=doc.fiscal_period,
                    status="NOT_FOUND",
                    citation=None,
                ),
            )
            for name in CANONICAL_METRIC_NAMES
        ]

        prompt_chars = sum(len(c.text) for c in ordered_chunks)
        prompt_tokens = max(1, prompt_chars // 4)
        completion_tokens = max(1, (len(found_metrics) * 28) + (len(found_covenants) * 24))
        latency_ms = round((time.perf_counter() - start) * 1000.0, 3)

        return ExtractionBundle(
            metrics=metrics,
            covenants=list(found_covenants.values()),
            model_id=self.model_id,
            prompt_tokens=prompt_tokens,
            completion_tokens=completion_tokens,
            estimated_cost_usd=0.0,
            latency_ms=latency_ms,
        )

    def draft_narrative(
        self,
        doc: IngestedDocument,
        metrics: list[ExtractedMetric],
        covenant_results: list[CovenantEvaluation],
        missing_items: list[str],
    ) -> DraftNarrative:
        verified_map = {
            m.name: m for m in metrics if m.status == "VERIFIED" and m.value is not None
        }
        breaches = [c for c in covenant_results if c.status == "BREACH"]
        warnings = [c for c in covenant_results if c.status == "WARNING"]
        insufficient = [c for c in covenant_results if c.status == "INSUFFICIENT_DATA"]
        passes = [c for c in covenant_results if c.status == "PASS"]

        rev_txt = (
            f"{doc.currency} ${verified_map['revenue'].value:,.1f}M"
            if "revenue" in verified_map
            else "unverified revenue"
        )
        ebitda_txt = (
            f"{doc.currency} ${verified_map['adjusted_ebitda'].value:,.1f}M"
            if "adjusted_ebitda" in verified_map
            else "unverified Adjusted EBITDA"
        )
        debt_txt = (
            f"{doc.currency} ${verified_map['total_debt'].value:,.1f}M"
            if "total_debt" in verified_map
            else "unverified Total Debt"
        )

        if breaches:
            posture = (
                f"CRITICAL COVENANT BREACH POSTURE ({len(breaches)} breach(es), "
                f"{len(warnings)} warning(s))"
            )
        elif insufficient:
            posture = (
                f"INCOMPLETE DISCLOSURE POSTURE ({len(insufficient)} covenant(s) "
                "halted for insufficient data)"
            )
        elif warnings:
            posture = (
                f"ELEVATED WATCHLIST POSTURE ({len(warnings)} covenant(s) within 10% "
                "early-warning buffer)"
            )
        else:
            posture = f"COMPLIANT CREDIT POSTURE (all {len(passes)} covenant checks passed)"

        executive_summary = (
            f"{doc.borrower_name} ({doc.fiscal_period}, {doc.industry}) reported {rev_txt} "
            f"in revenue, {ebitda_txt} in Adjusted EBITDA, and {debt_txt} in total debt. "
            f"Deterministic covenant verification indicates: {posture}. "
            f"Pre-prompt privacy screening redacted {doc.pii_redactions_count} PII token(s) "
            "prior to model processing. Credit Officer sign-off is required prior to export."
        )

        key_risks: list[str] = []
        for cov in breaches:
            val_str = f"{cov.computed_value:.4f}" if cov.computed_value is not None else "N/A"
            key_risks.append(
                f"BREACH — {cov.rule_name}: computed {val_str} violates {cov.operator} "
                f"{cov.threshold} ({cov.formula_trace})."
            )
        for cov in warnings:
            hpct = f"{cov.headroom_pct * 100:.2f}%" if cov.headroom_pct is not None else "N/A"
            key_risks.append(
                f"EARLY WARNING — {cov.rule_name}: computed {cov.computed_value:.4f} vs "
                f"{cov.operator} {cov.threshold} leaves only {hpct} headroom."
            )
        for cov in insufficient:
            key_risks.append(f"DATA GAP — {cov.rule_name}: {cov.formula_trace}.")
        if not key_risks and not missing_items:
            key_risks.append(
                "No quantitative covenant breaches or early-warning headroom alerts identified "
                f"across {len(passes)} verified financial covenants."
            )

        return DraftNarrative(
            executive_summary=executive_summary,
            key_risks=key_risks,
            model_id=self.model_id,
            prompt_tokens=120,
            completion_tokens=90,
            estimated_cost_usd=0.0,
        )


class _RemoteJSONExtractorBase:
    """Shared strict-JSON extraction & fallback narrative logic for live LLM providers."""

    def __init__(self, model_id: str) -> None:
        self.model_id = model_id
        self._narrative_helper = MockExtractorClient()

    def _call_chat_json(self, user_prompt: str) -> tuple[str, int, int]:
        raise NotImplementedError

    @staticmethod
    def _normalize_raw_metric(raw: dict[str, Any], doc: IngestedDocument) -> dict[str, Any]:
        item = dict(raw)
        item.setdefault("currency", doc.currency)
        item.setdefault("fiscal_period", doc.fiscal_period)
        item.setdefault("unit_scale", "MILLIONS")
        if item.get("value") is None:
            item["status"] = "NOT_FOUND"
            item["citation"] = None
        else:
            item.setdefault("status", "UNVERIFIED")
            if isinstance(item.get("citation"), dict):
                cit = dict(item["citation"])
                cit.setdefault("doc_id", doc.doc_id)
                item["citation"] = cit
        return item

    @staticmethod
    def _normalize_raw_covenant(raw: dict[str, Any], doc: IngestedDocument) -> dict[str, Any]:
        item = dict(raw)
        item.setdefault("warning_buffer_pct", 0.10)
        if isinstance(item.get("citation"), dict):
            cit = dict(item["citation"])
            cit.setdefault("doc_id", doc.doc_id)
            item["citation"] = cit
        return item

    def extract_financials(
        self,
        doc: IngestedDocument,
        chunks: list[DocumentChunk],
    ) -> ExtractionBundle:
        start = time.perf_counter()
        excerpt_block = "\n\n".join(
            f"[doc_id={c.doc_id} | page_num={c.page_num} | section={c.section}]\n{c.text}"
            for c in sorted(chunks, key=lambda item: (item.page_num, item.chunk_id))
        )
        user_prompt = (
            f"Target doc_id: {doc.doc_id}\n"
            f"Borrower: {doc.borrower_name} | Target fiscal_period: {doc.fiscal_period} | "
            f"Currency: {doc.currency}\n"
            f"Canonical metric names: {', '.join(CANONICAL_METRIC_NAMES)}\n"
            "Covenant metric_keys: leverage_ratio, interest_coverage, dscr, min_liquidity\n\n"
            f"Excerpts:\n{excerpt_block}"
        )

        last_err: Exception | None = None
        total_in = 0
        total_out = 0

        for attempt in range(2):
            prompt_to_send = user_prompt
            if attempt == 1 and last_err is not None:
                prompt_to_send = (
                    f"{user_prompt}\n\nPrevious JSON failed schema validation: {last_err}. "
                    "Return valid JSON only."
                )
            raw_content, in_toks, out_toks = self._call_chat_json(prompt_to_send)
            total_in += in_toks
            total_out += out_toks
            try:
                parsed = extract_json_payload(raw_content)
                metrics = [
                    ExtractedMetric.model_validate(self._normalize_raw_metric(item, doc))
                    for item in parsed.get("metrics", [])
                ]
                covenants = [
                    CovenantRule.model_validate(self._normalize_raw_covenant(item, doc))
                    for item in parsed.get("covenants", [])
                ]
                latency_ms = round((time.perf_counter() - start) * 1000.0, 3)
                return ExtractionBundle(
                    metrics=metrics,
                    covenants=covenants,
                    model_id=self.model_id,
                    prompt_tokens=total_in,
                    completion_tokens=total_out,
                    estimated_cost_usd=_estimate_cost(self.model_id, total_in, total_out),
                    latency_ms=latency_ms,
                )
            except Exception as exc:
                last_err = exc

        raise ValueError(f"LLM extraction failed JSON schema validation: {last_err}")

    def draft_narrative(
        self,
        doc: IngestedDocument,
        metrics: list[ExtractedMetric],
        covenant_results: list[CovenantEvaluation],
        missing_items: list[str],
    ) -> DraftNarrative:
        draft = self._narrative_helper.draft_narrative(
            doc, metrics, covenant_results, missing_items
        )
        return DraftNarrative(
            executive_summary=draft.executive_summary,
            key_risks=draft.key_risks,
            model_id=self.model_id,
            prompt_tokens=0,
            completion_tokens=0,
            estimated_cost_usd=0.0,
        )


class OpenAIClient(_RemoteJSONExtractorBase):
    """OpenAI Chat Completions JSON-mode client via httpx."""

    def __init__(self, api_key: str, model: str = "gpt-4o-mini") -> None:
        super().__init__(model_id=f"openai:{model}")
        self._api_key = api_key
        self._model = model

    def _call_chat_json(self, user_prompt: str) -> tuple[str, int, int]:
        resp = _post_with_retry(
            "https://api.openai.com/v1/chat/completions",
            headers={
                "Authorization": f"Bearer {self._api_key}",
                "Content-Type": "application/json",
            },
            payload={
                "model": self._model,
                "temperature": 0.0,
                "response_format": {"type": "json_object"},
                "messages": [
                    {"role": "system", "content": EXTRACTION_PROMPT_TEMPLATE},
                    {"role": "user", "content": user_prompt},
                ],
            },
            timeout=45.0,
        )
        data = resp.json()
        content = data["choices"][0]["message"]["content"]
        usage = data.get("usage", {})
        return content, int(usage.get("prompt_tokens", 0)), int(usage.get("completion_tokens", 0))


class AzureOpenAIClient(_RemoteJSONExtractorBase):
    """Azure OpenAI Chat Completions JSON-mode client via httpx."""

    def __init__(
        self,
        endpoint: str,
        api_key: str,
        deployment: str,
        api_version: str = "2024-06-01",
    ) -> None:
        super().__init__(model_id=f"azure_openai:{deployment}")
        self._endpoint = endpoint.rstrip("/")
        self._api_key = api_key
        self._deployment = deployment
        self._api_version = api_version

    def _call_chat_json(self, user_prompt: str) -> tuple[str, int, int]:
        url = (
            f"{self._endpoint}/openai/deployments/{self._deployment}/chat/completions"
            f"?api-version={self._api_version}"
        )
        resp = _post_with_retry(
            url,
            headers={"api-key": self._api_key, "Content-Type": "application/json"},
            payload={
                "temperature": 0.0,
                "response_format": {"type": "json_object"},
                "messages": [
                    {"role": "system", "content": EXTRACTION_PROMPT_TEMPLATE},
                    {"role": "user", "content": user_prompt},
                ],
            },
            timeout=45.0,
        )
        data = resp.json()
        content = data["choices"][0]["message"]["content"]
        usage = data.get("usage", {})
        return content, int(usage.get("prompt_tokens", 0)), int(usage.get("completion_tokens", 0))


class AnthropicClient(_RemoteJSONExtractorBase):
    """Anthropic Messages API client via httpx."""

    def __init__(self, api_key: str, model: str = "claude-3-5-sonnet-20241022") -> None:
        super().__init__(model_id=f"anthropic:{model}")
        self._api_key = api_key
        self._model = model

    def _call_chat_json(self, user_prompt: str) -> tuple[str, int, int]:
        resp = _post_with_retry(
            "https://api.anthropic.com/v1/messages",
            headers={
                "x-api-key": self._api_key,
                "anthropic-version": "2023-06-01",
                "content-type": "application/json",
            },
            payload={
                "model": self._model,
                "max_tokens": 2048,
                "temperature": 0.0,
                "system": EXTRACTION_PROMPT_TEMPLATE,
                "messages": [{"role": "user", "content": user_prompt}],
            },
            timeout=45.0,
        )
        data = resp.json()
        content = "".join(
            block.get("text", "") for block in data.get("content", []) if block.get("type") == "text"
        )
        usage = data.get("usage", {})
        return content, int(usage.get("input_tokens", 0)), int(usage.get("output_tokens", 0))


class GeminiClient(_RemoteJSONExtractorBase):
    """Google Gemini Generative Language API JSON-mode client via httpx."""

    def __init__(self, api_key: str, model: str = "gemini-flash-lite-latest") -> None:
        super().__init__(model_id=f"gemini:{model}")
        self._api_key = api_key
        self._model = model

    def _call_chat_json(self, user_prompt: str) -> tuple[str, int, int]:
        url = (
            f"https://generativelanguage.googleapis.com/v1beta/models/"
            f"{self._model}:generateContent"
        )
        resp = _post_with_retry(
            url,
            headers={
                "x-goog-api-key": self._api_key,
                "Content-Type": "application/json",
            },
            payload={
                "systemInstruction": {"parts": [{"text": EXTRACTION_PROMPT_TEMPLATE}]},
                "contents": [{"role": "user", "parts": [{"text": user_prompt}]}],
                "generationConfig": {
                    "temperature": 0.0,
                    "responseMimeType": "application/json",
                },
            },
            timeout=45.0,
        )
        data = resp.json()
        parts = data["candidates"][0]["content"]["parts"]
        content = "".join(part.get("text", "") for part in parts)
        usage = data.get("usageMetadata", {})
        return (
            content,
            int(usage.get("promptTokenCount", 0)),
            int(usage.get("candidatesTokenCount", 0)),
        )


def build_llm_client(settings: Settings) -> LLMClient:
    """Instantiate the configured LLM provider adapter."""
    if settings.llm_provider == "mock":
        return MockExtractorClient()

    if settings.llm_provider == "openai":
        if not settings.openai_api_key:
            raise ValueError("OPENAI_API_KEY is required when LLM_PROVIDER=openai")
        return OpenAIClient(api_key=settings.openai_api_key, model=settings.openai_model)

    if settings.llm_provider == "azure_openai":
        if (
            not settings.azure_openai_endpoint
            or not settings.azure_openai_api_key
            or not settings.azure_openai_deployment
        ):
            raise ValueError(
                "AZURE_OPENAI_ENDPOINT, AZURE_OPENAI_API_KEY, and AZURE_OPENAI_DEPLOYMENT "
                "are required when LLM_PROVIDER=azure_openai"
            )
        return AzureOpenAIClient(
            endpoint=settings.azure_openai_endpoint,
            api_key=settings.azure_openai_api_key,
            deployment=settings.azure_openai_deployment,
            api_version=settings.azure_openai_api_version,
        )

    if settings.llm_provider == "anthropic":
        if not settings.anthropic_api_key:
            raise ValueError("ANTHROPIC_API_KEY is required when LLM_PROVIDER=anthropic")
        return AnthropicClient(api_key=settings.anthropic_api_key, model=settings.anthropic_model)

    if settings.llm_provider == "gemini":
        if not settings.gemini_api_key:
            raise ValueError("GEMINI_API_KEY is required when LLM_PROVIDER=gemini")
        return GeminiClient(api_key=settings.gemini_api_key, model=settings.gemini_model)

    raise ValueError(f"Unsupported LLM_PROVIDER: {settings.llm_provider}")
