"""Unit tests for deterministic Python financial ratio and covenant headroom engine."""

from __future__ import annotations

from src.covenant_engine import evaluate_covenant, evaluate_covenants
from src.models import Citation, CovenantRule, ExtractedMetric


def _metric(
    name: str,
    value: float | None,
    *,
    status: str = "VERIFIED",
    unit_scale: str = "MILLIONS",
) -> ExtractedMetric:
    return ExtractedMetric(
        name=name,
        value=value,
        currency="CAD",
        unit_scale=unit_scale,  # type: ignore[arg-type]
        fiscal_period="FY2025",
        status=status,  # type: ignore[arg-type]
        citation=(
            Citation(doc_id="doc1", page_num=1, quote_span=f"{name}: {value}", verified=True)
            if status == "VERIFIED"
            else None
        ),
    )


def test_all_four_covenants_pass() -> None:
    metrics = [
        _metric("total_debt", 211.6),
        _metric("adjusted_ebitda", 92.0),
        _metric("interest_expense", 14.5),
        _metric("capex", 18.0),
        _metric("cash_taxes", 11.2),
        _metric("scheduled_principal_repayment", 15.0),
        _metric("cash_and_equivalents", 44.5),
        _metric("undrawn_revolver_availability", 65.0),
    ]
    rules = [
        CovenantRule(name="Total Leverage", metric_key="leverage_ratio", operator="<=", threshold=3.5),
        CovenantRule(name="Interest Coverage", metric_key="interest_coverage", operator=">=", threshold=3.0),
        CovenantRule(name="DSCR", metric_key="dscr", operator=">=", threshold=1.25),
        CovenantRule(name="Minimum Liquidity", metric_key="min_liquidity", operator=">=", threshold=25.0),
    ]
    results = evaluate_covenants(rules, metrics)
    assert [r.status for r in results] == ["PASS", "PASS", "PASS", "PASS"]
    assert results[0].computed_value == 2.3
    assert results[1].computed_value == 6.3448
    assert results[2].computed_value == 2.1288
    assert results[3].computed_value == 109.5


def test_warning_boundary_exact_10_percent_and_breach() -> None:
    # Exact 10.0% headroom on <= 3.50x means computed = 3.15x -> headroom = 0.35 (10.0% <= 10.0% -> WARNING)
    rule_lev = CovenantRule(name="Leverage", metric_key="leverage_ratio", operator="<=", threshold=3.5)
    res_warn = evaluate_covenant(
        rule_lev,
        {"total_debt": _metric("total_debt", 31.5), "adjusted_ebitda": _metric("adjusted_ebitda", 10.0)},
    )
    assert res_warn.status == "WARNING"
    assert res_warn.headroom_pct == 0.1

    # Breach when leverage exceeds threshold
    res_breach = evaluate_covenant(
        rule_lev,
        {"total_debt": _metric("total_debt", 40.0), "adjusted_ebitda": _metric("adjusted_ebitda", 10.0)},
    )
    assert res_breach.status == "BREACH"
    assert res_breach.headroom == -0.5


def test_zero_and_negative_ebitda_trigger_breach() -> None:
    rule = CovenantRule(name="Leverage", metric_key="leverage_ratio", operator="<=", threshold=3.5)
    for bad_ebitda in (0.0, -5.0):
        res = evaluate_covenant(
            rule,
            {"total_debt": _metric("total_debt", 50.0), "adjusted_ebitda": _metric("adjusted_ebitda", bad_ebitda)},
        )
        assert res.status == "BREACH"
        assert "Non-positive EBITDA" in res.formula_trace


def test_zero_interest_expense_passes_and_zero_debt_service_guarded() -> None:
    ic_rule = CovenantRule(name="IC", metric_key="interest_coverage", operator=">=", threshold=3.0)
    ic_res = evaluate_covenant(
        ic_rule,
        {"adjusted_ebitda": _metric("adjusted_ebitda", 20.0), "interest_expense": _metric("interest_expense", 0.0)},
    )
    assert ic_res.status == "PASS"
    assert "Zero interest expense" in ic_res.formula_trace

    dscr_rule = CovenantRule(name="DSCR", metric_key="dscr", operator=">=", threshold=1.25)
    dscr_res = evaluate_covenant(
        dscr_rule,
        {
            "adjusted_ebitda": _metric("adjusted_ebitda", 20.0),
            "capex": _metric("capex", 5.0),
            "cash_taxes": _metric("cash_taxes", 2.0),
            "interest_expense": _metric("interest_expense", 0.0),
            "scheduled_principal_repayment": _metric("scheduled_principal_repayment", 0.0),
        },
    )
    assert dscr_res.status == "PASS"


def test_missing_or_unverified_metrics_return_insufficient_data() -> None:
    rule = CovenantRule(name="Min Liq", metric_key="min_liquidity", operator=">=", threshold=25.0)
    res_missing = evaluate_covenant(
        rule,
        {
            "cash_and_equivalents": _metric("cash_and_equivalents", 30.0),
            "undrawn_revolver_availability": _metric("undrawn_revolver_availability", None, status="NOT_FOUND"),
        },
    )
    assert res_missing.status == "INSUFFICIENT_DATA"

    res_unverified = evaluate_covenant(
        rule,
        {
            "cash_and_equivalents": _metric("cash_and_equivalents", 30.0),
            "undrawn_revolver_availability": _metric("undrawn_revolver_availability", 10.0, status="UNVERIFIED"),
        },
    )
    assert res_unverified.status == "INSUFFICIENT_DATA"


def test_unit_scale_normalization_thousands_and_units() -> None:
    rule = CovenantRule(name="Min Liq", metric_key="min_liquidity", operator=">=", threshold=25.0)
    res = evaluate_covenant(
        rule,
        {
            "cash_and_equivalents": _metric("cash_and_equivalents", 15000.0, unit_scale="THOUSANDS"),
            "undrawn_revolver_availability": _metric("undrawn_revolver_availability", 15000000.0, unit_scale="UNITS"),
        },
    )
    assert res.status == "PASS"
    assert res.computed_value == 30.0
