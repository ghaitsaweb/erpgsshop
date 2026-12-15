from django.conf import settings


GS_HR_ID_CELERY_BEAT_SCHEDULE = {
    "gs-hr-id-apply-due-ptkp-changes": {
        "task": "gs_hr_id.apply_due_ptkp_changes",
        "schedule": 86400.0,
    },
}


def register_hr_indonesia_beat_schedule():
    schedule = settings.CELERY_BEAT_SCHEDULE
    for key, definition in GS_HR_ID_CELERY_BEAT_SCHEDULE.items():
        schedule.setdefault(key, definition.copy())
