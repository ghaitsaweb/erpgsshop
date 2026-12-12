"""Transactional workflow for HMX-compatible managed overtime requests."""

from collections import defaultdict
from datetime import timedelta
from decimal import Decimal, ROUND_HALF_UP

from django.core.exceptions import ValidationError
from django.db import IntegrityError, transaction
from django.db.models import Q, Sum
from django.utils import timezone

from core.models import Attendance, Employee

from .models import (
    CompanyHoliday,
    EmploymentContract,
    HRSetting,
    HRWorkflowAudit,
    LeaveAllocation,
    OvertimeAttendanceSnapshot,
    OvertimeExtraLeaveTier,
    OvertimeLeaveEntitlement,
    OvertimeRule,
    OvertimeRequest,
    OvertimeRequestLine,
    OvertimeRequestSequence,
    ScheduleAssignment,
)
from .overtime_rules import (
    build_overtime_rule_policy_snapshot,
    coefficient_total_for_hours,
    compensation_amount,
    meal_allowance_for_hours,
    payable_policy_hours,
    with_overtime_rule_details,
)


MAX_OVERTIME_DAYS = 366
MAX_OVERTIME_EMPLOYEES = 100
ACTIVE_LIMIT_STATUSES = {
    OvertimeRequest.Status.WAITING_APPROVAL,
    OvertimeRequest.Status.APPROVED,
    OvertimeRequest.Status.ACTUAL_RECORDED,
    OvertimeRequest.Status.DONE,
}


def _days(date_from, date_to):
    if not date_from or not date_to or date_to < date_from:
        raise ValidationError("Date To must be on or after Date From.")
    count = (date_to - date_from).days + 1
    if count > MAX_OVERTIME_DAYS:
        raise ValidationError(f"An Overtime request cannot exceed {MAX_OVERTIME_DAYS} days.")
    return [date_from + timedelta(days=offset) for offset in range(count)]


def _decimal_time(value):
    if value is None:
        return None
    return Decimal(value.hour) + (Decimal(value.minute) / Decimal("60")) + (
        Decimal(value.second) / Decimal("3600")
    )


def _audit(request, actor, action, previous_status, *, details=None):
    HRWorkflowAudit.objects.create(
        company_id=request.company_id,
        entity="overtime",
        record_id=request.pk,
        action=action,
        previous_status=previous_status,
        new_status=request.status,
        actor=actor,
        details=details or {},
    )


def _lock_employees(employee_ids):
    # Serialize limit checks for every employee in deterministic order.
    list(
        Employee.objects.select_for_update()
        .filter(pk__in=sorted(set(employee_ids)))
        .order_by("pk")
        .values_list("pk", flat=True)
    )


def allocate_overtime_reference(company_id, requested_date=None):
    """Allocate one gap-free company sequence while the workflow transaction is locked."""
    requested_date = requested_date or timezone.localdate()
    try:
        sequence, _created = OvertimeRequestSequence.objects.get_or_create(company_id=company_id)
    except IntegrityError:
        sequence = OvertimeRequestSequence.objects.get(company_id=company_id)
    sequence = OvertimeRequestSequence.objects.select_for_update().get(pk=sequence.pk)
    number = sequence.next_number
    sequence.next_number = number + 1
    sequence.save(update_fields=["next_number", "updated_at"])
    return f"OT/{requested_date:%Y/%m}/{number:04d}"


def overtime_settings(company_id):
    settings_row = HRSetting.objects.filter(company_id=company_id).first()
    if settings_row is not None:
        return settings_row
    return HRSetting(company_id=company_id)


def _assignments(employee_ids, date_from, date_to):
    rows = list(
        ScheduleAssignment.objects.filter(
            employee_id__in=employee_ids,
            active=True,
            date_start__lte=date_to,
        )
        .filter(Q(date_end__isnull=True) | Q(date_end__gte=date_from))
        .select_related("schedule", "schedule__shift", "schedule__overtime_rule")
        .order_by("employee_id", "-date_start", "-pk")
    )
    result = defaultdict(list)
    for row in rows:
        result[row.employee_id].append(row)
    return result


def _assignment_for(assignments, employee_id, work_date):
    matches = [
        row
        for row in assignments.get(employee_id, ())
        if row.date_start <= work_date and (row.date_end is None or row.date_end >= work_date)
    ]
    if len(matches) > 1:
        raise ValidationError("An employee has overlapping Work Schedule assignments in this period.")
    return matches[0] if matches else None


def _day_type(assignment, work_date, holidays):
    if work_date in holidays:
        return OvertimeRequestLine.DayType.PUBLIC_HOLIDAY
    working_days = {
        value.strip().lower()[:3]
        for value in (assignment.schedule.working_days or "").split(",")
        if value.strip()
    }
    if work_date.strftime("%a").lower()[:3] in working_days:
        return OvertimeRequestLine.DayType.WORKDAY
    if len(working_days) == 5:
        return OvertimeRequestLine.DayType.REST_DAY_5
    if len(working_days) == 6:
        return OvertimeRequestLine.DayType.REST_DAY_6
    return OvertimeRequestLine.DayType.REST_DAY


def sync_draft_lines(request):
    """Create the employee/date matrix with bounded bulk operations."""
    if request.status != OvertimeRequest.Status.DRAFT:
        raise ValidationError("Only Draft Overtime periods can be synchronized.")
    employees = list(request.employees.order_by("pk")[: MAX_OVERTIME_EMPLOYEES + 1])
    if not employees:
        raise ValidationError("Select at least one Employee.")
    if len(employees) > MAX_OVERTIME_EMPLOYEES:
        raise ValidationError(f"Select at most {MAX_OVERTIME_EMPLOYEES} Employees.")
    dates = _days(request.date_from, request.date_to)
    employee_ids = [employee.pk for employee in employees]
    assignments = _assignments(employee_ids, request.date_from, request.date_to)
    holidays = set(
        CompanyHoliday.objects.filter(
            company_id=request.company_id,
            holiday_date__range=(request.date_from, request.date_to),
        ).values_list("holiday_date", flat=True).iterator(chunk_size=500)
    )
    expected = set()
    existing = defaultdict(list)
    for line in request.lines.order_by("pk"):
        existing[(line.employee_id, line.date)].append(line)
    create_rows = []
    update_rows = []
    for employee in employees:
        for work_date in dates:
            assignment = _assignment_for(assignments, employee.pk, work_date)
            if assignment is None:
                raise ValidationError(f"{employee} has no active Work Schedule on {work_date}.")
            key = (employee.pk, work_date)
            expected.add(key)
            values = existing.get(key)
            line = values[0] if values else OvertimeRequestLine(
                request=request,
                employee=employee,
                date=work_date,
            )
            line.day_type = _day_type(assignment, work_date, holidays)
            if request.overtime_type == OvertimeRequest.OvertimeType.PLANNED:
                line.planned_start = request.planned_start
                line.planned_end = request.planned_end
                line.planned_hours = OvertimeRequestLine._duration(line.planned_start, line.planned_end)
            line.overtime_reason = line.overtime_reason or request.reason
            (update_rows if line.pk else create_rows).append(line)
    # Extra rows for the same employee/date are intentional split periods.
    stale_ids = [line.pk for key, lines in existing.items() for line in lines if key not in expected]
    if stale_ids:
        OvertimeRequestLine.objects.filter(pk__in=stale_ids).delete()
    if create_rows:
        OvertimeRequestLine.objects.bulk_create(create_rows, batch_size=500)
    if update_rows:
        OvertimeRequestLine.objects.bulk_update(
            update_rows,
            ["day_type", "planned_start", "planned_end", "planned_hours", "overtime_reason", "updated_at"],
            batch_size=500,
        )
    request.employee_id = employees[0].pk
    request.planned_hours = request.lines.aggregate(total=Sum("planned_hours"))["total"] or Decimal("0")
    request.hours = request.planned_hours
    request.save(update_fields=["employee", "planned_hours", "hours", "updated_at"])


def _resolve_rule(request, lines):
    employee_ids = sorted({line.employee_id for line in lines})
    assignments = _assignments(employee_ids, request.date_from, request.date_to)
    rule_ids = set()
    for line in lines:
        assignment = _assignment_for(assignments, line.employee_id, line.date)
        if assignment is None or assignment.schedule.overtime_rule_id is None:
            raise ValidationError(f"{line.employee} has no Overtime Rule on {line.date}.")
        rule_ids.add(assignment.schedule.overtime_rule_id)
    if len(rule_ids) != 1:
        raise ValidationError("All selected Employees and dates must resolve to the same Overtime Rule.")
    return with_overtime_rule_details(
        OvertimeRule.objects.filter(pk=rule_ids.pop(), active=True)
    ).first()


def _validate_limits(request, lines, policy, *, actual=False):
    if not policy.get("use_ot_limitation"):
        return
    employee_ids = sorted({line.employee_id for line in lines})
    month_start = request.date_from.replace(day=1)
    month_after = (request.date_to.replace(day=28) + timedelta(days=4)).replace(day=1)
    existing = defaultdict(Decimal)
    for row in (
        OvertimeRequestLine.objects.filter(
            employee_id__in=employee_ids,
            date__gte=month_start,
            date__lt=month_after,
            request__status__in=ACTIVE_LIMIT_STATUSES,
        )
        .exclude(request_id=request.pk)
        .values("employee_id", "date", "planned_hours", "actual_hours", "request__status")
        .iterator(chunk_size=500)
    ):
        hours = row["actual_hours"] if row["request__status"] in {
            OvertimeRequest.Status.ACTUAL_RECORDED,
            OvertimeRequest.Status.DONE,
        } else row["planned_hours"]
        existing[(row["employee_id"], row["date"])] += hours or Decimal("0")
    for line in lines:
        candidate = line.actual_hours if actual else line.planned_hours
        existing[(line.employee_id, line.date)] += candidate or Decimal("0")
    daily = Decimal(str(policy.get("ot_max_daily") or 0))
    weekly = Decimal(str(policy.get("ot_max_weekly") or 0))
    monthly = Decimal(str(policy.get("ot_max_monthly") or 0))
    by_week = defaultdict(Decimal)
    by_month = defaultdict(Decimal)
    for (employee_id, work_date), hours in existing.items():
        if daily and hours > daily:
            raise ValidationError(f"Employee overtime exceeds the {daily} hour daily limit on {work_date}.")
        iso = work_date.isocalendar()
        by_week[(employee_id, iso.year, iso.week)] += hours
        by_month[(employee_id, work_date.year, work_date.month)] += hours
    if weekly and any(hours > weekly for hours in by_week.values()):
        raise ValidationError(f"Employee overtime exceeds the {weekly} hour weekly limit.")
    if monthly and any(hours > monthly for hours in by_month.values()):
        raise ValidationError(f"Employee overtime exceeds the {monthly} hour monthly limit.")


@transaction.atomic
def confirm_overtime(request_id, actor):
    request = OvertimeRequest.objects.select_for_update().get(pk=request_id)
    if request.status != OvertimeRequest.Status.DRAFT:
        raise ValidationError("Only a Draft Overtime can be confirmed.")
    sync_draft_lines(request)
    lines = list(request.lines.select_related("employee").order_by("employee_id", "date", "pk"))
    if not lines:
        raise ValidationError("At least one Overtime period is required.")
    if request.overtime_type == OvertimeRequest.OvertimeType.PLANNED and any(
        not line.planned_hours for line in lines
    ):
        raise ValidationError("Every Planned Overtime period requires Planned Start and Planned End.")
    if request.overtime_type == OvertimeRequest.OvertimeType.DIRECT and any(
        line.actual_start is None or line.actual_end is None for line in lines
    ):
        raise ValidationError("Every Direct Overtime period requires Actual Start and Actual End.")
    _lock_employees(line.employee_id for line in lines)
    rule = _resolve_rule(request, lines)
    if rule is None:
        raise ValidationError("The resolved Overtime Rule is archived or unavailable.")
    policy = build_overtime_rule_policy_snapshot(rule)
    _validate_limits(request, lines, policy)
    settings_row = overtime_settings(request.company_id)
    previous = request.status
    request.reference = allocate_overtime_reference(request.company_id, request.date_from)
    request.overtime_rule = rule
    request.overtime_rule_policy_snapshot = policy
    request.applied_to = settings_row.overtime_applied_to
    request.extra_leave_type = settings_row.overtime_extra_leave_type
    request.combine_split_overtime_periods = settings_row.combine_split_overtime_periods
    if request.applied_to == OvertimeRequest.AppliedTo.EXTRA_LEAVE:
        if request.extra_leave_type_id is None:
            raise ValidationError("Configure the Overtime Target Leave Type before confirming Extra Leave overtime.")
        tier_rows = list(
            OvertimeExtraLeaveTier.objects.filter(leave_type_id=request.extra_leave_type_id)
            .order_by("min_ot_hours", "pk")
            .values_list("min_ot_hours", "leave_days_earned")[:101]
        )
        if len(tier_rows) > 100:
            raise ValidationError("Extra Leave conversion supports at most 100 tiers.")
        request.extra_leave_tier_snapshot = [
            {"min_ot_hours": float(minimum), "leave_days_earned": float(days)}
            for minimum, days in tier_rows
        ]
        if not request.extra_leave_tier_snapshot:
            raise ValidationError("Configure at least one Extra Leave conversion tier.")
    request.status = (
        OvertimeRequest.Status.WAITING_APPROVAL
        if settings_row.overtime_approval_required
        else OvertimeRequest.Status.APPROVED
    )
    request.request_by = request.request_by or actor
    request.save()
    _audit(request, actor, "confirm", previous)
    if request.status == OvertimeRequest.Status.APPROVED and request.overtime_type == OvertimeRequest.OvertimeType.DIRECT:
        return recompute_overtime(request.pk, actor)
    return request


@transaction.atomic
def approve_overtime(request_id, actor):
    request = OvertimeRequest.objects.select_for_update().get(pk=request_id)
    if request.status != OvertimeRequest.Status.WAITING_APPROVAL:
        raise ValidationError("Only an Overtime waiting for approval can be approved.")
    previous = request.status
    request.status = OvertimeRequest.Status.APPROVED
    request.approver = actor
    request.save(update_fields=["status", "approver", "updated_at"])
    _audit(request, actor, "approve", previous)
    if request.overtime_type == OvertimeRequest.OvertimeType.DIRECT:
        return recompute_overtime(request.pk, actor)
    return request


@transaction.atomic
def reject_overtime(request_id, actor, reason=""):
    request = OvertimeRequest.objects.select_for_update().get(pk=request_id)
    if request.status != OvertimeRequest.Status.WAITING_APPROVAL:
        raise ValidationError("Only an Overtime waiting for approval can be rejected.")
    previous = request.status
    request.status = OvertimeRequest.Status.REJECTED
    request.approver = actor
    request.save(update_fields=["status", "approver", "updated_at"])
    _audit(request, actor, "reject", previous, details={"reason": reason.strip()})
    return request


@transaction.atomic
def cancel_overtime(request_id, actor):
    request = OvertimeRequest.objects.select_for_update().get(pk=request_id)
    if request.status != OvertimeRequest.Status.WAITING_APPROVAL:
        raise ValidationError("Only an Overtime waiting for approval can be cancelled.")
    previous = request.status
    request.status = OvertimeRequest.Status.CANCELLED
    request.save(update_fields=["status", "updated_at"])
    _audit(request, actor, "cancel", previous)
    return request


def _hourly_rates(employee_ids, date_from, date_to):
    contracts = (
        EmploymentContract.objects.filter(
            employee_id__in=employee_ids,
            status=EmploymentContract.Status.ACTIVE,
            start_date__lte=date_to,
        )
        .filter(Q(end_date__isnull=True) | Q(end_date__gte=date_from))
        .prefetch_related("overtime_components")
        .order_by("employee_id", "-start_date", "-pk")
    )
    result = {}
    for contract in contracts:
        if contract.employee_id in result:
            continue
        included = sum(
            (
                component.source_amount * component.rate_multiplier
                for component in contract.overtime_components.all()
                if component.active and component.status == component.Status.INCLUDED
                and component.effective_date <= date_to
                and (component.end_date is None or component.end_date >= date_from)
            ),
            Decimal("0"),
        )
        result[contract.employee_id] = (included / Decimal("173")).quantize(
            Decimal("0.01"), rounding=ROUND_HALF_UP
        )
    return result


def _apply_attendance(request, lines, settings_row):
    if not settings_row.actual_overtime_from_attendance:
        return
    attendance = {
        (row.employee_id, row.attendance_date): row
        for row in Attendance.objects.filter(
            employee_id__in={line.employee_id for line in lines},
            attendance_date__range=(request.date_from, request.date_to),
        ).iterator(chunk_size=500)
    }
    assignments = _assignments(
        sorted({line.employee_id for line in lines}), request.date_from, request.date_to
    )
    snapshots = []
    for line in lines:
        if line.day_type != OvertimeRequestLine.DayType.WORKDAY:
            continue
        row = attendance.get((line.employee_id, line.date))
        if row is None or (row.check_out_at is None and row.check_out is None):
            raise ValidationError(f"Attendance checkout is not available for {line.employee} on {line.date}.")
        assignment = _assignment_for(assignments, line.employee_id, line.date)
        line.actual_start = _decimal_time(assignment.schedule.shift.end_time)
        checkout = row.check_out_at.timetz().replace(tzinfo=None) if row.check_out_at else row.check_out
        line.actual_end = _decimal_time(checkout)
        if line.actual_end <= line.actual_start:
            raise ValidationError(f"Attendance checkout must be after the shift end for {line.employee} on {line.date}.")
        snapshots.append(OvertimeAttendanceSnapshot(
            request=request,
            line=line,
            employee_id=line.employee_id,
            check_in=row.check_in_at,
            check_out=row.check_out_at,
            worked_hours=OvertimeRequestLine._duration(line.actual_start, line.actual_end),
            attendance_status=row.status,
        ))
    if snapshots:
        OvertimeAttendanceSnapshot.objects.bulk_create(
            snapshots,
            update_conflicts=True,
            unique_fields=["request", "line"],
            update_fields=[
                "employee", "check_in", "check_out", "worked_hours", "attendance_status", "updated_at",
            ],
            batch_size=500,
        )


@transaction.atomic
def recompute_overtime(request_id, actor):
    request = (
        OvertimeRequest.objects.select_for_update(of=("self",))
        .select_related("company")
        .get(pk=request_id)
    )
    if request.status != OvertimeRequest.Status.APPROVED and not (
        request.status == OvertimeRequest.Status.ACTUAL_RECORDED
        and request.actual_recompute_needed
    ):
        raise ValidationError("Only an Approved or attendance-corrected Overtime can be recomputed.")
    if request.overtime_type == OvertimeRequest.OvertimeType.PLANNED and request.date_from > timezone.localdate():
        raise ValidationError("Actual Overtime can only be recorded after its planned date is reached.")
    lines = list(
        request.lines.select_for_update().select_related("employee").order_by("employee_id", "date", "pk")
    )
    _lock_employees(line.employee_id for line in lines)
    settings_row = overtime_settings(request.company_id)
    _apply_attendance(request, lines, settings_row)
    if any(line.actual_start is None or line.actual_end is None for line in lines):
        raise ValidationError("Every Overtime period requires Actual Start and Actual End before recompute.")
    rates = _hourly_rates(
        sorted({line.employee_id for line in lines}), request.date_from, request.date_to
    )
    policy = request.overtime_rule_policy_snapshot or {}
    groups = defaultdict(list)
    for line in lines:
        gross = OvertimeRequestLine._duration(line.actual_start, line.actual_end)
        if (
            request.overtime_type == OvertimeRequest.OvertimeType.PLANNED
            and not settings_row.actual_overtime_allow_exceed_planned
            and gross > line.planned_hours
        ):
            raise ValidationError(f"Actual Overtime exceeds Planned Hours for {line.employee} on {line.date}.")
        groups[(line.employee_id, line.date)].append(line)
    for (employee_id, _work_date), group in groups.items():
        if request.combine_split_overtime_periods:
            gross = sum((OvertimeRequestLine._duration(line.actual_start, line.actual_end) for line in group), Decimal("0"))
            manual_break = sum((line.break_time or Decimal("0") for line in group), Decimal("0"))
            payable = payable_policy_hours(gross, manual_break, policy)
            owner = group[0]
            for line in group:
                line.actual_hours = Decimal("0")
                line.coefficient_hours = Decimal("0")
                line.overtime_fee = Decimal("0")
                line.meal_allowance = Decimal("0")
            owner.actual_hours = payable
            owner.coefficient_hours = coefficient_total_for_hours(payable, owner.day_type, policy)
            owner.meal_allowance = meal_allowance_for_hours(
                payable_policy_hours(gross, manual_break, policy, apply_rounding=False), policy
            )
            owner.overtime_fee = compensation_amount(
                payable, owner.day_type, policy, hourly_rate=rates.get(employee_id, 0)
            ) + owner.meal_allowance
        else:
            meal_owner = group[0]
            total_unrounded = Decimal("0")
            for line in group:
                gross = OvertimeRequestLine._duration(line.actual_start, line.actual_end)
                unrounded = payable_policy_hours(gross, line.break_time, policy, apply_rounding=False)
                payable = payable_policy_hours(gross, line.break_time, policy)
                total_unrounded += unrounded
                line.actual_hours = payable
                line.coefficient_hours = coefficient_total_for_hours(payable, line.day_type, policy)
                line.meal_allowance = Decimal("0")
                line.overtime_fee = compensation_amount(
                    payable, line.day_type, policy, hourly_rate=rates.get(employee_id, 0)
                )
            meal_owner.meal_allowance = meal_allowance_for_hours(total_unrounded, policy)
            meal_owner.overtime_fee += meal_owner.meal_allowance
    _validate_limits(request, lines, policy, actual=True)
    OvertimeRequestLine.objects.bulk_update(
        lines,
        [
            "actual_start", "actual_end", "actual_hours", "coefficient_hours",
            "overtime_fee", "meal_allowance", "updated_at",
        ],
        batch_size=500,
    )
    previous = request.status
    request.actual_hours = sum((line.actual_hours for line in lines), Decimal("0"))
    request.total_coefficient_hours = sum((line.coefficient_hours for line in lines), Decimal("0"))
    request.total_overtime_fee = sum((line.overtime_fee for line in lines), Decimal("0")).quantize(
        Decimal("0.01"), rounding=ROUND_HALF_UP
    )
    request.hours = request.actual_hours
    request.actual_date_from = min(line.date for line in lines)
    request.actual_date_to = max(line.date for line in lines)
    request.actual_recompute_needed = False
    request.status = OvertimeRequest.Status.ACTUAL_RECORDED
    request.save(update_fields=[
        "actual_hours", "total_coefficient_hours", "total_overtime_fee", "hours",
        "actual_date_from", "actual_date_to", "actual_recompute_needed", "status", "updated_at",
    ])
    _audit(request, actor, "recompute", previous)
    return request


def _leave_days(request, hours):
    eligible = [
        (Decimal(str(row["min_ot_hours"])), Decimal(str(row["leave_days_earned"])))
        for row in request.extra_leave_tier_snapshot
        if Decimal(str(row["min_ot_hours"])) <= hours
    ]
    return max(eligible, key=lambda row: row[0])[1] if eligible else Decimal("0")


def _post_extra_leave(request):
    if request.applied_to != OvertimeRequest.AppliedTo.EXTRA_LEAVE:
        return
    employee_ids = list(
        request.employees.order_by("pk").values_list("pk", flat=True)[: MAX_OVERTIME_EMPLOYEES + 1]
    )
    if len(employee_ids) > MAX_OVERTIME_EMPLOYEES:
        raise ValidationError(f"An Overtime request cannot exceed {MAX_OVERTIME_EMPLOYEES} Employees.")
    existing_entitlement_ids = set(
        OvertimeLeaveEntitlement.objects.filter(request=request, employee_id__in=employee_ids)
        .values_list("employee_id", flat=True)[: MAX_OVERTIME_EMPLOYEES + 1]
    )
    hours_by_employee = {
        row["employee_id"]: row["total"] or Decimal("0")
        for row in request.lines.filter(employee_id__in=employee_ids)
        .order_by()
        .values("employee_id")
        .annotate(total=Sum("actual_hours"))
        .iterator(chunk_size=500)
    }
    earned = {
        employee_id: days
        for employee_id in employee_ids
        if employee_id not in existing_entitlement_ids
        if (days := _leave_days(request, hours_by_employee.get(employee_id, Decimal("0")))) > 0
    }
    if not earned:
        return
    year = request.actual_date_to.year
    allocations = list(
        LeaveAllocation.objects.select_for_update()
        .filter(
            employee_id__in=earned,
            leave_type_id=request.extra_leave_type_id,
            year=year,
        )
        .order_by("employee_id")[: MAX_OVERTIME_EMPLOYEES + 1]
    )
    allocation_by_employee = {allocation.employee_id: allocation for allocation in allocations}
    create_allocations = [
        LeaveAllocation(
            employee_id=employee_id,
            leave_type_id=request.extra_leave_type_id,
            year=year,
            allocated_days=days,
            status="approved",
        )
        for employee_id, days in earned.items()
        if employee_id not in allocation_by_employee
    ]
    if create_allocations:
        LeaveAllocation.objects.bulk_create(create_allocations, batch_size=100)
        allocation_by_employee.update(
            {allocation.employee_id: allocation for allocation in create_allocations}
        )
    now = timezone.now()
    update_allocations = []
    for employee_id, days in earned.items():
        allocation = allocation_by_employee[employee_id]
        if allocation not in create_allocations:
            allocation.allocated_days += days
            allocation.updated_at = now
            update_allocations.append(allocation)
    if update_allocations:
        LeaveAllocation.objects.bulk_update(
            update_allocations, ["allocated_days", "updated_at"], batch_size=100
        )
    OvertimeLeaveEntitlement.objects.bulk_create(
        [
            OvertimeLeaveEntitlement(
                request=request,
                employee_id=employee_id,
                leave_type_id=request.extra_leave_type_id,
                allocation=allocation_by_employee[employee_id],
                days=days,
            )
            for employee_id, days in earned.items()
        ],
        batch_size=100,
    )


@transaction.atomic
def finish_overtime(request_id, actor):
    request = OvertimeRequest.objects.select_for_update().get(pk=request_id)
    if request.status != OvertimeRequest.Status.ACTUAL_RECORDED:
        raise ValidationError("Only recomputed Overtime can be marked Done.")
    if request.actual_recompute_needed:
        raise ValidationError("Attendance changed; recompute this Overtime before marking it Done.")
    lines = list(request.lines.select_for_update())
    _lock_employees(line.employee_id for line in lines)
    _validate_limits(request, lines, request.overtime_rule_policy_snapshot or {}, actual=True)
    _post_extra_leave(request)
    previous = request.status
    request.status = OvertimeRequest.Status.DONE
    request.save(update_fields=["status", "updated_at"])
    _audit(request, actor, "done", previous)
    return request


COMMANDS = {
    "confirm": confirm_overtime,
    "approve": approve_overtime,
    "reject": reject_overtime,
    "cancel": cancel_overtime,
    "recompute": recompute_overtime,
    "done": finish_overtime,
}


def transition_overtime(request_id, command, actor, *, reason=""):
    handler = COMMANDS.get(command)
    if handler is None:
        raise ValidationError("Unknown Overtime action.")
    if command == "reject":
        return handler(request_id, actor, reason=reason)
    return handler(request_id, actor)


def flag_overtime_for_attendance_change(sender, instance, **_kwargs):
    """Require recompute for closed actuals, while never rewriting Done payroll input."""
    request_ids = OvertimeRequestLine.objects.filter(
        employee_id=instance.employee_id,
        date=instance.attendance_date,
        request__status=OvertimeRequest.Status.ACTUAL_RECORDED,
    ).values("request_id")
    OvertimeRequest.objects.filter(pk__in=request_ids).update(actual_recompute_needed=True)
