"""HMX-parity attendance recomputation workflow owned by the HR module.

The list and record pages stay on the shared ERP entity views. This module
owns the wizard form, bounded recompute engine, review actions, and detail
presentation so no attendance-specific branch is added to ``core.views``.
"""

from __future__ import annotations

from collections import defaultdict
from datetime import date, datetime, time, timedelta
from decimal import Decimal
from time import monotonic
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from django import forms
from django.conf import settings
from django.contrib import messages
from django.core.exceptions import ValidationError
from django.db import transaction
from django.db.models import Count, Max, Q
from django.shortcuts import redirect, render
from django.urls import reverse
from django.utils import timezone

from core.developer import developer_metadata
from core.forms import StyledModelForm
from core.models import Attendance, Company, Employee

from .attendance_engine import (
    AttendanceProposal,
    _default_status_map,
    _rule_in_scope,
    build_proposal,
    formula_matches,
)
from .models import (
    AttendanceCalculation,
    AttendanceFormulaRule,
    AttendanceRecompute,
    AttendanceRecomputeTransaction,
    AttendanceStatusDefinition,
    AttendanceStatusLine,
    Payslip,
    RawAttendance,
    ScheduleAssignment,
)


ENGINE_VERSION = "gsshop-1.1.0"
MAX_SCOPE_EMPLOYEES = 5_000
MAX_RAW_EVENTS = 100_000
MAX_TRANSACTIONS = 50_000
MAX_ASSIGNMENTS = 20_000
MAX_DETAIL_TRANSACTIONS = 500
MAX_FORMULA_RULES = 10_000


class AttendanceRecomputeCreateForm(StyledModelForm):
    """Persistent equivalent of the HMX Attendance Recompute wizard."""

    class Meta:
        model = AttendanceRecompute
        fields = [
            "company",
            "date_from",
            "date_to",
            "scope_type",
            "employees",
            "departments",
            "job_positions",
            "work_locations",
            "recompute_mode",
            "force_rebuild",
            "reason",
        ]
        widgets = {
            "date_from": forms.DateInput(attrs={"type": "date"}),
            "date_to": forms.DateInput(attrs={"type": "date"}),
            "reason": forms.Textarea(attrs={"rows": 3, "placeholder": "Why is this recomputation needed?"}),
        }
        labels = {
            "employees": "Employees",
            "departments": "Departments",
            "job_positions": "Jobs",
            "work_locations": "Work Locations",
        }

    scope_fields = {
        AttendanceRecompute.ScopeType.EMPLOYEE: "employees",
        AttendanceRecompute.ScopeType.DEPARTMENT: "departments",
        AttendanceRecompute.ScopeType.JOB_POSITION: "job_positions",
        AttendanceRecompute.ScopeType.WORK_LOCATION: "work_locations",
    }

    def clean(self):
        cleaned = super().clean()
        company = cleaned.get("company")
        scope_type = cleaned.get("scope_type")
        selected_field = self.scope_fields.get(scope_type)
        selected = cleaned.get(selected_field) if selected_field else None
        has_selected = selected is not None and selected.exists()
        if selected_field and not has_selected:
            self.add_error(selected_field, "Select at least one record for this scope.")
        if company and has_selected and selected.exclude(company=company).exists():
            self.add_error(selected_field, "Every selected scope record must belong to the recompute company.")
        return cleaned


class AttendanceRecomputeForm(StyledModelForm):
    """Read-only HMX log form; only Branch remains editable until applied."""

    created_by_display = forms.CharField(label="Created By", required=False)
    started_at_display = forms.DateTimeField(label="Started At", required=False)
    finished_at_display = forms.DateTimeField(label="Finished At", required=False)
    applied_at_display = forms.DateTimeField(label="Applied At", required=False)
    archived_count_display = forms.IntegerField(label="Archive Integrity", required=False)

    class Meta:
        model = AttendanceRecompute
        fields = [
            "reference",
            "created_by_display",
            "trigger_type",
            "started_at_display",
            "company",
            "branch",
            "finished_at_display",
            "applied_at_display",
            "archived_count_display",
            "date_from",
            "date_to",
            "scope_type",
            "employees",
            "departments",
            "job_positions",
            "work_locations",
            "recompute_mode",
            "force_rebuild",
            "reason",
        ]
        widgets = {"reason": forms.Textarea(attrs={"rows": 3})}
        labels = {
            "reference": "Name",
            "employees": "Employees",
            "departments": "Departments",
            "job_positions": "Jobs",
            "work_locations": "Work Locations",
        }

    scope_fields = {
        AttendanceRecompute.ScopeType.EMPLOYEE: "employees",
        AttendanceRecompute.ScopeType.DEPARTMENT: "departments",
        AttendanceRecompute.ScopeType.JOB_POSITION: "job_positions",
        AttendanceRecompute.ScopeType.WORK_LOCATION: "work_locations",
    }

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        if self.instance.pk:
            self.initial.update(
                {
                    "created_by_display": self.instance.created_by_name,
                    "started_at_display": self.instance.started_at,
                    "finished_at_display": self.instance.finished_at,
                    "applied_at_display": self.instance.applied_at,
                    "archived_count_display": self.instance.archived_count,
                }
            )
        active_scope_field = self.scope_fields.get(getattr(self.instance, "scope_type", ""))
        for field_name in tuple(self.scope_fields.values()):
            if self.instance.pk and field_name != active_scope_field:
                self.fields.pop(field_name, None)
        for field_name, field in self.fields.items():
            field.disabled = field_name != "branch" or self.instance.state == AttendanceRecompute.State.APPLIED


def _display_name(user):
    if not user:
        return ""
    return user.get_full_name() or user.get_username()


def _next_reference(company_id):
    today = timezone.localdate()
    prefix = f"RCA/{today.year:04d}/{today.month:02d}/"
    latest = (
        AttendanceRecompute.objects.filter(company_id=company_id, reference__startswith=prefix)
        .aggregate(value=Max("reference"))["value"]
    )
    sequence = 1
    if latest:
        tail = latest.rsplit("/", 1)[-1]
        if tail.isdecimal():
            sequence = int(tail) + 1
    return f"{prefix}{sequence:04d}"


def _estimate(form):
    selected_field = form.scope_fields[form.cleaned_data["scope_type"]]
    employee_count = form.cleaned_data[selected_field].count()
    workday_count = (form.cleaned_data["date_to"] - form.cleaned_data["date_from"]).days + 1
    raw_count = employee_count * workday_count * 2
    seconds = raw_count / 10
    if seconds < 60:
        duration = f"~{int(seconds)} Seconds"
    elif seconds < 3600:
        duration = f"~{int(seconds / 60)} Minutes"
    else:
        duration = f"~{seconds / 3600:.1f} Hours"
    return employee_count, workday_count, raw_count, duration


def create_attendance_recompute(request, config, scope_form):
    form = AttendanceRecomputeCreateForm(request.POST or None)
    scope_form(form)
    if form.is_valid():
        employee_count, workday_count, raw_count, duration = _estimate(form)
        with transaction.atomic():
            company = Company.objects.select_for_update().get(pk=form.cleaned_data["company"].pk)
            log = AttendanceRecompute.objects.create(
                reference=_next_reference(company.pk),
                state=AttendanceRecompute.State.QUEUED,
                trigger_type=AttendanceRecompute.TriggerType.MANUAL,
                company=company,
                branch=getattr(request, "active_branch", None),
                date_from=form.cleaned_data["date_from"],
                date_to=form.cleaned_data["date_to"],
                scope_type=form.cleaned_data["scope_type"],
                recompute_mode=form.cleaned_data["recompute_mode"],
                force_rebuild=form.cleaned_data["force_rebuild"],
                reason=form.cleaned_data["reason"] or "Manual recomputation triggered from wizard.",
                created_by=request.user,
                created_by_name=_display_name(request.user),
                requested_at=timezone.now(),
                engine_version=ENGINE_VERSION,
                estimated_employee_count=employee_count,
                estimated_workday_count=workday_count,
                estimated_raw_count=raw_count,
                estimated_duration_label=duration,
            )
            scope_field = AttendanceRecomputeCreateForm.scope_fields[log.scope_type]
            getattr(log, scope_field).set(form.cleaned_data[scope_field])
        process_attendance_recompute(log.pk)
        messages.success(request, "Attendance recomputation created and processed for review.")
        return redirect("entity_edit", entity="attendance-recomputes", pk=log.pk)
    return render(
        request,
        "core/entity_form.html",
        {
            "form": form,
            "config": config,
            "entity": "attendance-recomputes",
            "mode": "Create",
            "developer_meta": developer_metadata(AttendanceRecompute, entity="attendance-recomputes"),
        },
    )


def _bounded_ids(queryset, limit, label):
    values = list(queryset.order_by("pk").values_list("pk", flat=True)[: limit + 1])
    if len(values) > limit:
        raise ValidationError(f"{label} exceeds the supported {limit:,}-record processing batch.")
    return values


def _resolve_scope_ids(log):
    employees = Employee.objects.filter(company_id=log.company_id, status=Employee.Status.ACTIVE)
    if log.scope_type == AttendanceRecompute.ScopeType.EMPLOYEE:
        employees = employees.filter(pk__in=log.employees.values("pk"))
    elif log.scope_type == AttendanceRecompute.ScopeType.DEPARTMENT:
        employees = employees.filter(department_record_id__in=log.departments.values("pk"))
    elif log.scope_type == AttendanceRecompute.ScopeType.JOB_POSITION:
        employees = employees.filter(job_position_id__in=log.job_positions.values("pk"))
    elif log.scope_type == AttendanceRecompute.ScopeType.WORK_LOCATION:
        employees = employees.filter(work_location_id__in=log.work_locations.values("pk"))
    else:
        return []
    return _bounded_ids(employees.distinct(), MAX_SCOPE_EMPLOYEES, "Employee scope")


def _zone_for(employee):
    name = getattr(getattr(employee, "work_location", None), "timezone", "") or settings.TIME_ZONE
    try:
        return ZoneInfo(name)
    except ZoneInfoNotFoundError:
        return ZoneInfo(settings.TIME_ZONE)


def _assignment_for(assignments, work_date):
    for assignment in assignments:
        if assignment.date_start <= work_date and (assignment.date_end is None or assignment.date_end >= work_date):
            return assignment
    return None


def _logical_date(raw, assignments_by_employee):
    zone = _zone_for(raw.employee)
    local = timezone.localtime(raw.captured_at, zone)
    work_date = local.date()
    if raw.event_type in {RawAttendance.EventType.CHECK_OUT, RawAttendance.EventType.BREAK_IN}:
        previous_date = work_date - timedelta(days=1)
        previous_assignment = _assignment_for(assignments_by_employee.get(raw.employee_id, ()), previous_date)
        if previous_assignment and previous_assignment.schedule.shift.end_time < previous_assignment.schedule.shift.start_time:
            scheduled_end = timezone.make_aware(
                datetime.combine(work_date, previous_assignment.schedule.shift.end_time),
                zone,
            )
            if raw.captured_at <= scheduled_end + timedelta(hours=6):
                return previous_date
    return work_date


def _attendance_snapshot(attendance):
    if attendance is None:
        return {}
    try:
        calculation = attendance.calculation
    except AttendanceCalculation.DoesNotExist:
        calculation = None
    return {
        "pk": attendance.pk,
        "check_in_at": attendance.check_in_at.isoformat() if attendance.check_in_at else None,
        "check_out_at": attendance.check_out_at.isoformat() if attendance.check_out_at else None,
        "status": attendance.status,
        "note": attendance.note,
        "updated_at": attendance.updated_at.isoformat() if attendance.updated_at else None,
        "source_fingerprint": calculation.source_fingerprint if calculation else "",
    }


def _proposal_payload(proposal, schedule, shift):
    return {
        "check_in_at": proposal.check_in_at.isoformat() if proposal.check_in_at else None,
        "check_out_at": proposal.check_out_at.isoformat() if proposal.check_out_at else None,
        "break_out_at": proposal.break_out_at.isoformat() if proposal.break_out_at else None,
        "break_in_at": proposal.break_in_at.isoformat() if proposal.break_in_at else None,
        "check_in_work_location_id": proposal.check_in_work_location_id,
        "check_out_work_location_id": proposal.check_out_work_location_id,
        "schedule_id": schedule.pk,
        "shift_id": shift.pk,
        "scheduled_start_at": proposal.scheduled_start_at.isoformat(),
        "scheduled_end_at": proposal.scheduled_end_at.isoformat(),
        "worked_minutes": proposal.worked_minutes,
        "break_minutes": proposal.break_minutes,
        "late_minutes": proposal.late_minutes,
        "early_leave_minutes": proposal.early_leave_minutes,
        "overtime_minutes": proposal.overtime_minutes,
        "missing_check_out": proposal.missing_check_out,
        "source_fingerprint": proposal.source_fingerprint,
    }


def _changed_fields(previous, payload):
    if not previous:
        return []
    comparisons = {
        "check_in_at": payload["check_in_at"],
        "check_out_at": payload["check_out_at"],
        "status": Attendance.Status.PRESENT,
        "source_fingerprint": payload["source_fingerprint"],
    }
    return [field for field, value in comparisons.items() if previous.get(field) != value]


def _locked_periods(employee_ids, log):
    rows = list(
        Payslip.objects.filter(
            employee_id__in=employee_ids,
            status__in=[Payslip.Status.CONFIRMED, Payslip.Status.PAID],
            period_start__lte=log.date_to,
            period_end__gte=log.date_from,
        )
        .order_by("employee_id", "period_start", "pk")
        .values_list("employee_id", "period_start", "period_end")[: MAX_TRANSACTIONS + 1]
    )
    if len(rows) > MAX_TRANSACTIONS:
        raise ValidationError("Payroll lock evidence exceeds the supported processing batch.")
    result = defaultdict(list)
    for employee_id, period_start, period_end in rows:
        result[employee_id].append((period_start, period_end))
    return result


def _is_payroll_locked(locked_periods, employee_id, work_date):
    return any(start <= work_date <= end for start, end in locked_periods.get(employee_id, ()))


def _refresh_log_statistics(log):
    lines = log.transactions
    values = lines.aggregate(
        total_record=Count("pk"),
        success_count=Count(
            "pk", filter=Q(processing_state=AttendanceRecomputeTransaction.ProcessingState.SUCCESS)
        ),
        failed_count=Count(
            "pk", filter=Q(processing_state=AttendanceRecomputeTransaction.ProcessingState.FAILED)
        ),
        skipped_count=Count(
            "pk", filter=Q(processing_state=AttendanceRecomputeTransaction.ProcessingState.SKIPPED)
        ),
        proposed_created_count=Count(
            "pk", filter=Q(outcome=AttendanceRecomputeTransaction.Outcome.CREATED)
        ),
        proposed_updated_count=Count(
            "pk", filter=Q(outcome=AttendanceRecomputeTransaction.Outcome.UPDATED)
        ),
        unchanged_count=Count(
            "pk", filter=Q(outcome=AttendanceRecomputeTransaction.Outcome.UNCHANGED)
        ),
        applied_count=Count("pk", filter=Q(is_applied=True)),
        archived_count=Count(
            "pk", filter=Q(is_applied=True, previous_attendance__isnull=False)
        ),
    )
    processed = values["success_count"] + values["failed_count"] + values["skipped_count"]
    values["progress_percentage"] = (
        Decimal(processed * 100) / Decimal(values["total_record"])
        if values["total_record"]
        else Decimal("0")
    )
    values["has_error"] = bool(values["failed_count"] or log.error_message)
    AttendanceRecompute.objects.filter(pk=log.pk).update(**values, updated_at=timezone.now())
    for key, value in values.items():
        setattr(log, key, value)


def process_attendance_recompute(log_id):
    started_clock = monotonic()
    log = AttendanceRecompute.objects.get(pk=log_id)
    AttendanceRecompute.objects.filter(pk=log.pk).update(
        state=AttendanceRecompute.State.PROCESSING,
        started_at=timezone.now(),
        error_message="",
        warning_message="",
        updated_at=timezone.now(),
    )
    log.refresh_from_db()
    try:
        employee_ids = _resolve_scope_ids(log)
        if not employee_ids:
            raise ValidationError("No employees were found in the selected scope.")
        employees = {
            employee.pk: employee
            for employee in Employee.objects.filter(pk__in=employee_ids).select_related("work_location")
        }
        assignments = list(
            ScheduleAssignment.objects.filter(
                employee_id__in=employee_ids,
                active=True,
                schedule__active=True,
                schedule__shift__active=True,
                date_start__lte=log.date_to,
            )
            .filter(Q(date_end__isnull=True) | Q(date_end__gte=log.date_from - timedelta(days=1)))
            .select_related("schedule__shift")
            .order_by("employee_id", "-date_start", "-pk")[: MAX_ASSIGNMENTS + 1]
        )
        if len(assignments) > MAX_ASSIGNMENTS:
            raise ValidationError("Schedule assignments exceed the supported processing batch.")
        assignments_by_employee = defaultdict(list)
        for assignment in assignments:
            assignments_by_employee[assignment.employee_id].append(assignment)

        window_start = timezone.make_aware(
            datetime.combine(log.date_from - timedelta(days=1), time.min),
            ZoneInfo(settings.TIME_ZONE),
        )
        window_end = timezone.make_aware(
            datetime.combine(log.date_to + timedelta(days=2), time.min),
            ZoneInfo(settings.TIME_ZONE),
        )
        raw_events = list(
            RawAttendance.objects.filter(
                employee_id__in=employee_ids,
                approval_status=RawAttendance.ApprovalStatus.APPROVED,
                captured_at__gte=window_start,
                captured_at__lt=window_end,
            )
            .select_related("employee__work_location", "work_location")
            .defer("face_image_content")
            .order_by("employee_id", "captured_at", "pk")[: MAX_RAW_EVENTS + 1]
        )
        if len(raw_events) > MAX_RAW_EVENTS:
            raise ValidationError("Raw attendance exceeds the supported processing batch; narrow the period or scope.")

        grouped = defaultdict(list)
        for raw in raw_events:
            work_date = _logical_date(raw, assignments_by_employee)
            if log.date_from <= work_date <= log.date_to:
                grouped[(raw.employee_id, work_date)].append(raw)
        if len(grouped) > MAX_TRANSACTIONS:
            raise ValidationError("Recompute transactions exceed the supported processing batch; narrow the period or scope.")

        existing_attendance = {
            (item.employee_id, item.attendance_date): item
            for item in Attendance.objects.filter(
                employee_id__in=employee_ids,
                attendance_date__range=(log.date_from, log.date_to),
            ).select_related("calculation")
        }
        payroll_locks = _locked_periods(employee_ids, log)
        transaction_rows = []
        raw_ids_by_index = []
        locked_count = 0
        for (employee_id, work_date), events in sorted(grouped.items()):
            before = monotonic()
            assignment = _assignment_for(assignments_by_employee.get(employee_id, ()), work_date)
            previous_attendance = existing_attendance.get((employee_id, work_date))
            previous_values = _attendance_snapshot(previous_attendance)
            payroll_locked = _is_payroll_locked(payroll_locks, employee_id, work_date)
            if payroll_locked:
                locked_count += 1
            common = {
                "recompute": log,
                "employee_id": employee_id,
                "attendance_date": work_date,
                "raw_count": len(events),
                "previous_attendance": previous_attendance,
                "previous_status": previous_attendance.status if previous_attendance else "",
                "previous_values": previous_values,
                "payroll_locked": payroll_locked,
            }
            if payroll_locked and log.recompute_mode == AttendanceRecompute.RecomputeMode.SAFE:
                row = AttendanceRecomputeTransaction(
                    **common,
                    outcome=AttendanceRecomputeTransaction.Outcome.SKIPPED,
                    processing_state=AttendanceRecomputeTransaction.ProcessingState.SKIPPED,
                    excluded=True,
                    processing_note="Skipped: attendance date is locked by a confirmed or paid payroll.",
                )
            elif assignment is None:
                row = AttendanceRecomputeTransaction(
                    **common,
                    outcome=AttendanceRecomputeTransaction.Outcome.FAILED,
                    processing_state=AttendanceRecomputeTransaction.ProcessingState.FAILED,
                    status=AttendanceRecomputeTransaction.Status.FAILED,
                    error_message="No active schedule assignment covers this date.",
                )
            else:
                proposal = build_proposal(
                    employees[employee_id],
                    work_date,
                    events,
                    assignment.schedule,
                    assignment.schedule.shift,
                )
                if proposal.check_in_at is None:
                    row = AttendanceRecomputeTransaction(
                        **common,
                        outcome=AttendanceRecomputeTransaction.Outcome.FAILED,
                        processing_state=AttendanceRecomputeTransaction.ProcessingState.FAILED,
                        status=AttendanceRecomputeTransaction.Status.FAILED,
                        error_message="At least one approved check-in punch is required.",
                    )
                else:
                    payload = _proposal_payload(proposal, assignment.schedule, assignment.schedule.shift)
                    changed = _changed_fields(previous_values, payload)
                    if previous_attendance is None:
                        outcome = AttendanceRecomputeTransaction.Outcome.CREATED
                    elif changed or log.force_rebuild or log.recompute_mode == AttendanceRecompute.RecomputeMode.FULL_REBUILD:
                        outcome = AttendanceRecomputeTransaction.Outcome.UPDATED
                    else:
                        outcome = AttendanceRecomputeTransaction.Outcome.UNCHANGED
                    row = AttendanceRecomputeTransaction(
                        **common,
                        proposed_values=payload,
                        proposed_check_in=proposal.check_in_at,
                        proposed_check_out=proposal.check_out_at,
                        proposed_worked_hours=Decimal(proposal.worked_minutes) / Decimal(60),
                        proposed_attendance_status=Attendance.Status.PRESENT,
                        outcome=outcome,
                        processing_state=AttendanceRecomputeTransaction.ProcessingState.SUCCESS,
                        changed_fields=changed,
                        processing_note="Attendance recomputed successfully.",
                    )
            row.duration_ms = max(0, int((monotonic() - before) * 1000))
            transaction_rows.append(row)
            raw_ids_by_index.append([event.pk for event in events])

        if log.transactions.exists():
            raise ValidationError("This recompute log already contains review transactions.")
        AttendanceRecomputeTransaction.objects.bulk_create(transaction_rows, batch_size=500)
        through = AttendanceRecomputeTransaction.raw_attendance.through
        source_field = AttendanceRecomputeTransaction.raw_attendance.field.m2m_field_name()
        target_field = AttendanceRecomputeTransaction.raw_attendance.field.m2m_reverse_field_name()
        through.objects.bulk_create(
            [
                through(**{f"{source_field}_id": row.pk, f"{target_field}_id": raw_id})
                for row, raw_ids in zip(transaction_rows, raw_ids_by_index)
                for raw_id in raw_ids
            ],
            batch_size=1_000,
            ignore_conflicts=True,
        )
        warning = ""
        if not raw_events:
            warning = "No approved raw attendance records were found in the selected range."
        elif locked_count:
            action = "skipped" if log.recompute_mode == AttendanceRecompute.RecomputeMode.SAFE else "recomputed"
            warning = f"{locked_count} attendance day(s) were {action} despite payroll lock review."
        AttendanceRecompute.objects.filter(pk=log.pk).update(
            state=AttendanceRecompute.State.READY_FOR_REVIEW,
            finished_at=timezone.now(),
            processing_duration=Decimal(str(round(monotonic() - started_clock, 3))),
            warning_message=warning,
            updated_at=timezone.now(),
        )
        log.refresh_from_db()
        _refresh_log_statistics(log)
        return log
    except Exception as exc:
        message = "; ".join(exc.messages) if isinstance(exc, ValidationError) else str(exc)
        AttendanceRecompute.objects.filter(pk=log.pk).update(
            state=AttendanceRecompute.State.FAILED,
            finished_at=timezone.now(),
            processing_duration=Decimal(str(round(monotonic() - started_clock, 3))),
            error_message=message,
            has_error=True,
            updated_at=timezone.now(),
        )
        log.refresh_from_db()
        return log


def _parse_datetime(value):
    return datetime.fromisoformat(value) if value else None


def _proposal_from_payload(transaction_row):
    payload = transaction_row.proposed_values
    return AttendanceProposal(
        work_date=transaction_row.attendance_date,
        check_in_at=_parse_datetime(payload.get("check_in_at")),
        check_out_at=_parse_datetime(payload.get("check_out_at")),
        break_out_at=_parse_datetime(payload.get("break_out_at")),
        break_in_at=_parse_datetime(payload.get("break_in_at")),
        check_in_work_location_id=payload.get("check_in_work_location_id"),
        check_out_work_location_id=payload.get("check_out_work_location_id"),
        scheduled_start_at=_parse_datetime(payload.get("scheduled_start_at")),
        scheduled_end_at=_parse_datetime(payload.get("scheduled_end_at")),
        worked_minutes=payload.get("worked_minutes", 0),
        break_minutes=payload.get("break_minutes", 0),
        late_minutes=payload.get("late_minutes", 0),
        early_leave_minutes=payload.get("early_leave_minutes", 0),
        overtime_minutes=payload.get("overtime_minutes", 0),
        missing_check_out=payload.get("missing_check_out", False),
        source_fingerprint=payload.get("source_fingerprint", ""),
    )


def _status_rows(company_id, attendance_proposals):
    statuses = _default_status_map(company_id)
    rules = list(
        AttendanceFormulaRule.objects.filter(
            company_id=company_id,
            active=True,
            status_definition__active=True,
        )
        .select_related("status_definition")
        .order_by("priority", "pk")[: MAX_FORMULA_RULES + 1]
    )
    if len(rules) > MAX_FORMULA_RULES:
        raise ValidationError("Attendance formula rules exceed the supported processing batch.")
    result = []
    for attendance, employee, proposal in attendance_proposals:
        matched = [
            rule
            for rule in rules
            if (rule.effective_from is None or rule.effective_from <= proposal.work_date)
            and (rule.effective_to is None or rule.effective_to >= proposal.work_date)
            and _rule_in_scope(rule, employee)
            and formula_matches(rule.conditions, proposal.formula_values)
        ]
        primary = next(
            (
                rule
                for rule in matched
                if rule.status_definition.category == AttendanceStatusDefinition.Category.PRIMARY
            ),
            None,
        )
        selected = [
            (primary.status_definition, primary, True)
            if primary
            else (statuses["PRESENT" if proposal.check_in_at else "ABSENT"], None, True)
        ]
        selected.extend(
            (rule.status_definition, rule, False)
            for rule in matched
            if rule.status_definition.category == AttendanceStatusDefinition.Category.SECONDARY
        )
        fallback = []
        if proposal.late_minutes:
            fallback.append(statuses["LATE"])
        if proposal.overtime_minutes:
            fallback.append(statuses["OVERTIME"])
        if proposal.missing_check_out:
            fallback.append(statuses["MISSING_CHECKOUT"])
        selected_ids = {status.pk for status, _rule, _primary in selected}
        selected.extend((status, None, False) for status in fallback if status.pk not in selected_ids)
        seen = set()
        sequence = 10
        for status, rule, is_primary in selected:
            if status.pk in seen:
                continue
            seen.add(status.pk)
            result.append(
                AttendanceStatusLine(
                    attendance=attendance,
                    status_definition=status,
                    formula_rule=rule,
                    is_primary=is_primary,
                    sequence=sequence,
                )
            )
            sequence += 10
    return result


@transaction.atomic
def apply_recompute_transactions(log_id, actor, transaction_ids=None):
    log = AttendanceRecompute.objects.select_for_update().get(pk=log_id)
    if log.state != AttendanceRecompute.State.READY_FOR_REVIEW:
        raise ValidationError('Only logs in "Ready for Review" can be applied.')
    lines = AttendanceRecomputeTransaction.objects.select_for_update(of=("self",)).filter(
        recompute=log,
        processing_state=AttendanceRecomputeTransaction.ProcessingState.SUCCESS,
        outcome__in=[
            AttendanceRecomputeTransaction.Outcome.CREATED,
            AttendanceRecomputeTransaction.Outcome.UPDATED,
        ],
        excluded=False,
        is_applied=False,
    )
    if transaction_ids is not None:
        lines = lines.filter(pk__in=transaction_ids)
    lines = list(lines.select_related("employee", "previous_attendance").order_by("pk")[: MAX_TRANSACTIONS + 1])
    if len(lines) > MAX_TRANSACTIONS:
        raise ValidationError("Eligible transactions exceed the supported application batch.")
    if not lines:
        raise ValidationError("No eligible transactions are available to apply.")

    employee_ids = {line.employee_id for line in lines}
    dates = {line.attendance_date for line in lines}
    attendance_by_key = {
        (item.employee_id, item.attendance_date): item
        for item in Attendance.objects.select_for_update(of=("self",)).filter(
            employee_id__in=employee_ids,
            attendance_date__in=dates,
        ).select_related("calculation")
    }
    now = timezone.now()
    new_attendance = []
    changed_attendance = []
    proposals_by_line = {}
    for line in lines:
        current = attendance_by_key.get((line.employee_id, line.attendance_date))
        if _attendance_snapshot(current) != line.previous_values:
            raise ValidationError(
                f"Conflict on {line.employee} / {line.attendance_date}: attendance changed after recompute."
            )
        proposal = _proposal_from_payload(line)
        proposals_by_line[line.pk] = proposal
        zone = _zone_for(line.employee)
        values = {
            "check_in": (
                timezone.localtime(proposal.check_in_at, zone).time().replace(tzinfo=None)
                if proposal.check_in_at
                else None
            ),
            "check_out": (
                timezone.localtime(proposal.check_out_at, zone).time().replace(tzinfo=None)
                if proposal.check_out_at
                else None
            ),
            "check_in_at": proposal.check_in_at,
            "check_out_at": proposal.check_out_at,
            "from_raw_attendance": True,
            "status": Attendance.Status.PRESENT,
            "note": "Recomputed from approved raw punches",
        }
        if current is None:
            current = Attendance(employee=line.employee, attendance_date=line.attendance_date, **values)
            new_attendance.append(current)
            attendance_by_key[(line.employee_id, line.attendance_date)] = current
        else:
            for field, value in values.items():
                setattr(current, field, value)
            current.updated_at = now
            changed_attendance.append(current)
    Attendance.objects.bulk_create(new_attendance, batch_size=500)
    Attendance.objects.bulk_update(
        changed_attendance,
        ["check_in", "check_out", "check_in_at", "check_out_at", "from_raw_attendance", "status", "note", "updated_at"],
        batch_size=500,
    )

    attendance_ids = [attendance_by_key[(line.employee_id, line.attendance_date)].pk for line in lines]
    calculations = {
        item.attendance_id: item
        for item in AttendanceCalculation.objects.filter(attendance_id__in=attendance_ids)
    }
    new_calculations = []
    changed_calculations = []
    attendance_proposals = []
    for line in lines:
        attendance = attendance_by_key[(line.employee_id, line.attendance_date)]
        proposal = proposals_by_line[line.pk]
        payload = line.proposed_values
        values = {
            "schedule_id": payload.get("schedule_id"),
            "shift_id": payload.get("shift_id"),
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
            "calculated_at": now,
        }
        calculation = calculations.get(attendance.pk)
        if calculation is None:
            new_calculations.append(AttendanceCalculation(attendance=attendance, **values))
        else:
            for field, value in values.items():
                setattr(calculation, field, value)
            calculation.updated_at = now
            changed_calculations.append(calculation)
        attendance_proposals.append((attendance, line.employee, proposal))
    AttendanceCalculation.objects.bulk_create(new_calculations, batch_size=500)
    AttendanceCalculation.objects.bulk_update(
        changed_calculations,
        [
            "schedule", "shift", "check_in_work_location", "check_out_work_location",
            "scheduled_start_at", "scheduled_end_at", "break_out_at", "break_in_at",
            "worked_minutes", "break_minutes", "late_minutes", "early_leave_minutes",
            "overtime_minutes", "missing_check_out", "source_fingerprint", "calculated_at", "updated_at",
        ],
        batch_size=500,
    )
    AttendanceStatusLine.objects.filter(attendance_id__in=attendance_ids).delete()
    AttendanceStatusLine.objects.bulk_create(
        _status_rows(log.company_id, attendance_proposals),
        batch_size=500,
    )
    raw_ids = AttendanceRecomputeTransaction.raw_attendance.through.objects.filter(
        attendancerecomputetransaction_id__in=[line.pk for line in lines]
    ).values("rawattendance_id")
    RawAttendance.objects.filter(pk__in=raw_ids).update(
        processed=True,
        processing_error="",
        updated_at=now,
    )
    for line in lines:
        line.is_applied = True
        line.status = AttendanceRecomputeTransaction.Status.APPLIED
        line.applied_attendance = attendance_by_key[(line.employee_id, line.attendance_date)]
        line.updated_at = now
    AttendanceRecomputeTransaction.objects.bulk_update(
        lines,
        ["is_applied", "status", "applied_attendance", "updated_at"],
        batch_size=500,
    )
    remaining = AttendanceRecomputeTransaction.objects.filter(
        recompute=log,
        processing_state=AttendanceRecomputeTransaction.ProcessingState.SUCCESS,
        outcome__in=[
            AttendanceRecomputeTransaction.Outcome.CREATED,
            AttendanceRecomputeTransaction.Outcome.UPDATED,
        ],
        excluded=False,
        is_applied=False,
    ).exists()
    if not remaining:
        log.state = AttendanceRecompute.State.APPLIED
        log.applied_at = now
        log.applied_by = actor
        log.applied_by_name = _display_name(actor)
        log.save(update_fields=["state", "applied_at", "applied_by", "applied_by_name", "updated_at"])
    _refresh_log_statistics(log)
    return log


def apply_all_recompute(log, actor):
    return apply_recompute_transactions(log.pk, actor)


def reject_all_recompute(log, actor):
    if log.state not in {
        AttendanceRecompute.State.READY_FOR_REVIEW,
        AttendanceRecompute.State.PROCESSING,
        AttendanceRecompute.State.FAILED,
    }:
        raise ValidationError("This recompute log can no longer be rejected.")
    AttendanceRecomputeTransaction.objects.filter(recompute=log, is_applied=False).update(
        status=AttendanceRecomputeTransaction.Status.REJECTED,
        outcome=AttendanceRecomputeTransaction.Outcome.SKIPPED,
        processing_state=AttendanceRecomputeTransaction.ProcessingState.SKIPPED,
        processing_note="Transaction rejected by user.",
        updated_at=timezone.now(),
    )
    log.state = AttendanceRecompute.State.REJECTED
    log.save(update_fields=["state", "updated_at"])
    _refresh_log_statistics(log)
    return log


def exclude_recompute_transaction(line, actor):
    if line.is_applied:
        raise ValidationError("An applied transaction can no longer be excluded.")
    if line.recompute.state != AttendanceRecompute.State.READY_FOR_REVIEW:
        raise ValidationError("Transactions can only be reviewed while the log is Ready for Review.")
    line.excluded = True
    line.save(update_fields=["excluded", "updated_at"])
    return line


def include_recompute_transaction(line, actor):
    if line.is_applied:
        raise ValidationError("An applied transaction can no longer be included.")
    if line.recompute.state != AttendanceRecompute.State.READY_FOR_REVIEW:
        raise ValidationError("Transactions can only be reviewed while the log is Ready for Review.")
    line.excluded = False
    line.save(update_fields=["excluded", "updated_at"])
    return line


def apply_recompute_transaction(line, actor):
    apply_recompute_transactions(line.recompute_id, actor, [line.pk])
    line.refresh_from_db()
    return line


def reject_recompute_transaction(line, actor):
    if line.is_applied:
        raise ValidationError("An applied transaction cannot be rejected.")
    if line.recompute.state != AttendanceRecompute.State.READY_FOR_REVIEW:
        raise ValidationError("Transactions can only be reviewed while the log is Ready for Review.")
    line.status = AttendanceRecomputeTransaction.Status.REJECTED
    line.outcome = AttendanceRecomputeTransaction.Outcome.SKIPPED
    line.processing_state = AttendanceRecomputeTransaction.ProcessingState.SKIPPED
    line.processing_note = "Transaction rejected by user."
    line.save(update_fields=["status", "outcome", "processing_state", "processing_note", "updated_at"])
    _refresh_log_statistics(line.recompute)
    return line


def _transaction_actions(log, line, return_url):
    if log.state != AttendanceRecompute.State.READY_FOR_REVIEW or line.is_applied:
        return []
    actions = []
    if line.excluded:
        actions.append(("Include", "include", False))
    else:
        actions.append(("Exclude", "exclude", False))
    if (
        not line.excluded
        and line.processing_state == AttendanceRecomputeTransaction.ProcessingState.SUCCESS
        and line.outcome in {
            AttendanceRecomputeTransaction.Outcome.CREATED,
            AttendanceRecomputeTransaction.Outcome.UPDATED,
        }
    ):
        actions.append(("Apply", "apply", True))
    actions.append(("Reject", "reject", False))
    return [
        {
            "label": label,
            "url": reverse(
                "document_action",
                kwargs={
                    "entity": "attendance-recompute-transactions",
                    "pk": line.pk,
                    "action": action,
                },
            ),
            "primary": primary,
            "next": return_url,
        }
        for label, action, primary in actions
    ]


def attendance_recompute_detail_context(request, log):
    rows = list(
        log.transactions.select_related("employee")
        .order_by("attendance_date", "employee__name", "pk")[: MAX_DETAIL_TRANSACTIONS + 1]
    )
    return_url = reverse("entity_edit", kwargs={"entity": "attendance-recomputes", "pk": log.pk})
    return {
        "detail_tables": [
            {
                "title": "Transactions",
                "headers": [
                    "Employee", "Attendance Date", "Raw Count", "Previous State", "In", "Out",
                    "Hours", "New Status", "Outcome", "Excluded", "Actions",
                ],
                "rows": [
                    [
                        line.employee,
                        line.attendance_date,
                        line.raw_count,
                        line.previous_status or "—",
                        line.proposed_check_in or "—",
                        line.proposed_check_out or "—",
                        line.proposed_worked_hours,
                        line.proposed_attendance_status or "—",
                        line.get_outcome_display(),
                        "Yes" if line.excluded else "No",
                        {"actions": _transaction_actions(log, line, return_url)},
                    ]
                    for line in rows[:MAX_DETAIL_TRANSACTIONS]
                ],
                "empty": "No recomputation transactions were generated.",
                "notice": (
                    f"Showing the first {MAX_DETAIL_TRANSACTIONS} transactions. Narrow the scope to review smaller batches."
                    if len(rows) > MAX_DETAIL_TRANSACTIONS
                    else ""
                ),
            }
        ],
        "detail_sections": [
            {
                "title": "Errors & Warnings",
                "rows": [
                    ("Error", log.error_message or "—"),
                    ("Warning", log.warning_message or "—"),
                ],
            }
        ] if log.error_message or log.warning_message else [],
    }
