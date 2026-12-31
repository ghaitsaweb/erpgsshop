"""Configurable recruitment pipeline and assessment services.

The public candidate/application models predate the HMX pipeline module and
still expose a small legacy status field.  This module owns the richer
pipeline behavior so the generic document registry only renders and dispatches
actions; it never decides recruitment business rules.
"""

from datetime import timedelta

from django.core.exceptions import ValidationError
from django.db import transaction
from django.utils import timezone

from .models import (
    Candidate,
    HRWorkflowAudit,
    RecruitmentApplication,
    RecruitmentApplicationAssessment,
    RecruitmentPipeline,
    RecruitmentStage,
    RecruitmentStageAssessment,
    RecruitmentStageHistory,
)


DEFAULT_STAGES = (
    (10, "APPLIED", "Applied", RecruitmentStage.Category.INITIAL),
    (20, "SCREENING", "Screening", RecruitmentStage.Category.SCREENING),
    (30, "ASSESSMENT", "Assessment", RecruitmentStage.Category.ASSESSMENT),
    (40, "INTERVIEW", "Interview", RecruitmentStage.Category.INTERVIEW),
    (50, "OFFERING", "Offering", RecruitmentStage.Category.OFFERING),
    (90, "HIRED", "Hired", RecruitmentStage.Category.HIRED),
    (100, "REJECTED", "Rejected", RecruitmentStage.Category.REJECTED),
    (110, "WITHDRAWN", "Withdrawn", RecruitmentStage.Category.WITHDRAWN),
)

LEGACY_STATUS_BY_CATEGORY = {
    RecruitmentStage.Category.INITIAL: RecruitmentApplication.Status.APPLIED,
    RecruitmentStage.Category.SCREENING: RecruitmentApplication.Status.SCREENING,
    RecruitmentStage.Category.ASSESSMENT: RecruitmentApplication.Status.SCREENING,
    RecruitmentStage.Category.INTERVIEW: RecruitmentApplication.Status.INTERVIEW,
    RecruitmentStage.Category.OFFERING: RecruitmentApplication.Status.OFFER,
    RecruitmentStage.Category.HIRED: RecruitmentApplication.Status.HIRED,
    RecruitmentStage.Category.REJECTED: RecruitmentApplication.Status.REJECTED,
    RecruitmentStage.Category.WITHDRAWN: RecruitmentApplication.Status.WITHDRAWN,
}

ACTION_CATEGORY = {
    "screen": RecruitmentStage.Category.SCREENING,
    "schedule-interview": RecruitmentStage.Category.INTERVIEW,
    "make-offer": RecruitmentStage.Category.OFFERING,
    "hire": RecruitmentStage.Category.HIRED,
    "reject": RecruitmentStage.Category.REJECTED,
    "withdraw": RecruitmentStage.Category.WITHDRAWN,
}


def get_or_create_default_pipeline(company):
    """Return the active company pipeline, creating the HMX-compatible default."""
    pipeline = RecruitmentPipeline.objects.filter(company=company, active=True).order_by("pk").first()
    if pipeline:
        return pipeline
    existing_default = RecruitmentPipeline.objects.filter(company=company, code="DEFAULT").order_by("pk").first()
    if existing_default:
        existing_default.active = True
        existing_default.save(update_fields=["active", "updated_at"])
        return existing_default
    pipeline = RecruitmentPipeline(company=company, code="DEFAULT", name="Default Recruitment Pipeline")
    pipeline.full_clean()
    pipeline.save()
    for sequence, code, name, category in DEFAULT_STAGES:
        stage = RecruitmentStage(
            pipeline=pipeline,
            code=code,
            name=name,
            sequence=sequence,
            category=category,
            is_initial=category == RecruitmentStage.Category.INITIAL,
        )
        stage.full_clean()
        stage.save()
    return pipeline


def _initial_stage(pipeline):
    return pipeline.stages.filter(active=True, is_initial=True).order_by("sequence", "pk").first() or pipeline.stages.filter(
        active=True
    ).order_by("sequence", "pk").first()


def _stage_sla_deadline(stage, entered_at):
    if stage.sla_days is None:
        return None
    return entered_at + timedelta(days=stage.sla_days)


def _assessment_configs(stage):
    configs = list(stage.assessment_configs.filter(active=True).order_by("sequence", "pk"))
    if configs or not stage.assessment_required:
        return configs
    return [
        RecruitmentStageAssessment(
            stage=stage,
            code=f"{stage.code}-DEFAULT",
            name=f"{stage.name} Assessment",
            provider="internal",
            assessment_type=stage.assessment_type or RecruitmentStage.AssessmentType.OTHER,
            sequence=10,
            required=True,
        )
    ]


def assign_stage_assessments(application, stage, *, queued_at=None):
    """Create stage assessment assignments exactly once.

    A default assessment is materialized for a stage configured with
    ``assessment_required`` but without a provider-specific row.  That keeps
    the local workflow useful while allowing an external provider adapter to
    fill the URL and result later.
    """
    queued_at = queued_at or timezone.now()
    assignments = []
    for config in _assessment_configs(stage):
        if config.pk:
            key = config.code
            defaults = {
                "configuration": config,
                "company_id": application.company_id,
                "name": config.name,
                "provider": config.provider,
                "assessment_type": config.assessment_type,
                "passing_score": stage.passing_score,
                "queued_at": queued_at,
            }
        else:
            key = f"{stage.code}-DEFAULT"
            defaults = {
                "company_id": application.company_id,
                "name": config.name,
                "provider": config.provider,
                "assessment_type": config.assessment_type,
                "passing_score": stage.passing_score,
                "queued_at": queued_at,
            }
        assignment, _created = RecruitmentApplicationAssessment.objects.get_or_create(
            application=application,
            stage=stage,
            assessment_key=key,
            defaults=defaults,
        )
        assignments.append(assignment)
    return assignments


def initialize_recruitment_application(application, *, actor=None, source="system"):
    """Attach a newly-created application to its pipeline and initial stage."""
    with transaction.atomic():
        locked = (
            RecruitmentApplication.objects.select_for_update()
            .select_related("company", "pipeline", "current_stage", "candidate")
            .get(pk=application.pk)
        )
        pipeline = locked.pipeline or getattr(locked.job_position, "recruitment_pipeline", None) or get_or_create_default_pipeline(locked.company)
        stage = locked.current_stage or _initial_stage(pipeline)
        if stage is None:
            raise ValidationError("The recruitment pipeline has no active initial stage.")
        if stage.pipeline_id != pipeline.pk:
            raise ValidationError("The application stage does not belong to the selected pipeline.")
        entered_at = locked.stage_entered_at or timezone.now()
        locked.pipeline = pipeline
        locked.current_stage = stage
        locked.stage_entered_at = entered_at
        locked.stage_sla_deadline = _stage_sla_deadline(stage, entered_at)
        locked.status = LEGACY_STATUS_BY_CATEGORY.get(stage.category, RecruitmentApplication.Status.APPLIED)
        locked._application_status_transition = True
        locked.save(
            update_fields=["pipeline", "current_stage", "stage_entered_at", "stage_sla_deadline", "status", "updated_at"]
        )
        history, created = RecruitmentStageHistory.objects.get_or_create(
            application=locked,
            company_id=locked.company_id,
            to_stage=stage,
            movement_type="initial",
            defaults={
                "source": source,
                "actor": actor,
                "entered_at": entered_at,
                "sla_deadline": locked.stage_sla_deadline,
                "snapshot": {"status": locked.status, "pipeline": pipeline.code, "stage": stage.code},
            },
        )
        assign_stage_assessments(locked, stage, queued_at=entered_at)
        return locked, history, created


def _validate_assessment_gate(application, stage):
    if not application.current_stage_id or application.current_stage.category != RecruitmentStage.Category.ASSESSMENT:
        return
    assignments = list(application.assessments.filter(stage=application.current_stage).order_by("pk"))
    required = [item for item in assignments if item.configuration_id is None or item.configuration.required]
    incomplete = [item for item in required if item.status not in {
        RecruitmentApplicationAssessment.Status.SUBMITTED,
        RecruitmentApplicationAssessment.Status.PASSED,
        RecruitmentApplicationAssessment.Status.FAILED,
    }]
    if incomplete:
        raise ValidationError("Complete all required assessments before leaving the assessment stage.")
    failed = [
        item for item in required
        if item.passing_score is not None
        and (item.score is None or item.score < item.passing_score)
        and item.status != RecruitmentApplicationAssessment.Status.PASSED
    ]
    if failed and stage.category not in {RecruitmentStage.Category.REJECTED, RecruitmentStage.Category.WITHDRAWN}:
        raise ValidationError("The application did not pass the required assessment.")


def move_application_to_stage(application, target_stage, actor=None, *, reason="", source="manual"):
    """Move an application, snapshot the stage event, and queue assessments."""
    with transaction.atomic():
        locked = (
            RecruitmentApplication.objects.select_for_update()
            .select_related("company", "candidate", "pipeline", "current_stage")
            .get(pk=application.pk)
        )
        target = RecruitmentStage.objects.select_related("pipeline").get(pk=getattr(target_stage, "pk", target_stage))
        if target.pipeline_id != locked.pipeline_id or target.pipeline.company_id != locked.company_id:
            raise ValidationError("The destination stage must belong to the application's pipeline and company.")
        if not target.active:
            raise ValidationError("An inactive recruitment stage cannot receive applications.")
        if not locked.candidate.active:
            raise ValidationError("Applications for merged candidates cannot progress.")
        if locked.current_stage_id == target.pk:
            raise ValidationError("The application is already in this recruitment stage.")
        if locked.current_stage and locked.current_stage.is_terminal:
            raise ValidationError("A terminal application cannot move without an explicit reopen action.")
        if target.category not in {RecruitmentStage.Category.REJECTED, RecruitmentStage.Category.WITHDRAWN}:
            from .recruitment import _candidate_blacklist_is_effective

            if _candidate_blacklist_is_effective(locked.candidate_id, locked.company_id):
                raise ValidationError("Blacklisted candidates cannot progress through the recruitment pipeline.")
        _validate_assessment_gate(locked, target)
        previous_stage = locked.current_stage
        previous_status = locked.status
        entered_at = timezone.now()
        new_status = LEGACY_STATUS_BY_CATEGORY.get(target.category, RecruitmentApplication.Status.SCREENING)
        locked.current_stage = target
        locked.stage_entered_at = entered_at
        locked.stage_sla_deadline = _stage_sla_deadline(target, entered_at)
        locked.status = new_status
        if target.category in {RecruitmentStage.Category.HIRED, RecruitmentStage.Category.REJECTED, RecruitmentStage.Category.WITHDRAWN}:
            locked.outcome = {
                RecruitmentStage.Category.HIRED: "hired",
                RecruitmentStage.Category.REJECTED: "rejected",
                RecruitmentStage.Category.WITHDRAWN: "withdrawn",
            }[target.category]
            locked.closed_at = entered_at
            locked.disposition_reason = (reason or "").strip()
            locked.disposition_at = entered_at
            locked.disposition_by = actor
        else:
            locked.outcome = "active"
            locked.closed_at = None
        locked._application_status_transition = True
        locked.save(update_fields=[
            "current_stage", "stage_entered_at", "stage_sla_deadline", "status", "outcome", "closed_at",
            "disposition_reason", "disposition_at", "disposition_by", "updated_at",
        ])
        history = RecruitmentStageHistory.objects.create(
            application=locked,
            company_id=locked.company_id,
            from_stage=previous_stage,
            to_stage=target,
            movement_type="terminal" if target.is_terminal else ("next" if previous_stage else "initial"),
            source=source,
            actor=actor,
            reason=(reason or "").strip(),
            entered_at=entered_at,
            sla_deadline=locked.stage_sla_deadline,
            snapshot={
                "previous_status": previous_status,
                "new_status": new_status,
                "pipeline": target.pipeline.code,
                "stage": target.code,
            },
        )
        assign_stage_assessments(locked, target, queued_at=entered_at)
        _sync_candidate_status(locked.candidate, new_status)
        HRWorkflowAudit.objects.create(
            company=locked.company,
            entity="recruitment-applications",
            record_id=locked.pk,
            action="stage_transition",
            previous_status=previous_status,
            new_status=new_status,
            actor=actor,
            occurred_at=entered_at,
            details={"from_stage": previous_stage.code if previous_stage else None, "to_stage": target.code, "reason": reason or ""},
        )
        return locked, history


def _sync_candidate_status(candidate, application_status):
    status = {
        RecruitmentApplication.Status.APPLIED: Candidate.Status.APPLIED,
        RecruitmentApplication.Status.SCREENING: Candidate.Status.SCREENING,
        RecruitmentApplication.Status.INTERVIEW: Candidate.Status.INTERVIEW,
        RecruitmentApplication.Status.OFFER: Candidate.Status.OFFER,
        RecruitmentApplication.Status.HIRED: Candidate.Status.HIRED,
        RecruitmentApplication.Status.REJECTED: Candidate.Status.REJECTED,
    }.get(application_status)
    if status and candidate.status != status:
        candidate.status = status
        candidate._candidate_status_transition = True
        candidate.save(update_fields=["status", "updated_at"])


def resolve_action_stage(application, action):
    category = ACTION_CATEGORY.get(action)
    if not category or not application.pipeline_id:
        return None
    stages = application.pipeline.stages.filter(active=True, category=category).order_by("sequence", "pk")
    if application.current_stage_id:
        later = stages.filter(sequence__gt=application.current_stage.sequence).first()
        return later or stages.first()
    return stages.first()


def transition_recruitment_application_stage(application, action, actor, request=None):
    if action == "move-next":
        target = application.pipeline.stages.filter(active=True, sequence__gt=application.current_stage.sequence).order_by("sequence", "pk").first()
    else:
        target_id = request.POST.get("stage_id", "") if request is not None else ""
        target = application.pipeline.stages.filter(pk=target_id, active=True).first() if str(target_id).isdecimal() else None
    if target is None:
        raise ValidationError("Select a valid active destination stage.")
    reason = request.POST.get("reason", "") if request is not None else ""
    return move_application_to_stage(application, target, actor, reason=reason, source="manual")[0]


def transition_recruitment_assessment(assessment, action, actor, request=None):
    if action not in {"assign", "submit", "pass", "fail", "retry", "cancel"}:
        raise ValidationError("Unsupported recruitment assessment action.")
    with transaction.atomic():
        locked = RecruitmentApplicationAssessment.objects.select_for_update().get(pk=assessment.pk)
        now = timezone.now()
        if action == "assign":
            locked.status = RecruitmentApplicationAssessment.Status.ASSIGNED
            locked.assigned_at = now
        elif action == "retry":
            if locked.status not in {locked.Status.FAILED, locked.Status.CANCELLED}:
                raise ValidationError("Only failed or cancelled assessments can be retried.")
            locked.status = locked.Status.QUEUED
            locked.attempt_count += 1
            locked.last_error = ""
        elif action == "cancel":
            locked.status = locked.Status.CANCELLED
        else:
            score_raw = request.POST.get("score", "") if request is not None else ""
            try:
                score = float(score_raw)
            except (TypeError, ValueError):
                raise ValidationError("A numeric assessment score is required.")
            if not 0 <= score <= 100:
                raise ValidationError("Assessment score must be between 0 and 100.")
            locked.score = score
            locked.submitted_at = now
            locked.status = locked.Status.PASSED if action == "pass" or (
                action == "submit" and locked.passing_score is not None and score >= locked.passing_score
            ) else locked.Status.FAILED
            locked.result_payload = {"score": score, "submitted_by": getattr(actor, "pk", None)}
        locked._assessment_transition = True
        locked.save(update_fields=["status", "assigned_at", "attempt_count", "last_error", "score", "submitted_at", "result_payload", "updated_at"])
        return locked
