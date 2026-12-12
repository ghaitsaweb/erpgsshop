"""Deterministic HMX-compatible overtime policy helpers.

The menu owns configuration only. Transaction workflows consume immutable
snapshots from this module so later rule edits never rewrite approved payroll
inputs.
"""

from copy import deepcopy
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP

from django.core.exceptions import ValidationError

from .models import OvertimeRule


OVERTIME_RULE_RELATIONS = (
    "rate_tiers",
    "rounding_tiers",
    "break_tiers",
    "meal_tiers",
    "fixed_lines",
    "flat_lines",
)


def with_overtime_rule_details(queryset):
    """Prefetch the fixed six rule collections with constant query growth."""
    return queryset.select_related("company").prefetch_related(*OVERTIME_RULE_RELATIONS)


def _number(value, default=Decimal("0")):
    if value in (None, ""):
        return default
    try:
        return Decimal(str(value))
    except (InvalidOperation, TypeError, ValueError):
        return default


def build_overtime_rule_policy_snapshot(rule):
    """Return the HMX policy shape as deterministic JSON-safe plain data."""
    if rule is None:
        return {}
    method = rule.compensation_method or OvertimeRule.CompensationMethod.RATE_BASED
    snapshot = {
        "rule_id": rule.pk,
        "rule_name": rule.name,
        "minimum_time": rule.minimum_time or 0,
        "rate_tiers": [
            {
                "sequence": tier.sequence or 0,
                "day_type": tier.day_type,
                "hour_from": float(tier.hour_from or 0),
                "hour_to": float(tier.hour_to or 0),
                "multiplier": float(tier.multiplier or 0),
            }
            for tier in sorted(
                rule.rate_tiers.all(),
                key=lambda item: (item.day_type or "", item.sequence or 0, item.hour_to or 0, item.pk),
            )
        ],
        "use_overtime_rounding": bool(rule.use_overtime_rounding),
        "rounding_tiers": [
            {
                "sequence": tier.sequence or 0,
                "minute_from": tier.minute_from,
                "minute_to": tier.minute_to,
                "rounded_to": float(tier.rounded_to or 0),
            }
            for tier in sorted(
                rule.rounding_tiers.all(),
                key=lambda item: (item.sequence or 0, item.minute_from, item.minute_to, item.pk),
            )
        ],
        "use_overtime_break": bool(rule.use_overtime_break),
        "deduct_break_from_ot": bool(rule.deduct_break_from_ot),
        "break_tiers": [
            {
                "min_hours": float(tier.min_hours or 0),
                "break_duration": tier.break_duration or 0,
            }
            for tier in sorted(
                rule.break_tiers.all(),
                key=lambda item: (item.min_hours or 0, item.break_duration or 0, item.pk),
            )
        ],
        "use_overtime_meal": bool(rule.use_overtime_meal),
        "meal_tiers": [
            {
                "min_hours": float(tier.min_hours or 0),
                "allowance_amount": float(tier.allowance_amount or 0),
            }
            for tier in sorted(
                rule.meal_tiers.all(),
                key=lambda item: (item.min_hours or 0, item.allowance_amount or 0, item.pk),
            )
        ],
        "use_ot_limitation": bool(rule.use_ot_limitation),
        "ot_max_daily": float(rule.ot_max_daily or 0),
        "ot_max_weekly": float(rule.ot_max_weekly or 0),
        "ot_max_monthly": float(rule.ot_max_monthly or 0),
    }
    if method == OvertimeRule.CompensationMethod.FIXED_COMPENSATION:
        snapshot.update(
            {
                "compensation_method": method,
                "compensation_interval": rule.compensation_interval or 0,
                "fixed_amounts": {
                    line.day_type: float(line.amount or 0)
                    for line in sorted(rule.fixed_lines.all(), key=lambda item: (item.day_type, item.pk))
                },
            }
        )
    elif method == OvertimeRule.CompensationMethod.FLAT_RATE:
        snapshot.update(
            {
                "compensation_method": method,
                "flat_amounts": {
                    line.day_type: float(line.amount or 0)
                    for line in sorted(rule.flat_lines.all(), key=lambda item: (item.day_type, item.pk))
                },
            }
        )
    return snapshot


def policy_break_hours(gross_hours, policy):
    gross = max(_number(gross_hours), Decimal("0"))
    if not gross or not policy.get("use_overtime_break") or not policy.get("deduct_break_from_ot"):
        return Decimal("0")
    eligible = [
        (_number(tier.get("min_hours")), max(_number(tier.get("break_duration")), Decimal("0")))
        for tier in policy.get("break_tiers", [])
        if _number(tier.get("min_hours")) <= gross
    ]
    if not eligible:
        return Decimal("0")
    _threshold, duration = max(eligible, key=lambda item: (item[0], item[1]))
    return duration / Decimal("60")


def policy_rounded_hours(hours, policy):
    hours = max(_number(hours), Decimal("0"))
    if not hours or not policy.get("use_overtime_rounding"):
        return hours
    whole_hours = int(hours)
    minute_part = int(((hours - whole_hours) * 60).quantize(Decimal("1"), rounding=ROUND_HALF_UP))
    if minute_part >= 60:
        whole_hours += 1
        minute_part = 0
    tiers = sorted(
        policy.get("rounding_tiers", []),
        key=lambda tier: (
            tier.get("sequence") or 0,
            tier.get("minute_from") if tier.get("minute_from") is not None else -1,
            tier.get("minute_to") if tier.get("minute_to") is not None else -1,
        ),
    )
    for tier in tiers:
        if (tier.get("minute_from") or 0) <= minute_part <= (tier.get("minute_to") or 0):
            return Decimal(whole_hours) + _number(tier.get("rounded_to"))
    return hours


def payable_policy_hours(gross_hours, manual_break_hours, policy, *, apply_minimum=True, apply_rounding=True):
    """Apply HMX ordering: minimum, largest break, then rounding."""
    gross = max(_number(gross_hours), Decimal("0"))
    if not gross:
        return Decimal("0")
    if apply_minimum and gross * 60 < _number(policy.get("minimum_time")):
        return Decimal("0")
    manual_break = max(_number(manual_break_hours), Decimal("0"))
    hours = max(gross - max(manual_break, policy_break_hours(gross, policy)), Decimal("0"))
    return policy_rounded_hours(hours, policy) if apply_rounding else hours


def meal_allowance_for_hours(policy_hours, policy):
    hours = max(_number(policy_hours), Decimal("0"))
    if not policy.get("use_overtime_meal"):
        return Decimal("0")
    eligible = [
        (_number(tier.get("min_hours")), max(_number(tier.get("allowance_amount")), Decimal("0")))
        for tier in policy.get("meal_tiers", [])
        if _number(tier.get("min_hours")) <= hours
    ]
    return max(eligible, key=lambda item: item[0])[1] if eligible else Decimal("0")


def coefficient_total_for_hours(hours, day_type, policy):
    hours = max(_number(hours), Decimal("0"))
    coefficient = Decimal("0")
    tiers = sorted(
        (tier for tier in policy.get("rate_tiers", []) if tier.get("day_type") == day_type),
        key=lambda tier: (tier.get("sequence") or 0, _number(tier.get("hour_to"))),
    )
    previous_end = Decimal("0")
    for index, tier in enumerate(tiers):
        end = _number(tier.get("hour_to"))
        if end <= previous_end:
            continue
        if hours <= previous_end:
            break
        slice_end = hours if index == len(tiers) - 1 else min(hours, end)
        if slice_end > previous_end:
            coefficient += (slice_end - previous_end) * _number(tier.get("multiplier"))
        previous_end = end
    return coefficient


def compensation_amount(hours, day_type, policy, *, hourly_rate=0):
    """Calculate one line's configured compensation after duration policy."""
    payable = max(_number(hours), Decimal("0"))
    method = policy.get("compensation_method", OvertimeRule.CompensationMethod.RATE_BASED)
    if method == OvertimeRule.CompensationMethod.FIXED_COMPENSATION:
        interval = _number(policy.get("compensation_interval"))
        if interval <= 0:
            raise ValidationError("Compensation Interval must be greater than 0 for Fixed Compensation.")
        amount = _number((policy.get("fixed_amounts") or {}).get(day_type))
        return payable * Decimal("60") / interval * amount
    if method == OvertimeRule.CompensationMethod.FLAT_RATE:
        return max(_number((policy.get("flat_amounts") or {}).get(day_type)), Decimal("0"))
    return coefficient_total_for_hours(payable, day_type, policy) * _number(hourly_rate)


def validate_rule_configuration(values, rows):
    """Validate a complete candidate rule before any parent or detail write."""
    errors = []
    rounding = rows.get("rounding_tiers", [])
    breaks = rows.get("break_tiers", [])
    meals = rows.get("meal_tiers", [])
    if values.get("use_overtime_rounding") and not rounding:
        errors.append("Overtime Rounding requires at least one usable rounding tier.")
    if values.get("use_overtime_break") and not any((row.get("break_duration") or 0) > 0 for row in breaks):
        errors.append("Overtime Break requires at least one tier with a positive duration.")
    if values.get("use_overtime_meal") and not any((row.get("allowance_amount") or 0) > 0 for row in meals):
        errors.append("Overtime Meal requires at least one tier with a positive allowance.")

    break_values = {}
    for row in breaks:
        break_values.setdefault(row.get("min_hours") or Decimal("0"), set()).add(row.get("break_duration") or 0)
    if any(len(values) > 1 for values in break_values.values()):
        errors.append("Break tiers with the same threshold must use the same duration.")

    meal_values = {}
    for row in meals:
        meal_values.setdefault(row.get("min_hours") or Decimal("0"), set()).add(
            row.get("allowance_amount") or Decimal("0")
        )
    if any(len(values) > 1 for values in meal_values.values()):
        errors.append("Meal tiers with the same threshold must use the same allowance.")
    previous = None
    for threshold in sorted(meal_values):
        amount = next(iter(meal_values[threshold]))
        if previous is not None and amount < previous:
            errors.append("Meal Allowance must not decrease at higher OT hour thresholds.")
            break
        previous = amount

    for key, label in (("fixed_lines", "Fixed Compensation"), ("flat_lines", "Flat Rate")):
        day_types = [row.get("day_type") for row in rows.get(key, []) if row.get("day_type")]
        if len(day_types) != len(set(day_types)):
            errors.append(f"{label}: each Day Type can only be configured once.")
    if errors:
        raise ValidationError(errors)


def copy_policy_snapshot(policy):
    """Return a defensive copy for workflow persistence."""
    return deepcopy(policy or {})
