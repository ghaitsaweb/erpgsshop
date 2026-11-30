"""HMX-parity face enrollment and GPS policy for self-service attendance."""

from __future__ import annotations

import base64
import binascii
import io
import json
from dataclasses import dataclass
from hashlib import sha256
from math import asin, cos, isfinite, radians, sin, sqrt

from PIL import Image, UnidentifiedImageError
from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.exceptions import ValidationError
from django.db import transaction
from django.shortcuts import redirect, render
from django.urls import reverse
from django.utils import timezone

from core.models import Employee

from .models import FaceRecognitionProfile, HRSetting


FACE_DESCRIPTOR_SIZE = 128
FACE_IMAGE_MAX_BYTES = 5 * 1024 * 1024
FACE_IMAGE_MAX_PIXELS = 4096 * 4096
GPS_ACCURACY_MAX_METERS = 99_999_999
# HMX mobile face-api parity: descriptor matches are accepted by Euclidean
# distance, while the configured similarity threshold remains an integrity
# review threshold for accepted punches.
FACE_MATCH_DISTANCE_THRESHOLD = 0.55
FACE_ALLOWED_HEADERS = {
    "data:image/jpeg;base64": "image/jpeg",
    "data:image/jpg;base64": "image/jpeg",
    "data:image/png;base64": "image/png",
    "data:image/webp;base64": "image/webp",
}


@dataclass(frozen=True)
class FaceEvidence:
    content: bytes
    content_type: str
    digest: str
    descriptor: tuple[float, ...]


@dataclass(frozen=True)
class LocationEvidence:
    latitude: float
    longitude: float
    accuracy: float
    distance_meters: int | None
    inside_geofence: bool


def self_employee(request):
    context = request.organization_context
    if context is None or context.company_id is None:
        raise ValidationError("Select an active company before recording attendance.")
    employees = list(
        Employee.objects.filter(
            user=request.user,
            company_id=context.company_id,
            status=Employee.Status.ACTIVE,
        )
        .select_related("work_location")
        .order_by("pk")[:2]
    )
    if not employees:
        raise ValidationError("Your user account is not linked to an active employee in this company.")
    if len(employees) > 1:
        raise ValidationError("Your user account is linked to more than one active employee in this company.")
    return employees[0]


def attendance_setting(company_id):
    setting = HRSetting.objects.filter(company_id=company_id).first()
    if setting is not None:
        return setting
    return HRSetting(
        company_id=company_id,
        use_face_recognition=False,
        face_similarity_threshold="0.8000",
        allow_out_of_radius_attendance=False,
    )


def _face_descriptor(raw_value):
    try:
        values = json.loads(raw_value or "")
    except (TypeError, ValueError, json.JSONDecodeError) as exc:
        raise ValidationError("The captured face descriptor is invalid. Capture your face again.") from exc
    if not isinstance(values, list) or len(values) != FACE_DESCRIPTOR_SIZE:
        raise ValidationError("Exactly one face must be visible in the camera.")
    descriptor = []
    for value in values:
        if isinstance(value, bool):
            raise ValidationError("The captured face descriptor is invalid.")
        try:
            number = float(value)
        except (TypeError, ValueError, OverflowError) as exc:
            raise ValidationError("The captured face descriptor is invalid.") from exc
        if not isfinite(number) or abs(number) > 10:
            raise ValidationError("The captured face descriptor is invalid.")
        descriptor.append(number)
    return tuple(descriptor)


def _face_image(raw_value):
    raw = str(raw_value or "").strip()
    if not raw or "," not in raw:
        raise ValidationError("Capture a live face image from the camera.")
    header, encoded = raw.split(",", 1)
    content_type = FACE_ALLOWED_HEADERS.get(header.lower())
    if content_type is None:
        raise ValidationError("The captured face image format is not supported.")
    encoded = "".join(encoded.split())
    if len(encoded) > ((FACE_IMAGE_MAX_BYTES + 2) // 3) * 4:
        raise ValidationError("The captured face image exceeds the 5 MB limit.")
    try:
        content = base64.b64decode(encoded, validate=True)
    except (binascii.Error, TypeError, ValueError) as exc:
        raise ValidationError("The captured face image is invalid.") from exc
    if not content or len(content) > FACE_IMAGE_MAX_BYTES:
        raise ValidationError("The captured face image is invalid.")
    try:
        image = Image.open(io.BytesIO(content))
        width, height = image.size
        image_format = (image.format or "").upper()
        image.verify()
    except (UnidentifiedImageError, OSError, ValueError) as exc:
        raise ValidationError("The captured face image is invalid.") from exc
    if width <= 0 or height <= 0 or width * height > FACE_IMAGE_MAX_PIXELS:
        raise ValidationError("The captured face image dimensions are invalid.")
    actual_content_type = {
        "JPEG": "image/jpeg",
        "PNG": "image/png",
        "WEBP": "image/webp",
    }.get(image_format)
    if actual_content_type is None or actual_content_type != content_type:
        raise ValidationError("The captured face image format does not match its content.")
    return content, content_type


def face_evidence(post_data):
    content, content_type = _face_image(post_data.get("face_image"))
    return FaceEvidence(
        content=content,
        content_type=content_type,
        digest=sha256(content).hexdigest(),
        descriptor=_face_descriptor(post_data.get("face_descriptor")),
    )


def verify_face(employee, evidence, setting):
    try:
        profile = (
            FaceRecognitionProfile.objects.select_for_update(of=("self",))
            .defer("face_image_content")
            .get(
                employee=employee,
                active=True,
                status=FaceRecognitionProfile.Status.ENROLLED,
            )
        )
    except FaceRecognitionProfile.DoesNotExist as exc:
        raise ValidationError("Face registration is required. Register your face first.") from exc
    registered = profile.face_descriptor
    if not isinstance(registered, list) or len(registered) != FACE_DESCRIPTOR_SIZE:
        raise ValidationError("The registered face reference is invalid. Register your face again.")
    try:
        distance = sqrt(
            sum((float(live) - float(saved)) ** 2 for live, saved in zip(evidence.descriptor, registered))
        )
    except (TypeError, ValueError, OverflowError) as exc:
        raise ValidationError("The registered face reference is invalid. Register your face again.") from exc
    similarity = max(0.0, min(1.0, 1.0 - distance))
    if not isfinite(distance) or distance > FACE_MATCH_DISTANCE_THRESHOLD:
        raise ValidationError(
            "Face does not match the enrolled employee "
            f"({similarity * 100:.1f}% similarity; distance {distance:.3f} / "
            f"maximum {FACE_MATCH_DISTANCE_THRESHOLD:.3f})."
        )
    return profile, similarity


def _coordinate(value, label, minimum, maximum):
    try:
        number = float(value)
    except (TypeError, ValueError, OverflowError) as exc:
        raise ValidationError(f"{label} from GPS is required.") from exc
    if not isfinite(number) or not minimum <= number <= maximum:
        raise ValidationError(f"{label} from GPS is invalid.")
    return number


def _distance_meters(latitude, longitude, target_latitude, target_longitude):
    lat1, lon1 = radians(latitude), radians(longitude)
    lat2, lon2 = radians(target_latitude), radians(target_longitude)
    delta_lat = lat2 - lat1
    delta_lon = lon2 - lon1
    value = sin(delta_lat / 2) ** 2 + cos(lat1) * cos(lat2) * sin(delta_lon / 2) ** 2
    return 6371000.0 * 2 * asin(sqrt(value))


def verify_location(employee, post_data, setting):
    location = employee.work_location
    if location is None or not location.active:
        raise ValidationError("An active work location must be assigned before recording attendance.")
    latitude = _coordinate(post_data.get("latitude"), "Latitude", -90, 90)
    longitude = _coordinate(post_data.get("longitude"), "Longitude", -180, 180)
    # Browser geolocation may fall back to a coarse Wi-Fi/IP estimate whose
    # accuracy radius is well above 100 km. HMX treats coordinates as
    # best-effort and does not reject that estimate; cap only to storage size.
    accuracy = _coordinate(
        post_data.get("gps_accuracy"),
        "GPS accuracy",
        0,
        GPS_ACCURACY_MAX_METERS,
    )
    radius = location.radius_meters
    if radius == 0:
        return LocationEvidence(latitude, longitude, accuracy, None, True)
    if location.latitude is None or location.longitude is None:
        raise ValidationError("The assigned work location does not have geofence coordinates.")
    distance = int(round(_distance_meters(
        latitude,
        longitude,
        float(location.latitude),
        float(location.longitude),
    )))
    inside = distance <= radius
    if not inside:
        if not setting.allow_out_of_radius_attendance:
            raise ValidationError(
                f"You are outside {location.name}'s attendance radius ({distance} m away; maximum {radius} m)."
            )
        if not str(post_data.get("attendance_reason") or "").strip():
            raise ValidationError("Enter a reason to record attendance outside the work-location radius.")
    return LocationEvidence(latitude, longitude, accuracy, distance, inside)


def biometric_page_context(request, employee, *, mode, event_type=""):
    setting = attendance_setting(employee.company_id)
    profile = (
        FaceRecognitionProfile.objects.filter(employee=employee, active=True)
        .defer("face_image_content", "face_descriptor")
        .first()
    )
    return {
        "employee": employee,
        "mode": mode,
        "event_type": event_type,
        "event_label": event_type.replace("_", " ").title() if event_type else "Register Face",
        "face_profile": profile,
        "face_required": bool(setting.use_face_recognition),
        "face_match_distance_threshold": f"{FACE_MATCH_DISTANCE_THRESHOLD:.2f}",
        "face_integrity_threshold_percent": float(setting.face_similarity_threshold or 0.8) * 100,
        "work_location": employee.work_location,
        "return_url": f"{reverse('entity_list', args=['raw-attendance'])}?scope=mine",
    }


@login_required
@transaction.atomic
def attendance_face_enroll(request):
    try:
        employee = self_employee(request)
    except ValidationError as exc:
        messages.error(request, "; ".join(exc.messages))
        return redirect(f"{reverse('entity_list', args=['raw-attendance'])}?scope=mine")
    existing = FaceRecognitionProfile.objects.filter(employee=employee).only("pk", "status").first()
    permission = "gsshop_hr.change_facerecognitionprofile" if existing else "gsshop_hr.add_facerecognitionprofile"
    if not request.user.has_perm(permission):
        messages.error(request, "You do not have permission to register an attendance face.")
        return redirect(f"{reverse('entity_list', args=['raw-attendance'])}?scope=mine")
    if request.method == "POST":
        try:
            if request.POST.get("consent") != "yes":
                raise ValidationError("Biometric consent is required before face registration.")
            evidence = face_evidence(request.POST)
            if existing:
                profile = (
                    FaceRecognitionProfile.objects.select_for_update(of=("self",))
                    .defer("face_image_content", "face_descriptor")
                    .get(pk=existing.pk)
                )
            else:
                profile = FaceRecognitionProfile(employee=employee)
            profile.provider = "face-api.js"
            profile.external_reference = f"face-api:{evidence.digest[:16]}"
            profile.consent_at = timezone.now()
            profile.enrolled_at = timezone.now()
            profile.face_image_content_type = evidence.content_type
            profile.face_image_content = evidence.content
            profile.face_descriptor = list(evidence.descriptor)
            profile.image_digest = evidence.digest
            profile.enrolled_by = request.user
            profile.status = FaceRecognitionProfile.Status.ENROLLED
            profile.active = True
            profile.save()
        except ValidationError as exc:
            messages.error(request, "; ".join(exc.messages))
        else:
            messages.success(request, "Face registered successfully. You can now use biometric attendance.")
            return redirect(f"{reverse('entity_list', args=['raw-attendance'])}?scope=mine")
    return render(
        request,
        "hr/attendance_biometric_capture.html",
        biometric_page_context(request, employee, mode="enroll"),
    )
