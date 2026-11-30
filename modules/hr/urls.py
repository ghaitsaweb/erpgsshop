from django.urls import path

from . import attendance_biometrics, raw_attendance


urlpatterns = [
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
