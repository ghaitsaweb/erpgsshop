"""Writable Job Position performance configuration owned by GS HR Talent."""

import hashlib
from urllib.parse import urlencode

from django.contrib import messages
from django.core.exceptions import ValidationError
from django.db import transaction
from django.shortcuts import redirect
from django.urls import reverse
from django.utils import timezone

from modules.hr.access import can_hr_entity_action, scope_hr_queryset
from modules.hr.models import JobPosition

from .models import (
    CompetencyTemplate,
    TalentCompetencyJobTemplateAssignment,
    TalentKPIJobTemplateAssignment,
    TalentKPITemplate,
)


def _timestamp(value):
    return value.isoformat() if value and hasattr(value, "isoformat") else str(value or "")


def workspace_version_token(job, kpi_assignment=None, competency_assignment=None):
    parts = [str(job.pk), _timestamp(job.updated_at)]
    for assignment in (kpi_assignment, competency_assignment):
        parts.extend([
            str(assignment.pk if assignment else ""),
            str(assignment.template_id if assignment else ""),
            _timestamp(assignment.updated_at if assignment else ""),
            str(bool(assignment and assignment.active)),
        ])
    return hashlib.sha256("|".join(parts).encode()).hexdigest()


def _optional_id(raw, field_name):
    value = str(raw or "").strip()
    if not value:
        return None
    if not value.isdecimal() or int(value) <= 0:
        raise ValidationError(f"{field_name} must be a valid template selection.")
    return int(value)


def _save_assignment(model, existing, *, company, job, template):
    if existing is None:
        if template is None:
            return None
        assignment = model(company=company, job_position=job, template=template, active=True)
        assignment.full_clean()
        assignment.save()
        return assignment
    if template is None:
        if existing.active:
            existing.active = False
            existing.updated_at = timezone.now()
            existing.save(update_fields=["active", "updated_at"])
        return existing
    if existing.template_id != template.pk or not existing.active:
        existing.template = template
        existing.active = True
        existing.updated_at = timezone.now()
        existing.full_clean()
        existing.save(update_fields=["template", "active", "updated_at"])
    return existing


@transaction.atomic
def _apply_job_position_workspace(request):
    if not can_hr_entity_action(request.user, "job-positions", "change"):
        raise PermissionError("You are not allowed to change Job Position performance configuration.")
    job_id = _optional_id(request.POST.get("job_position_id"), "Job Position")
    if job_id is None:
        raise ValidationError("Job Position is required.")
    jobs = scope_hr_queryset(request.user, "job-positions", JobPosition.objects.all())
    job = jobs.select_for_update().filter(pk=job_id).first()
    if job is None:
        raise PermissionError("Job Position was not found or is no longer accessible.")
    kpi_assignment = TalentKPIJobTemplateAssignment.objects.select_for_update().filter(
        company=job.company, job_position=job
    ).first()
    competency_assignment = TalentCompetencyJobTemplateAssignment.objects.select_for_update().filter(
        company=job.company, job_position=job
    ).first()
    expected_token = workspace_version_token(job, kpi_assignment, competency_assignment)
    submitted_token = str(request.POST.get("version_token", "")).strip()
    if not submitted_token or submitted_token != expected_token:
        raise ValidationError("This Job Position configuration changed after you opened it. Reload and try again.")

    kpi_id = _optional_id(request.POST.get("kpi_template_id"), "KPI Template")
    competency_id = _optional_id(request.POST.get("competency_template_id"), "Competency Template")
    kpi_template = None
    if kpi_id is not None:
        kpi_template = TalentKPITemplate.objects.filter(company=job.company, pk=kpi_id, active=True).first()
        if kpi_template is None:
            raise ValidationError("The selected KPI Template is not active or is outside the Job Position company.")
    competency_template = None
    if competency_id is not None:
        competency_template = CompetencyTemplate.objects.filter(
            company=job.company,
            pk=competency_id,
            active=True,
            state=CompetencyTemplate.State.ACTIVE,
        ).first()
        if competency_template is None:
            raise ValidationError("The selected Competency Template is not active or is outside the Job Position company.")
    _save_assignment(
        TalentKPIJobTemplateAssignment,
        kpi_assignment,
        company=job.company,
        job=job,
        template=kpi_template,
    )
    _save_assignment(
        TalentCompetencyJobTemplateAssignment,
        competency_assignment,
        company=job.company,
        job=job,
        template=competency_template,
    )


def save_job_position_workspace(request):
    """Handle the generic HR feature POST and return to the selected workspace."""
    try:
        _apply_job_position_workspace(request)
    except PermissionError as exc:
        messages.error(request, str(exc))
    except ValidationError as exc:
        messages.error(request, "; ".join(exc.messages))
    else:
        messages.success(request, "Job Position performance configuration saved.")
    query = {
        "job_position": request.POST.get("job_position_id", ""),
        "readiness": request.POST.get("readiness", "all"),
    }
    if request.POST.get("q"):
        query["q"] = request.POST["q"]
    return redirect(f"{reverse('hr_feature', kwargs={'feature': 'talent-job-position-workspace'})}?{urlencode(query)}")
