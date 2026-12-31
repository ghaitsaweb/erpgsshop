from pathlib import Path
from io import BytesIO
import hashlib
import secrets
from zipfile import ZIP_DEFLATED, ZipFile

from django.conf import settings
from django.contrib.auth.decorators import login_required
from django.core.exceptions import PermissionDenied, ValidationError
from django.core.mail import EmailMultiAlternatives
from django.db import transaction
from django.db.models import Q
from django.http import HttpResponse
from django.shortcuts import get_object_or_404, redirect
from django.utils import timezone
from reportlab.lib.pdfencrypt import StandardEncryption

from core.document_pdf import render_document_pdf
from modules.organization.context import access_scope

from .access import FULL_HR_GROUPS, PAYROLL_ADMIN
from .models import BonusPayslip, BonusPayslipLine, Payslip, PayslipLine


PAYSLIP_DOCUMENT_CONFIG = {
    "header_fields": [
        "employee", "department", "job_position", "period_start", "period_end",
        "payment_date", "currency", "status",
    ],
    "total_fields": [
        ("Basic Salary", "basic_salary"),
        ("Allowances", "allowances"),
        ("Deductions", "deductions"),
        ("Employer Contribution", "employer_contributions"),
        ("Net Pay", "net_salary"),
    ],
}

PAYSLIP_REPORT_CONFIG = {
    "title": "EMPLOYEE PAYSLIP",
    "reference": "number",
    "company_path": "company",
    "partner_path": "employee",
    "select_related": (
        "company", "employee", "department", "job_position", "period", "payroll_run",
    ),
    "line_select_related": ("salary_component",),
    "columns": (
        ("sequence", "Seq", .55),
        ("component_code", "Code", 1.0),
        ("name", "Salary Component", 2.8),
        ("line_group", "Group", 1.15),
        ("quantity", "Qty", .8),
        ("rate", "Rate", .85),
        ("amount", "Amount", 1.15),
    ),
}

BONUS_DOCUMENT_CONFIG = {
    "header_fields": [
        "employee", "department", "job_position", "joining_date_snapshot",
        "wage_basis", "basis_months_counted", "basis_sample_months", "currency",
    ],
    "total_fields": [("Bonus Amount", "bonus_amount")],
}

BONUS_REPORT_CONFIG = {
    "title": "BONUS PAYSLIP",
    "reference": "bonus_payslip.reference",
    "company_path": "bonus_payslip.company",
    "partner_path": "employee",
    "select_related": ("bonus_payslip__company", "employee", "department", "job_position", "basis_contract"),
    "line_select_related": (),
    "columns": (
        ("employee_id_snapshot", "Employee ID", 1.2),
        ("employee_name_snapshot", "Employee", 2.2),
        ("basis_amount", "Salary Basis", 1.2),
        ("multiplier", "Multiplier", .9),
        ("bonus_amount", "Bonus Amount", 1.3),
    ),
}


def register_hr_payroll_reports():
    # Payroll uses dedicated print routes, so its layouts remain module-owned
    # instead of being added to the generic document-menu PDF registry.
    return None


def _is_payroll_operator(user):
    return user.is_superuser or user.groups.filter(name__in=FULL_HR_GROUPS | {PAYROLL_ADMIN}).exists()


def generate_payslip_pdf_password():
    """Return the six-digit numeric password contract used by HMX payslip delivery."""
    return f"{secrets.randbelow(1_000_000):06d}"


def _payslip_queryset(user):
    queryset = Payslip.objects.select_related(*PAYSLIP_REPORT_CONFIG["select_related"])
    if user.is_superuser:
        return queryset
    company_ids = access_scope(user)[0]
    if user.groups.filter(name__in=FULL_HR_GROUPS | {PAYROLL_ADMIN}).exists():
        return queryset.filter(company_id__in=company_ids)
    return queryset.filter(
        Q(employee__user=user) | Q(employee__supervisor__user=user),
        company_id__in=company_ids,
        status__in={Payslip.Status.FINALIZED, Payslip.Status.DISBURSED, Payslip.Status.CONFIRMED, Payslip.Status.PAID},
    )


def _bonus_line_queryset(user):
    queryset = BonusPayslipLine.objects.select_related(*BONUS_REPORT_CONFIG["select_related"])
    company_ids = access_scope(user)[0]
    if _is_payroll_operator(user):
        return queryset.filter(bonus_payslip__company_id__in=company_ids)
    return queryset.filter(
        Q(employee__user=user) | Q(employee__supervisor__user=user),
        bonus_payslip__company_id__in=company_ids,
        bonus_payslip__state=BonusPayslip.State.COMPUTED,
        eligibility_result=BonusPayslipLine.Eligibility.ELIGIBLE,
        active=True,
    )


def _render_payslip(payslip, *, password=""):
    lines = list(
        PayslipLine.objects.filter(payslip=payslip, show_on_printout=True)
        .select_related(*PAYSLIP_REPORT_CONFIG["line_select_related"])
        .order_by("sequence", "pk")
        .iterator(chunk_size=200)
    )
    if any(line.currency != payslip.currency for line in lines):
        raise ValidationError("Every printable payslip line must use the payslip snapshot currency.")
    encryption = None
    if password:
        owner_password = hashlib.sha256(
            f"{settings.SECRET_KEY}:payslip:{payslip.pk}".encode()
        ).hexdigest()
        encryption = StandardEncryption(
            password,
            ownerPassword=owner_password,
            canPrint=1,
            canModify=0,
            canCopy=0,
            canAnnotate=0,
            strength=128,
        )
    return render_document_pdf(
        "employee-payslips",
        payslip,
        lines,
        PAYSLIP_DOCUMENT_CONFIG,
        encryption=encryption,
        report_config=PAYSLIP_REPORT_CONFIG,
    )


def _render_bonus_line(line):
    return render_document_pdf(
        "bonus-payslip-lines",
        line,
        [line],
        BONUS_DOCUMENT_CONFIG,
        report_config=BONUS_REPORT_CONFIG,
    )


@login_required
def payslip_pdf(request, pk):
    payslip = get_object_or_404(_payslip_queryset(request.user), pk=pk)
    if payslip.status in {Payslip.Status.DRAFT, Payslip.Status.CANCELLED, Payslip.Status.REJECTED}:
        raise PermissionDenied("This payslip is not printable in its current status.")
    pdf = _render_payslip(payslip)
    response = HttpResponse(pdf, content_type="application/pdf")
    disposition = "attachment" if request.GET.get("download") == "1" else "inline"
    safe_reference = Path(payslip.number).name.replace('"', "")
    response["Content-Disposition"] = f'{disposition}; filename="payslip-{safe_reference}.pdf"'
    return response


@login_required
def send_payslip_email(request, pk):
    if request.method != "POST":
        raise PermissionDenied("Payslip delivery requires POST.")
    if not _is_payroll_operator(request.user):
        raise PermissionDenied("Only HR or payroll managers can send employee payslips.")
    with transaction.atomic():
        payslip = get_object_or_404(
            _payslip_queryset(request.user).select_for_update(of=("self",)),
            pk=pk,
        )
        if payslip.status not in {Payslip.Status.APPROVED, Payslip.Status.FINALIZED, Payslip.Status.DISBURSED}:
            raise ValidationError("Approve or finalize the payslip before sending it.")
        recipient = (payslip.employee.email or "").strip()
        if not recipient:
            raise ValidationError("The employee has no email address.")
        if payslip.email_sent or payslip.email_delivery_status == "sent":
            return redirect("entity_edit", entity="payslips", pk=payslip.pk)
        if payslip.email_delivery_status == "sending":
            raise ValidationError("Payslip delivery is already in progress.")
        payslip.email_delivery_status = "sending"
        payslip.email_sent_to = recipient
        payslip.email_delivery_error = ""
        if not payslip.email_pdf_password:
            payslip.email_pdf_password = generate_payslip_pdf_password()
        payslip.save(update_fields=[
            "email_delivery_status", "email_sent_to", "email_delivery_error",
            "email_pdf_password", "updated_at",
        ])
    try:
        pdf = _render_payslip(payslip, password=payslip.email_pdf_password)
        message = EmailMultiAlternatives(
            subject=f"Employee Payslip {payslip.number}",
            body=(
                f"Hello {payslip.employee.name},\n\n"
                f"Your payslip for {payslip.period_start} to {payslip.period_end} is attached.\n"
                f"PDF password: {payslip.email_pdf_password}\n"
            ),
            from_email=getattr(settings, "DEFAULT_FROM_EMAIL", None),
            to=[recipient],
        )
        message.attach(f"payslip-{payslip.number}.pdf", pdf, "application/pdf")
        message.send(fail_silently=False)
    except Exception as exc:
        Payslip.objects.filter(pk=payslip.pk, email_delivery_status="sending").update(
            email_delivery_status="failed", email_delivery_error=str(exc)[:2000], updated_at=timezone.now()
        )
        raise ValidationError("Payslip email delivery failed.") from exc
    Payslip.objects.filter(pk=payslip.pk, email_delivery_status="sending").update(
        email_sent=True,
        email_sent_at=timezone.now(),
        email_sent_to=recipient,
        email_delivery_status="sent",
        email_delivery_error="",
        updated_at=timezone.now(),
    )
    return redirect("entity_edit", entity="payslips", pk=payslip.pk)


@login_required
def bonus_payslip_pdf(request, pk):
    line = get_object_or_404(_bonus_line_queryset(request.user), pk=pk)
    if line.bonus_payslip.state != BonusPayslip.State.COMPUTED or not line.active:
        raise PermissionDenied("This Bonus Payslip is not printable.")
    response = HttpResponse(_render_bonus_line(line), content_type="application/pdf")
    safe_reference = Path(line.employee_id_snapshot or str(line.pk)).name.replace('"', "")
    response["Content-Disposition"] = f'inline; filename="bonus-payslip-{safe_reference}.pdf"'
    return response


@login_required
def bonus_payslip_cycle_pdf(request, pk):
    if not _is_payroll_operator(request.user):
        raise PermissionDenied("Only HR or payroll managers can print a full bonus cycle.")
    company_ids = access_scope(request.user)[0]
    header = get_object_or_404(
        BonusPayslip.objects.filter(company_id__in=company_ids, state=BonusPayslip.State.COMPUTED), pk=pk
    )
    lines = list(
        BonusPayslipLine.objects.filter(
            bonus_payslip=header,
            active=True,
            eligibility_result=BonusPayslipLine.Eligibility.ELIGIBLE,
            bonus_amount__gt=0,
        ).select_related(*BONUS_REPORT_CONFIG["select_related"]).order_by("pk")[:501]
    )
    if not lines:
        raise ValidationError("This bonus cycle has no printable lines.")
    if len(lines) > 500:
        raise ValidationError("A single bonus ZIP is limited to 500 employees; use individual line printouts.")
    output = BytesIO()
    with ZipFile(output, "w", ZIP_DEFLATED) as archive:
        for line in lines:
            safe_id = Path(line.employee_id_snapshot or str(line.pk)).name.replace("/", "_")
            archive.writestr(f"bonus-payslip-{safe_id}.pdf", _render_bonus_line(line))
    response = HttpResponse(output.getvalue(), content_type="application/zip")
    response["Content-Disposition"] = f'attachment; filename="bonus-payslips-{header.reference}.zip"'
    return response


def deliver_bonus_payslip_line(line_id):
    with transaction.atomic():
        line = BonusPayslipLine.objects.select_for_update().select_related(
            *BONUS_REPORT_CONFIG["select_related"]
        ).get(pk=line_id)
        if line.send_status == BonusPayslipLine.SendStatus.SENT:
            return True
        if line.send_status not in {BonusPayslipLine.SendStatus.QUEUED, BonusPayslipLine.SendStatus.FAILED}:
            return False
        recipient = (line.recipient_email or "").strip()
        if not recipient:
            line.send_status = BonusPayslipLine.SendStatus.SKIPPED
            line.send_error = "No recipient email on the employee snapshot."
            line.save(update_fields=["send_status", "send_error", "updated_at"])
            return False
        line.send_status = BonusPayslipLine.SendStatus.SENDING
        line.send_error = ""
        line.save(update_fields=["send_status", "send_error", "updated_at"])
    try:
        pdf = _render_bonus_line(line)
        message = EmailMultiAlternatives(
            subject=f"Bonus Payslip {line.bonus_payslip.reference}",
            body=(
                f"Hello {line.employee_name_snapshot},\n\n"
                f"Your bonus payslip for {line.bonus_payslip.name} is attached.\n"
            ),
            from_email=getattr(settings, "DEFAULT_FROM_EMAIL", None),
            to=[recipient],
        )
        message.attach(f"bonus-payslip-{line.employee_id_snapshot}.pdf", pdf, "application/pdf")
        message.send(fail_silently=False)
    except Exception as exc:
        BonusPayslipLine.objects.filter(pk=line_id, send_status=BonusPayslipLine.SendStatus.SENDING).update(
            send_status=BonusPayslipLine.SendStatus.FAILED,
            send_error=str(exc)[:2000],
            updated_at=timezone.now(),
        )
        return False
    BonusPayslipLine.objects.filter(pk=line_id, send_status=BonusPayslipLine.SendStatus.SENDING).update(
        send_status=BonusPayslipLine.SendStatus.SENT,
        sent_at=timezone.now(),
        send_error="",
        updated_at=timezone.now(),
    )
    return True


@login_required
def send_bonus_payslip_cycle(request, pk):
    if request.method != "POST" or not _is_payroll_operator(request.user):
        raise PermissionDenied("Only HR or payroll managers can send Bonus Payslips.")
    company_ids = access_scope(request.user)[0]
    header = get_object_or_404(
        BonusPayslip.objects.filter(company_id__in=company_ids, state=BonusPayslip.State.COMPUTED), pk=pk
    )
    with transaction.atomic():
        queued = BonusPayslipLine.objects.filter(
            bonus_payslip=header,
            active=True,
            eligibility_result=BonusPayslipLine.Eligibility.ELIGIBLE,
            bonus_amount__gt=0,
            recipient_email__gt="",
        ).exclude(send_status=BonusPayslipLine.SendStatus.SENT).update(
            send_status=BonusPayslipLine.SendStatus.QUEUED,
            send_error="",
            updated_at=timezone.now(),
        )
        BonusPayslipLine.objects.filter(
            bonus_payslip=header,
            active=True,
            recipient_email="",
        ).exclude(send_status=BonusPayslipLine.SendStatus.SENT).update(
            send_status=BonusPayslipLine.SendStatus.SKIPPED,
            send_error="No recipient email on the employee snapshot.",
            updated_at=timezone.now(),
        )
        if queued:
            from .tasks import send_bonus_payslip_batch_task
            transaction.on_commit(lambda: send_bonus_payslip_batch_task.delay(header.pk))
    return redirect("entity_edit", entity="bonus-payslips", pk=header.pk)
