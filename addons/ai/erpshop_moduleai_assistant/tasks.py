from celery import shared_task

from .flow_generation import execute_flow_generation
from .services import execute_message
from .work_intelligence import refresh_due_work_profiles
from .digest import queue_due_digests
from .baileys import process_due_baileys_digests, project_transcript_outbox, queue_due_baileys_digests


@shared_task(bind=True, autoretry_for=(OSError,), retry_backoff=True, retry_kwargs={"max_retries": 2})
def process_assistant_message(self, message_id):
    return execute_message(message_id)


@shared_task(name="erpshop_ai_assistant.generate_business_flow")
def generate_business_flow(job_id):
    return execute_flow_generation(job_id)


@shared_task(name="erpshop_ai_assistant.refresh_work_profiles")
def refresh_assistant_work_profiles():
    results = refresh_due_work_profiles()
    return {"refreshed": len(results), "runs": results}


@shared_task(name="erpshop_ai_assistant.queue_due_digests")
def queue_assistant_digests():
    records = queue_due_digests()
    return {"created": len(records), "record_ids": [record.pk for record in records]}


@shared_task(name="erpshop_ai_assistant.project_baileys_transcripts")
def project_baileys_transcripts():
    return {"processed": project_transcript_outbox()}


@shared_task(name="erpshop_ai_assistant.queue_baileys_digests")
def queue_baileys_digests():
    rows = queue_due_baileys_digests()
    return {"queued": len(rows), "conversation_ids": [row.pk for row in rows]}


@shared_task(name="erpshop_ai_assistant.process_baileys_digests")
def process_baileys_digests():
    return {"results": process_due_baileys_digests()}
