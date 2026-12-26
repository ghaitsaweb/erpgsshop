"""Controlled recruitment stage movement for the native Candidate workspace."""

from django.core.exceptions import ValidationError
from django.db import transaction
from django.utils import timezone

from .models import Candidate, HRWorkflowAudit


_FORWARD_TRANSITIONS = {
    Candidate.Status.APPLIED: frozenset({Candidate.Status.SCREENING, Candidate.Status.REJECTED}),
    Candidate.Status.SCREENING: frozenset({Candidate.Status.INTERVIEW, Candidate.Status.REJECTED}),
    Candidate.Status.INTERVIEW: frozenset({Candidate.Status.OFFER, Candidate.Status.REJECTED}),
    Candidate.Status.OFFER: frozenset({Candidate.Status.HIRED, Candidate.Status.REJECTED}),
    Candidate.Status.HIRED: frozenset(),
    Candidate.Status.REJECTED: frozenset(),
}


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
        previous_status = locked.status
        if target_status == previous_status:
            raise ValidationError("The candidate is already in that recruitment stage.")
        if target_status not in _FORWARD_TRANSITIONS.get(previous_status, frozenset()):
            raise ValidationError(
                {"status": "That recruitment stage is not available from the candidate's current stage."}
            )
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
