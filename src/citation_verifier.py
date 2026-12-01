"""Deterministic citation grounding verifier and abstention enforcer."""

from __future__ import annotations

import re
import unicodedata

from .models import Citation, CovenantRule, ExtractedMetric, IngestedDocument

_NUMBER_TOKEN_RE = re.compile(r"\(?-?\$?\d[\d,]*(?:\.\d+)?\)?")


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


def _extract_numeric_candidates(text: str) -> list[float]:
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
                num = -abs(num)
            values.append(num)
        except ValueError:
            continue
    return values


def _value_matches_text(expected: float, text: str, unit_scale: str = "MILLIONS") -> bool:
    """Check whether expected figure (or its scaled representation) appears in text."""
    candidates = _extract_numeric_candidates(text)
    if not candidates:
        return False

    targets = [expected]
    if unit_scale == "THOUSANDS":
        targets.append(expected / 1000.0)
    elif unit_scale == "UNITS":
        targets.append(expected / 1_000_000.0)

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


def verify_metric(metric: ExtractedMetric, doc: IngestedDocument) -> ExtractedMetric:
    """Verify that an extracted metric has a valid page, verbatim quote span, and matching figure."""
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

    quote_present = bool(norm_quote) and norm_quote in norm_page
    num_in_quote = _value_matches_text(metric.value, citation.quote_span, metric.unit_scale)
    num_in_page = _value_matches_text(metric.value, page.text, metric.unit_scale)

    if quote_present and num_in_quote and num_in_page:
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
