"""Pure Python deterministic financial ratio and covenant headroom engine (zero LLM math)."""

from __future__ import annotations

from decimal import ROUND_HALF_UP, Decimal

from .models import CovenantEvaluation, CovenantRule, ExtractedMetric

_FOUR_DP = Decimal("0.0001")

_REQUIRED_INPUTS: dict[str, tuple[str, ...]] = {
    "leverage_ratio": ("total_debt", "adjusted_ebitda"),
    "interest_coverage": ("adjusted_ebitda", "interest_expense"),
    "dscr": (
        "adjusted_ebitda",
        "capex",
        "cash_taxes",
        "interest_expense",
        "scheduled_principal_repayment",
    ),
    "min_liquidity": ("cash_and_equivalents", "undrawn_revolver_availability"),
}


def _round4(value: Decimal) -> float:
    return float(value.quantize(_FOUR_DP, rounding=ROUND_HALF_UP))


def _to_millions(metric: ExtractedMetric) -> Decimal:
    """Convert a verified ExtractedMetric value into CAD/USD Millions as a Decimal."""
    assert metric.value is not None
    raw = Decimal(str(metric.value))
    if metric.unit_scale == "UNITS":
        return raw / Decimal("1000000")
    if metric.unit_scale == "THOUSANDS":
        return raw / Decimal("1000")
    return raw


def _classify_headroom(
    computed: Decimal,
    rule: CovenantRule,
) -> tuple[Decimal, Decimal, str]:
    threshold = Decimal(str(rule.threshold))
    buffer_pct = Decimal(str(rule.warning_buffer_pct))

    if rule.operator == "<=":
        headroom = threshold - computed
    else:
        headroom = computed - threshold

    if threshold != Decimal("0"):
        headroom_pct = headroom / abs(threshold)
    else:
        headroom_pct = Decimal("0")

    if headroom < Decimal("0"):
        status = "BREACH"
    elif headroom_pct <= buffer_pct:
        status = "WARNING"
    else:
        status = "PASS"

    return headroom, headroom_pct, status


def evaluate_covenant(
    rule: CovenantRule,
    metrics_by_name: dict[str, ExtractedMetric],
) -> CovenantEvaluation:
    """Evaluate a single quantitative covenant using verified inputs only."""
    required = _REQUIRED_INPUTS.get(rule.metric_key, ())
    missing_or_unverified: list[str] = []

    for req_name in required:
        metric = metrics_by_name.get(req_name)
        if metric is None or metric.status != "VERIFIED" or metric.value is None:
            status_label = metric.status if metric is not None else "MISSING"
            missing_or_unverified.append(f"{req_name} ({status_label})")

    if missing_or_unverified:
        return CovenantEvaluation(
            rule_name=rule.name,
            metric_key=rule.metric_key,
            computed_value=None,
            threshold=rule.threshold,
            operator=rule.operator,
            headroom=None,
            headroom_pct=None,
            status="INSUFFICIENT_DATA",
            formula_trace=f"Insufficient verified inputs: {', '.join(missing_or_unverified)}",
        )

    vals = {name: _to_millions(metrics_by_name[name]) for name in required}

    if rule.metric_key == "leverage_ratio":
        total_debt = vals["total_debt"]
        ebitda = vals["adjusted_ebitda"]
        if ebitda <= Decimal("0"):
            return CovenantEvaluation(
                rule_name=rule.name,
                metric_key=rule.metric_key,
                computed_value=None,
                threshold=rule.threshold,
                operator=rule.operator,
                headroom=None,
                headroom_pct=None,
                status="BREACH",
                formula_trace=(
                    f"Non-positive EBITDA (adjusted_ebitda={_round4(ebitda)}M <= 0); "
                    f"total_debt={_round4(total_debt)}M -> automatic BREACH"
                ),
            )
        computed = total_debt / ebitda
        trace = f"{_round4(total_debt)} / {_round4(ebitda)} = {_round4(computed)}x"

    elif rule.metric_key == "interest_coverage":
        ebitda = vals["adjusted_ebitda"]
        interest = vals["interest_expense"]
        if interest == Decimal("0"):
            return CovenantEvaluation(
                rule_name=rule.name,
                metric_key=rule.metric_key,
                computed_value=None,
                threshold=rule.threshold,
                operator=rule.operator,
                headroom=None,
                headroom_pct=None,
                status="PASS",
                formula_trace=(
                    f"Zero interest expense (adjusted_ebitda={_round4(ebitda)}M, "
                    "interest_expense=0.0M) -> PASS"
                ),
            )
        if interest < Decimal("0"):
            return CovenantEvaluation(
                rule_name=rule.name,
                metric_key=rule.metric_key,
                computed_value=None,
                threshold=rule.threshold,
                operator=rule.operator,
                headroom=None,
                headroom_pct=None,
                status="INSUFFICIENT_DATA",
                formula_trace=f"Negative interest_expense ({_round4(interest)}M) is invalid",
            )
        computed = ebitda / interest
        trace = f"{_round4(ebitda)} / {_round4(interest)} = {_round4(computed)}x"

    elif rule.metric_key == "dscr":
        ebitda = vals["adjusted_ebitda"]
        capex = vals["capex"]
        taxes = vals["cash_taxes"]
        interest = vals["interest_expense"]
        principal = vals["scheduled_principal_repayment"]
        numerator = ebitda - capex - taxes
        denominator = interest + principal
        if denominator <= Decimal("0"):
            status = "PASS" if numerator >= Decimal("0") else "BREACH"
            return CovenantEvaluation(
                rule_name=rule.name,
                metric_key=rule.metric_key,
                computed_value=None,
                threshold=rule.threshold,
                operator=rule.operator,
                headroom=None,
                headroom_pct=None,
                status=status,
                formula_trace=(
                    f"Zero/non-positive total debt service ({_round4(denominator)}M); "
                    f"CADS={_round4(numerator)}M -> {status}"
                ),
            )
        computed = numerator / denominator
        trace = (
            f"({_round4(ebitda)} - {_round4(capex)} - {_round4(taxes)}) / "
            f"({_round4(interest)} + {_round4(principal)}) = {_round4(computed)}x"
        )

    elif rule.metric_key == "min_liquidity":
        cash = vals["cash_and_equivalents"]
        revolver = vals["undrawn_revolver_availability"]
        computed = cash + revolver
        trace = f"{_round4(cash)} + {_round4(revolver)} = ${_round4(computed)}M"

    else:
        return CovenantEvaluation(
            rule_name=rule.name,
            metric_key=rule.metric_key,
            computed_value=None,
            threshold=rule.threshold,
            operator=rule.operator,
            headroom=None,
            headroom_pct=None,
            status="INSUFFICIENT_DATA",
            formula_trace=f"Unsupported metric_key '{rule.metric_key}'",
        )

    headroom, headroom_pct, status = _classify_headroom(computed, rule)
    return CovenantEvaluation(
        rule_name=rule.name,
        metric_key=rule.metric_key,
        computed_value=_round4(computed),
        threshold=rule.threshold,
        operator=rule.operator,
        headroom=_round4(headroom),
        headroom_pct=_round4(headroom_pct),
        status=status,
        formula_trace=trace,
    )


def evaluate_covenants(
    rules: list[CovenantRule],
    metrics: list[ExtractedMetric],
) -> list[CovenantEvaluation]:
    """Evaluate all extracted covenant rules deterministically from verified metrics."""
    metrics_by_name = {metric.name: metric for metric in metrics}
    return [evaluate_covenant(rule, metrics_by_name) for rule in rules]
