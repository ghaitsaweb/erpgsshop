"""Read-only progress endpoint for asynchronous Payroll Run processing."""

from django.contrib.auth.decorators import login_required
from django.http import JsonResponse
from django.shortcuts import get_object_or_404
from django.views.decorators.http import require_GET

from modules.organization.context import access_scope

from .access import FULL_HR_GROUPS, PAYROLL_ADMIN
from .models import PayrollRun


PROCESSING_STATES = {PayrollRun.Status.PREVIEWING, PayrollRun.Status.GENERATING}


def _visible_runs(user):
    queryset = PayrollRun.objects.all()
    if user.is_superuser:
        return queryset
    if not user.groups.filter(name__in=FULL_HR_GROUPS | {PAYROLL_ADMIN}).exists():
        return queryset.none()
    return queryset.filter(company_id__in=access_scope(user)[0])


@login_required
@require_GET
def payroll_run_status(request, pk):
    run = get_object_or_404(
        _visible_runs(request.user).only(
            "status",
            "employee_count",
            "preview_count",
            "generated_count",
            "processing_error",
        ),
        pk=pk,
    )
    processing = run.status in PROCESSING_STATES
    if run.status == PayrollRun.Status.PREVIEWING:
        current = run.preview_count
        stage = "preview"
    elif run.status == PayrollRun.Status.GENERATING:
        current = run.generated_count
        stage = "generate"
    else:
        current = run.generated_count or run.preview_count
        stage = ""
    if run.processing_error:
        message = run.processing_error
    elif processing:
        message = f"{run.get_status_display()}: {current} of {run.employee_count} employee(s)."
    else:
        message = run.get_status_display()
    return JsonResponse({
        "ok": not bool(run.processing_error),
        "state": run.status,
        "processing": processing,
        "message": message,
        "progress": {
            "stage": stage,
            "current": current,
            "total": run.employee_count,
        },
    })
