from django.urls import path

from . import attendance_biometrics, raw_attendance, leave_attachments


urlpatterns = [
    path(
        "app/leave-requests/<int:pk>/attachment/",
        leave_attachments.leave_request_attachment,
        name="leave_request_attachment",
    ),
    path(
        "hr/attendance/face-enroll/",
        attendance_biometrics.attendance_face_enroll,
        name="hr_attendance_face_enroll",
    ),
    path(
        "hr/attendance/punch/",
        raw_attendance.attendance_punch,
        name="hr_attendance_punch",
    ),
]
