from celery import shared_task

from .ptkp_changes import PTKP_CHANGE_BATCH_SIZE, apply_due_ptkp_changes


@shared_task(name="gs_hr_id.apply_due_ptkp_changes", ignore_result=True)
def apply_due_ptkp_changes_task():
    result = apply_due_ptkp_changes(batch_size=PTKP_CHANGE_BATCH_SIZE)
    if result["has_more"]:
        apply_due_ptkp_changes_task.apply_async(countdown=5)
    return result["updated"]
