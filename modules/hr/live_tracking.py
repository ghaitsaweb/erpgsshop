"""Live Duty tracking domain actions and the authenticated mobile API."""

import json
from decimal import Decimal, InvalidOperation

from django.contrib.auth.decorators import login_required
from django.core.exceptions import ValidationError
from django.db import IntegrityError, transaction
from django.db.models import Q
from django.http import JsonResponse
from django.utils import timezone
from django.utils.dateparse import parse_datetime
from django.views.decorators.http import require_GET, require_POST

from core.models import Attendance, Employee

from .attendance_biometrics import self_employee
from .models import LiveTrackingLocation, LiveTrackingPolicy, LiveTrackingSession


STOP_REASONS = {"manual", "checkout", "stale", "policy_disabled", "system", "cancelled"}
APP_STATES = {"foreground", "background"}
LOCATION_SOURCES = {"mobile_gps", "system"}


def _decimal(value, *, field, minimum=None, maximum=None, places=7, required=False):
    if value in (None, ""):
        if required:
            raise ValidationError(f"{field} is required.")
        return None
    try:
        result = Decimal(str(value))
    except (InvalidOperation, TypeError, ValueError):
        raise ValidationError(f"{field} must be a valid number.")
    if minimum is not None and result < minimum:
        raise ValidationError(f"{field} must be at least {minimum}.")
    if maximum is not None and result > maximum:
        raise ValidationError(f"{field} must be at most {maximum}.")
    quantum = Decimal(1).scaleb(-places)
    return result.quantize(quantum)


def _payload_value(payload, *names, default=None):
    for name in names:
        if name in payload and payload[name] not in (None, ""):
            return payload[name]
    return default


def _employee_attendance(employee):
    return (
        Attendance.objects.filter(employee=employee)
        .filter(
            Q(check_in_at__isnull=False, check_out_at__isnull=True)
            | Q(check_in__isnull=False, check_out__isnull=True)
        )
        .order_by("-attendance_date", "-pk")
        .first()
    )


def _policy_for_employee(employee):
    return (
        LiveTrackingPolicy.objects.filter(company_id=employee.company_id, active=True)
        .order_by("pk")
        .first()
    )


def _policy_payload(employee, policy=None):
    policy = policy or _policy_for_employee(employee)
    attendance = _employee_attendance(employee)
    active_session = (
        LiveTrackingSession.objects.filter(
            employee=employee,
            status=LiveTrackingSession.Status.RUNNING,
        )
        .select_related("policy")
        .order_by("-started_at", "-pk")
        .first()
    )
    if policy is None:
        reason = "No active Live Tracking Policy is configured for your company."
    elif policy.require_active_attendance and attendance is None:
        reason = "Check in before starting Live Duty."
    elif active_session is not None:
        reason = "A Live Duty session is already running."
    else:
        reason = ""
    return {
        "enabled": policy is not None,
        "canStart": bool(policy and not reason),
        "reasonLabel": reason,
        "policy": (
            {
                "id": policy.pk,
                "name": policy.name,
                "requireActiveAttendance": policy.require_active_attendance,
                "requirePurpose": policy.require_purpose,
                "autoStopOnCheckout": policy.auto_stop_on_checkout,
                "foregroundIntervalSeconds": policy.foreground_interval_seconds,
                "backgroundIntervalSeconds": policy.background_interval_seconds,
                "staleAfterSeconds": policy.stale_after_seconds,
                "minAccuracyMeters": policy.min_accuracy_meters,
                "accuracyMode": policy.accuracy_mode,
            }
            if policy
            else None
        ),
        "attendance": (
            {"id": attendance.pk, "date": attendance.attendance_date.isoformat()}
            if attendance
            else None
        ),
        "activeSession": _session_payload(active_session) if active_session else None,
    }


def _session_payload(session, *, include_locations=False):
    if session is None:
        return None
    payload = {
        "id": session.pk,
        "employeeId": session.employee_id,
        "companyId": session.company_id,
        "policyId": session.policy_id,
        "status": session.status,
        "startTrigger": session.start_trigger,
        "stopReason": session.stop_reason or "",
        "purpose": session.purpose,
        "mobileSessionRef": session.mobile_session_ref,
        "deviceUuid": session.device_uuid,
        "startedAt": session.started_at.isoformat() if session.started_at else None,
        "stoppedAt": session.stopped_at.isoformat() if session.stopped_at else None,
        "startLatitude": str(session.start_latitude) if session.start_latitude is not None else None,
        "startLongitude": str(session.start_longitude) if session.start_longitude is not None else None,
        "lastLatitude": str(session.last_latitude) if session.last_latitude is not None else None,
        "lastLongitude": str(session.last_longitude) if session.last_longitude is not None else None,
        "lastAccuracyMeters": str(session.last_accuracy_meters) if session.last_accuracy_meters is not None else None,
        "lastAddress": session.last_address,
        "lastPingAt": session.last_ping_at.isoformat() if session.last_ping_at else None,
        "locationCount": session.location_count,
        "notes": session.notes,
    }
    if include_locations:
        payload["locations"] = [
            _location_payload(location)
            for location in session.locations.order_by("ping_time", "pk")[:500]
        ]
    return payload


def _location_payload(location):
    return {
        "id": location.pk,
        "clientEventId": location.client_event_id,
        "pingTime": location.ping_time.isoformat(),
        "receivedAt": location.received_at.isoformat(),
        "latitude": str(location.latitude),
        "longitude": str(location.longitude),
        "accuracyMeters": str(location.accuracy_meters) if location.accuracy_meters is not None else None,
        "altitudeMeters": str(location.altitude_meters) if location.altitude_meters is not None else None,
        "speedMps": str(location.speed_mps) if location.speed_mps is not None else None,
        "headingDegrees": str(location.heading_degrees) if location.heading_degrees is not None else None,
        "batteryLevel": str(location.battery_level) if location.battery_level is not None else None,
        "appState": location.app_state,
        "source": location.source,
        "isMockLocation": location.is_mock_location,
        "isLowAccuracy": location.is_low_accuracy,
        "address": location.address,
    }


def _parse_ping_time(payload):
    value = _payload_value(payload, "ping_time", "captured_at", "capturedAt")
    if not value:
        return timezone.now()
    if not isinstance(value, str):
        raise ValidationError("ping_time must be an ISO datetime string.")
    parsed = parse_datetime(value.replace("Z", "+00:00"))
    if parsed is None:
        raise ValidationError("ping_time must be an ISO datetime string.")
    if timezone.is_naive(parsed):
        parsed = timezone.make_aware(parsed)
    return parsed


@transaction.atomic
def transition_live_tracking_session(instance, action, actor, _request=None):
    """Run a controlled backend workflow action from the generic HR form."""
    session = (
        LiveTrackingSession.objects.select_for_update()
        .select_related("employee", "company", "policy")
        .get(pk=instance.pk)
    )
    now = timezone.now()
    if action == "start":
        if session.status not in {LiveTrackingSession.Status.DRAFT, LiveTrackingSession.Status.STOPPED}:
            raise ValidationError("Only a draft or stopped Live Duty session can be started.")
        if session.policy_id is None:
            session.policy = _policy_for_employee(session.employee)
        if session.policy_id is None or not session.policy.active:
            raise ValidationError("An active Live Tracking Policy is required.")
        if session.policy.require_active_attendance and _employee_attendance(session.employee) is None:
            raise ValidationError("Check in before starting Live Duty.")
        if session.policy.require_purpose and not session.purpose.strip():
            raise ValidationError("Purpose is required to start Live Duty.")
        session.status = LiveTrackingSession.Status.RUNNING
        session.started_at = now
        session.stopped_at = None
        session.stop_reason = ""
    elif action == "stop":
        if session.status != LiveTrackingSession.Status.RUNNING:
            raise ValidationError("Only a running Live Duty session can be stopped.")
        session.status = LiveTrackingSession.Status.STOPPED
        session.stopped_at = now
        session.stop_reason = "manual"
    elif action == "cancel":
        if session.status not in {LiveTrackingSession.Status.DRAFT, LiveTrackingSession.Status.RUNNING}:
            raise ValidationError("Only a draft or running Live Duty session can be cancelled.")
        session.status = LiveTrackingSession.Status.CANCELLED
        session.stopped_at = now
        session.stop_reason = "cancelled"
    else:
        raise ValidationError("Unsupported Live Duty action.")
    session.save(
        update_fields=[
            "policy", "status", "started_at", "stopped_at", "stop_reason", "updated_at"
        ]
    )
    return session


@transaction.atomic
def start_live_tracking_session(employee, payload):
    payload = payload or {}
    policy = _policy_for_employee(employee)
    if policy is None:
        raise ValidationError("No active Live Tracking Policy is configured for your company.")
    attendance = _employee_attendance(employee)
    if policy.require_active_attendance and attendance is None:
        raise ValidationError("Check in before starting Live Duty.")
    purpose = str(_payload_value(payload, "purpose", default="")).strip()[:500]
    if policy.require_purpose and not purpose:
        raise ValidationError("Purpose is required to start Live Duty.")

    mobile_ref = str(_payload_value(payload, "mobile_session_ref", "mobileSessionRef", default=""))[:120]
    if mobile_ref:
        existing = (
            LiveTrackingSession.objects.filter(employee=employee, mobile_session_ref=mobile_ref)
            .select_related("employee", "company", "policy")
            .order_by("-pk")
            .first()
        )
        if existing and existing.status == LiveTrackingSession.Status.RUNNING:
            return existing

    latitude = _decimal(_payload_value(payload, "latitude"), field="latitude", minimum=Decimal("-90"), maximum=Decimal("90"))
    longitude = _decimal(_payload_value(payload, "longitude"), field="longitude", minimum=Decimal("-180"), maximum=Decimal("180"))
    if (latitude is None) != (longitude is None):
        raise ValidationError("latitude and longitude must be supplied together.")
    accuracy = _decimal(
        _payload_value(payload, "accuracy_meters", "accuracyMeters"),
        field="accuracy_meters",
        minimum=Decimal("0"),
        maximum=Decimal("999999.99"),
        places=2,
    )
    session = LiveTrackingSession.objects.create(
        employee=employee,
        company=employee.company,
        policy=policy,
        attendance=attendance,
        start_trigger="manual",
        purpose=purpose,
        mobile_session_ref=mobile_ref,
        device_uuid=str(_payload_value(payload, "device_uuid", "deviceUuid", default=""))[:120],
        notes=str(_payload_value(payload, "note", "notes", default=""))[:2000],
        start_latitude=latitude,
        start_longitude=longitude,
        last_latitude=latitude,
        last_longitude=longitude,
        last_accuracy_meters=accuracy,
    )
    try:
        session = transition_live_tracking_session(session, "start", employee.user)
    except IntegrityError:
        raise ValidationError("A Live Duty session is already running for this employee.")
    if latitude is not None:
        add_live_tracking_location(session.pk, employee, payload)
        session.refresh_from_db()
    return session


@transaction.atomic
def stop_live_tracking_session(session_id, employee, payload=None):
    session = (
        LiveTrackingSession.objects.select_for_update()
        .select_related("employee", "policy")
        .filter(pk=session_id, employee=employee)
        .first()
    )
    if session is None:
        raise ValidationError("Live Tracking Session not found.")
    if session.status != LiveTrackingSession.Status.RUNNING:
        raise ValidationError("Only a running Live Duty session can be stopped.")
    session.status = LiveTrackingSession.Status.STOPPED
    session.stopped_at = timezone.now()
    session.stop_reason = "manual"
    note = str(_payload_value(payload or {}, "note", default="")).strip()
    if note:
        session.notes = f"{session.notes}\n{note}".strip()[:2000]
    session.save(update_fields=["status", "stopped_at", "stop_reason", "notes", "updated_at"])
    return session


@transaction.atomic
def add_live_tracking_location(session_id, employee, payload):
    payload = payload or {}
    session = (
        LiveTrackingSession.objects.select_for_update()
        .select_related("employee", "company", "policy")
        .filter(pk=session_id, employee=employee)
        .first()
    )
    if session is None:
        raise ValidationError("Live Tracking Session not found.")
    if session.status != LiveTrackingSession.Status.RUNNING:
        raise ValidationError("Cannot add a location after the Live Duty session has stopped.")
    client_event_id = str(_payload_value(payload, "client_event_id", "clientEventId", default=""))[:120]
    if client_event_id:
        existing = LiveTrackingLocation.objects.filter(
            session=session, client_event_id=client_event_id
        ).first()
        if existing:
            return existing
    latitude = _decimal(_payload_value(payload, "latitude"), field="latitude", minimum=Decimal("-90"), maximum=Decimal("90"), required=True)
    longitude = _decimal(_payload_value(payload, "longitude"), field="longitude", minimum=Decimal("-180"), maximum=Decimal("180"), required=True)
    accuracy = _decimal(
        _payload_value(payload, "accuracy_meters", "accuracyMeters"),
        field="accuracy_meters",
        minimum=Decimal("0"),
        maximum=Decimal("999999.99"),
        places=2,
    )
    is_low_accuracy = bool(
        accuracy is not None
        and session.policy_id
        and accuracy > session.policy.min_accuracy_meters
    )
    if is_low_accuracy and session.policy.accuracy_mode == LiveTrackingPolicy.AccuracyMode.REJECT_PING:
        raise ValidationError("Location accuracy is below policy requirement.")
    app_state = _payload_value(payload, "app_state", "appState", default="foreground")
    if app_state not in APP_STATES:
        app_state = "foreground"
    source = _payload_value(payload, "source", default="mobile_gps")
    if source not in LOCATION_SOURCES:
        source = "mobile_gps"
    ping_time = _parse_ping_time(payload)
    received_at = timezone.now()
    location = LiveTrackingLocation.objects.create(
        session=session,
        employee=session.employee,
        company=session.company,
        policy=session.policy,
        client_event_id=client_event_id,
        ping_time=ping_time,
        received_at=received_at,
        latitude=latitude,
        longitude=longitude,
        accuracy_meters=accuracy,
        altitude_meters=_decimal(_payload_value(payload, "altitude_meters", "altitudeMeters"), field="altitude_meters", minimum=Decimal("-99999"), maximum=Decimal("999999"), places=2),
        speed_mps=_decimal(_payload_value(payload, "speed_mps", "speedMps"), field="speed_mps", minimum=Decimal("0"), maximum=Decimal("9999999"), places=3),
        heading_degrees=_decimal(_payload_value(payload, "heading_degrees", "headingDegrees"), field="heading_degrees", minimum=Decimal("0"), maximum=Decimal("360"), places=2),
        battery_level=_decimal(_payload_value(payload, "battery_level", "batteryLevel"), field="battery_level", minimum=Decimal("0"), maximum=Decimal("100"), places=2),
        is_mock_location=bool(_payload_value(payload, "is_mock_location", "isMockLocation", default=False)),
        is_low_accuracy=is_low_accuracy,
        app_state=app_state,
        source=source,
        address=str(_payload_value(payload, "address", "formattedAddress", default=""))[:255],
        raw_payload=payload if isinstance(payload, dict) else {},
    )
    if session.start_latitude is None:
        session.start_latitude = latitude
        session.start_longitude = longitude
    session.last_latitude = latitude
    session.last_longitude = longitude
    session.last_accuracy_meters = accuracy
    session.last_address = location.address
    session.last_ping_at = received_at
    session.location_count += 1
    session.save(
        update_fields=[
            "start_latitude", "start_longitude", "last_latitude", "last_longitude",
            "last_accuracy_meters", "last_address", "last_ping_at", "location_count", "updated_at",
        ]
    )
    return location


@transaction.atomic
def auto_stop_live_tracking_on_checkout(employee, *, attendance=None, attendance_raw=None):
    sessions = list(
        LiveTrackingSession.objects.select_for_update(of=("self",))
        .select_related("policy")
        .filter(employee=employee, status=LiveTrackingSession.Status.RUNNING)
        .order_by("-started_at", "-pk")[:1]
    )
    stopped = []
    now = timezone.now()
    for session in sessions:
        if session.policy_id and not session.policy.auto_stop_on_checkout:
            continue
        session.status = LiveTrackingSession.Status.STOPPED
        session.stopped_at = now
        session.stop_reason = "checkout"
        session.attendance = attendance
        session.attendance_raw = attendance_raw
        session.save(
            update_fields=[
                "status", "stopped_at", "stop_reason", "attendance", "attendance_raw", "updated_at"
            ]
        )
        stopped.append(session)
    return stopped


def _json_body(request):
    if not request.body:
        return {}
    try:
        payload = json.loads(request.body.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError):
        raise ValidationError("Request body must contain valid JSON.")
    if not isinstance(payload, dict):
        raise ValidationError("Request body must be a JSON object.")
    return payload


def _api_error(exc):
    messages = getattr(exc, "messages", [str(exc)])
    return JsonResponse({"status": "error", "message": "; ".join(messages)}, status=400)


@require_GET
@login_required
def live_tracking_policy_api(request):
    try:
        employee = self_employee(request)
        return JsonResponse({"status": "success", "data": _policy_payload(employee)})
    except ValidationError as exc:
        return _api_error(exc)


@require_GET
@login_required
def live_tracking_active_api(request):
    try:
        employee = self_employee(request)
        session = (
            LiveTrackingSession.objects.filter(
                employee=employee, status=LiveTrackingSession.Status.RUNNING
            )
            .select_related("policy")
            .order_by("-started_at", "-pk")
            .first()
        )
        return JsonResponse({"status": "success", "data": {"session": _session_payload(session)}})
    except ValidationError as exc:
        return _api_error(exc)


@require_GET
@login_required
def live_tracking_detail_api(request, pk):
    try:
        employee = self_employee(request)
        session = (
            LiveTrackingSession.objects.filter(pk=pk, employee=employee)
            .select_related("policy")
            .first()
        )
        if session is None:
            raise ValidationError("Live Tracking Session not found.")
        return JsonResponse({"status": "success", "data": {"session": _session_payload(session, include_locations=True)}})
    except ValidationError as exc:
        return _api_error(exc)


@require_POST
@login_required
def live_tracking_start_api(request):
    try:
        employee = self_employee(request)
        session = start_live_tracking_session(employee, _json_body(request))
        return JsonResponse({"status": "success", "message": "Live Duty session started.", "data": {"session": _session_payload(session)}})
    except (ValidationError, IntegrityError) as exc:
        return _api_error(exc)


@require_POST
@login_required
def live_tracking_stop_api(request, pk):
    try:
        employee = self_employee(request)
        session = stop_live_tracking_session(pk, employee, _json_body(request))
        return JsonResponse({"status": "success", "message": "Live Duty session stopped.", "data": {"session": _session_payload(session)}})
    except (ValidationError, IntegrityError) as exc:
        return _api_error(exc)


@require_POST
@login_required
def live_tracking_location_api(request, pk):
    try:
        employee = self_employee(request)
        location = add_live_tracking_location(pk, employee, _json_body(request))
        location.session.refresh_from_db()
        return JsonResponse({"status": "success", "message": "Live tracking location saved.", "data": {"location": _location_payload(location), "session": _session_payload(location.session)}})
    except (ValidationError, IntegrityError) as exc:
        return _api_error(exc)


def live_tracking_detail_context(_request, record):
    locations = record.locations.order_by("-ping_time", "-pk")[:50]
    return {
        "detail_tables": [{
            "title": "Recent Location Pings",
            "headers": ["Ping Time", "Latitude", "Longitude", "Accuracy", "App State", "Source"],
            "rows": [
                [
                    location.ping_time,
                    location.latitude,
                    location.longitude,
                    location.accuracy_meters or "—",
                    location.app_state,
                    location.source,
                ]
                for location in locations
            ],
            "empty": "No location pings recorded.",
        }]
    }
