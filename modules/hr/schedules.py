"""Celery Beat entries owned by the optional HR application."""

from django.conf import settings


HR_CELERY_BEAT_SCHEDULE = {
    "hr-expire-leave-buckets": {
        "task": "hr.expire_leave_buckets",
        "schedule": 86400.0,
    },
    "hr-expire-employee-documents": {
        "task": "hr.expire_employee_documents",
        "schedule": 86400.0,
    },
    "hr-expire-disciplinary-cases": {
        "task": "hr.expire_disciplinary_cases",
        "schedule": 86400.0,
    },
    "hr-mark-overdue-lifecycle-processes": {
        "task": "hr.mark_overdue_lifecycle_processes",
        "schedule": 86400.0,
    },
    "hr-refresh-employee-document-compliance": {
        "task": "hr.refresh_employee_document_compliance",
        "schedule": 86400.0,
    },
    "hr-process-raw-attendance": {
        "task": "hr.process_raw_attendance",
        "schedule": 180.0,
    },
}


def register_hr_beat_schedule():
    """Expose HR schedules only when Django actually installs the HR app."""
    schedule = settings.CELERY_BEAT_SCHEDULE
    for key, definition in HR_CELERY_BEAT_SCHEDULE.items():
        schedule.setdefault(key, definition.copy())
