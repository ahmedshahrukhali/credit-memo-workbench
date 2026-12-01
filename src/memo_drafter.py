"""Assembles executive CreditMemoDraft objects and approved Markdown exports."""

from __future__ import annotations

import uuid
from datetime import datetime, timezone

from .llm_client import LLMClient
from .models import (
    CovenantEvaluation,
    CovenantRule,
    CreditMemoDraft,
    ExtractedMetric,
    IngestedDocument,
)
from .telemetry import traced_stage


def collect_flagged_items(
    metrics: list[ExtractedMetric],
    covenants: list[CovenantRule],
    evaluations: list[CovenantEvaluation],
) -> list[str]:
    """Enumerate every missing, unverified, warning, breach, or insufficient-data item."""
    flagged: list[str] = []

    for metric in metrics:
        if metric.status == "NOT_FOUND":
            flagged.append(f"MISSING_METRIC: '{metric.name}' not disclosed in filing.")
        elif metric.status == "UNVERIFIED":
            flagged.append(
                f"UNVERIFIED_METRIC: '{metric.name}' failed page/quote citation verification."
            )

    for rule in covenants:
        if rule.citation is None or not rule.citation.verified:
            flagged.append(
                f"UNVERIFIED_COVENANT: '{rule.name}' threshold lacks verified page citation."
            )

    for ev in evaluations:
        if ev.status == "BREACH":
            flagged.append(f"COVENANT_BREACH: {ev.rule_name} ({ev.formula_trace}).")
        elif ev.status == "WARNING":
            flagged.append(f"COVENANT_WARNING: {ev.rule_name} ({ev.formula_trace}).")
        elif ev.status == "INSUFFICIENT_DATA":
            flagged.append(f"COVENANT_INSUFFICIENT_DATA: {ev.rule_name} ({ev.formula_trace}).")

    return flagged


def draft_credit_memo(
    doc: IngestedDocument,
    metrics: list[ExtractedMetric],
    covenant_rules: list[CovenantRule],
    covenant_results: list[CovenantEvaluation],
    llm_client: LLMClient,
) -> CreditMemoDraft:
    """Assemble a PENDING_REVIEW CreditMemoDraft from verified extractions & covenant math."""
    with traced_stage("draft", {"doc_id": doc.doc_id, "model_id": llm_client.model_id}):
        missing_or_flagged = collect_flagged_items(metrics, covenant_rules, covenant_results)
        narrative = llm_client.draft_narrative(
            doc=doc,
            metrics=metrics,
            covenant_results=covenant_results,
            missing_items=missing_or_flagged,
        )
        memo_id = f"MEMO-{uuid.uuid4().hex[:10].upper()}"
        return CreditMemoDraft(
            memo_id=memo_id,
            borrower_name=doc.borrower_name,
            doc_id=doc.doc_id,
            review_status="PENDING_REVIEW",
            executive_summary=narrative.executive_summary,
            extracted_metrics=metrics,
            covenant_results=covenant_results,
            key_risks=narrative.key_risks,
            missing_or_flagged_items=missing_or_flagged,
            pii_redactions_count=doc.pii_redactions_count,
            created_at=datetime.now(timezone.utc),
            reviewed_by=None,
            reviewer_notes=None,
        )


def render_memo_markdown(memo: CreditMemoDraft) -> str:
    """Render an approved CreditMemoDraft as clean institutional Markdown for export."""
    lines: list[str] = [
        f"# Credit Underwriting Memo — {memo.borrower_name}",
        "",
        f"- **Memo ID:** `{memo.memo_id}`",
        f"- **Document ID:** `{memo.doc_id}`",
        f"- **Review Status:** `{memo.review_status}`",
        f"- **Approved By:** {memo.reviewed_by or 'N/A'}",
        f"- **PII Redactions Applied:** {memo.pii_redactions_count}",
        f"- **Created (UTC):** {memo.created_at.isoformat()}",
        "",
        "## Executive Summary",
        "",
        memo.executive_summary,
        "",
        "## Verified Financial Metrics",
        "",
        "| Metric | Value | Scale | Status | Citation |",
        "|---|---:|---|---|---|",
    ]
    for metric in memo.extracted_metrics:
        val_str = f"{metric.value:,.2f}" if metric.value is not None else "N/A"
        cit_str = (
            f"p.{metric.citation.page_num} ({'verified' if metric.citation.verified else 'unverified'})"
            if metric.citation is not None
            else "None"
        )
        lines.append(
            f"| `{metric.name}` | {val_str} | {metric.currency} {metric.unit_scale} | "
            f"{metric.status} | {cit_str} |"
        )

    lines.extend(
        [
            "",
            "## Deterministic Covenant Headroom Analysis",
            "",
            "| Covenant | Computed | Rule | Headroom | Headroom % | Status | Trace |",
            "|---|---:|---|---:|---:|---|---|",
        ]
    )
    for cov in memo.covenant_results:
        comp_str = f"{cov.computed_value:.4f}" if cov.computed_value is not None else "N/A"
        hr_str = f"{cov.headroom:.4f}" if cov.headroom is not None else "N/A"
        hr_pct = f"{cov.headroom_pct * 100:.2f}%" if cov.headroom_pct is not None else "N/A"
        lines.append(
            f"| {cov.rule_name} | {comp_str} | {cov.operator} {cov.threshold} | "
            f"{hr_str} | {hr_pct} | **{cov.status}** | `{cov.formula_trace}` |"
        )

    lines.extend(["", "## Key Credit Risks", ""])
    for risk in memo.key_risks:
        lines.append(f"- {risk}")

    if memo.missing_or_flagged_items:
        lines.extend(["", "## Missing or Flagged Items", ""])
        for item in memo.missing_or_flagged_items:
            lines.append(f"- {item}")

    if memo.reviewer_notes:
        lines.extend(["", "## Credit Officer Notes", "", memo.reviewer_notes])

    return "\n".join(lines) + "\n"
