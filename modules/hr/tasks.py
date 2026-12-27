from celery import shared_task
from django.core.mail import send_mail
from django.utils import timezone

from .disciplinary import expire_disciplinary_cases, render_disciplinary_letter
from .leave_buckets import expire_leave_buckets
from .lifecycle_checklists import mark_overdue_lifecycle_processes
from .document_lifecycle import expire_employee_documents, refresh_employee_document_compliance
from .document_notifications import (
    dispatch_document_expiry_notifications,
    queue_document_expiry_notifications,
)
from .interview_notifications import process_interview_notifications
from .models import (
    BonusPayslipLine,
    EmployeeDisciplinary,
    EmployeeDocument,
    EmployeeDocumentNotification,
    EmployeeOffboarding,
    EmployeeOnboarding,
    LeaveBucket,
    LifecycleStatus,
)
from .payroll_documents import deliver_bonus_payslip_line
from .payroll_runs import (
    mark_payroll_processing_failed,
    process_payroll_generation_batch,
    process_payroll_preview_batch,
)
from .payroll_payments import mark_payroll_disbursement_failed, prepare_payroll_disbursement_batch
from .attendance_raw_queue import process_raw_attendance_batch


EXPIRY_BATCH_SIZE = 500
EXPIRY_MAX_BATCHES = 20
RAW_ATTENDANCE_BATCH_SIZE = 250
BONUS_DELIVERY_BATCH_SIZE = 50


@shared_task(name="hr.expire_leave_buckets", ignore_result=True)
def expire_leave_buckets_task():
    touched = expire_leave_buckets(batch_size=EXPIRY_BATCH_SIZE, max_batches=EXPIRY_MAX_BATCHES)
    if touched == EXPIRY_BATCH_SIZE * EXPIRY_MAX_BATCHES and LeaveBucket.objects.filter(
        status=LeaveBucket.Status.ACTIVE, expiry_date__lt=timezone.localdate()
    ).exists():
        expire_leave_buckets_task.apply_async(countdown=10)
    return touched


@shared_task(name="hr.process_raw_attendance", ignore_result=True)
def process_raw_attendance_task():
    result = process_raw_attendance_batch(batch_size=RAW_ATTENDANCE_BATCH_SIZE)
    if result["claimed"] >= RAW_ATTENDANCE_BATCH_SIZE:
        process_raw_attendance_task.apply_async(countdown=5)
    return result


@shared_task(name="hr.expire_employee_documents", ignore_result=True)
def expire_employee_documents_task():
    touched = expire_employee_documents(batch_size=EXPIRY_BATCH_SIZE, max_batches=EXPIRY_MAX_BATCHES)
    if touched == EXPIRY_BATCH_SIZE * EXPIRY_MAX_BATCHES and EmployeeDocument.objects.filter(
        status=EmployeeDocument.Status.ACTIVE, expiry_date__lte=timezone.localdate()
    ).exists():
        expire_employee_documents_task.apply_async(countdown=10)
    return touched


@shared_task(name="hr.expire_disciplinary_cases", ignore_result=True)
def expire_disciplinary_cases_task():
    touched = expire_disciplinary_cases(batch_size=EXPIRY_BATCH_SIZE, max_batches=EXPIRY_MAX_BATCHES)
    if touched == EXPIRY_BATCH_SIZE * EXPIRY_MAX_BATCHES and EmployeeDisciplinary.objects.filter(
        status=EmployeeDisciplinary.Status.CONFIRMED,
        expiry_date__lte=timezone.localdate(),
    ).exists():
        expire_disciplinary_cases_task.apply_async(countdown=10)
    return touched


@shared_task(name="hr.mark_overdue_lifecycle_processes", ignore_result=True)
def mark_overdue_lifecycle_processes_task():
    today = timezone.localdate()
    touched = mark_overdue_lifecycle_processes(today=today, batch_size=EXPIRY_BATCH_SIZE)
    has_more = EmployeeOnboarding.objects.filter(
        status=LifecycleStatus.CONFIRM,
        end_date__lt=today,
    ).exists() or EmployeeOffboarding.objects.filter(
        status=LifecycleStatus.CONFIRM,
        last_working_date__lt=today,
    ).exists()
    if has_more:
        mark_overdue_lifecycle_processes_task.apply_async(countdown=10)
    return touched


@shared_task(
    bind=True,
    name="hr.send_disciplinary_notification",
    autoretry_for=(Exception,),
    retry_backoff=True,
    retry_kwargs={"max_retries": 3},
)
def send_disciplinary_notification_task(self, case_id, event):
    case = (
        EmployeeDisciplinary.objects.select_related(
            "company", "employee__supervisor", "stage"
        )
        .filter(pk=case_id)
        .first()
    )
    if case is None:
        return 0
    recipients = {
        email.strip()
        for email in (
            case.employee.email,
            case.employee.supervisor.email if case.employee.supervisor_id else "",
        )
        if email and email.strip()
    }
    if not recipients:
        return 0
    subject, body = render_disciplinary_letter(case)
    if event != "confirmed":
        subject = f"{subject} · {event.title()}"
    return send_mail(subject, body, None, sorted(recipients), fail_silently=False)


@shared_task(name="hr.refresh_employee_document_compliance", ignore_result=True)
def refresh_employee_document_compliance_task(after_id=0):
    result = refresh_employee_document_compliance(
        after_id=after_id,
        batch_size=EXPIRY_BATCH_SIZE,
    )
    if result["complete"]:
        queue_document_expiry_notifications_task.delay()
    else:
        refresh_employee_document_compliance_task.apply_async(
            args=[result["next_cursor"]],
            countdown=2,
        )
    return result["updated"]


@shared_task(name="hr.queue_document_expiry_notifications", ignore_result=True)
def queue_document_expiry_notifications_task(after_id=0):
    result = queue_document_expiry_notifications(
        after_id=after_id,
        batch_size=EXPIRY_BATCH_SIZE,
    )
    dispatch_document_expiry_notifications_task.delay()
    if not result["complete"]:
        queue_document_expiry_notifications_task.apply_async(
            args=[result["next_cursor"]],
            countdown=2,
        )
    return result["created"]


@shared_task(name="hr.dispatch_document_expiry_notifications", ignore_result=True)
def dispatch_document_expiry_notifications_task():
    sent = dispatch_document_expiry_notifications(batch_size=EXPIRY_BATCH_SIZE)
    if sent == EXPIRY_BATCH_SIZE and EmployeeDocumentNotification.objects.filter(
        status=EmployeeDocumentNotification.Status.QUEUED,
        scheduled_for__lte=timezone.localdate(),
    ).exists():
        dispatch_document_expiry_notifications_task.apply_async(countdown=2)
    return sent


@shared_task(name="hr.process_interview_notifications", ignore_result=True)
def process_interview_notifications_task():
    result = process_interview_notifications(limit=200)
    if sum(result.values()) == 200:
        process_interview_notifications_task.apply_async(countdown=2)
    return result


@shared_task(name="hr.process_payroll_preview", ignore_result=True)
def process_payroll_preview_task(run_id):
    try:
        process_payroll_preview_batch(run_id)
    except Exception as exc:
        mark_payroll_processing_failed(run_id, exc)
        raise


@shared_task(name="hr.process_payroll_generation", ignore_result=True)
def process_payroll_generation_task(run_id):
    try:
        process_payroll_generation_batch(run_id)
    except Exception as exc:
        mark_payroll_processing_failed(run_id, exc)
        raise


@shared_task(name="hr.prepare_payroll_disbursement", ignore_result=True)
def prepare_payroll_disbursement_task(disbursement_id):
    try:
        prepare_payroll_disbursement_batch(disbursement_id)
    except Exception as exc:
        mark_payroll_disbursement_failed(disbursement_id, exc)
        raise


@shared_task(name="hr.send_bonus_payslip_batch", ignore_result=True)
def send_bonus_payslip_batch_task(header_id, after_id=0):
    line_ids = list(
        BonusPayslipLine.objects.filter(
            bonus_payslip_id=header_id,
            send_status=BonusPayslipLine.SendStatus.QUEUED,
            pk__gt=after_id,
        ).order_by("pk").values_list("pk", flat=True)[:BONUS_DELIVERY_BATCH_SIZE]
    )
    for line_id in line_ids:
        deliver_bonus_payslip_line(line_id)
    if len(line_ids) == BONUS_DELIVERY_BATCH_SIZE:
        send_bonus_payslip_batch_task.apply_async(args=[header_id, line_ids[-1]], countdown=2)
    return len(line_ids)
