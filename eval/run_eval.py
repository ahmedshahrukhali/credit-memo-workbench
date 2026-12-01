"""Golden benchmark harness for Credit-Memo-Workbench."""

from __future__ import annotations

import argparse
import json
import math
import sys
import tempfile
import time
from pathlib import Path
from typing import Any

PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from src.config import Settings  # noqa: E402
from src.main import WorkbenchService  # noqa: E402
from src.models import CreditMemoDraft, ExtractedMetric  # noqa: E402


def _percentile(values: list[float], pct: float) -> float:
    if not values:
        return 0.0
    ordered = sorted(values)
    idx = (len(ordered) - 1) * pct
    low = math.floor(idx)
    high = math.ceil(idx)
    if low == high:
        return ordered[low]
    return ordered[low] + (ordered[high] - ordered[low]) * (idx - low)


def _to_millions_float(value: float, unit_scale: str) -> float:
    if unit_scale == "THOUSANDS":
        return value / 1000.0
    if unit_scale == "UNITS":
        return value / 1_000_000.0
    return value


def _metric_matches(
    actual: ExtractedMetric | None,
    expected_value: float,
    expected_unit_scale: str,
    tolerance_pct: float,
) -> bool:
    if actual is None or actual.value is None or actual.status != "VERIFIED":
        return False
    actual_m = _to_millions_float(actual.value, actual.unit_scale)
    expected_m = _to_millions_float(expected_value, expected_unit_scale)
    if expected_m == 0.0:
        return abs(actual_m) <= 1e-6
    return (abs(actual_m - expected_m) / abs(expected_m)) <= tolerance_pct


def run_evaluation(
    dataset_path: Path,
    provider: str = "mock",
) -> dict[str, Any]:
    """Execute end-to-end memo generation across sample filings and score golden cases."""
    golden = json.loads(dataset_path.read_text(encoding="utf-8"))
    metric_cases: list[dict[str, Any]] = golden["metric_cases"]
    covenant_cases: list[dict[str, Any]] = golden["covenant_cases"]

    with tempfile.TemporaryDirectory() as tmp_dir:
        db_path = Path(tmp_dir) / "eval_audit.db"
        settings = Settings(
            llm_provider=provider,  # type: ignore[arg-type]
            audit_db_path=str(db_path),
            otel_exporter="none",
        )
        service = WorkbenchService(settings=settings)

        needed_docs = sorted(
            {case["doc_id"] for case in metric_cases} | {case["doc_id"] for case in covenant_cases}
        )
        memos: dict[str, CreditMemoDraft] = {}
        latencies_ms: list[float] = []

        for doc_id in needed_docs:
            start = time.perf_counter()
            memos[doc_id] = service.generate_memo(doc_id)
            latencies_ms.append((time.perf_counter() - start) * 1000.0)

        audit_records = service.governance.audit_log.list_records()
        costs = [
            rec.estimated_cost_usd
            for rec in audit_records
            if rec.event_type == "MEMO_GENERATED"
        ]
        chain_valid, _, _ = service.governance.audit_log.verify_chain()

    failures: list[dict[str, Any]] = []

    # 1. Financial Field Exact Match (<= 0.5% tolerance, scale-normalized) & Citation Grounding
    present_cases = [c for c in metric_cases if c["expected_status"] == "VERIFIED"]
    exact_matches = 0
    for case in present_cases:
        memo = memos[case["doc_id"]]
        metric_map = {m.name: m for m in memo.extracted_metrics}
        actual = metric_map.get(case["metric_name"])
        matched = _metric_matches(
            actual,
            float(case["expected_value"]),
            str(case.get("unit_scale", "MILLIONS")),
            float(case["tolerance_pct"]),
        )
        page_ok = (
            actual is not None
            and actual.citation is not None
            and actual.citation.page_num == case["expected_page_num"]
        )
        if matched and page_ok:
            exact_matches += 1
        else:
            failures.append(
                {
                    "case_id": case["case_id"],
                    "doc_id": case["doc_id"],
                    "type": "metric",
                    "metric": case["metric_name"],
                    "expected": {
                        "value": case["expected_value"],
                        "scale": case.get("unit_scale", "MILLIONS"),
                        "page": case["expected_page_num"],
                    },
                    "actual": (
                        {
                            "value": actual.value,
                            "scale": actual.unit_scale,
                            "status": actual.status,
                            "page": actual.citation.page_num if actual.citation else None,
                        }
                        if actual is not None
                        else None
                    ),
                }
            )

    non_null_metrics = [
        m
        for memo in memos.values()
        for m in memo.extracted_metrics
        if m.value is not None
    ]
    verified_citations = [
        m for m in non_null_metrics if m.status == "VERIFIED" and m.citation and m.citation.verified
    ]

    # 2. Unanswerable / Missing-Clause Abstention F1
    tp = fp = fn = 0
    for case in metric_cases:
        memo = memos[case["doc_id"]]
        metric_map = {m.name: m for m in memo.extracted_metrics}
        actual = metric_map.get(case["metric_name"])
        predicted_absent = actual is None or actual.status == "NOT_FOUND"
        actually_absent = case["expected_status"] == "NOT_FOUND"
        if predicted_absent and actually_absent:
            tp += 1
        elif predicted_absent and not actually_absent:
            fp += 1
        elif not predicted_absent and actually_absent:
            fn += 1
            failures.append(
                {
                    "case_id": case["case_id"],
                    "doc_id": case["doc_id"],
                    "type": "abstention_fn",
                    "metric": case["metric_name"],
                    "expected": "NOT_FOUND",
                    "actual": actual.model_dump(mode="json") if actual is not None else None,
                }
            )

    precision = tp / (tp + fp) if (tp + fp) > 0 else 0.0
    recall = tp / (tp + fn) if (tp + fn) > 0 else 0.0
    abstention_f1 = (
        (2 * precision * recall) / (precision + recall) if (precision + recall) > 0 else 0.0
    )

    # 3. Deterministic Covenant Verdict Accuracy
    cov_matches = 0
    for case in covenant_cases:
        memo = memos[case["doc_id"]]
        cov_map = {c.metric_key: c for c in memo.covenant_results}
        actual_cov = cov_map.get(case["metric_key"])
        ok = False
        if actual_cov is not None and actual_cov.status == case["expected_status"]:
            expected_val = case["expected_computed_value"]
            if expected_val is None and actual_cov.computed_value is None:
                ok = True
            elif (
                expected_val is not None
                and actual_cov.computed_value is not None
                and abs(actual_cov.computed_value - float(expected_val)) <= 0.001
            ):
                ok = True
        if ok:
            cov_matches += 1
        else:
            failures.append(
                {
                    "case_id": case["case_id"],
                    "doc_id": case["doc_id"],
                    "type": "covenant",
                    "metric_key": case["metric_key"],
                    "expected": {
                        "status": case["expected_status"],
                        "computed_value": case["expected_computed_value"],
                    },
                    "actual": actual_cov.model_dump(mode="json") if actual_cov else None,
                }
            )

    exact_match_rate = (exact_matches / len(present_cases)) * 100.0 if present_cases else 0.0
    citation_rate = (
        (len(verified_citations) / len(non_null_metrics)) * 100.0 if non_null_metrics else 0.0
    )
    covenant_acc = (cov_matches / len(covenant_cases)) * 100.0 if covenant_cases else 0.0

    p50_ms = round(_percentile(latencies_ms, 0.50), 2)
    p95_ms = round(_percentile(latencies_ms, 0.95), 2)
    avg_cost = round(sum(costs) / len(costs), 6) if costs else 0.0

    return {
        "provider": provider,
        "model_id": service.llm_client.model_id,
        "total_cases": len(metric_cases) + len(covenant_cases),
        "filings_evaluated": len(needed_docs),
        "field_exact_match_pct": round(exact_match_rate, 2),
        "field_exact_match_counts": f"{exact_matches}/{len(present_cases)}",
        "citation_grounding_pct": round(citation_rate, 2),
        "citation_grounding_counts": f"{len(verified_citations)}/{len(non_null_metrics)}",
        "abstention_precision": round(precision * 100.0, 2),
        "abstention_recall": round(recall * 100.0, 2),
        "abstention_f1_pct": round(abstention_f1 * 100.0, 2),
        "covenant_verdict_accuracy_pct": round(covenant_acc, 2),
        "covenant_verdict_counts": f"{cov_matches}/{len(covenant_cases)}",
        "latency_p50_ms": p50_ms,
        "latency_p95_ms": p95_ms,
        "estimated_cost_per_memo_usd": avg_cost,
        "audit_chain_valid": chain_valid,
        "failures": failures,
    }


def format_markdown_report(report: dict[str, Any]) -> str:
    """Format evaluation metrics as a Markdown summary table."""
    lines = [
        f"### Evaluation Results (`{report['model_id']}`, {report['total_cases']} cases / {report['filings_evaluated']} filings)",
        "",
        "| Metric | Target | Measured |",
        "|---|---|---|",
        f"| **Financial Field Exact Match (<= 0.5% tol.)** | >= 95% | {report['field_exact_match_pct']:.1f}% ({report['field_exact_match_counts']}) |",
        f"| **Citation Grounding Rate (Verified Quotes)** | 100% | {report['citation_grounding_pct']:.1f}% ({report['citation_grounding_counts']}) |",
        f"| **Unanswerable / Missing-Clause Abstention F1** | >= 95% | {report['abstention_f1_pct']:.1f}% (P={report['abstention_precision']:.1f}%, R={report['abstention_recall']:.1f}%) |",
        f"| **Deterministic Covenant Verdict Accuracy** | 100% | {report['covenant_verdict_accuracy_pct']:.1f}% ({report['covenant_verdict_counts']}) |",
        f"| **End-to-End Memo Latency (p50 / p95)** | < 12s / < 25s | {report['latency_p50_ms']:.2f} ms / {report['latency_p95_ms']:.2f} ms |",
        f"| **Estimated Cost per Credit Memo** | < $0.05 | ${report['estimated_cost_per_memo_usd']:.4f} |",
        f"| **SHA-256 Audit Chain Integrity** | Valid | {'PASS' if report['audit_chain_valid'] else 'FAIL'} |",
    ]
    return "\n".join(lines)


def main() -> int:
    parser = argparse.ArgumentParser(description="Run Credit-Memo-Workbench golden evaluation.")
    parser.add_argument(
        "--provider",
        default="mock",
        choices=["mock", "azure_openai", "openai", "anthropic", "gemini"],
        help="LLM provider backend to evaluate.",
    )
    parser.add_argument(
        "--dataset",
        type=Path,
        default=PROJECT_ROOT / "eval" / "golden_dataset.json",
        help="Path to golden_dataset.json.",
    )
    parser.add_argument(
        "--output",
        type=Path,
        default=PROJECT_ROOT / "eval" / "latest_report.json",
        help="Path to write JSON evaluation summary.",
    )
    parser.add_argument(
        "--strict",
        action="store_true",
        help="Exit non-zero if any acceptance threshold is not met.",
    )
    args = parser.parse_args()

    report = run_evaluation(args.dataset, provider=args.provider)
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")

    print(format_markdown_report(report))

    if args.strict:
        passed = (
            report["field_exact_match_pct"] >= 95.0
            and report["citation_grounding_pct"] == 100.0
            and report["abstention_f1_pct"] >= 95.0
            and report["covenant_verdict_accuracy_pct"] == 100.0
            and report["audit_chain_valid"] is True
        )
        if not passed:
            print("ERROR: Strict evaluation acceptance thresholds failed.", file=sys.stderr)
            return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
