"""Purpose-built, company-scoped workspace for employee disciplinary cases."""

from urllib.parse import urlencode

from django.contrib import messages
from django.core.exceptions import ValidationError
from django.db import transaction
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.utils import timezone

from core.record_navigation import build_record_navigation

from .disciplinary import (
    cancel_disciplinary_case,
    confirm_disciplinary_case,
    render_disciplinary_letter,
)
from .forms import DISCIPLINARY_LETTER_VARIABLES, EmployeeDisciplinaryForm
from .models import EmployeeDisciplinary, HRWorkflowAudit


DISCIPLINARY_TABS = (
    ("case", "Case overview"),
    ("history", "Employee history"),
    ("letter", "Letter preview"),
    ("audit", "Audit trail"),
)
TAB_NAMES = {key for key, _label in DISCIPLINARY_TABS}
WORKSPACE_LIST_LIMIT = 100


def _workspace_url(case, tab="case"):
    base = reverse("entity_edit", kwargs={"entity": "employee-disciplinary", "pk": case.pk})
    return f"{base}?{urlencode({'tab': tab})}"


def _audit_creation(case, actor):
    HRWorkflowAudit.objects.create(
        company_id=case.company_id,
        entity="employee-disciplinary",
        record_id=case.pk,
        action="create",
        previous_status="",
        new_status=case.status,
        actor=actor,
        details={"source": "disciplinary_workspace"},
    )


def disciplinary_create(request, config, *, scope_form):
    form = EmployeeDisciplinaryForm(request.POST or None)
    scope_form(form)
    if form.is_valid():
        with transaction.atomic():
            case = form.save(commit=False)
            case.status = EmployeeDisciplinary.Status.DRAFT
            case.reference = None
            case.full_clean()
            case.save()
            _audit_creation(case, request.user)
        messages.success(
            request,
            "Draft disciplinary case created. Review the employee history, then confirm it.",
        )
        return redirect(_workspace_url(case))
    return render(
        request,
        "hr/disciplinary_workspace.html",
        {
            "config": config,
            "case_form": form,
            "tabs": DISCIPLINARY_TABS,
            "active_tab": "case",
            "is_new": True,
        },
    )


def _case_progress(case, today):
    if not case.expiry_date:
        return {"percentage": 0, "days_remaining": None, "label": "Calculated on confirmation"}
    total_days = max((case.expiry_date - case.incident_date).days, 1)
    elapsed_days = max((today - case.incident_date).days, 0)
    percentage = min(100, round(elapsed_days * 100 / total_days))
    days_remaining = (case.expiry_date - today).days
    if case.status == EmployeeDisciplinary.Status.CANCELLED:
        label = "Cancelled"
    elif case.status == EmployeeDisciplinary.Status.SUPERSEDED:
        label = "Superseded by a higher stage"
    elif days_remaining < 0 or case.status == EmployeeDisciplinary.Status.EXPIRED:
        label = "Expired"
    elif days_remaining == 0:
        label = "Expires today"
    else:
        label = f"{days_remaining} days remaining"
    return {"percentage": percentage, "days_remaining": days_remaining, "label": label}


def disciplinary_workspace(
    request,
    config,
    scoped_queryset,
    pk,
    *,
    can_change,
    can_workflow,
    scope_form,
):
    case = get_object_or_404(
        scoped_queryset.select_related(
            "company",
            "employee__company",
            "employee__branch",
            "employee__department_record",
            "employee__job_position",
            "employee__supervisor",
            "stage",
            "cancelled_by",
            "superseded_by__stage",
        ),
        pk=pk,
    )
    tab = request.GET.get("tab", "case")
    if tab not in TAB_NAMES:
        tab = "case"
    form = EmployeeDisciplinaryForm(instance=case)
    scope_form(form)

    if request.method == "POST":
        action = request.POST.get("workspace_action", "")
        try:
            if action == "save_case":
                if not can_change or case.status != EmployeeDisciplinary.Status.DRAFT:
                    raise ValidationError("Only a Draft disciplinary case can be edited.")
                with transaction.atomic():
                    locked = get_object_or_404(scoped_queryset.select_for_update(), pk=case.pk)
                    form = EmployeeDisciplinaryForm(request.POST, instance=locked)
                    scope_form(form)
                    if form.is_valid():
                        updated = form.save(commit=False)
                        updated.full_clean()
                        updated.save()
                        HRWorkflowAudit.objects.create(
                            company_id=updated.company_id,
                            entity="employee-disciplinary",
                            record_id=updated.pk,
                            action="edit",
                            previous_status=updated.status,
                            new_status=updated.status,
                            actor=request.user,
                            details={"source": "disciplinary_workspace"},
                        )
                        messages.success(request, "Draft disciplinary case updated.")
                        return redirect(_workspace_url(updated))
                tab = "case"
            elif action == "confirm_case":
                if not can_workflow("confirm", case):
                    raise ValidationError("Your role cannot confirm this disciplinary case.")
                case = confirm_disciplinary_case(case, request.user)
                messages.success(
                    request,
                    "Disciplinary case confirmed. Its validity and employee history are now frozen.",
                )
                return redirect(_workspace_url(case))
            elif action == "cancel_case":
                if not can_workflow("cancel", case):
                    raise ValidationError("Your role cannot cancel this disciplinary case.")
                case = cancel_disciplinary_case(
                    case,
                    request.user,
                    request.POST.get("cancel_reason", ""),
                )
                messages.success(
                    request,
                    "Disciplinary case cancelled and the previous valid stage restored.",
                )
                return redirect(_workspace_url(case))
            else:
                raise ValidationError("Unsupported Disciplinary workspace action.")
        except ValidationError as exc:
            messages.error(request, "; ".join(exc.messages))

    employee_cases = list(
        EmployeeDisciplinary.objects.filter(
            company_id=case.company_id,
            employee_id=case.employee_id,
        )
        .exclude(pk=case.pk)
        .select_related("stage", "superseded_by")
        .order_by("-created_at", "-pk")[:WORKSPACE_LIST_LIMIT]
    )
    transition_history = list(
        case.history_entries.select_related("stage", "actor")
        .order_by("-created_at", "-pk")[:WORKSPACE_LIST_LIMIT]
    )
    audits = list(
        HRWorkflowAudit.objects.filter(
            company_id=case.company_id,
            entity="employee-disciplinary",
            record_id=case.pk,
        )
        .select_related("actor")
        .order_by("-occurred_at", "-pk")[:WORKSPACE_LIST_LIMIT]
    )
    subject, letter_body = render_disciplinary_letter(case)
    status_steps = [
        {
            "key": EmployeeDisciplinary.Status.DRAFT,
            "label": "Draft",
            "state": "current" if case.status == EmployeeDisciplinary.Status.DRAFT else "done",
        },
        {
            "key": EmployeeDisciplinary.Status.CONFIRMED,
            "label": "On Going",
            "state": (
                "current"
                if case.status == EmployeeDisciplinary.Status.CONFIRMED
                else "done"
                if case.status in {
                    EmployeeDisciplinary.Status.EXPIRED,
                    EmployeeDisciplinary.Status.CANCELLED,
                    EmployeeDisciplinary.Status.SUPERSEDED,
                }
                else "upcoming"
            ),
        },
        {
            "key": case.status if case.status not in {
                EmployeeDisciplinary.Status.DRAFT,
                EmployeeDisciplinary.Status.CONFIRMED,
            } else "final",
            "label": (
                case.get_status_display()
                if case.status not in {
                    EmployeeDisciplinary.Status.DRAFT,
                    EmployeeDisciplinary.Status.CONFIRMED,
                }
                else "Final state"
            ),
            "state": (
                "current"
                if case.status not in {
                    EmployeeDisciplinary.Status.DRAFT,
                    EmployeeDisciplinary.Status.CONFIRMED,
                }
                else "upcoming"
            ),
        },
    ]
    return render(
        request,
        "hr/disciplinary_workspace.html",
        {
            "config": config,
            "case": case,
            "case_form": form,
            "tabs": DISCIPLINARY_TABS,
            "active_tab": tab,
            "is_new": False,
            "can_edit_case": can_change and case.status == EmployeeDisciplinary.Status.DRAFT,
            "can_confirm": (
                case.status == EmployeeDisciplinary.Status.DRAFT
                and can_workflow("confirm", case)
            ),
            "can_cancel": (
                case.status == EmployeeDisciplinary.Status.CONFIRMED
                and can_workflow("cancel", case)
            ),
            "employee_cases": employee_cases,
            "transition_history": transition_history,
            "audits": audits,
            "subject": subject,
            "letter_body": letter_body,
            "letter_variables": sorted(DISCIPLINARY_LETTER_VARIABLES),
            "status_steps": status_steps,
            "progress": _case_progress(case, timezone.localdate()),
            "record_navigation": build_record_navigation(
                scoped_queryset,
                case,
                "employee-disciplinary",
                request.GET.urlencode(),
            ),
        },
    )
