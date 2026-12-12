"""Deterministic attendance calculation from approved raw punches.

The engine owns the observable Core HR attendance contract: one punch may
produce an open attendance, later punches recompute that same day, explicit
break punches reduce worked time, and status lines are rebuilt idempotently.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date, datetime, time, timedelta
from hashlib import sha256
from operator import eq, ge, gt, le, lt, ne
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from django.conf import settings
from django.core.exceptions import ValidationError
from django.db import transaction
from django.db.models import Q
from django.utils import timezone

from core.models import Attendance, Employee

from .models import (
    AttendanceCalculation,
    AttendanceChangeRequest,
    AttendanceFormulaRule,
    AttendanceStatusDefinition,
    AttendanceStatusLine,
    LeaveRequest,
    RawAttendance,
    ScheduleAssignment,
)


DEFAULT_STATUSES = (
    ("PRESENT", "Present", AttendanceStatusDefinition.Category.PRIMARY, 10),
    ("ABSENT", "Absent", AttendanceStatusDefinition.Category.PRIMARY, 20),
    ("LATE", "Late", AttendanceStatusDefinition.Category.SECONDARY, 30),
    ("OVERTIME", "Overtime", AttendanceStatusDefinition.Category.SECONDARY, 40),
    ("MISSING_CHECKOUT", "Missing Check-out", AttendanceStatusDefinition.Category.SECONDARY, 50),
)

FORMULA_FIELDS = {
    "has_check_in",
    "has_check_out",
    "worked_minutes",
    "break_minutes",
    "late_minutes",
    "early_leave_minutes",
    "overtime_minutes",
    "missing_check_out",
}

FORMULA_OPERATORS = {
    "eq": eq,
    "ne": ne,
    "gt": gt,
    "gte": ge,
    "lt": lt,
    "lte": le,
}


@dataclass(frozen=True)
class AttendanceProposal:
    work_date: date
    check_in_at: datetime | None
    check_out_at: datetime | None
    break_out_at: datetime | None
    break_in_at: datetime | None
    check_in_work_location_id: int | None
    check_out_work_location_id: int | None
    scheduled_start_at: datetime
    scheduled_end_at: datetime
    worked_minutes: int
    break_minutes: int
    late_minutes: int
    early_leave_minutes: int
    overtime_minutes: int
    missing_check_out: bool
    source_fingerprint: str

    @property
    def formula_values(self):
        return {
            "has_check_in": self.check_in_at is not None,
            "has_check_out": self.check_out_at is not None,
            "worked_minutes": self.worked_minutes,
            "break_minutes": self.break_minutes,
            "late_minutes": self.late_minutes,
            "early_leave_minutes": self.early_leave_minutes,
            "overtime_minutes": self.overtime_minutes,
            "missing_check_out": self.missing_check_out,
        }


def _timezone_for(employee):
    name = getattr(getattr(employee, "work_location", None), "timezone", "") or settings.TIME_ZONE
    try:
        return ZoneInfo(name)
    except ZoneInfoNotFoundError as exc:
        raise ValidationError("The employee work location has an invalid timezone.") from exc


def _aware(local_date, local_time, zone):
    return timezone.make_aware(datetime.combine(local_date, local_time), zone)


def _schedule_for(employee, work_date, *, lock=False):
    queryset = ScheduleAssignment.objects.filter(
        employee_id=employee.pk,
        active=True,
        date_start__lte=work_date,
    ).filter(Q(date_end__isnull=True) | Q(date_end__gte=work_date))
    if lock:
        queryset = queryset.select_for_update()
    assignments = list(
        queryset.select_related("schedule__shift")
        .order_by("-date_start", "-pk")[:2]
    )
    if len(assignments) != 1:
        raise ValidationError("Exactly one active schedule assignment is required for this work date.")
    schedule = assignments[0].schedule
    shift = schedule.shift
    if schedule.company_id != employee.company_id or shift.company_id != employee.company_id:
        raise ValidationError("The schedule and shift must belong to the employee company.")
    if not schedule.active or not shift.active:
        raise ValidationError("The assigned schedule and shift must be active.")
    working_days = {item.strip() for item in schedule.working_days.split(",") if item.strip()}
    weekday = ("Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun")[work_date.weekday()]
    if weekday not in working_days:
        raise ValidationError("This date is not a valid working day for the assigned schedule.")
    if shift.start_time == shift.end_time:
        raise ValidationError("A 24-hour shift needs an explicit duration.")
    return schedule, shift


def work_date_for_raw(employee, raw):
    zone = _timezone_for(employee)
    local_date = timezone.localtime(raw.captured_at, zone).date()
    if raw.event_type in {RawAttendance.EventType.CHECK_OUT, RawAttendance.EventType.BREAK_IN}:
        previous = local_date - timedelta(days=1)
        try:
            _schedule, shift = _schedule_for(employee, previous)
        except ValidationError:
            pass
        else:
            if shift.end_time < shift.start_time:
                scheduled_end = _aware(local_date, shift.end_time, zone)
                if raw.captured_at <= scheduled_end + timedelta(hours=6):
                    return previous
    return local_date


def _raw_window(employee, work_date, shift):
    zone = _timezone_for(employee)
    start = _aware(work_date, time.min, zone)
    if shift.end_time < shift.start_time:
        end = _aware(work_date + timedelta(days=1), shift.end_time, zone) + timedelta(hours=6)
    else:
        end = _aware(work_date + timedelta(days=1), time.min, zone)
    return start, end


def _minutes(delta):
    return max(0, int(delta.total_seconds() // 60))


def build_proposal(employee, work_date, raw_events, schedule, shift):
    zone = _timezone_for(employee)
    scheduled_start = _aware(work_date, shift.start_time, zone)
    scheduled_end_date = work_date + timedelta(days=1 if shift.end_time < shift.start_time else 0)
    scheduled_end = _aware(scheduled_end_date, shift.end_time, zone)

    check_in = next(
        (event for event in raw_events if event.event_type == RawAttendance.EventType.CHECK_IN),
        None,
    )
    check_out_candidates = [
        event
        for event in raw_events
        if check_in
        and event.event_type == RawAttendance.EventType.CHECK_OUT
        and event.captured_at > check_in.captured_at
    ]
    check_out = check_out_candidates[-1] if check_out_candidates else None
    break_events = [
        event
        for event in raw_events
        if event.event_type in {RawAttendance.EventType.BREAK_OUT, RawAttendance.EventType.BREAK_IN}
        and check_in
        and event.captured_at > check_in.captured_at
        and (check_out is None or event.captured_at < check_out.captured_at)
    ]
    break_out = None
    break_in = None
    break_minutes = 0
    pending_break = None
    for event in break_events:
        if event.event_type == RawAttendance.EventType.BREAK_OUT:
            pending_break = event
        elif pending_break and event.captured_at > pending_break.captured_at:
            break_out = break_out or pending_break
            break_in = event
            break_minutes += _minutes(event.captured_at - pending_break.captured_at)
            pending_break = None

    check_in_at = check_in.captured_at if check_in else None
    check_out_at = check_out.captured_at if check_out else None
    total_minutes = _minutes(check_out_at - check_in_at) if check_in_at and check_out_at else 0
    worked_minutes = max(0, total_minutes - break_minutes)
    late_minutes = _minutes(check_in_at - scheduled_start) if check_in_at else 0
    early_leave_minutes = _minutes(scheduled_end - check_out_at) if check_out_at else 0
    overtime_minutes = _minutes(check_out_at - scheduled_end) if check_out_at else 0
    fingerprint_source = "|".join(
        f"{event.pk}:{event.event_type}:{event.captured_at.isoformat()}"
        for event in raw_events
    )
    return AttendanceProposal(
        work_date=work_date,
        check_in_at=check_in_at,
        check_out_at=check_out_at,
        break_out_at=break_out.captured_at if break_out else None,
        break_in_at=break_in.captured_at if break_in else None,
        check_in_work_location_id=check_in.work_location_id if check_in else None,
        check_out_work_location_id=check_out.work_location_id if check_out else None,
        scheduled_start_at=scheduled_start,
        scheduled_end_at=scheduled_end,
        worked_minutes=worked_minutes,
        break_minutes=break_minutes,
        late_minutes=late_minutes,
        early_leave_minutes=early_leave_minutes,
        overtime_minutes=overtime_minutes,
        missing_check_out=check_in_at is not None and check_out_at is None,
        source_fingerprint=sha256(fingerprint_source.encode()).hexdigest(),
    )


def _condition_matches(condition, values):
    field = condition.get("field")
    operator_name = condition.get("operator")
    if field not in FORMULA_FIELDS or operator_name not in FORMULA_OPERATORS:
        raise ValidationError("Attendance formula contains an unsupported field or operator.")
    try:
        return FORMULA_OPERATORS[operator_name](values[field], condition.get("value"))
    except TypeError as exc:
        raise ValidationError("Attendance formula compares incompatible value types.") from exc


def formula_matches(conditions, values):
    if not conditions:
        return True
    if not isinstance(conditions, dict) or set(conditions) - {"all", "any"}:
        raise ValidationError("Attendance formula conditions must contain only all/any groups.")
    all_group = conditions.get("all", [])
    any_group = conditions.get("any", [])
    if not isinstance(all_group, list) or not isinstance(any_group, list):
        raise ValidationError("Attendance formula condition groups must be lists.")
    return all(_condition_matches(item, values) for item in all_group) and (
        not any_group or any(_condition_matches(item, values) for item in any_group)
    )


def _default_status_map(company_id):
    analysis_categories = {
        "PRESENT": AttendanceStatusDefinition.AnalysisCategory.WORK,
        "ABSENT": AttendanceStatusDefinition.AnalysisCategory.ABSENCE,
        "LATE": AttendanceStatusDefinition.AnalysisCategory.WORK,
        "OVERTIME": AttendanceStatusDefinition.AnalysisCategory.WORK,
        "MISSING_CHECKOUT": AttendanceStatusDefinition.AnalysisCategory.WORK,
    }
    existing = {
        item.code: item
        for item in AttendanceStatusDefinition.objects.filter(company_id=company_id, code__in=[row[0] for row in DEFAULT_STATUSES])
    }
    missing = [
        AttendanceStatusDefinition(
            company_id=company_id,
            code=code,
            name=name,
            category=category,
            analysis_category=analysis_categories[code],
            sequence=sequence,
        )
        for code, name, category, sequence in DEFAULT_STATUSES
        if code not in existing
    ]
    if missing:
        AttendanceStatusDefinition.objects.bulk_create(missing, ignore_conflicts=True)
        existing = {
            item.code: item
            for item in AttendanceStatusDefinition.objects.filter(
                company_id=company_id,
                code__in=[row[0] for row in DEFAULT_STATUSES],
            )
        }
    return existing


def ensure_default_attendance_statuses(sender=None, instance=None, created=False, **_kwargs):
    """Seed fixed attendance statuses when a company is first created."""
    if created and instance is not None:
        _default_status_map(instance.pk)


def _rule_in_scope(rule, employee):
    if rule.scope == AttendanceFormulaRule.Scope.ALL:
        return True
    if rule.scope == AttendanceFormulaRule.Scope.EMPLOYEE:
        return rule.employee_id == employee.pk
    if rule.scope == AttendanceFormulaRule.Scope.DEPARTMENT:
        return rule.department_id == employee.department_record_id
    if rule.scope == AttendanceFormulaRule.Scope.JOB_POSITION:
        return rule.job_position_id == employee.job_position_id
    return False


def rebuild_status_lines(attendance, employee, proposal):
    statuses = _default_status_map(employee.company_id)
    scope_query = Q(scope=AttendanceFormulaRule.Scope.ALL)
    scope_query |= Q(scope=AttendanceFormulaRule.Scope.EMPLOYEE, employee_id=employee.pk)
    if employee.department_record_id:
        scope_query |= Q(
            scope=AttendanceFormulaRule.Scope.DEPARTMENT,
            department_id=employee.department_record_id,
        )
    if employee.job_position_id:
        scope_query |= Q(
            scope=AttendanceFormulaRule.Scope.JOB_POSITION,
            job_position_id=employee.job_position_id,
        )
    rules = (
        AttendanceFormulaRule.objects.filter(
            company_id=employee.company_id,
            active=True,
            status_definition__active=True,
        )
        .filter(scope_query)
        .filter(Q(effective_from__isnull=True) | Q(effective_from__lte=proposal.work_date))
        .filter(Q(effective_to__isnull=True) | Q(effective_to__gte=proposal.work_date))
        .select_related("status_definition")
        .order_by("priority", "pk")
    )
    candidate_rules = list(rules[:1001])
    if len(candidate_rules) > 1000:
        raise ValidationError("More than 1000 attendance formulas match one employee day; narrow the rule scopes.")
    matched = [
        rule
        for rule in candidate_rules
        if _rule_in_scope(rule, employee) and formula_matches(rule.conditions, proposal.formula_values)
    ]
    primary = next(
        (rule for rule in matched if rule.status_definition.category == AttendanceStatusDefinition.Category.PRIMARY),
        None,
    )
    selected = []
    if primary:
        selected.append((primary.status_definition, primary, True))
    else:
        default_code = "PRESENT" if proposal.check_in_at else "ABSENT"
        selected.append((statuses[default_code], None, True))
    selected.extend(
        (rule.status_definition, rule, False)
        for rule in matched
        if rule.status_definition.category == AttendanceStatusDefinition.Category.SECONDARY
    )
    fallback_secondary = []
    if proposal.late_minutes:
        fallback_secondary.append(statuses["LATE"])
    if proposal.overtime_minutes:
        fallback_secondary.append(statuses["OVERTIME"])
    if proposal.missing_check_out:
        fallback_secondary.append(statuses["MISSING_CHECKOUT"])
    selected_status_ids = {status.pk for status, _rule, _primary in selected}
    selected.extend(
        (status, None, False) for status in fallback_secondary if status.pk not in selected_status_ids
    )
    deduplicated = []
    seen_status_ids = set()
    for status, rule, is_primary in selected:
        if status.pk in seen_status_ids:
            continue
        seen_status_ids.add(status.pk)
        deduplicated.append((status, rule, is_primary))
    selected = deduplicated
    AttendanceStatusLine.objects.filter(attendance=attendance).delete()
    AttendanceStatusLine.objects.bulk_create(
        [
            AttendanceStatusLine(
                attendance=attendance,
                status_definition=status,
                formula_rule=rule,
                is_primary=is_primary,
                sequence=index * 10,
            )
            for index, (status, rule, is_primary) in enumerate(selected, start=1)
        ]
    )


def persist_calculation(attendance, employee, schedule, shift, proposal):
    AttendanceCalculation.objects.update_or_create(
        attendance=attendance,
        defaults={
            "schedule": schedule,
            "shift": shift,
            "check_in_work_location_id": proposal.check_in_work_location_id,
            "check_out_work_location_id": proposal.check_out_work_location_id,
            "scheduled_start_at": proposal.scheduled_start_at,
            "scheduled_end_at": proposal.scheduled_end_at,
            "break_out_at": proposal.break_out_at,
            "break_in_at": proposal.break_in_at,
            "worked_minutes": proposal.worked_minutes,
            "break_minutes": proposal.break_minutes,
            "late_minutes": proposal.late_minutes,
            "early_leave_minutes": proposal.early_leave_minutes,
            "overtime_minutes": proposal.overtime_minutes,
            "missing_check_out": proposal.missing_check_out,
            "source_fingerprint": proposal.source_fingerprint,
            "calculated_at": timezone.now(),
        },
    )
    rebuild_status_lines(attendance, employee, proposal)


def proposal_from_attendance(attendance, employee, schedule, shift):
    zone = _timezone_for(employee)
    scheduled_start = _aware(attendance.attendance_date, shift.start_time, zone)
    scheduled_end_date = attendance.attendance_date + timedelta(
        days=1 if shift.end_time < shift.start_time else 0
    )
    scheduled_end = _aware(scheduled_end_date, shift.end_time, zone)
    check_in_at = attendance.check_in_at
    if check_in_at is None and attendance.check_in:
        check_in_at = _aware(attendance.attendance_date, attendance.check_in, zone)
    check_out_at = attendance.check_out_at
    if check_out_at is None and attendance.check_out:
        out_date = attendance.attendance_date
        if shift.end_time < shift.start_time or (
            attendance.check_in and attendance.check_out <= attendance.check_in
        ):
            out_date += timedelta(days=1)
        check_out_at = _aware(out_date, attendance.check_out, zone)
    existing = AttendanceCalculation.objects.filter(attendance=attendance).first()
    break_out_at = existing.break_out_at if existing else None
    break_in_at = existing.break_in_at if existing else None
    break_minutes = (
        _minutes(break_in_at - break_out_at)
        if break_out_at and break_in_at and break_in_at > break_out_at
        else 0
    )
    total_minutes = _minutes(check_out_at - check_in_at) if check_in_at and check_out_at else 0
    fingerprint = sha256(
        f"correction:{attendance.pk}:{check_in_at}:{check_out_at}:{break_out_at}:{break_in_at}".encode()
    ).hexdigest()
    return AttendanceProposal(
        work_date=attendance.attendance_date,
        check_in_at=check_in_at,
        check_out_at=check_out_at,
        break_out_at=break_out_at,
        break_in_at=break_in_at,
        check_in_work_location_id=(existing.check_in_work_location_id if existing else None),
        check_out_work_location_id=(existing.check_out_work_location_id if existing else None),
        scheduled_start_at=scheduled_start,
        scheduled_end_at=scheduled_end,
        worked_minutes=max(0, total_minutes - break_minutes),
        break_minutes=break_minutes,
        late_minutes=_minutes(check_in_at - scheduled_start) if check_in_at else 0,
        early_leave_minutes=_minutes(scheduled_end - check_out_at) if check_out_at else 0,
        overtime_minutes=_minutes(check_out_at - scheduled_end) if check_out_at else 0,
        missing_check_out=check_in_at is not None and check_out_at is None,
        source_fingerprint=fingerprint,
    )


@transaction.atomic
def recalculate_attendance(attendance_id):
    attendance = (
        Attendance.objects.select_for_update(of=("self",))
        .select_related("employee__work_location")
        .get(pk=attendance_id)
    )
    employee = attendance.employee
    schedule, shift = _schedule_for(employee, attendance.attendance_date, lock=True)
    proposal = proposal_from_attendance(attendance, employee, schedule, shift)
    persist_calculation(attendance, employee, schedule, shift, proposal)
    return attendance, proposal


@transaction.atomic
def process_employee_day(employee_id, work_date, *, expected_company_id=None):
    employee = (
        Employee.objects.select_for_update(of=("self",))
        .select_related("work_location")
        .get(pk=employee_id)
    )
    if expected_company_id is not None and employee.company_id != expected_company_id:
        raise ValidationError("Employee company changed after the punch was selected. Reload the record.")
    schedule, shift = _schedule_for(employee, work_date, lock=True)
    window_start, window_end = _raw_window(employee, work_date, shift)
    raw_queryset = (
        RawAttendance.objects.select_for_update(of=("self",))
        .filter(
            employee_id=employee.pk,
            approval_status__in=[
                RawAttendance.ApprovalStatus.APPROVED,
                RawAttendance.ApprovalStatus.NOT_REQUIRED,
            ],
            captured_at__gte=window_start,
            captured_at__lt=window_end,
        )
        .select_related("work_location")
        .defer("face_image_content")
        .order_by("captured_at", "pk")
    )
    raw_events = list(raw_queryset[:1001])
    if len(raw_events) > 1000:
        raise ValidationError("More than 1000 approved raw punches exist for one work date; split or archive the source data.")
    if not raw_events:
        raise ValidationError("No approved raw attendance exists for this work date.")
    proposal = build_proposal(employee, work_date, raw_events, schedule, shift)
    if proposal.check_in_at is None:
        raise ValidationError("At least one approved work punch is required.")
    if AttendanceChangeRequest.objects.filter(
        employee_id=employee.pk,
        status__in=["submitted", "approved"],
    ).filter(
        Q(correction_lines__attendance_date=work_date)
        | Q(correction_lines__isnull=True, attendance_date=work_date)
    ).exists():
        raise ValidationError("An attendance correction protects this day from raw-punch recomputation.")

    attendance = (
        Attendance.objects.select_for_update()
        .filter(employee_id=employee.pk, attendance_date=work_date)
        .first()
    )
    if attendance and not attendance.from_raw_attendance:
        raise ValidationError("Daily attendance already exists; use the correction workflow instead.")
    attendance_values = {
        "check_in": timezone.localtime(proposal.check_in_at, _timezone_for(employee)).time().replace(tzinfo=None),
        "check_out": (
            timezone.localtime(proposal.check_out_at, _timezone_for(employee)).time().replace(tzinfo=None)
            if proposal.check_out_at
            else None
        ),
        "check_in_at": proposal.check_in_at,
        "check_out_at": proposal.check_out_at,
        "from_raw_attendance": True,
        "status": Attendance.Status.PRESENT,
        "note": "Calculated from approved raw punches",
    }
    if attendance is None:
        attendance = Attendance.objects.create(
            employee=employee,
            attendance_date=work_date,
            **attendance_values,
        )
    else:
        for field, value in attendance_values.items():
            setattr(attendance, field, value)
        attendance.save(update_fields=[*attendance_values, "updated_at"])

    persist_calculation(attendance, employee, schedule, shift, proposal)
    processed_at = timezone.now()
    raw_queryset.update(
        processed=True,
        state=RawAttendance.State.PROCESSED,
        processing_started_at=None,
        last_processed_at=processed_at,
        last_error_code="",
        processing_error="",
        updated_at=processed_at,
    )
    return attendance, proposal, [event.pk for event in raw_events]


@transaction.atomic
def process_raw_event(raw_id, *, expected_company_id=None):
    raw = (
        RawAttendance.objects.select_related("employee__work_location")
        .defer("face_image_content")
        .get(pk=raw_id)
    )
    if raw.approval_status not in {
        RawAttendance.ApprovalStatus.APPROVED,
        RawAttendance.ApprovalStatus.NOT_REQUIRED,
    }:
        raise ValidationError("Only approved raw attendance can be processed.")
    work_date = work_date_for_raw(raw.employee, raw)
    return process_employee_day(
        raw.employee_id,
        work_date,
        expected_company_id=expected_company_id,
    )


@transaction.atomic
def create_scheduled_absences(company_id, work_date, *, after_employee_id=0, batch_size=200):
    """Create one bounded batch of missing scheduled attendance rows.

    The returned cursor makes the daily job resumable and keeps memory/query
    growth independent of the tenant's total employee count.
    """
    if not 1 <= batch_size <= 1000:
        raise ValidationError("Batch size must be between 1 and 1000.")
    weekday = ("Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun")[work_date.weekday()]
    employee_ids = list(
        ScheduleAssignment.objects.filter(
            employee__company_id=company_id,
            employee__status=Employee.Status.ACTIVE,
            employee_id__gt=after_employee_id,
            active=True,
            schedule__active=True,
            schedule__shift__active=True,
            date_start__lte=work_date,
        )
        .filter(Q(date_end__isnull=True) | Q(date_end__gte=work_date))
        .filter(schedule__working_days__contains=weekday)
        .order_by("employee_id")
        .values_list("employee_id", flat=True)
        .distinct()[:batch_size]
    )
    if not employee_ids:
        return {"created": 0, "next_cursor": after_employee_id, "complete": True}

    employees = {
        employee.pk: employee
        for employee in Employee.objects.select_for_update(of=("self",))
        .filter(pk__in=employee_ids)
        .select_related("work_location")
    }
    existing_dates = set(
        Attendance.objects.filter(
            employee_id__in=employee_ids,
            attendance_date=work_date,
        ).values_list("employee_id", flat=True)
    )
    leave_employee_ids = set(
        LeaveRequest.objects.filter(
            employee_id__in=employee_ids,
            status="approved",
            start_date__lte=work_date,
            end_date__gte=work_date,
        )
        .values_list("employee_id", flat=True)
    )
    assignments = list(
        ScheduleAssignment.objects.select_for_update()
        .filter(
            employee_id__in=employee_ids,
            active=True,
            schedule__active=True,
            schedule__shift__active=True,
            schedule__working_days__contains=weekday,
            date_start__lte=work_date,
        )
        .filter(Q(date_end__isnull=True) | Q(date_end__gte=work_date))
        .select_related("schedule__shift")
        .order_by("employee_id", "-date_start", "-pk")[:2001]
    )
    if len(assignments) > 2000:
        raise ValidationError("Too many schedule assignments exist in one absence batch.")
    assignments_by_employee = {}
    ambiguous_employee_ids = set()
    for assignment in assignments:
        if assignment.employee_id in assignments_by_employee:
            ambiguous_employee_ids.add(assignment.employee_id)
        assignments_by_employee[assignment.employee_id] = assignment
    if ambiguous_employee_ids:
        raise ValidationError("An employee has overlapping active schedule assignments for this date.")

    proposals = {}
    attendance_rows = []
    for employee_id in employee_ids:
        if employee_id in existing_dates or employee_id in leave_employee_ids:
            continue
        employee = employees[employee_id]
        assignment = assignments_by_employee.get(employee_id)
        if assignment is None:
            continue
        schedule, shift = assignment.schedule, assignment.schedule.shift
        if schedule.company_id != company_id or shift.company_id != company_id:
            raise ValidationError("Schedule and shift must belong to the absence job company.")
        proposal = build_proposal(employee, work_date, [], schedule, shift)
        proposals[employee_id] = (schedule, shift, proposal)
        attendance_rows.append(Attendance(
            employee=employee,
            attendance_date=work_date,
            status=Attendance.Status.ABSENT,
            note="Created from scheduled no-attendance job",
        ))
    Attendance.objects.bulk_create(attendance_rows, batch_size=500)
    AttendanceCalculation.objects.bulk_create(
        [
            AttendanceCalculation(
                attendance=attendance,
                schedule=proposals[attendance.employee_id][0],
                shift=proposals[attendance.employee_id][1],
                scheduled_start_at=proposals[attendance.employee_id][2].scheduled_start_at,
                scheduled_end_at=proposals[attendance.employee_id][2].scheduled_end_at,
                source_fingerprint=proposals[attendance.employee_id][2].source_fingerprint,
                calculated_at=timezone.now(),
            )
            for attendance in attendance_rows
        ],
        batch_size=500,
    )
    absent_status = _default_status_map(company_id)["ABSENT"]
    AttendanceStatusLine.objects.bulk_create(
        [
            AttendanceStatusLine(
                attendance=attendance,
                status_definition=absent_status,
                is_primary=True,
                sequence=10,
            )
            for attendance in attendance_rows
        ],
        batch_size=500,
    )
    return {
        "created": len(attendance_rows),
        "next_cursor": employee_ids[-1],
        "complete": len(employee_ids) < batch_size,
    }
