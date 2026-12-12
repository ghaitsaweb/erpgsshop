"""Read-only Employee Attendance presentation matching the HMX HR workspace."""

from datetime import date, datetime, time, timedelta
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from django.conf import settings
from django import forms
from django.contrib import messages
from django.db import transaction
from django.db.models import Q
from django.http import Http404, HttpResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.utils import timezone
from django.utils.http import content_disposition_header

from core.developer import developer_metadata
from core.forms import StyledModelForm
from core.models import Attendance, Company, Employee
from core.record_navigation import build_record_navigation

from .forms import AttendanceChangeRequestForm
from .models import (
    AttendanceCalculation,
    AttendanceChangeRequest,
    AttendanceRecomputeTransaction,
    FaceRecognitionProfile,
    RawAttendance,
)


ATTENDANCE_FILTER_DAYS = 31
ATTENDANCE_MAX_FILTER_DAYS = 366
ATTENDANCE_DETAIL_EVENT_LIMIT = 50
ATTENDANCE_DETAIL_STATUS_LIMIT = 100


class EmployeeAttendanceForm(StyledModelForm):
    """Standard read-only form fields declared by the HMX attendance form."""

    class Meta:
        model = Attendance
        fields = [
            "employee",
            "attendance_date",
            "check_in_at",
            "check_out_at",
            "status",
            "from_raw_attendance",
            "note",
        ]
        labels = {
            "attendance_date": "Working Date",
            "check_in_at": "Check In",
            "check_out_at": "Check Out",
            "status": "Attendance Status",
            "from_raw_attendance": "From Raw Attendance",
        }
        widgets = {
            "check_in_at": forms.DateTimeInput(attrs={"type": "datetime-local"}),
            "check_out_at": forms.DateTimeInput(attrs={"type": "datetime-local"}),
        }


def _filter_dates(request):
    today = timezone.localdate()
    default_start = today - timedelta(days=ATTENDANCE_FILTER_DAYS - 1)
    try:
        date_to = date.fromisoformat(request.GET.get("date_to", ""))
    except (TypeError, ValueError):
        date_to = today
    try:
        date_from = date.fromisoformat(request.GET.get("date_from", ""))
    except (TypeError, ValueError):
        date_from = default_start
    if date_from > date_to:
        date_from, date_to = date_to, date_from
    earliest = date_to - timedelta(days=ATTENDANCE_MAX_FILTER_DAYS - 1)
    if date_from < earliest:
        date_from = earliest
    return date_from, date_to


def filter_attendance_list(request, queryset):
    """Keep the interactive attendance list bounded and company scoped."""
    date_from, date_to = _filter_dates(request)
    queryset = queryset.filter(attendance_date__range=(date_from, date_to))
    company_id = request.GET.get("company", "").strip()
    if company_id.isdecimal():
        queryset = queryset.filter(employee__company_id=int(company_id))
    status = request.GET.get("status", "").strip()
    supported_statuses = {value for value, _label in queryset.model.Status.choices}
    if status in supported_statuses:
        queryset = queryset.filter(status=status)
    primary_status = request.GET.get("primary_status", "").strip()[:120]
    if primary_status:
        queryset = queryset.filter(
            status_lines__is_primary=True,
        ).filter(
            Q(status_lines__status_definition__code__iexact=primary_status)
            | Q(status_lines__status_definition__name__iexact=primary_status)
        ).distinct()
    return queryset


def attendance_list_context(request, _queryset):
    date_from, date_to = _filter_dates(request)
    organization_context = getattr(request, "organization_context", None)
    allowed_company_ids = tuple(
        getattr(organization_context, "allowed_company_ids", ())
    )
    companies = Company.objects.filter(pk__in=allowed_company_ids).order_by("name", "pk")[:100]
    return {
        "attendance_filter": {
            "date_from": date_from.isoformat(),
            "date_to": date_to.isoformat(),
            "company": request.GET.get("company", "").strip(),
            "status": request.GET.get("status", "").strip(),
            "primary_status": request.GET.get("primary_status", "").strip()[:120],
            "companies": companies,
            "status_choices": Attendance.Status.choices,
        }
    }


def _employee_timezone(employee):
    timezone_name = getattr(getattr(employee, "work_location", None), "timezone", "")
    try:
        return ZoneInfo(timezone_name or settings.TIME_ZONE)
    except ZoneInfoNotFoundError:
        return ZoneInfo(settings.TIME_ZONE)


def _raw_event_bounds(attendance, calculation):
    zone = _employee_timezone(attendance.employee)
    start = timezone.make_aware(datetime.combine(attendance.attendance_date, time.min), zone)
    end = start + timedelta(days=1)
    if calculation and calculation.scheduled_end_at:
        end = max(end, calculation.scheduled_end_at + timedelta(hours=6))
    return start, end


def attendance_detail_context(_request, attendance):
    """Load each growing relation once, with an explicit display bound."""
    try:
        calculation = attendance.calculation
    except AttendanceCalculation.DoesNotExist:
        calculation = None

    status_rows = list(attendance.status_lines.all()[: ATTENDANCE_DETAIL_STATUS_LIMIT + 1])
    status_lines = status_rows[:ATTENDANCE_DETAIL_STATUS_LIMIT]
    primary_status = next((line for line in status_lines if line.is_primary), None)
    start, end = _raw_event_bounds(attendance, calculation)
    raw_rows = list(
        RawAttendance.objects.filter(
            employee_id=attendance.employee_id,
            captured_at__gte=start,
            captured_at__lt=end,
        )
        .select_related("work_location", "approval_by")
        .defer("face_image_content")
        .order_by("captured_at", "pk")[: ATTENDANCE_DETAIL_EVENT_LIMIT + 1]
    )
    raw_events = raw_rows[:ATTENDANCE_DETAIL_EVENT_LIMIT]
    check_in_event = next(
        (event for event in raw_events if event.event_type == RawAttendance.EventType.CHECK_IN),
        None,
    )
    check_out_event = next(
        (event for event in reversed(raw_events) if event.event_type == RawAttendance.EventType.CHECK_OUT),
        None,
    )
    recompute_transaction = (
        AttendanceRecomputeTransaction.objects.filter(
            employee_id=attendance.employee_id,
            attendance_date=attendance.attendance_date,
        )
        .select_related("recompute")
        .order_by("-created_at", "-pk")
        .first()
    )
    face_profile = FaceRecognitionProfile.objects.filter(
        employee_id=attendance.employee_id,
        active=True,
    ).defer("face_image_content", "face_descriptor").first()
    shift = calculation.shift if calculation else None
    schedule = calculation.schedule if calculation else None
    allowed_break_minutes = shift.break_minutes if shift else 0
    actual_break_minutes = calculation.break_minutes if calculation else 0
    primary_status_label = (
        str(primary_status.status_definition)
        if primary_status
        else attendance.get_status_display()
    )
    check_in_coordinates = (
        f"{check_in_event.latitude}, {check_in_event.longitude}"
        if check_in_event and check_in_event.latitude is not None
        else "—"
    )
    check_out_coordinates = (
        f"{check_out_event.latitude}, {check_out_event.longitude}"
        if check_out_event and check_out_event.latitude is not None
        else "—"
    )
    detail_sections = [
        {
            "title": "Employee",
            "rows": [
                ("Company", attendance.employee.company),
                ("Job Title", attendance.employee.job_position or attendance.employee.position or "—"),
                (
                    "Department",
                    attendance.employee.department_record or attendance.employee.department or "—",
                ),
                ("Work Pattern", schedule or "—"),
            ],
        },
        {
            "title": "Schedule & Status",
            "rows": [
                ("Primary Status", primary_status_label),
                ("Shift", shift or "—"),
                ("Work From", calculation.scheduled_start_at if calculation else "—"),
                ("Work To", calculation.scheduled_end_at if calculation else "—"),
                ("Minimum Hours", f"{int(schedule.hours_per_day * 60)} minutes" if schedule else "—"),
                ("Worked Hours", f"{calculation.worked_minutes} minutes" if calculation else "—"),
                ("Late", f"{calculation.late_minutes} minutes" if calculation else "—"),
                ("Early Leave", f"{calculation.early_leave_minutes} minutes" if calculation else "—"),
                ("Overtime", f"{calculation.overtime_minutes} minutes" if calculation else "—"),
            ],
        },
        {
            "title": "Check In",
            "rows": [
                (
                    "Work Location",
                    (calculation.check_in_work_location if calculation else None)
                    or (check_in_event.work_location if check_in_event else None)
                    or "—",
                ),
                ("Coordinates", check_in_coordinates),
                ("Face Similarity", check_in_event.face_similarity if check_in_event else "—"),
                ("Notes", (check_in_event.note if check_in_event else "") or attendance.note or "—"),
            ],
        },
        {
            "title": "Check Out",
            "rows": [
                (
                    "Work Location",
                    (calculation.check_out_work_location if calculation else None)
                    or (check_out_event.work_location if check_out_event else None)
                    or "—",
                ),
                ("Coordinates", check_out_coordinates),
                ("Face Similarity", check_out_event.face_similarity if check_out_event else "—"),
                ("Notes", (check_out_event.note if check_out_event else "") or attendance.note or "—"),
            ],
        },
        {
            "title": "Break",
            "rows": [
                ("Break Check In", calculation.break_out_at if calculation else "—"),
                ("Break Check Out", calculation.break_in_at if calculation else "—"),
                ("Allowed Break Duration", f"{allowed_break_minutes} minutes" if allowed_break_minutes else "—"),
                (
                    "Actual Break Duration",
                    f"{actual_break_minutes} minutes"
                    if calculation and calculation.break_out_at and calculation.break_in_at
                    else "—",
                ),
                (
                    "Break Late",
                    f"{max(0, actual_break_minutes - allowed_break_minutes)} minutes"
                    if calculation and calculation.break_out_at and calculation.break_in_at
                    else "—",
                ),
                (
                    "Review Required",
                    "Yes" if calculation and calculation.break_out_at and not calculation.break_in_at else "No",
                ),
            ],
        },
        {
            "title": "Biometric",
            "rows": [
                ("Employee", attendance.employee.name),
                ("Enrollment Status", face_profile.get_status_display() if face_profile else "Not enrolled"),
                ("Provider", face_profile.provider if face_profile and face_profile.provider else "—"),
                ("Last Verified", face_profile.last_verified_at if face_profile else "—"),
            ],
        },
    ]
    if recompute_transaction:
        detail_sections.append(
            {
                "title": "Recompute Log",
                "rows": [
                    ("Batch", recompute_transaction.recompute),
                    ("Status", recompute_transaction.get_status_display()),
                    ("Updated", recompute_transaction.updated_at),
                    ("Error", recompute_transaction.error_message or "—"),
                ],
            }
        )
    formula_rows = [
        (
            line.sequence,
            "Yes" if line.is_primary else "No",
            line.status_definition.name,
            line.status_definition.code,
            line.status_definition.get_category_display(),
            line.formula_rule or "Default engine",
        )
        for line in status_lines
    ]
    return {
        "attendance_calculation": calculation,
        "attendance_schedule": schedule,
        "attendance_shift": shift,
        "attendance_primary_status": primary_status,
        "attendance_status_lines": status_lines,
        "attendance_status_has_more": len(status_rows) > ATTENDANCE_DETAIL_STATUS_LIMIT,
        "attendance_raw_events": raw_events,
        "attendance_raw_has_more": len(raw_rows) > ATTENDANCE_DETAIL_EVENT_LIMIT,
        "attendance_check_in_event": check_in_event,
        "attendance_check_out_event": check_out_event,
        "attendance_recompute_transaction": recompute_transaction,
        "attendance_face_profile": face_profile,
        "attendance_minimum_minutes": int(schedule.hours_per_day * 60) if schedule else 0,
        "attendance_allowed_break_minutes": allowed_break_minutes,
        "attendance_actual_break_minutes": actual_break_minutes,
        "attendance_break_late_minutes": max(0, actual_break_minutes - allowed_break_minutes),
        "attendance_break_review_required": bool(
            calculation and calculation.break_out_at and not calculation.break_in_at
        ),
        "detail_sections": detail_sections,
        "detail_tables": [
            {
                "title": "Formula Status Details",
                "headers": ("Sequence", "Primary", "Status", "Code", "Category", "Formula Rule"),
                "rows": formula_rows,
                "empty": "No formula status details were recorded.",
                "notice": (
                    "Showing the first 100 status details."
                    if len(status_rows) > ATTENDANCE_DETAIL_STATUS_LIMIT
                    else ""
                ),
            }
        ],
    }


def attendance_change_detail_context(_request, change_request):
    """Build the standard HMX-style request sections with one bounded line read."""
    lines = list(
        change_request.correction_lines.select_related("request__employee")
        .order_by("attendance_date", "pk")[:33]
    )
    line_rows = [
        (
            line.attendance_date,
            line.schedule_display or "—",
            line.original_check_in or "—",
            line.original_check_out or "—",
            line.requested_check_in or "—",
            line.requested_check_out or "—",
            line.line_reason or "—",
            (
                {
                    "label": line.attachment_name,
                    "url": reverse(
                        "entity_attachment",
                        args=["attendance-change-request-lines", line.pk],
                    ),
                }
                if line.attachment_name and line.attachment_content
                else "—"
            ),
        )
        for line in lines[:32]
    ]
    record_links = [
        {
            "label": "View Attendance Change Lines",
            "url": f'{reverse("entity_list", args=["attendance-change-request-lines"])}?request={change_request.pk}',
        }
    ]
    if change_request.status == "draft":
        record_links.insert(
            0,
            {
                "label": "Add Attendance Change Line",
                "url": f'{reverse("entity_create", args=["attendance-change-request-lines"])}?request={change_request.pk}',
            },
        )
    return {
        "record_links": record_links,
        "detail_sections": [
            {
                "title": "Request Information",
                "rows": [
                    ("Employee", change_request.employee),
                    ("Reference", change_request.reference or "—"),
                    ("Company", change_request.company or change_request.employee.company),
                    ("Date From", change_request.attendance_date),
                    ("Date To", change_request.date_end or change_request.attendance_date),
                    ("Requester", change_request.requester or "—"),
                    ("Status", change_request.get_status_display()),
                    ("Reason", change_request.reason),
                ],
            },
            {
                "title": "Approval Information",
                "rows": [
                    ("Approver", change_request.approver or "—"),
                    ("Submitted At", change_request.submitted_at or "—"),
                    ("Approved By", change_request.approved_by or "—"),
                    ("Approved At", change_request.approved_at or "—"),
                    ("Rejected By", change_request.rejected_by or "—"),
                    ("Rejected At", change_request.rejected_at or "—"),
                    ("Rejection Reason", change_request.rejection_reason or "—"),
                ],
            },
        ],
        "detail_tables": [
            {
                "title": "Attendance Change Lines",
                "headers": (
                    "Date",
                    "Schedule",
                    "Original In",
                    "Original Out",
                    "Correction In",
                    "Correction Out",
                    "Reason",
                    "Attachment",
                ),
                "rows": line_rows,
                "empty": "No Attendance Change Lines were recorded.",
                "notice": "Showing the first 32 lines." if len(lines) > 32 else "",
            }
        ],
    }


def attendance_change_line_attachment(line):
    if not line.attachment_name or not line.attachment_content:
        raise Http404("Attachment not found.")
    response = HttpResponse(
        bytes(line.attachment_content),
        content_type=line.attachment_content_type or "application/octet-stream",
    )
    response["Content-Disposition"] = content_disposition_header(
        True,
        line.attachment_name,
    )
    response["X-Content-Type-Options"] = "nosniff"
    return response


def save_attendance_change_request_form(*, form, actor):
    """Persist a Draft request through its module-owned creation contract."""
    with transaction.atomic():
        instance = form.save(commit=False)
        instance.status = "draft"
        instance.company_id = instance.employee.company_id
        instance.requester = actor
        instance.full_clean()
        instance.save()
        form.save_m2m()
    return instance


def create_attendance_change_request(request, config, *, scope_form):
    """Create a Draft in the shared ERP form while preserving self-service scope."""
    initial = {}
    self_service = request.GET.get("scope") == "mine"
    if self_service:
        employee = Employee.objects.filter(user=request.user).first()
        if employee is not None:
            initial["employee"] = employee
    form = AttendanceChangeRequestForm(
        request.POST or None,
        request.FILES or None,
        initial=initial,
    )
    scope_form(form)
    if self_service:
        form.fields["employee"].disabled = True
    if form.is_valid():
        instance = save_attendance_change_request_form(form=form, actor=request.user)
        messages.success(
            request,
            "Draft Attendance Change Request created. Add its correction lines, then submit it.",
        )
        return redirect(
            f'{reverse("entity_edit", args=["attendance-change-requests", instance.pk])}'
            + ("?scope=mine" if self_service else "")
        )
    return render(
        request,
        "core/entity_form.html",
        {
            "form": form,
            "config": config,
            "entity": "attendance-change-requests",
            "mode": "Create",
            "workflow_locked": False,
            "developer_meta": developer_metadata(
                AttendanceChangeRequest,
                entity="attendance-change-requests",
            ),
        },
    )


def prepare_attendance_change_request_form(request, form, _instance):
    if request.GET.get("scope") == "mine":
        form.fields["employee"].disabled = True


@transaction.atomic
def edit_attendance_change_request(
    request,
    config,
    scoped_queryset,
    pk,
    *,
    can_change,
    scope_form,
):
    """Keep Draft corrections immutable under concurrent workflow changes."""
    instance = get_object_or_404(scoped_queryset.select_for_update(of=("self",)), pk=pk)
    if not can_change or instance.status != "draft":
        messages.error(request, "This record is locked by its workflow status.")
        return redirect("entity_edit", entity="attendance-change-requests", pk=pk)
    form = AttendanceChangeRequestForm(request.POST, request.FILES, instance=instance)
    scope_form(form)
    prepare_attendance_change_request_form(request, form, instance)
    if form.is_valid():
        form.save()
        messages.success(request, "Attendance Change Request updated successfully.")
        target = reverse("entity_edit", args=["attendance-change-requests", pk])
        if request.GET.get("scope") == "mine":
            target = f"{target}?scope=mine"
        return redirect(target)
    workflow_actions = [
        {"key": key, **definition}
        for key, definition in config["workflow"].items()
        if instance.status in definition["from"]
    ]
    return render(
        request,
        "core/entity_form.html",
        {
            "form": form,
            "config": config,
            "entity": "attendance-change-requests",
            "mode": "Edit",
            "object": instance,
            "current_status": instance.status,
            "workflow_actions": workflow_actions,
            "workflow_locked": False,
            "record_navigation": build_record_navigation(
                scoped_queryset, instance, "attendance-change-requests", request.GET.urlencode()
            ),
            "developer_meta": developer_metadata(
                AttendanceChangeRequest,
                entity="attendance-change-requests",
                instance=instance,
            ),
            **attendance_change_detail_context(request, instance),
        },
    )
