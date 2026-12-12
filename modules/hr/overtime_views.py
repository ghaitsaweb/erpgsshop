"""HMX-parity list and form workspace for Manage Overtimes."""

from django.contrib import messages
from django.core.exceptions import ValidationError
from django.db import transaction
from decimal import Decimal

from django.db.models import Count, DecimalField, Q, Sum, Value
from django.db.models.functions import Coalesce
from django.shortcuts import get_object_or_404, redirect, render
from django.utils import timezone

from core.developer import developer_metadata
from core.record_navigation import build_record_navigation

from .models import HRWorkflowAudit, OvertimeRequest
from .overtime import sync_draft_lines, transition_overtime
from .overtime_forms import OvertimeLineFormSet, OvertimeRequestForm, configure_overtime_forms


WORKFLOW_ACTIONS = {
    "confirm": {"label": "Confirm", "statuses": {OvertimeRequest.Status.DRAFT}, "primary": True},
    "approve": {"label": "Approve", "statuses": {OvertimeRequest.Status.WAITING_APPROVAL}, "primary": True},
    "reject": {"label": "Reject", "statuses": {OvertimeRequest.Status.WAITING_APPROVAL}},
    "cancel": {"label": "Cancel", "statuses": {OvertimeRequest.Status.WAITING_APPROVAL}},
    "recompute": {"label": "Recompute Overtime", "statuses": {OvertimeRequest.Status.APPROVED, OvertimeRequest.Status.ACTUAL_RECORDED}, "primary": True},
    "done": {"label": "Done", "statuses": {OvertimeRequest.Status.ACTUAL_RECORDED}, "primary": True},
}


def filter_overtime_list(request, queryset):
    overtime_type = request.GET.get("overtime_type", "").strip()
    if overtime_type in OvertimeRequest.OvertimeType.values:
        queryset = queryset.filter(overtime_type=overtime_type)
    group = request.GET.get("group", "").strip()
    if group == "employee":
        return queryset.order_by("employee__name", "-date_from", "-pk")
    if group == "department":
        return queryset.order_by("employee__department", "-date_from", "-pk")
    if group == "type":
        return queryset.order_by("overtime_type", "-date_from", "-pk")
    if group == "status":
        return queryset.order_by("status", "-date_from", "-pk")
    return queryset


def overtime_list_metrics(queryset):
    current_year = timezone.localdate().year
    totals = queryset.aggregate(
        approval=Count("pk", filter=Q(status=OvertimeRequest.Status.WAITING_APPROVAL)),
        close=Count("pk", filter=Q(status=OvertimeRequest.Status.ACTUAL_RECORDED)),
        planned=Coalesce(
            Sum(
                "planned_hours",
                filter=Q(status__in={
                    OvertimeRequest.Status.DRAFT,
                    OvertimeRequest.Status.WAITING_APPROVAL,
                    OvertimeRequest.Status.APPROVED,
                    OvertimeRequest.Status.ACTUAL_RECORDED,
                }),
            ),
            Value(Decimal("0"), output_field=DecimalField(max_digits=18, decimal_places=2)),
        ),
        completed=Count(
            "pk",
            filter=Q(
                status__in={OvertimeRequest.Status.ACTUAL_RECORDED, OvertimeRequest.Status.DONE},
                date_from__year=current_year,
            ),
        ),
    )
    return [
        {"label": "Approval Queue", "value": totals["approval"], "query": "status=waiting_approval", "tone": "orange"},
        {"label": "Ready to Close", "value": totals["close"], "query": "status=actual_recorded", "tone": "blue"},
        {"label": "Team Planned Hours", "value": totals["planned"], "tone": "purple"},
        {"label": "Completed YTD", "value": totals["completed"], "tone": "green"},
    ]


def _context(request, config, form, formset, mode, *, instance=None, scoped_queryset=None, can_change=True, can_workflow=None):
    actions = []
    if instance is not None:
        for key, definition in WORKFLOW_ACTIONS.items():
            if key == "recompute" and instance.status == OvertimeRequest.Status.ACTUAL_RECORDED and not instance.actual_recompute_needed:
                continue
            if can_change and instance.status in definition["statuses"] and can_workflow and can_workflow(key, instance):
                actions.append({"key": key, **definition})
    audits = []
    if instance is not None:
        audits = list(
            HRWorkflowAudit.objects.filter(entity="overtime", record_id=instance.pk)
            .select_related("actor")
            .order_by("-occurred_at", "-pk")[:100]
        )
    return {
        "config": config,
        "entity": "overtime",
        "mode": mode,
        "object": instance,
        "form": form,
        "line_formset": formset,
        "workflow_actions": actions,
        "workflow_audits": audits,
        "can_change": can_change,
        "developer_meta": developer_metadata(OvertimeRequest, entity="overtime", instance=instance),
        "record_navigation": (
            build_record_navigation(scoped_queryset, instance, "overtime", request.GET.urlencode())
            if instance is not None and scoped_queryset is not None
            else None
        ),
    }


def overtime_create(request, config, *, scope_form):
    overtime = OvertimeRequest(request_by=request.user, date_from=timezone.localdate(), date_to=timezone.localdate())
    form = OvertimeRequestForm(request.POST or None, instance=overtime)
    scope_form(form)
    if request.method == "POST" and form.is_valid():
        try:
            with transaction.atomic():
                overtime = form.save()
                sync_draft_lines(overtime)
        except ValidationError as error:
            form.add_error(None, error)
            form.instance.pk = None
        else:
            messages.success(request, "Overtime created. Review its periods, then Confirm.")
            return redirect("entity_edit", entity="overtime", pk=overtime.pk)
    empty_formset = OvertimeLineFormSet(instance=OvertimeRequest())
    return render(
        request,
        "hr/overtime_form.html",
        _context(request, config, form, empty_formset, "Create"),
    )


def overtime_workspace(
    request,
    config,
    scoped_queryset,
    pk,
    *,
    can_change,
    can_workflow,
    scope_form,
):
    if request.method == "POST":
        with transaction.atomic():
            overtime = get_object_or_404(
                scoped_queryset.select_for_update(of=("self",)).prefetch_related("employees"), pk=pk
            )
            command = request.POST.get("command", "save").strip() or "save"
            form = OvertimeRequestForm(request.POST, instance=overtime)
            scope_form(form)
            formset = OvertimeLineFormSet(request.POST, instance=overtime)
            configure_overtime_forms(form, formset, overtime, can_change=can_change)
            allowed = command == "save" or (
                command in WORKFLOW_ACTIONS and can_workflow(command, overtime)
            )
            valid = form.is_valid() and formset.is_valid()
            if not allowed:
                form.add_error(None, "You do not have permission for this Overtime action.")
            elif valid:
                try:
                    overtime = form.save()
                    formset.instance = overtime
                    formset.save()
                    if overtime.status == OvertimeRequest.Status.DRAFT:
                        sync_draft_lines(overtime)
                    if command != "save":
                        overtime = transition_overtime(
                            overtime.pk,
                            command,
                            request.user,
                            reason=request.POST.get("rejection_reason", ""),
                        )
                except ValidationError as error:
                    form.add_error(None, error)
                else:
                    messages.success(
                        request,
                        "Overtime updated successfully." if command == "save" else f"Overtime {command} completed successfully.",
                    )
                    return redirect("entity_edit", entity="overtime", pk=overtime.pk)
    else:
        overtime = get_object_or_404(
            scoped_queryset.prefetch_related("employees", "lines__employee"), pk=pk
        )
        form = OvertimeRequestForm(instance=overtime)
        scope_form(form)
        formset = OvertimeLineFormSet(instance=overtime)
        configure_overtime_forms(form, formset, overtime, can_change=can_change)
    return render(
        request,
        "hr/overtime_form.html",
        _context(
            request,
            config,
            form,
            formset,
            "Edit" if can_change else "View",
            instance=overtime,
            scoped_queryset=scoped_queryset,
            can_change=can_change,
            can_workflow=can_workflow,
        ),
    )
