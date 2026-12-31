"""Controlled recruitment stage movement for the native Candidate workspace."""

import re
from datetime import datetime

from django.core.exceptions import ValidationError
from django.db import transaction
from django.db.models import Q
from django.utils import timezone

from core.models import Employee

from .access import can_hr_entity_action
from .models import (
    Candidate,
    CandidateBlacklistEntry,
    CandidateMergeAudit,
    HRWorkflowAudit,
    ApprovalStatus,
    ManpowerPlan,
    ManpowerPlanLine,
    ManpowerRequisition,
    ManpowerRequisitionFulfillment,
    RecruitmentApplication,
    RecruitmentInterview,
    RecruitmentInterviewHistory,
    RecruitmentInterviewEvaluation,
    RecruitmentInterviewPanel,
    RecruitmentOffer,
    RecruitmentOfferLetter,
    RecruitmentOfferLetterAudit,
    RecruitmentScorecardTemplate,
)
from .recruitment_pipeline import move_application_to_stage, resolve_action_stage


_FORWARD_TRANSITIONS = {
    Candidate.Status.APPLIED: frozenset({Candidate.Status.SCREENING, Candidate.Status.REJECTED}),
    Candidate.Status.SCREENING: frozenset({Candidate.Status.INTERVIEW, Candidate.Status.REJECTED}),
    Candidate.Status.INTERVIEW: frozenset({Candidate.Status.OFFER, Candidate.Status.REJECTED}),
    Candidate.Status.OFFER: frozenset({Candidate.Status.HIRED, Candidate.Status.REJECTED}),
    Candidate.Status.HIRED: frozenset(),
    Candidate.Status.REJECTED: frozenset(),
}


def _candidate_blacklist_is_effective(candidate_id, company_id):
    return CandidateBlacklistEntry.objects.filter(
        candidate_id=candidate_id,
        company_id=company_id,
        status=CandidateBlacklistEntry.Status.ACTIVE,
    ).filter(Q(blacklisted_until__isnull=True) | Q(blacklisted_until__gte=timezone.localdate())).exists()


_MERGEABLE_CANDIDATE_FIELDS = ("job_title", "email", "phone", "source", "notes")
_ACTIVE_APPLICATION_STATUSES = frozenset(
    {
        RecruitmentApplication.Status.APPLIED,
        RecruitmentApplication.Status.SCREENING,
        RecruitmentApplication.Status.INTERVIEW,
        RecruitmentApplication.Status.OFFER,
    }
)


def _validate_candidate_merge_access(actor):
    if not actor or not getattr(actor, "pk", None):
        raise ValidationError("A saved user is required to merge candidates.")
    if not can_hr_entity_action(actor, "candidates", "change"):
        raise ValidationError("Only HR administrators and managers can merge candidates.")


def _candidate_merge_preview(primary, secondary, actor):
    _validate_candidate_merge_access(actor)
    if not primary or not primary.pk or not secondary or not secondary.pk:
        raise ValidationError("Two saved candidates are required for a merge.")
    if primary.pk == secondary.pk:
        raise ValidationError("A candidate cannot be merged with itself.")
    if primary.company_id != secondary.company_id:
        raise ValidationError("Candidates must belong to the same company.")
    if not primary.active or primary.merged_into_id:
        raise ValidationError("The primary candidate must be active and not already merged.")
    if not secondary.active or secondary.merged_into_id:
        raise ValidationError("The secondary candidate must be active and not already merged.")

    active_blacklists = list(
        CandidateBlacklistEntry.objects.filter(
            company_id=primary.company_id,
            candidate_id__in=[primary.pk, secondary.pk],
            status=CandidateBlacklistEntry.Status.ACTIVE,
        ).only("candidate_id", "pk")
    )
    blacklist_by_candidate = {entry.candidate_id: entry for entry in active_blacklists}
    if primary.pk in blacklist_by_candidate and secondary.pk in blacklist_by_candidate:
        raise ValidationError("Candidates with two active blacklist entries cannot be merged.")

    primary_active_jobs = set(
        RecruitmentApplication.objects.filter(
            candidate_id=primary.pk,
            status__in=_ACTIVE_APPLICATION_STATUSES,
        ).values_list("job_position_id", flat=True)
    )
    secondary_active_jobs = set(
        RecruitmentApplication.objects.filter(
            candidate_id=secondary.pk,
            status__in=_ACTIVE_APPLICATION_STATUSES,
        ).values_list("job_position_id", flat=True)
    )
    if primary_active_jobs.intersection(secondary_active_jobs):
        raise ValidationError("The candidates have active applications for the same job position.")

    field_fills = {
        field: getattr(secondary, field)
        for field in _MERGEABLE_CANDIDATE_FIELDS
        if not getattr(primary, field) and getattr(secondary, field)
    }
    return {
        "primary": primary,
        "secondary": secondary,
        "field_fills": field_fills,
        "application_count": RecruitmentApplication.objects.filter(candidate_id=secondary.pk).count(),
        "blacklist_count": CandidateBlacklistEntry.objects.filter(candidate_id=secondary.pk).count(),
    }


def prepare_candidate_merge(primary, secondary, actor):
    """Return a side-effect-free merge preview for the candidate merge wizard."""
    return _candidate_merge_preview(primary, secondary, actor)


def execute_candidate_merge(primary, secondary, actor, reason):
    """Merge secondary into primary atomically, retaining an immutable audit trail."""
    _validate_candidate_merge_access(actor)
    reason = (reason or "").strip()
    if not reason:
        raise ValidationError("A merge reason is required.")
    if not primary or not primary.pk or not secondary or not secondary.pk:
        raise ValidationError("Two saved candidates are required for a merge.")
    if primary.pk == secondary.pk:
        raise ValidationError("A candidate cannot be merged with itself.")

    with transaction.atomic():
        locked_candidates = list(
            Candidate.objects.select_for_update()
            .select_related("company")
            .filter(pk__in=[primary.pk, secondary.pk])
            .order_by("pk")
        )
        candidates_by_id = {candidate.pk: candidate for candidate in locked_candidates}
        if len(candidates_by_id) != 2:
            raise ValidationError("Both candidates must still exist before merging.")
        locked_primary = candidates_by_id[primary.pk]
        locked_secondary = candidates_by_id[secondary.pk]

        applications = list(
            RecruitmentApplication.objects.select_for_update()
            .filter(candidate_id__in=[locked_primary.pk, locked_secondary.pk])
            .only("pk", "candidate_id", "job_position_id", "status")
        )
        primary_active_jobs = {
            application.job_position_id
            for application in applications
            if application.candidate_id == locked_primary.pk
            and application.status in _ACTIVE_APPLICATION_STATUSES
        }
        secondary_active_jobs = {
            application.job_position_id
            for application in applications
            if application.candidate_id == locked_secondary.pk
            and application.status in _ACTIVE_APPLICATION_STATUSES
        }
        if primary_active_jobs.intersection(secondary_active_jobs):
            raise ValidationError("The candidates have active applications for the same job position.")

        blacklist_entries = list(
            CandidateBlacklistEntry.objects.select_for_update()
            .filter(
                company_id=locked_primary.company_id,
                candidate_id__in=[locked_primary.pk, locked_secondary.pk],
                status=CandidateBlacklistEntry.Status.ACTIVE,
            )
            .only("pk", "candidate_id")
        )
        blacklist_candidate_ids = {entry.candidate_id for entry in blacklist_entries}
        if locked_primary.pk in blacklist_candidate_ids and locked_secondary.pk in blacklist_candidate_ids:
            raise ValidationError("Candidates with two active blacklist entries cannot be merged.")

        _candidate_merge_preview(locked_primary, locked_secondary, actor)
        field_updates = []
        for field in _MERGEABLE_CANDIDATE_FIELDS:
            if not getattr(locked_primary, field) and getattr(locked_secondary, field):
                setattr(locked_primary, field, getattr(locked_secondary, field))
                field_updates.append(field)
        if field_updates:
            locked_primary.save(update_fields=[*field_updates, "updated_at"])

        application_count = len(
            [application for application in applications if application.candidate_id == locked_secondary.pk]
        )
        blacklist_count = CandidateBlacklistEntry.objects.filter(candidate_id=locked_secondary.pk).count()
        if application_count:
            RecruitmentApplication.objects.filter(candidate_id=locked_secondary.pk).update(candidate=locked_primary)
        if blacklist_count:
            CandidateBlacklistEntry.objects.filter(candidate_id=locked_secondary.pk).update(candidate=locked_primary)

        merged_at = timezone.now()
        locked_secondary.active = False
        locked_secondary.merged_into = locked_primary
        locked_secondary.merged_at = merged_at
        locked_secondary.merged_by = actor
        locked_secondary.merge_reason = reason
        locked_secondary._candidate_merge_transition = True
        locked_secondary.save(
            update_fields=["active", "merged_into", "merged_at", "merged_by", "merge_reason", "updated_at"]
        )
        audit = CandidateMergeAudit.objects.create(
            company=locked_primary.company,
            primary_candidate=locked_primary,
            secondary_candidate=locked_secondary,
            merged_by=actor,
            merged_at=merged_at,
            reason=reason,
            moved_application_count=application_count,
            moved_blacklist_count=blacklist_count,
        )
        HRWorkflowAudit.objects.create(
            company=locked_primary.company,
            entity="candidates",
            record_id=locked_secondary.pk,
            action="merge",
            previous_status=locked_secondary.status,
            new_status=locked_secondary.status,
            actor=actor,
            occurred_at=merged_at,
            details={
                "primary_candidate_id": locked_primary.pk,
                "secondary_candidate_id": locked_secondary.pk,
                "reason": reason,
                "moved_application_count": application_count,
                "moved_blacklist_count": blacklist_count,
            },
        )
        return {"primary": locked_primary, "secondary": locked_secondary, "audit": audit}


OFFER_LETTER_PLACEHOLDER_RE = re.compile(r"{{\s*([a-zA-Z_][a-zA-Z0-9_]*)\s*}}")
OFFER_LETTER_PLACEHOLDERS = frozenset(
    {
        "applicant_name",
        "job_position",
        "company_name",
        "joining_date",
        "recruiter_name",
        "offered_salary",
        "currency",
        "pay_frequency",
        "contract_type",
        "offer_expiration_date",
    }
)


def _offer_letter_context(letter):
    application = letter.application
    recruiter = application.recruiter
    return {
        "applicant_name": application.candidate.name,
        "job_position": application.job_position.name,
        "company_name": letter.company.name,
        "joining_date": letter.proposed_joining_date.isoformat() if letter.proposed_joining_date else "",
        "recruiter_name": (
            recruiter.get_full_name() or recruiter.username if recruiter else ""
        ),
        "offered_salary": str(letter.offered_salary) if letter.offered_salary is not None else "",
        "currency": letter.currency or "",
        "pay_frequency": letter.pay_frequency or "",
        "contract_type": letter.get_contract_type_display() if letter.contract_type else "",
        "offer_expiration_date": (
            letter.offer_expiration_date.isoformat() if letter.offer_expiration_date else ""
        ),
    }


def render_offer_letter_placeholders(content, context):
    """Render and validate the small, explicit offering-letter placeholder contract."""
    content = content or ""
    names = {match.group(1) for match in OFFER_LETTER_PLACEHOLDER_RE.finditer(content)}
    unknown = sorted(names - OFFER_LETTER_PLACEHOLDERS)
    unresolved = sorted(name for name in names if not context.get(name))
    if unknown:
        raise ValidationError({"document_content": "Unknown placeholders: " + ", ".join(unknown)})
    if unresolved:
        raise ValidationError({"document_content": "Missing values for placeholders: " + ", ".join(unresolved)})
    return OFFER_LETTER_PLACEHOLDER_RE.sub(
        lambda match: str(context.get(match.group(1), "")),
        content,
    )


def _validate_offer_letter_for_submission(letter):
    template = letter.template
    document_content = letter.document_content or template.document_content
    email_subject = letter.email_subject or template.email_subject
    email_body = letter.email_body or template.email_body
    missing = {
        field: "This field is required before submission."
        for field in (
            "offered_salary",
            "currency",
            "pay_frequency",
            "proposed_joining_date",
            "contract_type",
            "offer_expiration_date",
        )
        if getattr(letter, field) in (None, "", False)
    }
    missing.update(
        {
            field: "This field is required before submission."
            for field, value in (
                ("document_content", document_content),
                ("email_subject", email_subject),
                ("email_body", email_body),
            )
            if value in (None, "", False)
        }
    )
    if missing:
        raise ValidationError(missing)
    if letter.offered_salary < 0:
        raise ValidationError({"offered_salary": "Offered salary cannot be negative."})
    if letter.offer_expiration_date < timezone.localdate():
        raise ValidationError({"offer_expiration_date": "The offer has already expired."})
    if not letter.application.candidate.active:
        raise ValidationError("Merged candidates cannot receive an offering letter.")
    context = _offer_letter_context(letter)
    return {
        "document_content": render_offer_letter_placeholders(document_content, context),
        "email_subject": render_offer_letter_placeholders(email_subject, context),
        "email_body": render_offer_letter_placeholders(email_body, context),
        "offered_salary": str(letter.offered_salary),
        "currency": letter.currency,
        "pay_frequency": letter.pay_frequency,
        "proposed_joining_date": letter.proposed_joining_date.isoformat(),
        "contract_type": letter.get_contract_type_display(),
        "offer_expiration_date": letter.offer_expiration_date.isoformat(),
    }


def _create_offer_letter_audit(letter, actor, event, status_before, reason="", snapshot=None):
    return RecruitmentOfferLetterAudit.objects.create(
        letter=letter,
        company=letter.company,
        event=event,
        status_before=status_before or "",
        status_after=letter.status,
        actor=actor,
        reason=reason,
        snapshot=snapshot or {},
    )


def transition_recruitment_offer_letter(letter, action, actor, request=None):
    """Move an offering letter through draft, approval, and finalized snapshot states."""
    if not actor or not getattr(actor, "pk", None):
        raise ValidationError("A user is required to transition an offering letter.")
    if not can_hr_entity_action(actor, "recruitment-offer-letters", "change"):
        raise ValidationError("Only HR administrators and managers can transition offering letters.")
    with transaction.atomic():
        locked = (
            RecruitmentOfferLetter.objects.select_for_update()
            .select_related(
                "company",
                "template",
                "application__candidate",
                "application__job_position",
                "application__recruiter",
            )
            .get(pk=letter.pk)
        )
        previous_status = locked.status
        reason = (request.POST.get("reason", "") if request is not None else "").strip()
        snapshot = {}
        if action == "submit":
            if previous_status != RecruitmentOfferLetter.Status.DRAFT:
                raise ValidationError("Only a draft offering letter can be submitted.")
            snapshot = _validate_offer_letter_for_submission(locked)
            locked.approval_snapshot = snapshot
            locked.status = RecruitmentOfferLetter.Status.WAITING_APPROVAL
            event = "submitted_for_approval"
        elif action == "approve":
            if previous_status != RecruitmentOfferLetter.Status.WAITING_APPROVAL:
                raise ValidationError("Only an offering letter waiting for approval can be approved.")
            if not locked.approval_snapshot:
                raise ValidationError("The approval snapshot is missing; submit the draft again.")
            locked.status = RecruitmentOfferLetter.Status.APPROVED
            event = "approved"
        elif action == "reject":
            if previous_status != RecruitmentOfferLetter.Status.WAITING_APPROVAL:
                raise ValidationError("Only an offering letter waiting for approval can be rejected.")
            if not reason:
                raise ValidationError("A rejection reason is required.")
            locked.rejection_reason = reason
            locked.status = RecruitmentOfferLetter.Status.REJECTED
            event = "rejected"
        elif action == "return-to-draft":
            if previous_status != RecruitmentOfferLetter.Status.REJECTED:
                raise ValidationError("Only a rejected offering letter can return to draft.")
            locked.rejection_reason = ""
            locked.approval_snapshot = {}
            locked.status = RecruitmentOfferLetter.Status.DRAFT
            event = "returned_to_draft"
        elif action == "finalize":
            if previous_status != RecruitmentOfferLetter.Status.APPROVED:
                raise ValidationError("Only an approved offering letter can be finalized.")
            snapshot = locked.approval_snapshot or _validate_offer_letter_for_submission(locked)
            locked.finalized_html_snapshot = snapshot["document_content"]
            locked.finalized_email_subject = snapshot["email_subject"]
            locked.finalized_email_body = snapshot["email_body"]
            locked.finalized_at = timezone.now()
            locked.status = RecruitmentOfferLetter.Status.FINALIZED
            event = "finalized"
        else:
            raise ValidationError("Unsupported offering letter action.")
        locked._offer_letter_status_transition = True
        update_fields = ["status", "updated_at"]
        if action == "submit":
            update_fields.append("approval_snapshot")
        if action in {"reject", "return-to-draft"}:
            update_fields.extend(["rejection_reason", "approval_snapshot"])
        if action == "finalize":
            update_fields.extend(
                ["finalized_html_snapshot", "finalized_email_subject", "finalized_email_body", "finalized_at"]
            )
        locked.save(update_fields=update_fields)
        _create_offer_letter_audit(locked, actor, event, previous_status, reason, snapshot)
        return locked


def transition_candidate_stage(candidate, target_status, actor, *, reason=""):
    """Move one candidate through the allowed forward pipeline and audit it."""
    if not candidate or not candidate.pk:
        raise ValidationError("A saved candidate is required for a stage transition.")
    if not actor or not getattr(actor, "pk", None):
        raise ValidationError("A user is required to transition a candidate.")
    valid_statuses = {value for value, _label in Candidate.Status.choices}
    if target_status not in valid_statuses:
        raise ValidationError({"status": "Select a valid recruitment stage."})

    with transaction.atomic():
        locked = Candidate.objects.select_for_update().select_related("company").get(pk=candidate.pk)
        if not locked.active:
            raise ValidationError("Merged candidates cannot move through the recruitment pipeline.")
        previous_status = locked.status
        if target_status == previous_status:
            raise ValidationError("The candidate is already in that recruitment stage.")
        if target_status not in _FORWARD_TRANSITIONS.get(previous_status, frozenset()):
            raise ValidationError(
                {"status": "That recruitment stage is not available from the candidate's current stage."}
            )
        if target_status != Candidate.Status.REJECTED and _candidate_blacklist_is_effective(locked.pk, locked.company_id):
            raise ValidationError("Blacklisted candidates cannot progress through the recruitment pipeline.")
        locked.status = target_status
        locked._candidate_status_transition = True
        locked.save(update_fields=["status", "updated_at"])
        HRWorkflowAudit.objects.create(
            company=locked.company,
            entity="candidates",
            record_id=locked.pk,
            action="stage_transition",
            previous_status=previous_status,
            new_status=target_status,
            actor=actor,
            occurred_at=timezone.now(),
            details={"reason": reason.strip()} if reason.strip() else {},
        )
        return locked


APPLICATION_TRANSITIONS = {
    "screen": (RecruitmentApplication.Status.APPLIED, RecruitmentApplication.Status.SCREENING),
    "schedule-interview": (RecruitmentApplication.Status.SCREENING, RecruitmentApplication.Status.INTERVIEW),
    "make-offer": (RecruitmentApplication.Status.INTERVIEW, RecruitmentApplication.Status.OFFER),
    "hire": (RecruitmentApplication.Status.OFFER, RecruitmentApplication.Status.HIRED),
}


def _sync_legacy_candidate(candidate, application_status):
    candidate_status = {
        RecruitmentApplication.Status.APPLIED: Candidate.Status.APPLIED,
        RecruitmentApplication.Status.SCREENING: Candidate.Status.SCREENING,
        RecruitmentApplication.Status.INTERVIEW: Candidate.Status.INTERVIEW,
        RecruitmentApplication.Status.OFFER: Candidate.Status.OFFER,
        RecruitmentApplication.Status.HIRED: Candidate.Status.HIRED,
        RecruitmentApplication.Status.REJECTED: Candidate.Status.REJECTED,
    }.get(application_status)
    if candidate_status is None or candidate.status == candidate_status:
        return
    candidate.status = candidate_status
    candidate._candidate_status_transition = True
    candidate.save(update_fields=["status", "updated_at"])


def _apply_application_status_transition(application, previous_status, target_status, actor, reason="", source="stage"):
    """Persist one application transition and its terminal disposition snapshot."""
    normalized_reason = (reason or "").strip()
    update_fields = ["status", "updated_at"]
    if target_status in {
        RecruitmentApplication.Status.HIRED,
        RecruitmentApplication.Status.REJECTED,
        RecruitmentApplication.Status.WITHDRAWN,
    }:
        application.disposition_reason = normalized_reason
        application.disposition_at = timezone.now()
        application.disposition_by = actor
        update_fields.extend(["disposition_reason", "disposition_at", "disposition_by"])
    application.status = target_status
    application._application_status_transition = True
    application.save(update_fields=update_fields)
    HRWorkflowAudit.objects.create(
        company=application.company,
        entity="recruitment-applications",
        record_id=application.pk,
        action="disposition" if target_status in {
            RecruitmentApplication.Status.HIRED,
            RecruitmentApplication.Status.REJECTED,
            RecruitmentApplication.Status.WITHDRAWN,
        } else "stage_transition",
        previous_status=previous_status,
        new_status=target_status,
        actor=actor,
        occurred_at=timezone.now(),
        details={"reason": normalized_reason, "source": source} if normalized_reason or source else {},
    )


def transition_recruitment_application(application, action, actor, request=None):
    """Move an application through the controlled recruitment pipeline."""
    if not actor or not getattr(actor, "pk", None):
        raise ValidationError("A user is required to transition an application.")
    if application.pipeline_id:
        target_stage = resolve_action_stage(application, action)
        if target_stage is None:
            raise ValidationError("That recruitment action has no active destination stage in the pipeline.")
        reason = (request.POST.get("reason", "") if request is not None else "").strip()
        if action in {"reject", "withdraw"} and not reason:
            raise ValidationError("A reason is required for this application action.")
        return move_application_to_stage(application, target_stage, actor, reason=reason, source="manual")[0]
    with transaction.atomic():
        locked = (
            RecruitmentApplication.objects.select_for_update()
            .select_related("company", "candidate", "job_position")
            .get(pk=application.pk)
        )
        previous_status = locked.status
        if (
            action not in {"reject", "withdraw"}
            and _candidate_blacklist_is_effective(locked.candidate_id, locked.company_id)
        ):
            raise ValidationError("Blacklisted candidates cannot progress through the recruitment pipeline.")
        if not locked.candidate.active:
            raise ValidationError("Applications for merged candidates cannot progress through the pipeline.")
        if action == "reject":
            if previous_status in {
                RecruitmentApplication.Status.HIRED,
                RecruitmentApplication.Status.REJECTED,
                RecruitmentApplication.Status.WITHDRAWN,
            }:
                raise ValidationError("This application is already in a terminal stage.")
            target_status = RecruitmentApplication.Status.REJECTED
        elif action == "withdraw":
            if previous_status in {
                RecruitmentApplication.Status.HIRED,
                RecruitmentApplication.Status.REJECTED,
                RecruitmentApplication.Status.WITHDRAWN,
            }:
                raise ValidationError("This application is already in a terminal stage.")
            target_status = RecruitmentApplication.Status.WITHDRAWN
        else:
            expected_status, target_status = APPLICATION_TRANSITIONS.get(action, (None, None))
            if expected_status != previous_status:
                raise ValidationError("That recruitment stage is not available from the current application stage.")
        reason = (request.POST.get("reason", "") if request is not None else "").strip()
        if action in {"reject", "withdraw"} and not reason:
            raise ValidationError("A reason is required for this application action.")
        _apply_application_status_transition(
            locked,
            previous_status,
            target_status,
            actor,
            reason=reason,
            source=f"application:{action}",
        )
        _sync_legacy_candidate(locked.candidate, target_status)
        return locked


def handoff_recruitment_application_to_employee(application, employee_reference, actor, note=""):
    """Link one Hired application to one active Employee atomically.

    The HMX flow opens the standard Employee form and links the saved Employee
    back to its source application.  The native GSSHOP UI already has a full
    Employee form, so this equivalent handoff action accepts its Employee ID or
    database record ID after the Employee has been created.
    """
    if not actor or not getattr(actor, "pk", None):
        raise ValidationError("A user is required to complete an Employee handoff.")
    if not can_hr_entity_action(actor, "recruitment-applications", "change"):
        raise ValidationError("Only HR administrators and managers can complete an Employee handoff.")
    reference = str(employee_reference or "").strip()
    if not reference:
        raise ValidationError("Select an Employee for this handoff.")

    with transaction.atomic():
        locked = (
            RecruitmentApplication.objects.select_for_update()
            .select_related("company", "candidate", "job_position", "employee")
            .get(pk=application.pk)
        )
        if locked.status != RecruitmentApplication.Status.HIRED:
            raise ValidationError("Only a Hired application can be handed off to an Employee.")
        if not locked.candidate.active:
            raise ValidationError("Applications for merged candidates cannot be handed off.")
        if _candidate_blacklist_is_effective(locked.candidate_id, locked.company_id):
            raise ValidationError("Blacklisted candidates cannot be handed off to an Employee.")
        if locked.employee_id or locked.employee_handoff:
            raise ValidationError("This application already has an Employee handoff.")

        employee_lookup = Q(employee_id__iexact=reference)
        if reference.isdecimal():
            employee_lookup |= Q(pk=int(reference))
        employee = (
            Employee.objects.select_for_update()
            .select_related("company", "job_position")
            .filter(company_id=locked.company_id)
            .filter(employee_lookup)
            .first()
        )
        if employee is None:
            raise ValidationError("The selected Employee was not found in the application company.")
        if employee.status != Employee.Status.ACTIVE:
            raise ValidationError("Only an active Employee can receive a recruitment handoff.")
        if locked.job_position_id and employee.job_position_id != locked.job_position_id:
            raise ValidationError("Employee job position must match the application job position.")
        if RecruitmentApplication.objects.filter(employee_id=employee.pk).exists():
            raise ValidationError("This Employee is already linked to another recruitment application.")

        locked.employee = employee
        locked.employee_handoff = True
        locked.employee_handoff_at = timezone.now()
        locked.employee_handoff_by = actor
        locked.employee_handoff_note = (note or "").strip()
        locked.save(
            update_fields=[
                "employee",
                "employee_handoff",
                "employee_handoff_at",
                "employee_handoff_by",
                "employee_handoff_note",
                "updated_at",
            ]
        )
        locked._workflow_audit_details = {
            "employee_id": employee.employee_id,
            "employee_record_id": employee.pk,
            "note": locked.employee_handoff_note,
        }
        return locked


def handoff_recruitment_application_workflow(application, action, actor, request=None):
    """Workflow adapter for the Hired application Employee handoff action."""
    if action != "handoff-to-employee":
        raise ValidationError("Unsupported recruitment application handoff action.")
    employee_reference = request.POST.get("employee_id", "") if request is not None else ""
    note = request.POST.get("note", "") if request is not None else ""
    return handoff_recruitment_application_to_employee(
        application,
        employee_reference,
        actor,
        note=note,
    )


def transition_manpower_plan(plan, action, actor, reason=""):
    """Adapt manpower plan lifecycle to the shared approval engine."""
    if not actor or not getattr(actor, "pk", None):
        raise ValidationError("A user is required to transition a manpower plan.")
    previous_status = plan.status
    normalized_reason = (reason or "").strip()
    if action == "submit":
        if previous_status != ApprovalStatus.DRAFT:
            raise ValidationError("Only a draft manpower plan can be submitted.")
        lines = list(
            ManpowerPlanLine.objects.filter(plan_id=plan.pk)
            .select_related("company", "department", "job_position", "plan")
            .iterator(chunk_size=100)
        )
        if not lines:
            raise ValidationError("Add at least one planning line before submitting the manpower plan.")
        plan.requested_by = plan.requested_by or actor
        plan.full_clean()
        for line in lines:
            line.full_clean()
        plan.status = ApprovalStatus.SUBMITTED
        plan.submitted_at = timezone.now()
        plan._manpower_plan_status_transition = True
        plan.save(update_fields=["requested_by", "status", "submitted_at", "updated_at"])
    elif action == "approve":
        if previous_status != ApprovalStatus.SUBMITTED:
            raise ValidationError("Only a submitted manpower plan can be approved.")
        plan.status = ApprovalStatus.APPROVED
        plan.approver = actor
        plan.decided_at = timezone.now()
        plan.decision_note = normalized_reason
        plan._manpower_plan_status_transition = True
        plan.save(update_fields=["status", "approver", "decided_at", "decision_note", "updated_at"])
    elif action == "reject":
        if previous_status != ApprovalStatus.SUBMITTED:
            raise ValidationError("Only a submitted manpower plan can be rejected.")
        if not normalized_reason:
            raise ValidationError("A rejection reason is required for manpower plans.")
        plan.status = ApprovalStatus.REJECTED
        plan.approver = actor
        plan.decided_at = timezone.now()
        plan.decision_note = normalized_reason
        plan._manpower_plan_status_transition = True
        plan.save(update_fields=["status", "approver", "decided_at", "decision_note", "updated_at"])
    elif action == "cancel":
        if previous_status not in {ApprovalStatus.DRAFT, ApprovalStatus.SUBMITTED}:
            raise ValidationError("Only a draft or submitted manpower plan can be cancelled.")
        plan.status = ApprovalStatus.CANCELLED
        plan.decision_note = normalized_reason
        plan._manpower_plan_status_transition = True
        plan.save(update_fields=["status", "decision_note", "updated_at"])
    else:
        raise ValidationError("Unsupported manpower plan action.")
    plan._workflow_audit_previous_status = previous_status
    plan._workflow_audit_new_status = plan.status
    plan._workflow_audit_details = {
        "reason": normalized_reason,
        "plan_period_id": plan.planning_period_id,
    }
    return plan


def transition_manpower_requisition(requisition, action, actor, reason=""):
    """Adapt manpower requisition lifecycle to the shared approval engine."""
    if not actor or not getattr(actor, "pk", None):
        raise ValidationError("A user is required to transition a manpower requisition.")
    previous_status = requisition.status
    normalized_reason = (reason or "").strip()
    if action == "submit":
        if previous_status != ApprovalStatus.DRAFT:
            raise ValidationError("Only a draft manpower requisition can be submitted.")
        if requisition.requested_by_id and requisition.requested_by_id != actor.pk and not can_hr_entity_action(
            actor, "manpower-requisitions", "change"
        ):
            raise ValidationError("Only the requester or an HR manager can submit this requisition.")
        requisition.requested_by = requisition.requested_by or actor
        requisition.full_clean()
        requisition.status = ApprovalStatus.SUBMITTED
        requisition.submitted_at = timezone.now()
        requisition._manpower_requisition_status_transition = True
        requisition.save(update_fields=["requested_by", "status", "submitted_at", "updated_at"])
    elif action == "approve":
        if previous_status != ApprovalStatus.SUBMITTED:
            raise ValidationError("Only a submitted manpower requisition can be approved.")
        requisition.status = ApprovalStatus.APPROVED
        requisition.approver = actor
        requisition.decided_at = timezone.now()
        requisition.decision_note = normalized_reason
        requisition._manpower_requisition_status_transition = True
        requisition.save(update_fields=["status", "approver", "decided_at", "decision_note", "updated_at"])
    elif action == "reject":
        if previous_status != ApprovalStatus.SUBMITTED:
            raise ValidationError("Only a submitted manpower requisition can be rejected.")
        if not normalized_reason:
            raise ValidationError("A rejection reason is required for manpower requisitions.")
        requisition.status = ApprovalStatus.REJECTED
        requisition.approver = actor
        requisition.decided_at = timezone.now()
        requisition.decision_note = normalized_reason
        requisition._manpower_requisition_status_transition = True
        requisition.save(update_fields=["status", "approver", "decided_at", "decision_note", "updated_at"])
    elif action == "cancel":
        if previous_status not in {ApprovalStatus.DRAFT, ApprovalStatus.SUBMITTED}:
            raise ValidationError("Only a draft or submitted manpower requisition can be cancelled.")
        requisition.status = ApprovalStatus.CANCELLED
        requisition.decision_note = normalized_reason
        requisition._manpower_requisition_status_transition = True
        requisition.save(update_fields=["status", "decision_note", "updated_at"])
    else:
        raise ValidationError("Unsupported manpower requisition action.")
    requisition._workflow_audit_previous_status = previous_status
    requisition._workflow_audit_new_status = requisition.status
    requisition._workflow_audit_details = {
        "reason": normalized_reason,
        "requested_headcount": requisition.requested_headcount,
        "job_position_id": requisition.job_position_id,
    }
    return requisition


def record_manpower_requisition_fulfillment(requisition, employee, actor, note=""):
    """Assign one active employee to an approved requisition slot atomically."""
    if not actor or not getattr(actor, "pk", None):
        raise ValidationError("A user is required to record requisition fulfillment.")
    employee_id = employee.pk if hasattr(employee, "pk") else employee
    if not employee_id:
        raise ValidationError("An employee is required to fulfill the requisition.")
    with transaction.atomic():
        locked = (
            ManpowerRequisition.objects.select_for_update()
            .select_related("company", "job_position")
            .get(pk=requisition.pk)
        )
        if locked.status != ApprovalStatus.APPROVED:
            raise ValidationError("Only an approved manpower requisition can be fulfilled.")
        employee_locked = Employee.objects.select_for_update().select_related("company", "job_position").get(
            pk=employee_id
        )
        if employee_locked.company_id != locked.company_id:
            raise ValidationError("Employee and requisition must belong to the same company.")
        if employee_locked.status != Employee.Status.ACTIVE:
            raise ValidationError("Only active employees can fulfill a manpower requisition.")
        if (
            locked.job_position_id
            and locked.job_position_id != employee_locked.job_position_id
        ):
            raise ValidationError("Employee job position must match the requisition job position.")
        if ManpowerRequisitionFulfillment.objects.filter(
            requisition_id=locked.pk, employee_id=employee_locked.pk
        ).exists():
            raise ValidationError("This employee already fulfills the requisition.")
        if locked.fulfilled_headcount >= locked.requested_headcount:
            raise ValidationError("All manpower requisition slots are already fulfilled.")
        now = timezone.now()
        fulfillment = ManpowerRequisitionFulfillment(
            company_id=locked.company_id,
            requisition=locked,
            employee=employee_locked,
            fulfilled_at=now,
            fulfilled_by=actor,
            note=(note or "").strip(),
        )
        fulfillment.full_clean()
        fulfillment.save()
        locked.fulfilled_headcount += 1
        if locked.fulfilled_headcount == locked.requested_headcount:
            locked.fulfilled_at = now
            locked.fulfilled_by = actor
            locked.save(update_fields=["fulfilled_headcount", "fulfilled_at", "fulfilled_by", "updated_at"])
        else:
            locked.save(update_fields=["fulfilled_headcount", "updated_at"])
        locked._workflow_audit_previous_status = locked.status
        locked._workflow_audit_new_status = locked.status
        locked._workflow_audit_details = {
            "employee_id": employee_locked.pk,
            "fulfilled_headcount": locked.fulfilled_headcount,
            "requested_headcount": locked.requested_headcount,
        }
        return fulfillment


def fulfill_manpower_requisition_workflow(requisition, action, actor, request=None):
    if action != "fulfill":
        raise ValidationError("Unsupported manpower requisition fulfillment action.")
    employee_reference = (request.POST.get("employee_id", "") if request is not None else "").strip()
    if employee_reference.isdecimal():
        employee_id = int(employee_reference)
    else:
        employee_id = Employee.objects.filter(employee_id=employee_reference).values_list("pk", flat=True).first()
    if not employee_id:
        raise ValidationError("Select a valid employee to fulfill the requisition.")
    record_manpower_requisition_fulfillment(
        requisition,
        employee_id,
        actor,
        note=(request.POST.get("note", "") if request is not None else ""),
    )
    requisition.refresh_from_db()
    requisition._workflow_audit_previous_status = requisition.status
    requisition._workflow_audit_new_status = requisition.status
    requisition._workflow_audit_details = {
        "employee_id": employee_id,
        "fulfilled_headcount": requisition.fulfilled_headcount,
        "requested_headcount": requisition.requested_headcount,
    }
    return requisition


def transition_candidate_blacklist(entry, action, actor, request=None):
    """Activate or remove a candidate blacklist entry with an audit trail."""
    if not actor or not getattr(actor, "pk", None):
        raise ValidationError("A user is required to change a candidate blacklist entry.")
    with transaction.atomic():
        locked = CandidateBlacklistEntry.objects.select_for_update().select_related("company", "candidate").get(
            pk=entry.pk
        )
        if locked.candidate.company_id != locked.company_id:
            raise ValidationError("Candidate and blacklist entry must belong to the same company.")
        if not locked.candidate.active:
            raise ValidationError("Merged candidates cannot have blacklist workflow changes.")
        if action == "blacklist":
            if locked.status != CandidateBlacklistEntry.Status.DRAFT:
                raise ValidationError("Only a draft blacklist entry can be activated.")
            if not locked.reason.strip():
                raise ValidationError("A blacklist reason is required.")
            if CandidateBlacklistEntry.objects.filter(
                company_id=locked.company_id,
                candidate_id=locked.candidate_id,
                status=CandidateBlacklistEntry.Status.ACTIVE,
            ).exists():
                raise ValidationError("This candidate already has an active blacklist entry.")
            locked.status = CandidateBlacklistEntry.Status.ACTIVE
            locked.created_by = locked.created_by or actor
            locked._blacklist_status_transition = True
            locked.save(update_fields=["status", "created_by", "updated_at"])
            HRWorkflowAudit.objects.create(
                company=locked.company,
                entity="candidate-blacklist-entries",
                record_id=locked.pk,
                action="blacklist",
                previous_status=CandidateBlacklistEntry.Status.DRAFT,
                new_status=locked.status,
                actor=actor,
                occurred_at=timezone.now(),
                details={"candidate_id": locked.candidate_id, "reason": locked.reason.strip()},
            )
            return locked
        if action == "remove":
            if locked.status != CandidateBlacklistEntry.Status.ACTIVE:
                raise ValidationError("Only an active blacklist entry can be removed.")
            reason = (request.POST.get("reason", "") if request is not None else "").strip()
            if not reason:
                raise ValidationError("A removal reason is required.")
            locked.status = CandidateBlacklistEntry.Status.REMOVED
            locked.removed_by = actor
            locked.removed_at = timezone.now()
            locked.removal_reason = reason
            locked._blacklist_status_transition = True
            locked.save(update_fields=["status", "removed_by", "removed_at", "removal_reason", "updated_at"])
            HRWorkflowAudit.objects.create(
                company=locked.company,
                entity="candidate-blacklist-entries",
                record_id=locked.pk,
                action="remove_blacklist",
                previous_status=CandidateBlacklistEntry.Status.ACTIVE,
                new_status=locked.status,
                actor=actor,
                occurred_at=timezone.now(),
                details={"candidate_id": locked.candidate_id, "reason": reason},
            )
            return locked
        raise ValidationError("Unsupported candidate blacklist action.")


def transition_recruitment_interview(interview, action, actor, request=None):
    if not actor or not getattr(actor, "pk", None):
        raise ValidationError("A user is required to transition an interview.")
    with transaction.atomic():
        locked = RecruitmentInterview.objects.select_for_update().select_related("company").get(pk=interview.pk)
        reason = (request.POST.get("reason", "") if request is not None else "").strip()
        if locked.status != RecruitmentInterview.Status.SCHEDULED:
            raise ValidationError("Only a scheduled interview can be completed or cancelled.")
        if action == "complete":
            locked.status = RecruitmentInterview.Status.COMPLETED
        elif action == "cancel":
            if not reason:
                raise ValidationError("A cancellation reason is required.")
            locked.status = RecruitmentInterview.Status.CANCELLED
            locked.cancellation_reason = reason
        else:
            raise ValidationError("Unsupported interview action.")
        locked.save(update_fields=["status", "cancellation_reason", "updated_at"])
        if action == "cancel":
            RecruitmentInterviewHistory.objects.create(
                company=locked.company,
                interview=locked,
                event_type=RecruitmentInterviewHistory.EventType.CANCELLED,
                old_start=locked.scheduled_start,
                old_end=locked.scheduled_end,
                reason=reason,
                changed_by=actor,
            )
            from .interview_notifications import (
                prepare_interview_notifications,
                skip_pending_interview_reminders,
            )

            skip_pending_interview_reminders(locked, "Interview was cancelled.")
            prepare_interview_notifications(
                locked,
                "cancelled",
                reason=reason,
            )
        return locked


def _parse_interview_schedule_value(value, field_label):
    try:
        parsed = datetime.fromisoformat(str(value or "").strip().replace("Z", "+00:00"))
    except ValueError as exc:
        raise ValidationError(f"Enter a valid {field_label}.") from exc
    if timezone.is_naive(parsed):
        parsed = timezone.make_aware(parsed, timezone.get_current_timezone())
    return parsed


def reschedule_recruitment_interview(interview, new_start, new_end, actor, reason):
    """Reschedule a scheduled interview and append one immutable history row."""
    if not actor or not getattr(actor, "pk", None):
        raise ValidationError("A user is required to reschedule an interview.")
    normalized_reason = (reason or "").strip()
    if not normalized_reason:
        raise ValidationError("A rescheduling reason is required.")
    with transaction.atomic():
        locked = (
            RecruitmentInterview.objects.select_for_update()
            .select_related("company", "application", "interviewer")
            .get(pk=interview.pk)
        )
        if locked.status != RecruitmentInterview.Status.SCHEDULED:
            raise ValidationError("Only a scheduled interview can be rescheduled.")
        old_start, old_end = locked.scheduled_start, locked.scheduled_end
        locked.scheduled_start = new_start
        locked.scheduled_end = new_end
        locked.schedule_version += 1
        locked._interview_schedule_transition = True
        locked.full_clean()
        locked.save(update_fields=["scheduled_start", "scheduled_end", "schedule_version", "updated_at"])
        RecruitmentInterviewHistory.objects.create(
            company=locked.company,
            interview=locked,
            event_type=RecruitmentInterviewHistory.EventType.RESCHEDULED,
            old_start=old_start,
            old_end=old_end,
            new_start=new_start,
            new_end=new_end,
            reason=normalized_reason,
            changed_by=actor,
        )
        from .interview_notifications import (
            prepare_interview_notifications,
            skip_pending_interview_reminders,
        )

        skip_pending_interview_reminders(locked, "Interview was rescheduled.")
        prepare_interview_notifications(
            locked,
            "rescheduled",
            reason=normalized_reason,
            include_reminders=True,
        )
        locked._workflow_audit_details = {
            "reason": normalized_reason,
            "schedule_version": locked.schedule_version,
            "old_start": old_start.isoformat(),
            "old_end": old_end.isoformat(),
            "new_start": new_start.isoformat(),
            "new_end": new_end.isoformat(),
        }
        return locked


def reschedule_recruitment_interview_workflow(interview, action, actor, request=None):
    if action != "reschedule":
        raise ValidationError("Unsupported interview reschedule action.")
    if request is None:
        raise ValidationError("A new interview schedule is required.")
    new_start = _parse_interview_schedule_value(request.POST.get("new_start"), "start time")
    new_end = _parse_interview_schedule_value(request.POST.get("new_end"), "end time")
    return reschedule_recruitment_interview(
        interview,
        new_start,
        new_end,
        actor,
        request.POST.get("reason", ""),
    )


def transition_recruitment_offer(offer, action, actor, request=None):
    if not actor or not getattr(actor, "pk", None):
        raise ValidationError("A user is required to transition an offer.")
    with transaction.atomic():
        locked = RecruitmentOffer.objects.select_for_update().select_related("company", "application").get(pk=offer.pk)
        previous_status = locked.status
        reason = (request.POST.get("reason", "") if request is not None else "").strip()
        if action == "send":
            if previous_status != RecruitmentOffer.Status.DRAFT:
                raise ValidationError("Only a draft offer can be sent.")
            locked.status = RecruitmentOffer.Status.SENT
            locked.sent_at = timezone.now()
        elif action == "accept":
            if previous_status != RecruitmentOffer.Status.SENT:
                raise ValidationError("Only a sent offer can be accepted.")
            locked.status = RecruitmentOffer.Status.ACCEPTED
            locked.accepted_at = timezone.now()
            application = (
                RecruitmentApplication.objects.select_for_update()
                .select_related("company", "candidate", "job_position")
                .get(pk=locked.application_id)
            )
            _apply_application_status_transition(
                application,
                application.status,
                RecruitmentApplication.Status.HIRED,
                actor,
                reason=reason or "Offer accepted",
                source="offer:accept",
            )
            _sync_legacy_candidate(application.candidate, application.status)
        elif action == "reject":
            if previous_status != RecruitmentOffer.Status.SENT:
                raise ValidationError("Only a sent offer can be rejected.")
            if not reason:
                raise ValidationError("A rejection reason is required.")
            locked.status = RecruitmentOffer.Status.REJECTED
            locked.rejection_reason = reason
            application = (
                RecruitmentApplication.objects.select_for_update()
                .select_related("company", "candidate", "job_position")
                .get(pk=locked.application_id)
            )
            _apply_application_status_transition(
                application,
                application.status,
                RecruitmentApplication.Status.REJECTED,
                actor,
                reason=reason,
                source="offer:reject",
            )
            _sync_legacy_candidate(application.candidate, application.status)
        elif action == "cancel":
            if previous_status not in {RecruitmentOffer.Status.DRAFT, RecruitmentOffer.Status.SENT}:
                raise ValidationError("Only a draft or sent offer can be cancelled.")
            locked.status = RecruitmentOffer.Status.CANCELLED
            locked.rejection_reason = reason
        else:
            raise ValidationError("Unsupported offer action.")
        locked._offer_status_transition = True
        locked.save(update_fields=["status", "sent_at", "accepted_at", "rejection_reason", "updated_at"])
        return locked


def _validate_scorecard_for_publish(template):
    criteria = list(template.criteria.order_by("sequence", "pk")[:51])
    if not criteria:
        raise ValidationError("Add at least one criterion before publishing the scorecard.")
    if len(criteria) > 50:
        raise ValidationError("A scorecard cannot contain more than 50 criteria.")
    labels = [criterion.label.strip().casefold() for criterion in criteria]
    if len(labels) != len(set(labels)):
        raise ValidationError("Scorecard criterion names must be unique.")
    weight_total = sum(criterion.weight for criterion in criteria)
    if weight_total > 100:
        raise ValidationError("Scorecard criterion weights cannot exceed 100%.")
    missing_rubric = [criterion.label for criterion in criteria if criterion.is_required and not criterion.rubric.strip()]
    if missing_rubric:
        raise ValidationError("Required criteria need rubric guidance: " + ", ".join(missing_rubric))


def transition_scorecard_template(template, action, actor):
    """Publish or archive a scorecard while keeping its rubric immutable."""
    if not actor or not getattr(actor, "pk", None):
        raise ValidationError("A user is required to transition a scorecard.")
    with transaction.atomic():
        locked = RecruitmentScorecardTemplate.objects.select_for_update().get(pk=template.pk)
        if action == "publish":
            if locked.status != RecruitmentScorecardTemplate.Status.DRAFT:
                raise ValidationError("Only a draft scorecard can be published.")
            _validate_scorecard_for_publish(locked)
            target_status = RecruitmentScorecardTemplate.Status.ACTIVE
        elif action == "archive":
            if locked.status != RecruitmentScorecardTemplate.Status.ACTIVE:
                raise ValidationError("Only an active scorecard can be archived.")
            target_status = RecruitmentScorecardTemplate.Status.ARCHIVED
        else:
            raise ValidationError("Unsupported scorecard action.")
        locked.status = target_status
        locked._scorecard_status_transition = True
        locked.save(update_fields=["status", "updated_at"])
        return locked


def _panel_required_inputs_resolved(panel):
    members = list(panel.members.select_related("evaluation"))
    if not members:
        raise ValidationError("Add at least one interviewer before finalizing the panel.")
    for member in members:
        if not member.is_required:
            continue
        if member.participation_status in {
            member.ParticipationStatus.SKIPPED,
            member.ParticipationStatus.NOT_ATTENDED,
            member.ParticipationStatus.EXCUSED,
        }:
            if not member.participation_reason.strip():
                raise ValidationError(f"A reason is required for interviewer {member.interviewer}.")
            continue
        if not hasattr(member, "evaluation") or member.evaluation.status != RecruitmentInterviewEvaluation.Status.SUBMITTED:
            raise ValidationError(f"Interviewer {member.interviewer} has not submitted an evaluation.")


def transition_interview_evaluation(evaluation, action, actor):
    """Submit one interviewer evaluation and advance the panel readiness state."""
    if not actor or not getattr(actor, "pk", None):
        raise ValidationError("A user is required to submit an evaluation.")
    with transaction.atomic():
        locked = (
            RecruitmentInterviewEvaluation.objects.select_for_update()
            .select_related("panel", "member__interviewer")
            .prefetch_related("panel__criteria", "lines")
            .get(pk=evaluation.pk)
        )
        if action != "submit":
            raise ValidationError("Unsupported evaluation action.")
        if locked.status != RecruitmentInterviewEvaluation.Status.DRAFT:
            raise ValidationError("Only a draft evaluation can be submitted.")
        if locked.panel.status in {
            locked.panel.Status.FINALIZED,
            locked.panel.Status.CANCELLED,
        }:
            raise ValidationError("Finalized or cancelled panels cannot accept evaluations.")
        lines_by_criterion = {line.criterion_id: line for line in locked.lines.all()}
        missing = []
        for criterion in locked.panel.criteria.all():
            line = lines_by_criterion.get(criterion.pk)
            if criterion.is_required and (
                line is None or (line.score is None and not line.score_state)
            ):
                missing.append(criterion.label)
        if missing:
            raise ValidationError("Complete required criteria before submitting: " + ", ".join(missing))
        if not locked.recommendation:
            raise ValidationError("Select a recommendation before submitting the evaluation.")
        locked.status = RecruitmentInterviewEvaluation.Status.SUBMITTED
        locked.submitted_at = timezone.now()
        locked._evaluation_status_transition = True
        locked.save(update_fields=["status", "submitted_at", "updated_at"])
        member = locked.member
        member.participation_status = member.ParticipationStatus.SUBMITTED
        member.save(update_fields=["participation_status", "updated_at"])
        panel = locked.panel
        required_members = list(panel.members.select_related("evaluation"))
        all_resolved = all(
            not member_row.is_required
            or member_row.participation_status
            in {
                member_row.ParticipationStatus.SUBMITTED,
                member_row.ParticipationStatus.SKIPPED,
                member_row.ParticipationStatus.NOT_ATTENDED,
                member_row.ParticipationStatus.EXCUSED,
            }
            for member_row in required_members
        )
        panel.status = (
            panel.Status.READY_FOR_REVIEW if all_resolved else panel.Status.WAITING_INPUTS
        )
        panel._panel_status_transition = True
        panel.save(update_fields=["status", "updated_at"])
        return locked


def transition_interview_panel(panel, action, actor, request=None):
    """Finalize or cancel a scorecard panel without changing the application stage."""
    if not actor or not getattr(actor, "pk", None):
        raise ValidationError("A user is required to transition a scorecard panel.")
    with transaction.atomic():
        locked = RecruitmentInterviewPanel.objects.select_for_update().get(pk=panel.pk)
        reason = (request.POST.get("reason", "") if request is not None else "").strip()
        if action == "finalize":
            if locked.status != RecruitmentInterviewPanel.Status.READY_FOR_REVIEW:
                raise ValidationError("A panel can only be finalized after required evaluations are submitted.")
            _panel_required_inputs_resolved(locked)
            locked.status = RecruitmentInterviewPanel.Status.FINALIZED
            locked.finalized_by = actor
            locked.finalized_at = timezone.now()
        elif action == "cancel":
            if locked.status in {
                RecruitmentInterviewPanel.Status.FINALIZED,
                RecruitmentInterviewPanel.Status.CANCELLED,
            }:
                raise ValidationError("This panel is already in a terminal state.")
            if not reason:
                raise ValidationError("A cancellation reason is required.")
            locked.status = RecruitmentInterviewPanel.Status.CANCELLED
            locked.cancel_reason = reason
        else:
            raise ValidationError("Unsupported panel action.")
        locked._panel_status_transition = True
        locked.save(update_fields=["status", "finalized_by", "finalized_at", "cancel_reason", "updated_at"])
        return locked
