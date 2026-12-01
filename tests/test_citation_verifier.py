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


def test_comparative_table_column_binding_and_parentheses() -> None:
    doc = IngestedDocument(
        doc_id="sec_10k",
        borrower_name="Rail Corp",
        fiscal_period="FY2024",
        doc_sha256="def456",
        pages=[
            DocumentPage(
                page_num=4,
                section="Income",
                text=(
                    "CONSOLIDATED STATEMENTS OF INCOME (CAD Millions)\n"
                    "Line Item | FY2024 | FY2023 | FY2022\n"
                    "Total Revenues | 14,546.0 | 12,555.0 | 8,814.0\n"
                    "Interest Expense (Net) | (801.0) | (771.0) | (652.0)"
                ),
            ),
            DocumentPage(
                page_num=9,
                section="Liquidity",
                text=(
                    "CREDIT FACILITY LIQUIDITY SCHEDULE (CAD Thousands)\n"
                    "Line Item | FY2024 | FY2023 | FY2022\n"
                    "Undrawn Revolving Credit Availability | 11,200,000 | 10,450,000 | 9,800,000"
                ),
            ),
        ],
    )

    # Correct FY2024 column passes
    rev_ok = verify_metric(
        ExtractedMetric(
            name="revenue",
            value=14546.0,
            fiscal_period="FY2024",
            status="UNVERIFIED",
            citation=Citation(
                doc_id="sec_10k",
                page_num=4,
                quote_span="Total Revenues | 14,546.0 | 12,555.0 | 8,814.0",
            ),
        ),
        doc,
    )
    assert rev_ok.status == "VERIFIED"

    # Prior-year FY2023 figure cited for FY2024 MUST be rejected as UNVERIFIED
    rev_wrong_year = verify_metric(
        ExtractedMetric(
            name="revenue",
            value=12555.0,
            fiscal_period="FY2024",
            status="UNVERIFIED",
            citation=Citation(
                doc_id="sec_10k",
                page_num=4,
                quote_span="Total Revenues | 14,546.0 | 12,555.0 | 8,814.0",
            ),
        ),
        doc,
    )
    assert rev_wrong_year.status == "UNVERIFIED"
    assert rev_wrong_year.citation is not None and rev_wrong_year.citation.verified is False

    # Accounting parentheses (801.0) matches outflow metric 801.0
    int_ok = verify_metric(
        ExtractedMetric(
            name="interest_expense",
            value=801.0,
            fiscal_period="FY2024",
            status="UNVERIFIED",
            citation=Citation(
                doc_id="sec_10k",
                page_num=4,
                quote_span="Interest Expense (Net) | (801.0) | (771.0) | (652.0)",
            ),
        ),
        doc,
    )
    assert int_ok.status == "VERIFIED"

    # CAD Thousands figure verifies cleanly
    rev_k_ok = verify_metric(
        ExtractedMetric(
            name="undrawn_revolver_availability",
            value=11200000.0,
            unit_scale="THOUSANDS",
            fiscal_period="FY2024",
            status="UNVERIFIED",
            citation=Citation(
                doc_id="sec_10k",
                page_num=9,
                quote_span="Undrawn Revolving Credit Availability | 11,200,000 | 10,450,000 | 9,800,000",
            ),
        ),
        doc,
    )
    assert rev_k_ok.status == "VERIFIED"
