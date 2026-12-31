"""HMX-parity Payroll Run and Employee Payslip transitions."""

from django.core.exceptions import ValidationError
from django.db import transaction
from django.utils import timezone

from .models import CompensationBenefit, PayrollDisbursement, PayrollRun, Payslip
from .payroll_hooks import run_payroll_hook
from .payroll_payments import prepare_payroll_disbursement, post_payroll_disbursement
from .payroll_runs import (
    _authorized_payroll_payment,
    _authorized_run,
    bypass_pending_transactions,
    check_payroll_run,
    post_generated_payroll_accrual,
    start_payroll_generation,
    start_payroll_preview,
)


def _lock_approved_compensation(run, now):
    """Lock every C&B snapshot paid by one approved run in one SQL update."""
    return CompensationBenefit.objects.filter(
        payslips__payroll_run=run,
        payroll_locked_at__isnull=True,
    ).update(
        payroll_locked_at=now,
        payroll_locked_by_run=run,
        updated_at=now,
    )


def _finalize_payslips_for_approval(run, now):
    """Finalize the approved run's payslips and lock their C&B snapshots."""
    slips = Payslip.objects.filter(payroll_run=run)
    if not slips.exists() or slips.exclude(
        status__in={Payslip.Status.GENERATED, Payslip.Status.APPROVED, Payslip.Status.FINALIZED}
    ).exists():
        raise ValidationError("Only unchanged generated payslips can be approved.")
    finalized = slips.filter(
        status__in={Payslip.Status.GENERATED, Payslip.Status.APPROVED}
    ).update(
        status=Payslip.Status.FINALIZED,
        locked=True,
        approved_at=now,
        finalized_at=now,
        updated_at=now,
    )
    locked_compensations = _lock_approved_compensation(run, now)
    return finalized, locked_compensations


@transaction.atomic
def transition_payroll_run(record, action, actor, request=None):
    run = PayrollRun.objects.select_for_update(of=("self",)).select_related("period", "payslip_type").get(pk=record.pk)
    _authorized_run(run, actor)
    now = timezone.now()

    if action in {"calculate", "mark-ready"}:
        return check_payroll_run(run, actor, mark_ready=action == "mark-ready")
    if action == "post":
        return post_generated_payroll_accrual(run, actor)
    if action == "check":
        run = check_payroll_run(run, actor, mark_ready=True)
        if run.status == PayrollRun.Status.READY:
            run.status = PayrollRun.Status.CHECKED
            run.save(update_fields=["status", "updated_at"])
        return run
    if action == "bypass":
        run = bypass_pending_transactions(
            run,
            actor,
            reason=(request.POST.get("reason", "") if request is not None else ""),
        )
        if run.status == PayrollRun.Status.READY:
            run.status = PayrollRun.Status.CHECKED
            run.save(update_fields=["status", "updated_at"])
        return run
    if action == "preview":
        return start_payroll_preview(run, actor)
    if action == "generate":
        return start_payroll_generation(run, actor)
    if action == "submit":
        if run.status != PayrollRun.Status.GENERATED:
            raise ValidationError("Only a generated Payroll Run can be submitted.")
        if run.generated_count == 0 or run.generated_count != run.employee_count:
            raise ValidationError("Generate every employee payslip before submission.")
        slips = Payslip.objects.filter(payroll_run=run)
        if slips.exclude(
            status__in={Payslip.Status.GENERATED, Payslip.Status.APPROVED, Payslip.Status.FINALIZED}
        ).exists():
            raise ValidationError("Generated payslips changed before submission.")
        slips.update(locked=True, updated_at=now)
        run.status = PayrollRun.Status.SUBMITTED
        run.approval_status = "pending"
        run.save(update_fields=["status", "approval_status", "updated_at"])
        return run
    if action == "approve":
        from .payroll_hooks import run_payroll_extension_hooks

        if run.status != PayrollRun.Status.SUBMITTED:
            raise ValidationError("Only a submitted Payroll Run can be approved.")
        run_payroll_extension_hooks("before_approve", run)
        result = run_payroll_hook("approve", run, actor)
        run.refresh_from_db()
        if run.status != PayrollRun.Status.SUBMITTED:
            raise ValidationError("Payroll status changed during approval.")
        finalized, locked_compensations = _finalize_payslips_for_approval(run, now)
        run.status = PayrollRun.Status.APPROVED
        run.approval_status = "approved"
        run.approved_at = now
        run.save(update_fields=["status", "approval_status", "approved_at", "updated_at"])
        run._workflow_audit_details = {
            **(result or {}),
            "finalized_payslips": finalized,
            "locked_compensations": locked_compensations,
        }
        return run
    if action == "reject":
        if run.status != PayrollRun.Status.SUBMITTED:
            raise ValidationError("Only a submitted Payroll Run can be rejected.")
        reason = (request.POST.get("reason", "") if request is not None else "").strip()
        if not reason:
            raise ValidationError("A rejection reason is required for Payroll Runs.")
        Payslip.objects.filter(
            payroll_run=run,
            status__in={Payslip.Status.GENERATED, Payslip.Status.APPROVED, Payslip.Status.FINALIZED},
        ).update(
            status=Payslip.Status.REJECTED,
            locked=True,
            updated_at=now,
        )
        run.status = PayrollRun.Status.REJECTED
        run.approval_status = "rejected"
        run.approval_rejection_reason = reason
        run.save(update_fields=[
            "status", "approval_status", "approval_rejection_reason", "updated_at",
        ])
        from .payroll_transactions import release_generated_payroll_sources

        release_generated_payroll_sources(run)
        return run
    if action == "finalize":
        if run.status != PayrollRun.Status.APPROVED:
            raise ValidationError("Only an approved Payroll Run can be finalized.")
        slips = Payslip.objects.filter(payroll_run=run)
        if not slips.exists() or slips.exclude(
            status__in={Payslip.Status.APPROVED, Payslip.Status.FINALIZED}
        ).exists():
            raise ValidationError("Only a fully approved Payroll Run can be finalized.")
        slips.filter(status=Payslip.Status.APPROVED).update(
            status=Payslip.Status.FINALIZED, locked=True, finalized_at=now, updated_at=now
        )
        _lock_approved_compensation(run, now)
        run.status = PayrollRun.Status.FINALIZED
        run.save(update_fields=["status", "updated_at"])
        return run
    if action == "prepare-payment":
        if run.status == PayrollRun.Status.POSTED:
            return prepare_payroll_disbursement(run, actor)
        result = run_payroll_hook("prepare_disbursement", run, actor)
        if result is None:
            raise ValidationError("Install and configure GS HR Accounting before payroll disbursement.")
        run._workflow_audit_details = {
            "disbursement_id": result.pk,
            "amount": str(result.amount),
        }
        return run
    if action == "cancel":
        if run.status == PayrollRun.Status.GENERATED:
            Payslip.objects.filter(
                payroll_run=run,
                status=Payslip.Status.GENERATED,
            ).update(status=Payslip.Status.CANCELLED, updated_at=now)
            from .payroll_transactions import release_generated_payroll_sources

            release_generated_payroll_sources(run)
        run.status = PayrollRun.Status.CANCELLED
        run.save(update_fields=["status", "updated_at"])
        return run
    raise ValidationError("Unsupported Payroll Run action.")


@transaction.atomic
def transition_payslip(record, action, actor, request=None):
    del request
    payslip = Payslip.objects.select_for_update().select_related("payroll_run").get(pk=record.pk)
    if not payslip.payroll_run_id:
        raise ValidationError("This payslip is not linked to a Payroll Run.")
    _authorized_run(payslip.payroll_run, actor)
    now = timezone.now()
    if action == "approve":
        if payslip.status != Payslip.Status.GENERATED:
            raise ValidationError("Only a generated payslip can be approved.")
        payslip.status = Payslip.Status.APPROVED
        payslip.approved_at = now
        payslip.save(update_fields=["status", "approved_at", "updated_at"])
        return payslip
    if action == "finalize":
        if payslip.status not in {Payslip.Status.GENERATED, Payslip.Status.APPROVED}:
            raise ValidationError("Only a generated or approved payslip can be finalized.")
        payslip.status = Payslip.Status.FINALIZED
        payslip.locked = True
        payslip.finalized_at = now
        payslip.save(update_fields=["status", "locked", "finalized_at", "updated_at"])
        return payslip
    raise ValidationError("Unsupported Employee Payslip action.")


@transaction.atomic
def transition_payroll_disbursement(record, action, actor, request=None):
    if action != "confirm-payment":
        raise ValidationError("Unsupported payroll disbursement action.")
    disbursement = PayrollDisbursement.objects.select_for_update().select_related("payroll_run").get(pk=record.pk)
    _authorized_payroll_payment(disbursement.payroll_run, actor)
    if disbursement.payroll_run.status == PayrollRun.Status.POSTED:
        return post_payroll_disbursement(
            disbursement,
            actor,
            payment_reference=(request.POST.get("payment_reference", "") if request is not None else ""),
        )
    result = run_payroll_hook(
        "disburse",
        disbursement,
        actor,
        payment_reference=(request.POST.get("payment_reference", "") if request is not None else ""),
    )
    if result is None:
        raise ValidationError("Install GS HR Accounting before confirming this disbursement.")
    return result
