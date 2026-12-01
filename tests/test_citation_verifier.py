"""Unit tests for deterministic citation grounding & abstention verifier."""

from __future__ import annotations

from src.citation_verifier import verify_covenant_rule, verify_metric
from src.models import Citation, CovenantRule, DocumentPage, ExtractedMetric, IngestedDocument


def _sample_doc() -> IngestedDocument:
    return IngestedDocument(
        doc_id="test_doc",
        borrower_name="Test Corp",
        doc_sha256="abc123",
        pages=[
            DocumentPage(
                page_num=1,
                section="Income",
                text="Revenue: $485.0M\nAdjusted EBITDA: $92.0M\nTotal Debt: $1,250.0M",
            ),
            DocumentPage(
                page_num=2,
                section="Covenants",
                text="1. Total Leverage Ratio: Maximum <= 3.50x.",
            ),
        ],
    )


def test_verify_metric_exact_and_normalized_whitespace() -> None:
    doc = _sample_doc()
    metric = ExtractedMetric(
        name="revenue",
        value=485.0,
        status="UNVERIFIED",
        citation=Citation(doc_id="test_doc", page_num=1, quote_span="Revenue:   $485.0M"),
    )
    verified = verify_metric(metric, doc)
    assert verified.status == "VERIFIED"
    assert verified.citation is not None and verified.citation.verified is True

    formatted = ExtractedMetric(
        name="total_debt",
        value=1250.0,
        status="UNVERIFIED",
        citation=Citation(doc_id="test_doc", page_num=1, quote_span="Total Debt: $1,250.0M"),
    )
    assert verify_metric(formatted, doc).status == "VERIFIED"


def test_verify_metric_rejects_hallucinated_number_or_wrong_page() -> None:
    doc = _sample_doc()
    hallucinated = ExtractedMetric(
        name="adjusted_ebitda",
        value=99.9,
        status="UNVERIFIED",
        citation=Citation(doc_id="test_doc", page_num=1, quote_span="Adjusted EBITDA: $92.0M"),
    )
    res_bad_num = verify_metric(hallucinated, doc)
    assert res_bad_num.status == "UNVERIFIED"
    assert res_bad_num.citation is not None and res_bad_num.citation.verified is False

    wrong_page = ExtractedMetric(
        name="revenue",
        value=485.0,
        status="UNVERIFIED",
        citation=Citation(doc_id="test_doc", page_num=2, quote_span="Revenue: $485.0M"),
    )
    res_wrong_page = verify_metric(wrong_page, doc)
    assert res_wrong_page.status == "UNVERIFIED"


def test_verify_metric_preserves_not_found_abstention() -> None:
    doc = _sample_doc()
    missing = ExtractedMetric(name="capex", value=None, status="NOT_FOUND", citation=None)
    res = verify_metric(missing, doc)
    assert res.status == "NOT_FOUND"
    assert res.value is None
    assert res.citation is None


def test_verify_covenant_rule_pass_and_fail() -> None:
    doc = _sample_doc()
    valid_rule = CovenantRule(
        name="Total Leverage Ratio",
        metric_key="leverage_ratio",
        operator="<=",
        threshold=3.5,
        citation=Citation(
            doc_id="test_doc",
            page_num=2,
            quote_span="1. Total Leverage Ratio: Maximum <= 3.50x.",
        ),
    )
    res_ok = verify_covenant_rule(valid_rule, doc)
    assert res_ok.citation is not None and res_ok.citation.verified is True

    fake_rule = CovenantRule(
        name="Total Leverage Ratio",
        metric_key="leverage_ratio",
        operator="<=",
        threshold=4.25,
        citation=Citation(
            doc_id="test_doc",
            page_num=2,
            quote_span="1. Total Leverage Ratio: Maximum <= 3.50x.",
        ),
    )
    res_fail = verify_covenant_rule(fake_rule, doc)
    assert res_fail.citation is not None and res_fail.citation.verified is False
