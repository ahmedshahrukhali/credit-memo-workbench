"""Deterministic citation grounding verifier with multi-year column binding."""

from __future__ import annotations

import re
import unicodedata

from .models import Citation, CovenantRule, ExtractedMetric, IngestedDocument

_NUMBER_TOKEN_RE = re.compile(r"\(?-?\$?\d[\d,]*(?:\.\d+)?\)?")
_YEAR_RE = re.compile(r"(?<!\d)(20\d{2})(?!\d)")

# Cash outflow / expense items often shown in accounting parentheses e.g. (801.0)
_OUTFLOW_METRICS: frozenset[str] = frozenset(
    {
        "interest_expense",
        "capex",
        "cash_taxes",
        "scheduled_principal_repayment",
    }
)


def normalize_text(text: str) -> str:
    """Normalize unicode punctuation, hyphens, quotes, and whitespace for substring matching."""
    text = unicodedata.normalize("NFKC", text)
    text = (
        text.replace("\u2013", "-")
        .replace("\u2014", "-")
        .replace("\u2018", "'")
        .replace("\u2019", "'")
        .replace("\u201c", '"')
        .replace("\u201d", '"')
    )
    return " ".join(text.lower().split())


def _extract_numeric_candidates(text: str, *, allow_paren_abs: bool = False) -> list[float]:
    """Parse numeric literals from text, supporting commas, $, and accounting parentheses."""
    values: list[float] = []
    for raw in _NUMBER_TOKEN_RE.findall(text):
        cleaned = raw.strip()
        is_neg = cleaned.startswith("(") and cleaned.endswith(")")
        cleaned = cleaned.strip("()").replace("$", "").replace(",", "")
        if not cleaned or cleaned in {"-", "."}:
            continue
        try:
            num = float(cleaned)
            if is_neg:
                values.append(-abs(num))
                if allow_paren_abs:
                    values.append(abs(num))
            else:
                values.append(num)
        except ValueError:
            continue
    return values


def _value_matches_text(
    expected: float,
    text: str,
    unit_scale: str = "MILLIONS",
    *,
    allow_paren_abs: bool = False,
    page_in_thousands: bool = False,
) -> bool:
    """Check whether expected figure (or its scaled representation) appears in text."""
    candidates = _extract_numeric_candidates(text, allow_paren_abs=allow_paren_abs)
    if not candidates:
        return False

    targets = [expected]
    if unit_scale == "THOUSANDS":
        targets.append(expected / 1000.0)
    elif unit_scale == "UNITS":
        targets.append(expected / 1_000_000.0)
    elif unit_scale == "MILLIONS" and page_in_thousands:
        targets.append(expected * 1000.0)

    for candidate in candidates:
        for target in targets:
            if target == 0.0:
                if abs(candidate) <= 1e-6:
                    return True
            else:
                rel_err = abs(candidate - target) / abs(target)
                if rel_err <= 0.001:
                    return True
    return False


def _find_comparative_header_cells(page_text: str, quote_span: str) -> list[str] | None:
    """Locate the pipe-delimited multi-year table header row preceding quote_span."""
    norm_quote = normalize_text(quote_span)
    lines = page_text.splitlines()
    quote_idx = len(lines)
    for idx, line in enumerate(lines):
        if norm_quote and norm_quote in normalize_text(line):
            quote_idx = idx
            break

    candidate_headers: list[tuple[int, list[str]]] = []
    for idx, line in enumerate(lines):
        if "|" not in line:
            continue
        cells = [cell.strip() for cell in line.split("|")]
        year_cells = [cell for cell in cells if _YEAR_RE.search(cell)]
        if len(year_cells) >= 2:
            candidate_headers.append((idx, cells))

    if not candidate_headers:
        return None

    prior_headers = [cells for idx, cells in candidate_headers if idx <= quote_idx]
    if prior_headers:
        return prior_headers[-1]
    return candidate_headers[0][1]


def _verify_comparative_column(
    metric: ExtractedMetric,
    page_text: str,
    *,
    allow_paren_abs: bool,
    page_in_thousands: bool,
) -> bool:
    """Verify pipe-delimited comparative rows bind to the exact target fiscal_period column."""
    assert metric.citation is not None and metric.value is not None
    quote_span = metric.citation.quote_span
    if "|" not in quote_span:
        return True

    year_match = _YEAR_RE.search(metric.fiscal_period)
    if year_match is None:
        return True
    target_year = year_match.group(1)

    header_cells = _find_comparative_header_cells(page_text, quote_span)
    if not header_cells:
        return True

    target_col_idx: int | None = None
    for idx, header_cell in enumerate(header_cells):
        match = _YEAR_RE.search(header_cell)
        if match and match.group(1) == target_year:
            target_col_idx = idx
            break

    if target_col_idx is None:
        return True

    quote_cells = [cell.strip() for cell in quote_span.split("|")]
    if target_col_idx >= len(quote_cells):
        return False

    target_cell = quote_cells[target_col_idx]
    return _value_matches_text(
        metric.value,
        target_cell,
        metric.unit_scale,
        allow_paren_abs=allow_paren_abs,
        page_in_thousands=page_in_thousands,
    )


def verify_metric(metric: ExtractedMetric, doc: IngestedDocument) -> ExtractedMetric:
    """Verify page presence, verbatim quote span, comparative year column, and numeric match."""
    if metric.status == "NOT_FOUND" or metric.value is None:
        return metric.model_copy(
            update={"value": None, "status": "NOT_FOUND", "citation": None}
        )

    citation = metric.citation
    if citation is None or citation.doc_id != doc.doc_id or not citation.quote_span.strip():
        return metric.model_copy(
            update={
                "status": "UNVERIFIED",
                "citation": (
                    citation.model_copy(update={"verified": False})
                    if citation is not None
                    else None
                ),
            }
        )

    page = next((p for p in doc.pages if p.page_num == citation.page_num), None)
    if page is None:
        return metric.model_copy(
            update={
                "status": "UNVERIFIED",
                "citation": citation.model_copy(update={"verified": False}),
            }
        )

    norm_page = normalize_text(page.text)
    norm_quote = normalize_text(citation.quote_span)
    allow_paren_abs = metric.name in _OUTFLOW_METRICS
    page_in_thousands = "thousands" in norm_page and "millions" not in norm_page

    quote_present = bool(norm_quote) and norm_quote in norm_page
    num_in_quote = _value_matches_text(
        metric.value,
        citation.quote_span,
        metric.unit_scale,
        allow_paren_abs=allow_paren_abs,
        page_in_thousands=page_in_thousands,
    )
    num_in_page = _value_matches_text(
        metric.value,
        page.text,
        metric.unit_scale,
        allow_paren_abs=allow_paren_abs,
        page_in_thousands=page_in_thousands,
    )
    column_ok = _verify_comparative_column(
        metric,
        page.text,
        allow_paren_abs=allow_paren_abs,
        page_in_thousands=page_in_thousands,
    )

    if quote_present and num_in_quote and num_in_page and column_ok:
        return metric.model_copy(
            update={
                "status": "VERIFIED",
                "citation": Citation(
                    doc_id=citation.doc_id,
                    page_num=citation.page_num,
                    quote_span=citation.quote_span.strip(),
                    verified=True,
                ),
            }
        )

    return metric.model_copy(
        update={
            "status": "UNVERIFIED",
            "citation": citation.model_copy(update={"verified": False}),
        }
    )


def verify_covenant_rule(rule: CovenantRule, doc: IngestedDocument) -> CovenantRule:
    """Verify that a covenant rule's threshold and quote appear verbatim on the cited page."""
    citation = rule.citation
    if citation is None or citation.doc_id != doc.doc_id or not citation.quote_span.strip():
        return rule.model_copy(
            update={
                "citation": (
                    citation.model_copy(update={"verified": False})
                    if citation is not None
                    else None
                )
            }
        )

    page = next((p for p in doc.pages if p.page_num == citation.page_num), None)
    if page is None:
        return rule.model_copy(
            update={"citation": citation.model_copy(update={"verified": False})}
        )

    norm_page = normalize_text(page.text)
    norm_quote = normalize_text(citation.quote_span)

    quote_present = bool(norm_quote) and norm_quote in norm_page
    threshold_in_quote = _value_matches_text(rule.threshold, citation.quote_span)
    threshold_in_page = _value_matches_text(rule.threshold, page.text)

    verified = quote_present and threshold_in_quote and threshold_in_page
    return rule.model_copy(
        update={
            "citation": Citation(
                doc_id=citation.doc_id,
                page_num=citation.page_num,
                quote_span=citation.quote_span.strip(),
                verified=verified,
            )
        }
    )


def verify_all(
    metrics: list[ExtractedMetric],
    covenants: list[CovenantRule],
    doc: IngestedDocument,
) -> tuple[list[ExtractedMetric], list[CovenantRule]]:
    """Verify all extracted financial metrics and covenant rules against the ingested document."""
    verified_metrics = [verify_metric(m, doc) for m in metrics]
    verified_covenants = [verify_covenant_rule(c, doc) for c in covenants]
    return verified_metrics, verified_covenants
