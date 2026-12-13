from decimal import Decimal, InvalidOperation
from pathlib import Path

from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.exceptions import PermissionDenied, ValidationError
from django.db import transaction
from django.http import HttpResponse
from django.shortcuts import get_object_or_404, redirect
from django.utils import timezone
from django.views.decorators.http import require_POST

from modules.hr.models import PayrollDisbursement, PayrollRun
from modules.hr.payroll_runs import _authorized_run

from .models import PayrollDisbursementDetail, PayrollDisbursementLiabilityLine, PayrollLiability
from .services import retry_disbursement, retry_payroll_accrual


MAX_PROOF_SIZE = 10 * 1024 * 1024
PROOF_TYPES = {
    "application/pdf": b"%PDF-",
    "image/png": b"\x89PNG\r\n\x1a\n",
    "image/jpeg": b"\xff\xd8\xff",
}


def _authorized_detail(user, pk, *, lock=False):
    queryset = PayrollDisbursementDetail.objects.select_related("disbursement__payroll_run")
    if lock:
        queryset = queryset.select_for_update(of=("self",))
    detail = get_object_or_404(queryset, disbursement_id=pk)
    _authorized_run(detail.disbursement.payroll_run, user)
    return detail


def _validated_proof(upload):
    if upload.size <= 0 or upload.size > MAX_PROOF_SIZE:
        raise ValidationError("Payment proof must be between 1 byte and 10 MB.")
    content_type = (upload.content_type or "").lower()
    signature = PROOF_TYPES.get(content_type)
    if signature is None:
        raise ValidationError("Payment proof must be a PDF, PNG, or JPEG file.")
    content = upload.read(MAX_PROOF_SIZE + 1)
    if len(content) > MAX_PROOF_SIZE or not content.startswith(signature):
        raise ValidationError("Payment proof content does not match its declared file type.")
    return content_type, content


@login_required
@transaction.atomic
def update_disbursement_payment(request, pk):
    if request.method != "POST":
        raise PermissionDenied("Payroll payment updates require POST.")
    detail = _authorized_detail(request.user, pk, lock=True)
    disbursement = PayrollDisbursement.objects.select_for_update(of=("self",)).get(pk=pk)
    if disbursement.status != PayrollDisbursement.Status.GENERATED:
        raise ValidationError("Only a prepared payroll disbursement can be edited.")

    rows = list(
        PayrollDisbursementLiabilityLine.objects.select_for_update()
        .filter(detail=detail)
        .order_by("pk")
        .iterator(chunk_size=200)
    )
    liabilities = PayrollLiability.objects.select_for_update().in_bulk([row.liability_id for row in rows])
    for row in rows:
        raw_value = request.POST.get(f"line_{row.pk}")
        if raw_value is None:
            continue
        try:
            amount = Decimal(raw_value).quantize(Decimal("0.01"))
        except (InvalidOperation, TypeError, ValueError) as exc:
            raise ValidationError("Every liability amount must be a valid number.") from exc
        liability = liabilities[row.liability_id]
        if amount <= 0 or amount > liability.remaining_amount:
            raise ValidationError("A liability amount must be positive and within its current outstanding balance.")
        row.amount = amount
        row.updated_at = timezone.now()
    if rows:
        PayrollDisbursementLiabilityLine.objects.bulk_update(rows, ["amount", "updated_at"])

    upload = request.FILES.get("proof")
    if upload is not None:
        content_type, content = _validated_proof(upload)
        detail.proof_name = Path(upload.name).name[:255]
        detail.proof_content_type = content_type
        detail.proof_size = len(content)
        detail.proof_content = content
        detail.proof_uploaded_by = request.user
        detail.proof_uploaded_at = timezone.now()
        detail.proof_url = ""
        detail.save(update_fields=[
            "proof_name", "proof_content_type", "proof_size", "proof_content",
            "proof_uploaded_by", "proof_uploaded_at", "proof_url", "updated_at",
        ])
    if not detail.proof_content and not detail.proof_url and not detail.proof_name:
        raise ValidationError("Attach payment proof before confirming the payroll disbursement.")
    messages.success(request, "Payroll liability amounts and payment proof were saved.")
    return redirect("entity_edit", entity="payroll-disbursements", pk=pk)


@login_required
def disbursement_payment_proof(request, pk):
    detail = _authorized_detail(request.user, pk)
    if not detail.proof_content:
        raise PermissionDenied("No stored payment proof is available.")
    response = HttpResponse(bytes(detail.proof_content), content_type=detail.proof_content_type or "application/octet-stream")
    safe_name = Path(detail.proof_name or f"payroll-payment-{pk}").name.replace('"', "")
    response["Content-Disposition"] = f'attachment; filename="{safe_name}"'
    response["X-Content-Type-Options"] = "nosniff"
    return response


@require_POST
@login_required
def retry_accrual_posting(request, pk):
    run = get_object_or_404(PayrollRun, pk=pk)
    try:
        result = retry_payroll_accrual(run, request.user)
    except ValidationError as error:
        messages.error(request, "; ".join(error.messages))
    else:
        if result["status"] == "posted":
            messages.success(request, "Payroll accrual was posted from its retained snapshot.")
        else:
            messages.error(request, result.get("posting_error", "Payroll accrual posting failed again."))
    return redirect("entity_edit", entity="payroll-runs", pk=pk)


@require_POST
@login_required
def retry_payment_posting(request, pk):
    disbursement = get_object_or_404(PayrollDisbursement, pk=pk)
    try:
        result = retry_disbursement(disbursement, request.user)
    except ValidationError as error:
        messages.error(request, "; ".join(error.messages))
    else:
        if result.status == PayrollDisbursement.Status.COMPLETED:
            messages.success(request, "Payroll payment was posted from its retained snapshot.")
        else:
            messages.error(request, result.response_message or "Payroll payment posting failed again.")
    return redirect("entity_edit", entity="payroll-disbursements", pk=pk)
