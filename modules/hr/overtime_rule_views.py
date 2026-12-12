"""Module-owned workspace handlers for HMX Overtime Rules parity."""

from django.contrib import messages
from django.core.exceptions import ValidationError
from django.db import transaction
from django.shortcuts import get_object_or_404, redirect, render

from core.developer import developer_metadata
from core.record_navigation import build_record_navigation

from .models import OvertimeRule
from .overtime_rule_forms import (
    OVERTIME_RULE_DETAIL_LIMIT,
    OvertimeRuleForm,
    build_overtime_rule_formsets,
)
from .overtime_rules import validate_rule_configuration


def _validate_complete_rule(form, formsets):
    if not form.is_valid():
        main_valid = False
    else:
        main_valid = True
    detail_valid = True
    # Evaluate every formset so the user gets all row errors in one response.
    for formset in formsets.values():
        if not formset.is_valid():
            detail_valid = False
    if not (main_valid and detail_valid):
        return False
    try:
        validate_rule_configuration(
            form.cleaned_data,
            {key: formset.candidate_rows() for key, formset in formsets.items()},
        )
    except ValidationError as error:
        for message in error.messages:
            form.add_error(None, message)
        return False
    return True


def _save_rule(form, formsets):
    with transaction.atomic():
        rule = form.save()
        for formset in formsets.values():
            formset.instance = rule
            formset.save()
    return rule


def filter_overtime_rule_list(request, queryset):
    state = request.GET.get("state", "active").strip()
    if state in {"", "active"}:
        queryset = queryset.filter(active=True)
    elif state == "archived":
        queryset = queryset.filter(active=False)
    if request.GET.get("limitation") == "1":
        queryset = queryset.filter(use_ot_limitation=True)
    if request.GET.get("localization") == "1":
        queryset = queryset.filter(use_localization_preset=True)
    return queryset


def _detail_limit_error(rule):
    """Fail closed instead of materializing an unbounded corrupted detail set."""
    relations = {
        "Rate tiers": rule.rate_tiers,
        "Fixed compensation lines": rule.fixed_lines,
        "Flat rate lines": rule.flat_lines,
        "Rounding tiers": rule.rounding_tiers,
        "Break tiers": rule.break_tiers,
        "Meal tiers": rule.meal_tiers,
    }
    for label, manager in relations.items():
        if manager.count() > OVERTIME_RULE_DETAIL_LIMIT:
            return (
                f"{label} exceed the supported {OVERTIME_RULE_DETAIL_LIMIT}-row interactive limit. "
                "Repair the rule data before editing it."
            )
    return ""


def _context(*, request, config, form, formsets, mode, instance=None, navigation_queryset=None):
    return {
        "config": config,
        "entity": "overtime-rules",
        "mode": mode,
        "object": instance,
        "form": form,
        "rate_formset": formsets["rate_tiers"],
        "fixed_formset": formsets["fixed_lines"],
        "flat_formset": formsets["flat_lines"],
        "rounding_formset": formsets["rounding_tiers"],
        "break_formset": formsets["break_tiers"],
        "meal_formset": formsets["meal_tiers"],
        "detail_limit": OVERTIME_RULE_DETAIL_LIMIT,
        "developer_meta": developer_metadata(
            OvertimeRule,
            entity="overtime-rules",
            instance=instance,
        ),
        "record_navigation": (
            build_record_navigation(
                navigation_queryset,
                instance,
                "overtime-rules",
                request.GET.urlencode(),
            )
            if instance is not None and navigation_queryset is not None
            else None
        ),
    }


def overtime_rule_create(request, config, *, scope_form):
    rule = OvertimeRule()
    form = OvertimeRuleForm(request.POST or None, instance=rule)
    scope_form(form)
    formsets = build_overtime_rule_formsets(request.POST or None, instance=rule)
    if request.method == "POST" and _validate_complete_rule(form, formsets):
        _save_rule(form, formsets)
        messages.success(request, "Overtime Rule created successfully.")
        return redirect("entity_list", entity="overtime-rules")
    return render(
        request,
        "hr/overtime_rule_form.html",
        _context(request=request, config=config, form=form, formsets=formsets, mode="Create"),
    )


def overtime_rule_workspace(
    request,
    config,
    scoped_queryset,
    pk,
    *,
    can_change,
    scope_form,
    **_kwargs,
):
    if request.method == "POST" and can_change:
        with transaction.atomic():
            rule = get_object_or_404(scoped_queryset.select_for_update(of=("self",)), pk=pk)
            command = request.POST.get("command", "").strip()
            if command in {"archive", "restore"}:
                rule.active = command == "restore"
                rule.save(update_fields=["active", "updated_at"])
                messages.success(
                    request,
                    "Overtime Rule restored successfully."
                    if rule.active
                    else "Overtime Rule archived successfully.",
                )
                destination = "active" if rule.active else "archived"
                return redirect(f"/app/overtime-rules/?state={destination}")
            limit_error = _detail_limit_error(rule)
            if limit_error:
                messages.error(request, limit_error)
                return redirect("entity_list", entity="overtime-rules")
            form = OvertimeRuleForm(request.POST, instance=rule)
            scope_form(form)
            formsets = build_overtime_rule_formsets(request.POST, instance=rule)
            if _validate_complete_rule(form, formsets):
                _save_rule(form, formsets)
                messages.success(request, "Overtime Rule updated successfully.")
                return redirect("entity_list", entity="overtime-rules")
    else:
        rule = get_object_or_404(scoped_queryset, pk=pk)
        limit_error = _detail_limit_error(rule)
        if limit_error:
            messages.error(request, limit_error)
            return redirect("entity_list", entity="overtime-rules")
        form = OvertimeRuleForm(instance=rule)
        scope_form(form)
        formsets = build_overtime_rule_formsets(instance=rule, include_blank=can_change)
    if not can_change:
        for field in form.fields.values():
            field.disabled = True
        for formset in formsets.values():
            for detail_form in formset.forms:
                for field in detail_form.fields.values():
                    field.disabled = True
    return render(
        request,
        "hr/overtime_rule_form.html",
        _context(
            request=request,
            config=config,
            form=form,
            formsets=formsets,
            mode="Edit" if can_change else "View",
            instance=rule,
            navigation_queryset=scoped_queryset,
        ),
    )
