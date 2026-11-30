"""Raw-punch UI and workflow adapters for the module-owned attendance engine."""

import uuid

from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.exceptions import ValidationError
from django.db import transaction
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.utils import timezone

from core.developer import developer_metadata
from core.models import Attendance, Employee

from .attendance_engine import process_raw_event
from .attendance_biometrics import (
    attendance_setting,
    biometric_page_context,
    face_evidence,
    self_employee,
    verify_face,
    verify_location,
)
from .forms import RawAttendanceForm
from .models import FaceRecognitionProfile, RawAttendance


def process_raw_attendance(raw, *, expected_company_id=None):
    """Process or recompute one raw event's logical workday idempotently."""
    if raw.approval_status != RawAttendance.ApprovalStatus.APPROVED:
        raise ValidationError("Only approved raw attendance can be processed.")
    try:
        attendance, proposal, raw_ids = process_raw_event(
            raw.pk,
            expected_company_id=expected_company_id,
        )
    except ValidationError as exc:
        error_message = "; ".join(exc.messages)
        transaction.on_commit(
            lambda: RawAttendance.objects.filter(pk=raw.pk).update(
                processing_error=error_message,
                updated_at=timezone.now(),
            )
        )
        raise
    raw.processed = True
    raw.processing_error = ""
    raw._workflow_audit_details = {
        "employee_id": raw.employee_id,
        "attendance_date": proposal.work_date.isoformat(),
        "attendance_id": attendance.pk,
        "raw_ids": raw_ids,
        "check_in_at": proposal.check_in_at.isoformat() if proposal.check_in_at else None,
        "check_out_at": proposal.check_out_at.isoformat() if proposal.check_out_at else None,
        "break_minutes": proposal.break_minutes,
        "worked_minutes": proposal.worked_minutes,
        "late_minutes": proposal.late_minutes,
        "overtime_minutes": proposal.overtime_minutes,
    }
    return attendance


@transaction.atomic
def transition_raw_attendance(raw, action, actor, *, reason=""):
    """Approve/reject a raw punch or calculate its logical workday."""
    raw = RawAttendance.objects.select_for_update().select_related("employee").get(pk=raw.pk)
    if action == "process":
        if raw.processed:
            raise ValidationError("This raw punch has already been processed.")
        process_raw_attendance(raw, expected_company_id=raw.employee.company_id)
        raw.refresh_from_db(fields=["processed", "processing_error", "updated_at"])
        raw._workflow_audit_previous_status = "unprocessed"
        raw._workflow_audit_new_status = "processed"
        return raw
    if action not in {"approve-punch", "reject-punch"}:
        raise ValidationError("Unsupported raw attendance action.")
    if raw.approval_status != RawAttendance.ApprovalStatus.PENDING:
        raise ValidationError("Only a pending raw punch can be reviewed.")

    normalized_reason = (reason or "").strip()
    if action == "reject-punch" and not normalized_reason:
        raise ValidationError("Enter a rejection reason.")
    raw.approval_status = (
        RawAttendance.ApprovalStatus.APPROVED
        if action == "approve-punch"
        else RawAttendance.ApprovalStatus.REJECTED
    )
    raw.approval_by = actor
    raw.approval_at = timezone.now()
    raw.rejection_reason = normalized_reason if action == "reject-punch" else ""
    raw.processing_error = ""
    raw.save(update_fields=[
        "approval_status", "approval_by", "approval_at", "rejection_reason",
        "processing_error", "updated_at",
    ])
    raw._workflow_audit_details = {
        "employee_id": raw.employee_id,
        "approval_status": raw.approval_status,
        "reason": normalized_reason,
    }
    return raw


@transaction.atomic
def edit_raw_attendance(
    request,
    config,
    scoped_queryset,
    pk,
    *,
    can_change,
    scope_form,
):
    """Serialize edits with processing and keep consumed punches immutable."""
    original = get_object_or_404(scoped_queryset, pk=pk)
    Employee.objects.select_for_update().get(pk=original.employee_id)
    instance = get_object_or_404(scoped_queryset.select_for_update(), pk=pk)
    if (
        instance.employee_id != original.employee_id
        or instance.processed
        or instance.approval_status != RawAttendance.ApprovalStatus.PENDING
    ):
        messages.error(request, "Only an unchanged pending raw punch can be edited.")
        return redirect("entity_edit", entity="raw-attendance", pk=pk)
    form = RawAttendanceForm(request.POST, request.FILES, instance=instance)
    scope_form(form)
    if form.is_valid():
        form.save()
        messages.success(request, "Raw Attendance Event updated successfully.")
        return redirect("entity_list", entity="raw-attendance")
    return render(
        request,
        "core/entity_form.html",
        {
            "form": form,
            "config": config,
            "entity": "raw-attendance",
            "mode": "Edit",
            "object": instance,
            "current_status": instance.approval_status,
            "workflow_actions": [],
            "workflow_locked": False,
            "developer_meta": developer_metadata(
                RawAttendance,
                entity="raw-attendance",
                instance=instance,
            ),
        },
    )


def raw_attendance_list_context(request, _queryset):
    """Expose HMX-style self attendance commands in the standard list toolbar."""
    if request.GET.get("scope") != "mine":
        return {}
    try:
        employee = self_employee(request)
    except ValidationError:
        employee = None
    profile = (
        FaceRecognitionProfile.objects.filter(employee=employee, active=True)
        .only("pk", "status", "employee_id", "active")
        .first()
        if employee
        else None
    )
    return {
        "list_actions": [
            {
                "label": "Re-enroll Face" if profile and profile.status == FaceRecognitionProfile.Status.ENROLLED else "Register Face",
                "href": reverse("hr_attendance_face_enroll"),
                "primary": False,
            },
            {
                "label": "Check In",
                "href": f"{reverse('hr_attendance_punch')}?event_type={RawAttendance.EventType.CHECK_IN}",
                "primary": True,
            },
            {
                "label": "Check Out",
                "href": f"{reverse('hr_attendance_punch')}?event_type={RawAttendance.EventType.CHECK_OUT}",
                "primary": False,
            },
        ]
    }


def raw_attendance_deletable(request):
    """Match HMX: HR management may delete; My Raw Attendance may not."""
    return request.GET.get("scope") != "mine"


@login_required
def attendance_punch(request):
    """Capture and verify face + GPS before recording one self-service punch."""
    if not request.user.has_perm("gsshop_hr.add_rawattendance"):
        messages.error(request, "You do not have permission to record attendance.")
        return redirect(f"{reverse('entity_list', kwargs={'entity': 'raw-attendance'})}?scope=mine")
    event_type = request.POST.get("event_type", "") if request.method == "POST" else request.GET.get("event_type", "")
    if event_type not in {RawAttendance.EventType.CHECK_IN, RawAttendance.EventType.CHECK_OUT}:
        messages.error(request, "Unsupported attendance action.")
        return redirect(f"{reverse('entity_list', kwargs={'entity': 'raw-attendance'})}?scope=mine")
    try:
        employee = self_employee(request)
    except ValidationError as exc:
        messages.error(request, "; ".join(exc.messages))
        return redirect(f"{reverse('entity_list', kwargs={'entity': 'raw-attendance'})}?scope=mine")
    setting = attendance_setting(employee.company_id)
    if request.method == "GET":
        if setting.use_face_recognition and not FaceRecognitionProfile.objects.filter(
            employee=employee,
            active=True,
            status=FaceRecognitionProfile.Status.ENROLLED,
        ).exists():
            messages.warning(request, "Register your face before recording biometric attendance.")
            return redirect("hr_attendance_face_enroll")
        if employee.work_location_id is None:
            messages.error(request, "An active work location must be assigned before recording attendance.")
            return redirect(f"{reverse('entity_list', kwargs={'entity': 'raw-attendance'})}?scope=mine")
        return render(
            request,
            "hr/attendance_biometric_capture.html",
            biometric_page_context(request, employee, mode="punch", event_type=event_type),
        )
    try:
        with transaction.atomic():
            employee = (
                Employee.objects.select_for_update(of=("self",))
                .select_related("work_location")
                .get(pk=employee.pk)
            )
            setting = attendance_setting(employee.company_id)
            evidence = face_evidence(request.POST)
            profile = None
            similarity = None
            if setting.use_face_recognition:
                profile, similarity = verify_face(employee, evidence, setting)
            location = verify_location(employee, request.POST, setting)
            open_attendance = (
                Attendance.objects.select_for_update(of=("self",))
                .filter(employee=employee, check_in_at__isnull=False, check_out_at__isnull=True)
                .order_by("-attendance_date", "-pk")
                .first()
            )
            if event_type == RawAttendance.EventType.CHECK_IN and open_attendance:
                raise ValidationError("You are already checked in. Use Check Out to close the attendance.")
            if event_type == RawAttendance.EventType.CHECK_OUT and open_attendance is None:
                raise ValidationError("No open check-in was found. Record Check In first.")
            captured_at = timezone.now()
            raw = RawAttendance.objects.create(
                employee=employee,
                captured_at=captured_at,
                event_type=event_type,
                source="self_service_biometric",
                device_identifier=str(request.POST.get("device_identifier") or "browser")[:100],
                source_event_key=f"self:{request.user.pk}:{uuid.uuid4().hex}",
                work_location=employee.work_location,
                latitude=location.latitude,
                longitude=location.longitude,
                gps_accuracy=location.accuracy,
                distance_to_location_meters=location.distance_meters,
                inside_geofence=location.inside_geofence,
                face_similarity=round(similarity * 100, 2) if similarity is not None else None,
                face_image_content_type=evidence.content_type,
                face_image_content=evidence.content,
                approval_status=RawAttendance.ApprovalStatus.APPROVED,
                note=(str(request.POST.get("attendance_reason") or "").strip()[:200] or "Employee biometric attendance"),
            )
            attendance = process_raw_attendance(raw, expected_company_id=employee.company_id)
            if profile is not None:
                FaceRecognitionProfile.objects.filter(pk=profile.pk).update(
                    last_verified_at=captured_at,
                    updated_at=captured_at,
                )
    except ValidationError as exc:
        messages.error(request, "; ".join(exc.messages))
    else:
        label = "Check In" if event_type == RawAttendance.EventType.CHECK_IN else "Check Out"
        messages.success(
            request,
            f"{label} recorded with face and GPS verification at {timezone.localtime(captured_at):%Y-%m-%d %H:%M:%S}. Attendance #{attendance.pk} updated.",
        )
    return redirect(f"{reverse('entity_list', kwargs={'entity': 'raw-attendance'})}?scope=mine")
