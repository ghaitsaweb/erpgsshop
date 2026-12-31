"""Company and period scoped payroll readiness checks.

Each check is an aggregate or EXISTS query. The employee cohort is never
materialized in a request, so query count and memory do not grow per employee.
"""

from collections import defaultdict
from decimal import Decimal

from django.core.exceptions import ValidationError
from django.db import transaction
from django.db.models import Count, Exists, OuterRef, Q, Subquery, Sum
from django.utils import timezone

from core.models import Attendance, Employee
from modules.finance.access import ACCOUNTING_MANAGER, ACCOUNTING_SUPER_USER
from modules.organization.context import access_scope

from .access import FULL_HR_GROUPS, PAYROLL_ADMIN
from .models import (
    ApprovalStatus,
    AttendanceChangeRequest,
    BonusPayslipLine,
    CompensationBenefit,
    EmploymentContract,
    LeaveRequest,
    LeaveEncashment,
    OvertimeRequest,
    OvertimeRequestLine,
    PayrollPeriod,
    PayrollAccountingEvent,
    PayrollRun,
    PayrollRunChecklistItem,
    PayrollRunPreviewComponent,
    PayrollRunPreviewLine,
    PayrollRunPreviewVariable,
    Payslip,
    PayslipLine,
    PayslipVariableLine,
    SalaryComponent,
)


BYPASSABLE_PENDING_CHECK_CODES = frozenset({"attendance", "overtime", "leave"})


def _authorized_run(run, actor):
    if actor.is_superuser:
        return
    if not actor.groups.filter(name__in=FULL_HR_GROUPS | {PAYROLL_ADMIN}).exists():
        raise ValidationError("Only HR or payroll managers can check a payroll run.")
    if run.company_id not in access_scope(actor)[0]:
        raise ValidationError("The payroll run is outside your company scope.")


PAYROLL_PAYMENT_OPERATOR_GROUPS = {
    PAYROLL_ADMIN,
    ACCOUNTING_MANAGER,
    ACCOUNTING_SUPER_USER,
}


def _authorized_payroll_payment(run, actor):
    """Enforce HMX's payment-posting boundary separately from run access."""
    if actor.is_superuser:
        return
    if not actor.groups.filter(name__in=PAYROLL_PAYMENT_OPERATOR_GROUPS).exists():
        raise ValidationError(
            "Only Payroll Admins or Accounting Managers can confirm payroll payments."
        )
    if run.company_id not in access_scope(actor)[0]:
        raise ValidationError("The payroll payment is outside your company scope.")


def payroll_run_dates(run):
    period_line_id = getattr(run, "period_line_id", None)
    if period_line_id:
        if run.period_line.period_id != run.period_id:
            raise ValidationError("Payroll period line must belong to the selected payroll period.")
        return run.period_line.date_start, run.period_line.date_end
    period = getattr(run, "period", None)
    if period is not None:
        return period.date_start, period.date_end
    return run.date_start, run.date_end


def _cohort(run):
    date_start, date_end = payroll_run_dates(run)
    cohort = Employee.objects.filter(
        company_id=run.company_id,
        join_date__lte=date_end,
    ).filter(Q(status=Employee.Status.ACTIVE) | Q(inactive_date__gte=date_start))
    if run.selection_mode == PayrollRun.SelectionMode.EMPLOYEE:
        cohort = cohort.filter(pk__in=run.selected_employees.values("pk"))
    elif run.selection_mode == PayrollRun.SelectionMode.DEPARTMENT:
        cohort = cohort.filter(department_record_id__in=run.selected_departments.values("pk"))
    elif run.selection_mode == PayrollRun.SelectionMode.JOB_POSITION:
        cohort = cohort.filter(job_position_id__in=run.selected_job_positions.values("pk"))
    elif run.selection_mode == PayrollRun.SelectionMode.EMPLOYEE_TAG:
        cohort = cohort.filter(categories__in=run.selected_employee_categories.values("pk")).distinct()
    return cohort.order_by()


def _check_counts(run):
    """Return fixed-size checklist facts for one company and payroll period."""
    period = run.period
    date_start, date_end = payroll_run_dates(run)
    if period.company_id != run.company_id:
        raise ValidationError("Payroll period and run must belong to the same company.")
    if date_end < date_start:
        raise ValidationError("Payroll period dates are invalid.")
    if not period.date_start <= period.cutoff_date <= period.date_end:
        raise ValidationError("Payroll cut-off date must be inside the payroll period.")
    cohort = _cohort(run)
    cohort_ids = cohort.values("pk")
    employee_count = cohort.count()
    partial_employment = cohort.filter(
        Q(join_date__gt=date_start)
        | Q(inactive_date__isnull=False, inactive_date__lt=date_end)
    ).count()
    contract_scope = EmploymentContract.objects.filter(
        employee_id=OuterRef("pk"),
        status=EmploymentContract.Status.ACTIVE,
        start_date__lte=date_end,
    ).filter(Q(end_date__isnull=True) | Q(end_date__gte=date_start)).order_by()
    missing_contract = cohort.annotate(eligible=Exists(contract_scope)).filter(eligible=False).count()
    snapshot_scope = CompensationBenefit.objects.filter(
        employee_id=OuterRef("pk"),
        contract__status=EmploymentContract.Status.ACTIVE,
        contract__start_date__lte=date_end,
        effective_date__lte=date_end,
        status=ApprovalStatus.APPROVED,
    ).filter(Q(contract__end_date__isnull=True) | Q(contract__end_date__gte=date_start)).order_by()
    missing_snapshot = cohort.annotate(eligible=Exists(snapshot_scope)).filter(eligible=False).count()
    midperiod_compensation = CompensationBenefit.objects.filter(
        employee_id__in=cohort_ids,
        employee__join_date__lte=date_start,
        status=ApprovalStatus.APPROVED,
        effective_date__gt=date_start,
        effective_date__lte=date_end,
    ).order_by().count()
    pending_attendance = AttendanceChangeRequest.objects.filter(
        employee_id__in=cohort_ids,
        attendance_date__range=(date_start, date_end),
        status=ApprovalStatus.SUBMITTED,
    ).order_by().count()
    overtime_scope = OvertimeRequestLine.objects.filter(
        employee_id__in=cohort_ids,
        date__range=(date_start, date_end),
    )
    pending_overtime = overtime_scope.filter(
        request__status=OvertimeRequest.Status.WAITING_APPROVAL,
    ).order_by().values("request_id").distinct().count()
    pending_leave = LeaveRequest.objects.filter(
        employee_id__in=cohort_ids,
        start_date__lte=date_end,
        end_date__gte=date_start,
        status=LeaveRequest.Status.SUBMITTED,
    ).order_by().count()
    approved_unpaid_or_unknown_leave = LeaveRequest.objects.filter(
        employee_id__in=cohort_ids,
        start_date__lte=date_end,
        end_date__gte=date_start,
        status=LeaveRequest.Status.APPROVED,
    ).filter(Q(leave_type_record__isnull=True) | Q(leave_type_record__paid=False)).order_by().count()
    approved_overtime = OvertimeRequest.objects.filter(
        status__in={OvertimeRequest.Status.APPROVED, OvertimeRequest.Status.ACTUAL_RECORDED},
    ).filter(
        Q(
            lines__employee_id__in=cohort_ids,
            lines__date__range=(date_start, date_end),
        )
        | Q(
            lines__isnull=True,
            employee_id__in=cohort_ids,
            overtime_date__range=(date_start, date_end),
        )
    ).order_by().values("pk").distinct().count()
    attendance_exceptions = Attendance.objects.filter(
        employee_id__in=cohort_ids,
        attendance_date__range=(date_start, date_end),
        status__in=[Attendance.Status.ABSENT, Attendance.Status.SICK, Attendance.Status.LEAVE],
    ).order_by().count()
    unassigned_encashments = LeaveEncashment.objects.filter(
        employee_id__in=cohort_ids,
        request_date__range=(date_start, date_end),
        status=LeaveEncashment.Status.APPROVED,
    ).order_by().count()
    duplicate_payslips = (
        Payslip.objects.filter(
            employee_id__in=cohort_ids,
            period_start=date_start,
            period_end=date_end,
            is_final_computation=True,
        )
        .exclude(status__in={Payslip.Status.CANCELLED, Payslip.Status.REJECTED})
        .order_by()
        .values("employee_id")
        .distinct()
        .count()
    )
    return employee_count, [
        ("cohort", "Employees in Scope", "blocking", 0 if employee_count else 1, f"{employee_count} employee(s) in scope."),
        ("period", "Open Payroll Period", "blocking", 0 if (
            period.status == PayrollPeriod.Status.OPEN
            and (not run.period_line_id or run.period_line.status == run.period_line.Status.OPEN)
        ) else 1,
         "Period is open." if (
             period.status == PayrollPeriod.Status.OPEN
             and (not run.period_line_id or run.period_line.status == run.period_line.Status.OPEN)
         ) else "Open the payroll period and selected monthly period before calculation."),
        ("partial_employment", "Partial-Period Employment", "warning", partial_employment,
         f"{partial_employment} employee(s) will have legacy contract basic salary prorated."),
        ("contract", "Active Contract", "blocking", missing_contract,
         f"{missing_contract} employee(s) have no active contract overlapping the payroll period."),
        ("compensation", "Approved Compensation Snapshot", "blocking", missing_snapshot,
         f"{missing_snapshot} employee(s) have no approved compensation snapshot effective in the payroll period."),
        ("midperiod_compensation", "Mid-Period Compensation Changes", "blocking", midperiod_compensation,
         f"{midperiod_compensation} compensation change(s) need prorated payroll."),
        ("attendance", "Pending Attendance Changes", "blocking", pending_attendance,
         f"{pending_attendance} attendance change request(s) are awaiting approval."),
        ("overtime", "Pending Overtime", "blocking", pending_overtime,
         f"{pending_overtime} overtime request(s) are awaiting approval."),
        ("leave", "Pending Leave", "blocking", pending_leave,
         f"{pending_leave} leave request(s) are awaiting approval."),
        ("unpaid_leave", "Unpaid or Unclassified Leave", "blocking", approved_unpaid_or_unknown_leave,
         f"{approved_unpaid_or_unknown_leave} approved leave request(s) need a payroll deduction or classification."),
        ("approved_overtime", "Overtime Ready to Recompute/Close", "blocking", approved_overtime,
         f"{approved_overtime} overtime request(s) still need recompute or closing."),
        ("absence", "Attendance Exceptions", "blocking", attendance_exceptions,
         f"{attendance_exceptions} non-present attendance day(s) need payroll valuation."),
        ("encashment_assignment", "Unassigned Encashments", "blocking", unassigned_encashments,
         f"{unassigned_encashments} approved encashment(s) are not assigned to payroll."),
        ("duplicate_payslip", "Closed Payroll Period", "blocking", duplicate_payslips,
         f"{duplicate_payslips} employee(s) already have a final computation payslip for this period."),
    ]


def _pending_transaction_ids(run):
    """Return the exact, period-bounded records covered by a payroll bypass."""
    date_start, date_end = payroll_run_dates(run)
    cohort_ids = _cohort(run).values("pk")
    attendance_ids = list(
        AttendanceChangeRequest.objects.filter(
            employee_id__in=cohort_ids,
            attendance_date__range=(date_start, date_end),
            status=ApprovalStatus.SUBMITTED,
        ).order_by("pk").values_list("pk", flat=True)
    )
    overtime_ids = list(
        OvertimeRequest.objects.filter(
            lines__employee_id__in=cohort_ids,
            lines__date__range=(date_start, date_end),
            status=OvertimeRequest.Status.WAITING_APPROVAL,
        ).order_by("pk").values_list("pk", flat=True).distinct()
    )
    leave_ids = list(
        LeaveRequest.objects.filter(
            employee_id__in=cohort_ids,
            start_date__lte=date_end,
            end_date__gte=date_start,
            status=LeaveRequest.Status.SUBMITTED,
        ).order_by("pk").values_list("pk", flat=True)
    )
    return {"attendance": attendance_ids, "overtime": overtime_ids, "leave": leave_ids}


def _valid_bypass_codes(run):
    if not run.pending_transaction_bypass or not isinstance(run.pending_transaction_bypass_snapshot, dict):
        return set()
    current = _pending_transaction_ids(run)
    snapshot = run.pending_transaction_bypass_snapshot
    return {
        code for code in BYPASSABLE_PENDING_CHECK_CODES
        if snapshot.get(code, {}).get("record_ids")
        and snapshot[code]["record_ids"] == current[code]
    }


def _save_checks(run, checks, now, *, ignored_blocking_codes=frozenset()):
    items = [
        PayrollRunChecklistItem(
            run=run,
            code=code,
            name=name,
            severity=severity,
            state=(
                PayrollRunChecklistItem.State.PASSED
                if not affected
                else PayrollRunChecklistItem.State.FAILED
                if severity == "blocking"
                else PayrollRunChecklistItem.State.WARNING
            ),
            affected_count=affected,
            message=message,
            checked_at=now,
            updated_at=now,
        )
        for code, name, severity, affected, message in checks
    ]
    PayrollRunChecklistItem.objects.bulk_create(
        items,
        update_conflicts=True,
        unique_fields=["run", "code"],
        update_fields=["name", "severity", "state", "affected_count", "message", "checked_at", "updated_at"],
    )
    return sum(
        1 for code, _name, severity, affected, _message in checks
        if severity == "blocking" and affected and code not in ignored_blocking_codes
    )


@transaction.atomic
def check_payroll_run(record, actor, *, mark_ready=False):
    run = PayrollRun.objects.select_for_update().select_related("period").get(pk=record.pk)
    _authorized_run(run, actor)
    allowed = {PayrollRun.Status.DRAFT, PayrollRun.Status.CALCULATING, PayrollRun.Status.FAILED}
    if run.status not in allowed:
        raise ValidationError("This payroll run cannot be checked in its current status.")
    employee_count, checks = _check_counts(run)
    now = timezone.now()
    blocking_count = _save_checks(run, checks, now, ignored_blocking_codes=_valid_bypass_codes(run))
    run.checklist_checked_at = now
    run.checklist_blocking_count = blocking_count
    run.employee_count = employee_count
    run.status = PayrollRun.Status.READY if mark_ready and not blocking_count else PayrollRun.Status.CALCULATING
    run.processing_error = ""
    run.save(update_fields=[
        "checklist_checked_at", "checklist_blocking_count", "employee_count",
        "status", "processing_error", "updated_at",
    ])
    run._workflow_audit_details = {
        "checklist_blocking_count": blocking_count,
        "checklist_checked_at": now.isoformat(),
    }
    return run


@transaction.atomic
def bypass_pending_transactions(record, actor, *, reason):
    run = PayrollRun.objects.select_for_update().select_related("period").get(pk=record.pk)
    _authorized_run(run, actor)
    if run.status not in {PayrollRun.Status.CALCULATING, PayrollRun.Status.FAILED}:
        raise ValidationError("Run the payroll checklist before bypassing pending transactions.")
    reason = (reason or "").strip()
    if len(reason) < 12:
        raise ValidationError("Enter a specific bypass reason of at least 12 characters.")

    pending = _pending_transaction_ids(run)
    snapshot = {
        code: {"record_ids": ids, "record_count": len(ids)}
        for code, ids in pending.items() if ids
    }
    if not snapshot:
        raise ValidationError("There are no pending attendance, overtime, or leave approvals to bypass.")
    now = timezone.now()
    run.pending_transaction_bypass = True
    run.pending_transaction_bypass_reason = reason
    run.pending_transaction_bypassed_by = actor
    run.pending_transaction_bypassed_at = now
    run.pending_transaction_bypass_snapshot = snapshot
    run.save(update_fields=[
        "pending_transaction_bypass", "pending_transaction_bypass_reason",
        "pending_transaction_bypassed_by", "pending_transaction_bypassed_at",
        "pending_transaction_bypass_snapshot", "updated_at",
    ])
    return check_payroll_run(run, actor, mark_ready=True)


def _effective_compensations(employee_ids, run):
    date_start, date_end = payroll_run_dates(run)
    latest = (
        CompensationBenefit.objects.filter(
            employee_id=OuterRef("pk"),
            status=ApprovalStatus.APPROVED,
            effective_date__lte=date_end,
            contract__status=EmploymentContract.Status.ACTIVE,
            contract__start_date__lte=date_end,
        )
        .filter(Q(contract__end_date__isnull=True) | Q(contract__end_date__gte=date_start))
        .order_by("-effective_date", "-pk")
        .values("pk")[:1]
    )
    selected = dict(
        Employee.objects.filter(pk__in=employee_ids)
        .annotate(compensation_pk=Subquery(latest))
        .values_list("pk", "compensation_pk")
    )
    snapshots = CompensationBenefit.objects.filter(
        pk__in=[pk for pk in selected.values() if pk is not None]
    ).select_related("contract__salary_package").in_bulk()
    return {employee_id: snapshots.get(snapshot_pk) for employee_id, snapshot_pk in selected.items()}


def _waiting_encashments(employee_ids, run):
    date_start, date_end = payroll_run_dates(run)
    return {
        row["employee_id"]: row["total"]
        for row in LeaveEncashment.objects.filter(
            employee_id__in=employee_ids,
            request_date__range=(date_start, date_end),
            status=LeaveEncashment.Status.WAITING_FOR_PAYROLL,
        ).order_by().values("employee_id").annotate(total=Sum("amount"))
    }


def _payable_overtime(employee_ids, run):
    date_start, date_end = payroll_run_dates(run)
    return {
        row["employee_id"]: row["total"]
        for row in OvertimeRequestLine.objects.filter(
            employee_id__in=employee_ids,
            date__range=(date_start, date_end),
            request__status=OvertimeRequest.Status.DONE,
            request__applied_to=OvertimeRequest.AppliedTo.PAYSLIP,
        ).order_by().values("employee_id").annotate(total=Sum("overtime_fee"))
    }


@transaction.atomic
def start_payroll_preview(record, actor, *, schedule=True):
    run = (
        PayrollRun.objects.select_for_update(of=("self",))
        .select_related("period", "period_line")
        .get(pk=record.pk)
    )
    _authorized_run(run, actor)
    if run.status not in {PayrollRun.Status.READY, PayrollRun.Status.CHECKED}:
        raise ValidationError("Only a checked payroll run can build a preview.")
    employee_count, checks = _check_counts(run)
    if employee_count != run.employee_count or any(severity == "blocking" and affected for _, _, severity, affected, _ in checks):
        raise ValidationError("Payroll inputs changed or checks are blocking; create a new checked run.")
    if run.preview_lines.exists():
        date_start, date_end = payroll_run_dates(run)
        complete_reusable_preview = (
            run.preview_count == employee_count
            and employee_count > 0
            and run.preview_blocking_count == 0
            and run.generated_count == 0
            and (run.preview_period_start, run.preview_period_end) == (date_start, date_end)
            and run.preview_lines.filter(
                state=PayrollRunPreviewLine.State.READY,
            ).count() == employee_count
            and not Payslip.objects.filter(payroll_run=run).exists()
        )
        if not complete_reusable_preview:
            raise ValidationError("This run already contains incomplete or stale preview rows.")
        run.status = PayrollRun.Status.PREVIEWED
        run.processing_error = ""
        run.save(update_fields=["status", "processing_error", "updated_at"])
        return run
    from .payroll_hooks import run_payroll_extension_hooks

    run_payroll_extension_hooks("pre_preview", run)
    run.status = PayrollRun.Status.PREVIEWING
    run.processing_error = ""
    run.preview_period_start, run.preview_period_end = payroll_run_dates(run)
    run.save(update_fields=["status", "processing_error", "preview_period_start", "preview_period_end", "updated_at"])
    if schedule:
        from .tasks import process_payroll_preview_task
        transaction.on_commit(lambda: process_payroll_preview_task.delay(run.pk))
    return run


@transaction.atomic
def process_payroll_preview_batch(run_id, *, batch_size=200, schedule_next=True):
    if not 1 <= batch_size <= 500:
        raise ValueError("Payroll preview batch size must be between 1 and 500.")
    run = PayrollRun.objects.select_for_update(of=("self",)).select_related(
        "period", "period_line", "payslip_type"
    ).get(pk=run_id)
    if run.status != PayrollRun.Status.PREVIEWING:
        return False
    if payroll_run_dates(run) != (run.preview_period_start, run.preview_period_end):
        raise ValidationError("The payroll period changed after preview started.")
    employee_ids = list(
        _cohort(run).filter(pk__gt=run.preview_cursor)
        .order_by("pk").values_list("pk", flat=True)[:batch_size]
    )
    if not employee_ids:
        if run.preview_count != run.employee_count:
            raise ValidationError("The payroll employee scope changed while the preview was running.")
        run.status = PayrollRun.Status.PREVIEWED
        run.previewed_at = timezone.now()
        run.save(update_fields=["status", "previewed_at", "updated_at"])
        return False
    snapshots = _effective_compensations(employee_ids, run)
    encashments = _waiting_encashments(employee_ids, run)
    overtime = _payable_overtime(employee_ids, run)
    from .payroll_engine import build_payroll_batch

    calculated = build_payroll_batch(run, employee_ids, snapshots, encashments, overtime)
    lines = []
    gross_total = deduction_total = contribution_total = net_total = Decimal("0.00")
    blocked = 0
    for employee_id in employee_ids:
        snapshot = snapshots.get(employee_id)
        result = calculated[employee_id]
        basic = result["basic"]
        deduction = result["deductions"]
        encashment = encashments.get(employee_id, Decimal("0.00"))
        overtime_amount = overtime.get(employee_id, Decimal("0.00"))
        gross = result["gross"]
        allowance = result["earnings"] - basic
        net = result["net"]
        issue = "; ".join(result["issues"])[:255]
        if issue:
            blocked += 1
        else:
            gross_total += gross
            deduction_total += deduction
            contribution_total += result["contributions"]
            net_total += net
        lines.append(PayrollRunPreviewLine(
            run=run,
            employee_id=employee_id,
            compensation=snapshot,
            basic_salary=basic,
            allowance_amount=allowance,
            encashment_amount=encashment,
            overtime_amount=overtime_amount,
            deduction_amount=deduction,
            gross_amount=gross,
            net_amount=net,
            state=PayrollRunPreviewLine.State.BLOCKED if issue else PayrollRunPreviewLine.State.READY,
            issue=issue,
        ))
    created_lines = PayrollRunPreviewLine.objects.bulk_create(lines)
    created_by_employee = {line.employee_id: line for line in created_lines}
    component_rows = []
    variable_rows = []
    for employee_id in employee_ids:
        preview_line = created_by_employee[employee_id]
        for payload in calculated[employee_id]["components"]:
            component_rows.append(PayrollRunPreviewComponent(
                preview_line=preview_line,
                employee_id=employee_id,
                component=payload["component"],
                sequence=payload["sequence"],
                component_code=payload["component_code"],
                name=payload["name"],
                line_group=payload["line_group"],
                component_category=payload["component_category"],
                payslip_category=payload["payslip_category"],
                contribution_category=payload["contribution_category"],
                show_on_printout=payload["show_on_printout"],
                is_employer_borne=payload["is_employer_borne"],
                source_model=payload["source_model"],
                source_id=payload["source_id"],
                quantity=payload["quantity"],
                rate=payload["rate"],
                amount=payload["amount"],
                calculation_trace=payload["calculation_trace"],
            ))
        for payload in calculated[employee_id]["variables"]:
            variable_rows.append(PayrollRunPreviewVariable(
                preview_line=preview_line,
                variable=payload["variable"],
                sequence=payload["sequence"],
                code=payload["code"],
                name=payload["name"],
                variable_kind=payload["variable_kind"],
                source_type=payload["source_type"],
                unit=payload["unit"],
                value=payload["value"],
                hours=payload["hours"],
                amount=payload["amount"],
                visible_in_payslip=payload["visible_in_payslip"],
                calculation_trace=payload["calculation_trace"],
            ))
    PayrollRunPreviewComponent.objects.bulk_create(component_rows)
    PayrollRunPreviewVariable.objects.bulk_create(variable_rows)
    run.preview_cursor = employee_ids[-1]
    run.preview_count += len(lines)
    run.preview_blocking_count += blocked
    run.gross_amount += gross_total
    run.deduction_amount += deduction_total
    run.contribution_amount += contribution_total
    run.net_amount += net_total
    update_fields = [
        "preview_cursor", "preview_count", "preview_blocking_count", "gross_amount",
        "deduction_amount", "contribution_amount", "net_amount", "updated_at",
    ]
    more = len(employee_ids) == batch_size
    if not more:
        if run.preview_count != run.employee_count:
            raise ValidationError("The payroll employee scope changed while the preview was running.")
        run.status = PayrollRun.Status.PREVIEWED
        run.previewed_at = timezone.now()
        update_fields += ["status", "previewed_at"]
    run.save(update_fields=update_fields)
    if more and schedule_next:
        from .tasks import process_payroll_preview_task
        transaction.on_commit(lambda: process_payroll_preview_task.apply_async(args=[run.pk], countdown=1))
    return more


@transaction.atomic
def start_payroll_generation(record, actor, *, schedule=True):
    run = (
        PayrollRun.objects.select_for_update(of=("self",))
        .select_related("period", "period_line")
        .get(pk=record.pk)
    )
    _authorized_run(run, actor)
    if run.status != PayrollRun.Status.PREVIEWED or run.preview_blocking_count:
        raise ValidationError("A complete preview without blocked employees is required.")
    if run.preview_count != run.employee_count or run.preview_count == 0:
        raise ValidationError("The payroll preview is incomplete.")
    if payroll_run_dates(run) != (run.preview_period_start, run.preview_period_end):
        raise ValidationError("The payroll period changed after preview.")
    employee_count, checks = _check_counts(run)
    if employee_count != run.preview_count or any(severity == "blocking" and affected for _, _, severity, affected, _ in checks):
        raise ValidationError("Payroll inputs changed or checks are blocking; generation cannot start.")
    run.status = PayrollRun.Status.GENERATING
    run.processing_error = ""
    run.save(update_fields=["status", "processing_error", "updated_at"])
    if schedule:
        from .tasks import process_payroll_generation_task
        transaction.on_commit(lambda: process_payroll_generation_task.delay(run.pk))
    return run


@transaction.atomic
def process_payroll_generation_batch(run_id, *, batch_size=200, schedule_next=True):
    if not 1 <= batch_size <= 500:
        raise ValueError("Payroll generation batch size must be between 1 and 500.")
    run = PayrollRun.objects.select_for_update(of=("self",)).select_related(
        "period", "period_line", "payslip_type"
    ).get(pk=run_id)
    if run.status != PayrollRun.Status.GENERATING:
        return False
    # All runs for one period serialize here, including duplicate checks.
    PayrollPeriod.objects.select_for_update().get(pk=run.period_id)
    if run.period.status != PayrollPeriod.Status.OPEN or (
        run.period_line_id and run.period_line.status != run.period_line.Status.OPEN
    ) or payroll_run_dates(run) != (run.preview_period_start, run.preview_period_end):
        raise ValidationError("The payroll period changed after preview.")
    lines = list(
        PayrollRunPreviewLine.objects.filter(
            run=run, pk__gt=run.generation_cursor,
        ).order_by("pk")[:batch_size]
    )
    if not lines:
        if run.generated_count != run.preview_count:
            raise ValidationError("The generated payslip count does not match the preview.")
        run.status = PayrollRun.Status.GENERATED
        run.generated_at = timezone.now()
        run.save(update_fields=["status", "generated_at", "updated_at"])
        return False
    if any(line.state != PayrollRunPreviewLine.State.READY for line in lines):
        raise ValidationError("A blocked payroll preview line cannot generate a payslip.")
    employee_ids = [line.employee_id for line in lines]
    date_start, date_end = payroll_run_dates(run)
    current_scope = set(_cohort(run).filter(pk__in=employee_ids).values_list("pk", flat=True))
    if current_scope != set(employee_ids):
        raise ValidationError("An employee's payroll scope changed after preview.")
    current_snapshots = _effective_compensations(employee_ids, run)
    if any(
        (snapshot := current_snapshots.get(line.employee_id)) is None
        or snapshot.pk != line.compensation_id
        or (run.previewed_at and snapshot.updated_at > run.previewed_at)
        for line in lines
    ):
        raise ValidationError("A compensation snapshot changed after payroll preview.")
    if CompensationBenefit.objects.filter(
        employee_id__in=employee_ids,
        employee__join_date__lte=date_start,
        status=ApprovalStatus.APPROVED,
        effective_date__gt=date_start,
        effective_date__lte=date_end,
    ).exists():
        raise ValidationError("A mid-period compensation change needs payroll proration.")
    if AttendanceChangeRequest.objects.filter(
        employee_id__in=employee_ids,
        attendance_date__range=(date_start, date_end),
        status=ApprovalStatus.SUBMITTED,
    ).exists() or OvertimeRequestLine.objects.filter(
        employee_id__in=employee_ids,
        date__range=(date_start, date_end),
        request__status__in={
            OvertimeRequest.Status.WAITING_APPROVAL,
            OvertimeRequest.Status.APPROVED,
            OvertimeRequest.Status.ACTUAL_RECORDED,
        },
    ).exists() or LeaveRequest.objects.filter(
        employee_id__in=employee_ids,
        start_date__lte=date_end,
        end_date__gte=date_start,
    ).filter(
        Q(status=LeaveRequest.Status.SUBMITTED)
        | Q(status=LeaveRequest.Status.APPROVED, leave_type_record__isnull=True)
        | Q(status=LeaveRequest.Status.APPROVED, leave_type_record__paid=False)
    ).exists() or Attendance.objects.filter(
        employee_id__in=employee_ids,
        attendance_date__range=(date_start, date_end),
        status__in=[Attendance.Status.ABSENT, Attendance.Status.SICK, Attendance.Status.LEAVE],
    ).exists() or LeaveEncashment.objects.filter(
        employee_id__in=employee_ids,
        request_date__range=(date_start, date_end),
        status=LeaveEncashment.Status.APPROVED,
    ).exists():
        raise ValidationError("A payroll-affecting HR record changed after preview.")
    existing_final = Payslip.objects.filter(
        employee_id__in=employee_ids,
        company_id=run.company_id,
        period_start=date_start,
        period_end=date_end,
        is_final_computation=True,
    ).exclude(status__in={Payslip.Status.CANCELLED, Payslip.Status.REJECTED}).exclude(
        payroll_run=run,
    ).exists()
    if existing_final:
        raise ValidationError("This payroll period is already closed by a final computation payslip.")
    waiting = list(
        LeaveEncashment.objects.select_for_update().filter(
            employee_id__in=employee_ids,
            request_date__range=(date_start, date_end),
            status=LeaveEncashment.Status.WAITING_FOR_PAYROLL,
        ).order_by("employee_id", "pk")
    )
    by_employee = defaultdict(lambda: Decimal("0.00"))
    for encashment in waiting:
        by_employee[encashment.employee_id] += encashment.amount
    if any(by_employee[line.employee_id] != line.encashment_amount for line in lines):
        raise ValidationError("Leave encashments changed after the payroll preview.")
    overtime = _payable_overtime(employee_ids, run)
    if any(overtime.get(line.employee_id, Decimal("0.00")) != line.overtime_amount for line in lines):
        raise ValidationError("Completed Overtime changed after the payroll preview.")
    now = timezone.now()
    preview_components = defaultdict(list)
    for component_line in PayrollRunPreviewComponent.objects.filter(
        preview_line_id__in=[line.pk for line in lines]
    ).select_related("component").order_by("preview_line_id", "sequence", "pk"):
        preview_components[component_line.preview_line_id].append(component_line)
    preview_variables = defaultdict(list)
    for variable_line in PayrollRunPreviewVariable.objects.filter(
        preview_line_id__in=[line.pk for line in lines]
    ).select_related("variable").order_by("preview_line_id", "sequence", "pk"):
        preview_variables[variable_line.preview_line_id].append(variable_line)
    from .payroll_transactions import lock_payroll_sources

    transaction_sources = lock_payroll_sources(
        run,
        [row for component_rows in preview_components.values() for row in component_rows],
    )
    bonus_source_model = BonusPayslipLine._meta.label_lower
    bonus_component_rows = [
        component_line
        for component_rows in preview_components.values()
        for component_line in component_rows
        if component_line.source_model == bonus_source_model and component_line.source_id
    ]
    bonus_sources = {
        row.pk: row
        for row in BonusPayslipLine.objects.select_for_update().filter(
            pk__in=[component.source_id for component in bonus_component_rows],
        ).select_related("bonus_payslip")
    }
    for component_line in bonus_component_rows:
        bonus_line = bonus_sources.get(component_line.source_id)
        if (
            bonus_line is None
            or bonus_line.payroll_run_id is not None
            or not bonus_line.active
            or bonus_line.eligibility_result != BonusPayslipLine.Eligibility.ELIGIBLE
            or bonus_line.bonus_amount != component_line.amount
            or bonus_line.currency != run.currency
            or bonus_line.bonus_payslip.currency != run.currency
            or not date_start <= bonus_line.bonus_payslip.payment_date <= date_end
        ):
            raise ValidationError("A Bonus Payslip line changed after payroll preview.")
    employee_snapshots = {
        row["id"]: row
        for row in Employee.objects.filter(pk__in=employee_ids).values(
            "id", "company_id", "department_record_id", "job_position_id"
        )
    }
    is_flexible_run = bool(run.payslip_type_id and run.payslip_type.is_flexible)
    closes_period = bool(run.is_final_computation if is_flexible_run else run.final_run)
    reference_ids_by_employee = defaultdict(list)
    reference_gross_by_employee = defaultdict(lambda: Decimal("0.00"))
    if closes_period:
        prior_payslips = Payslip.objects.filter(
            employee_id__in=employee_ids,
            company_id=run.company_id,
            period_start=date_start,
            period_end=date_end,
            is_final_computation=False,
        ).exclude(
            status__in={Payslip.Status.CANCELLED, Payslip.Status.REJECTED},
        ).exclude(payroll_run=run).order_by("employee_id", "pk")
        prior_ids = []
        for prior in prior_payslips.only("pk", "employee_id"):
            reference_ids_by_employee[prior.employee_id].append(prior.pk)
            prior_ids.append(prior.pk)
        for row in PayslipLine.objects.filter(
            payslip_id__in=prior_ids,
            payslip_category=SalaryComponent.PayslipCategory.INCOME,
        ).filter(
            Q(
                salary_component__taxable=True,
                component_category__in={"basic", "allowance", "other", "contribution", "others"},
            )
            | Q(salary_component__isnull=True, component_code__in={"BASIC", "BASIC_SALARY"})
        ).order_by().values("employee_id").annotate(total=Sum("amount")):
            reference_gross_by_employee[row["employee_id"]] = row["total"] or Decimal("0.00")
    payslip_rows = []
    for line in lines:
        snapshot = current_snapshots[line.employee_id]
        components = preview_components[line.pk]
        earnings = sum((row.amount for row in components if row.line_group == PayslipLine.LineGroup.EARNING), Decimal("0"))
        deductions = sum((
            row.amount for row in components
            if row.line_group in {PayslipLine.LineGroup.DEDUCTION, PayslipLine.LineGroup.TAX}
            and not row.is_employer_borne
        ), Decimal("0"))
        contributions = sum((
            row.amount for row in components
            if row.line_group == PayslipLine.LineGroup.CONTRIBUTION or row.is_employer_borne
        ), Decimal("0"))
        gross = earnings + contributions
        employee_snapshot = employee_snapshots[line.employee_id]
        salary_package_id = run.salary_package_id or (
            snapshot.contract.salary_package_id if snapshot.contract_id else None
        )
        payslip_rows.append(Payslip(
            employee_id=line.employee_id,
            contract_id=snapshot.contract_id,
            payroll_run=run,
            company_id=employee_snapshot["company_id"],
            department_id=employee_snapshot["department_record_id"],
            job_position_id=employee_snapshot["job_position_id"],
            payslip_type_id=run.payslip_type_id,
            period_id=run.period_id,
            compensation_id=snapshot.pk,
            salary_package_id=salary_package_id,
            number=f"PS-{run.pk}-{line.employee_id}",
            period_start=date_start,
            period_end=date_end,
            payment_date=run.payment_date,
            currency=run.currency,
            currency_snapshot={"code": run.currency, "decimal_places": 2},
            final_run=run.final_run,
            is_flexible=is_flexible_run,
            is_final_computation=closes_period,
            flexible_gross_amount=reference_gross_by_employee[line.employee_id],
            basic_salary=line.basic_salary,
            allowances=earnings - line.basic_salary,
            deductions=deductions,
            employer_contributions=contributions,
            net_salary=earnings - deductions,
            generated_at=now,
            calculation_trace={"preview_line_id": line.pk, "engine": "payroll_engine_v1"},
            status=Payslip.Status.GENERATED,
        ))
    created_payslips = Payslip.objects.bulk_create(payslip_rows)
    reference_through = Payslip.payslip_references.through
    reference_rows = []
    for payslip in created_payslips:
        reference_rows.extend(
            reference_through(from_payslip_id=payslip.pk, to_payslip_id=reference_id)
            for reference_id in reference_ids_by_employee[payslip.employee_id]
        )
    if reference_rows:
        reference_through.objects.bulk_create(reference_rows, ignore_conflicts=True)
    payslips_by_employee = {payslip.employee_id: payslip for payslip in created_payslips}
    preview_by_employee = {line.employee_id: line for line in lines}
    payslip_component_rows = []
    payslip_variable_rows = []
    for employee_id, payslip in payslips_by_employee.items():
        preview_line = preview_by_employee[employee_id]
        for row in preview_components[preview_line.pk]:
            payslip_component_rows.append(PayslipLine(
                payslip=payslip,
                employee_id=employee_id,
                salary_component_id=row.component_id,
                sequence=row.sequence,
                component_code=row.component_code,
                name=row.name,
                line_group=row.line_group,
                component_category=row.component_category,
                payslip_category=row.payslip_category,
                contribution_category=row.contribution_category,
                show_on_printout=row.show_on_printout,
                is_employer_borne=row.is_employer_borne,
                source_model=row.source_model,
                source_id=row.source_id,
                quantity=row.quantity,
                rate=row.rate,
                amount=row.amount,
                currency=run.currency,
                calculation_trace=row.calculation_trace,
            ))
        for row in preview_variables[preview_line.pk]:
            payslip_variable_rows.append(PayslipVariableLine(
                payslip=payslip,
                variable_id=row.variable_id,
                sequence=row.sequence,
                code=row.code,
                name=row.name,
                variable_kind=row.variable_kind,
                source_type=row.source_type,
                unit=row.unit,
                value=row.value,
                hours=row.hours,
                amount=row.amount,
                visible_in_payslip=row.visible_in_payslip,
                calculation_trace=row.calculation_trace,
            ))
    created_component_lines = PayslipLine.objects.bulk_create(payslip_component_rows)
    PayslipVariableLine.objects.bulk_create(payslip_variable_rows)
    from .payroll_hooks import run_payroll_extension_hooks

    run_payroll_extension_hooks(
        "generated_batch",
        run,
        created_payslips,
        created_component_lines,
    )
    from .payslip_locations import rebuild_payslip_location_summaries

    rebuild_payslip_location_summaries([payslip.pk for payslip in created_payslips])
    from .payroll_transactions import link_generated_payroll_sources

    link_generated_payroll_sources(run, created_component_lines, transaction_sources)
    generated_bonus_lines = []
    for payslip_line in created_component_lines:
        if payslip_line.source_model != bonus_source_model or not payslip_line.source_id:
            continue
        bonus_line = bonus_sources[payslip_line.source_id]
        bonus_line.payroll_run = run
        bonus_line.generated_payslip_line = payslip_line
        bonus_line.updated_at = now
        generated_bonus_lines.append(bonus_line)
    if generated_bonus_lines:
        BonusPayslipLine.objects.bulk_update(
            generated_bonus_lines,
            ["payroll_run", "generated_payslip_line", "updated_at"],
        )
    payslip_ids = {employee_id: payslip.pk for employee_id, payslip in payslips_by_employee.items()}
    for encashment in waiting:
        encashment.payslip_id = payslip_ids[encashment.employee_id]
        encashment.status = LeaveEncashment.Status.PAYROLL_GENERATED
        encashment.updated_at = now
    if waiting:
        LeaveEncashment.objects.bulk_update(waiting, ["payslip", "status", "updated_at"])
    run.generation_cursor = lines[-1].pk
    run.generated_count += len(lines)
    update_fields = ["generation_cursor", "generated_count", "updated_at"]
    more = len(lines) == batch_size
    if not more:
        if run.generated_count != run.preview_count:
            raise ValidationError("The generated payslip count does not match the preview.")
        run.status = PayrollRun.Status.GENERATED
        run.generated_at = now
        update_fields += ["status", "generated_at"]
    run.save(update_fields=update_fields)
    if more and schedule_next:
        from .tasks import process_payroll_generation_task
        transaction.on_commit(lambda: process_payroll_generation_task.apply_async(args=[run.pk], countdown=1))
    return more


@transaction.atomic
def mark_payroll_processing_failed(run_id, message):
    run = PayrollRun.objects.select_for_update().get(pk=run_id)
    if run.status in {PayrollRun.Status.PREVIEWING, PayrollRun.Status.GENERATING}:
        run.status = PayrollRun.Status.FAILED
        run.processing_error = str(message)[:255]
        run.save(update_fields=["status", "processing_error", "updated_at"])


@transaction.atomic
def post_generated_payroll_accrual(record, actor):
    """Post a balanced accrual for the currently supported zero-deduction run."""
    run = (
        PayrollRun.objects.select_for_update(of=("self",))
        .select_related("period", "period_line")
        .get(pk=record.pk)
    )
    _authorized_run(run, actor)
    if run.status == PayrollRun.Status.POSTED:
        return run
    if run.status != PayrollRun.Status.GENERATED:
        raise ValidationError("Generate all payroll payslips before posting an accrual.")
    if run.generated_count == 0 or run.generated_count != run.preview_count or run.generated_count != run.employee_count:
        raise ValidationError("The generated payroll employee count does not match its preview.")
    date_start, date_end = payroll_run_dates(run)
    if run.period.company_id != run.company_id or (
        date_start, date_end
    ) != (run.preview_period_start, run.preview_period_end):
        raise ValidationError("The payroll period changed after preview.")
    totals = Payslip.objects.filter(payroll_run=run).order_by().aggregate(
        count=Count("pk"), basic=Sum("basic_salary"), allowances=Sum("allowances"),
        contributions=Sum("employer_contributions"), deductions=Sum("deductions"), net=Sum("net_salary"),
    )
    gross = (
        (totals["basic"] or Decimal("0.00"))
        + (totals["allowances"] or Decimal("0.00"))
        + (totals["contributions"] or Decimal("0.00"))
    )
    deductions = totals["deductions"] or Decimal("0.00")
    net = totals["net"] or Decimal("0.00")
    if totals["count"] != run.generated_count or (
        gross, deductions, net
    ) != (run.gross_amount, run.deduction_amount, run.net_amount):
        raise ValidationError("Payslip totals no longer match the generated payroll run.")
    if deductions or gross <= 0 or net != gross:
        raise ValidationError("Configure deduction liability accounts before posting this payroll run.")
    if Payslip.objects.filter(payroll_run=run).exclude(
        status__in={Payslip.Status.DRAFT, Payslip.Status.GENERATED, Payslip.Status.APPROVED, Payslip.Status.FINALIZED}
    ).exists():
        raise ValidationError("Generated payslips must remain unchanged until payroll accrual posting.")
    reference = f"PAYROLL-{run.pk}-ACCRUAL"
    if PayrollAccountingEvent.objects.filter(
        payroll_run=run, event_type=PayrollAccountingEvent.EventType.ACCRUAL,
    ).exclude(reference=reference).exists():
        raise ValidationError("Another payroll accrual already exists for this run.")
    event, _created = PayrollAccountingEvent.objects.get_or_create(
        payroll_run=run,
        event_type=PayrollAccountingEvent.EventType.ACCRUAL,
        reference=reference,
        defaults={"event_date": date_end, "amount": gross},
    )
    if event.amount != gross:
        raise ValidationError("The existing payroll accrual amount differs from the payslip total.")
    from modules.finance.services import post_payroll_accounting_event

    event = post_payroll_accounting_event(event, actor)
    if event.status == "posted":
        now = timezone.now()
        Payslip.objects.filter(
            payroll_run=run,
            status__in={Payslip.Status.DRAFT, Payslip.Status.GENERATED},
        ).update(
            status=Payslip.Status.CONFIRMED, updated_at=now
        )
        run.status = PayrollRun.Status.POSTED
        run.save(update_fields=["status", "updated_at"])
    run._workflow_audit_details = {
        "accounting_event_id": event.pk,
        "journal_reference": event.journal_reference,
        "accrual_status": event.status,
        "gross": str(gross),
    }
    return run
