from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.exceptions import ValidationError
from django.http import HttpResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.utils import timezone
from django.utils.http import content_disposition_header
from django.views.decorators.http import require_http_methods

from core.models import Company
from modules.hr.access import can_hr_entity_action, scope_hr_queryset
from modules.hr.models import PayrollPeriod, PayrollPeriodLine
from modules.organization.context import access_scope

from .bank_transfer import generate_bank_transfer_export, verified_export_content
from .bpjs import BPJS_REPORT_TYPES, build_bpjs_export
from .coretax import REPORT_CONFIG, build_coretax_export
from .forms import (
    BpjsReportForm,
    CoretaxExportForm,
    PayrollBankTransferForm,
    PesangonMassCalculationForm,
    SPTGenerationForm,
)
from .models import (
    GeneratedSPT,
    PayrollBankTransferExport,
    PreviousEmployerTaxInput,
    TaxSPTType,
)
from .pesangon import calculate_pesangon_batch
from .spt import SPT_TYPE_A1_CODE, generate_spt_1721_a1


def _initial_payroll_period(user, today):
    company_ids = access_scope(user)[0]
    company = Company.objects.filter(pk__in=company_ids, active=True).order_by(
        "name", "pk"
    ).first()
    if company is None:
        return None, None, None
    period = PayrollPeriod.objects.filter(
        company=company,
        date_start__lte=today,
        date_end__gte=today,
    ).order_by("-date_start", "-pk").first()
    if period is None:
        period = PayrollPeriod.objects.filter(company=company).order_by(
            "-date_start", "-pk"
        ).first()
    if period is None:
        return company, None, None
    month_line = PayrollPeriodLine.objects.filter(
        period=period,
        year=today.year,
        month=today.month,
    ).first()
    if month_line is None:
        month_line = PayrollPeriodLine.objects.filter(period=period).order_by(
            "year", "month", "pk"
        ).first()
    return company, period, month_line


@login_required
def previous_employer_attachment(request, pk):
    entity = "indonesia-previous-employer-tax-inputs"
    permission = "gs_hr_id.view_previousemployertaxinput"
    if not request.user.has_perm(permission) or not can_hr_entity_action(
        request.user,
        entity,
        "view",
    ):
        return HttpResponse(status=403)
    queryset = scope_hr_queryset(
        request.user,
        entity,
        PreviousEmployerTaxInput.objects.all(),
    )
    record = get_object_or_404(queryset, pk=pk)
    if not record.attachment_name or not record.attachment_content:
        return HttpResponse(status=404)
    response = HttpResponse(
        bytes(record.attachment_content),
        content_type=record.attachment_content_type or "application/octet-stream",
    )
    response["Content-Disposition"] = content_disposition_header(True, record.attachment_name)
    response["X-Content-Type-Options"] = "nosniff"
    return response


@login_required
@require_http_methods(["GET", "POST"])
def generate_spt(request):
    if not request.user.has_perm("gs_hr_id.add_generatedspt") or not can_hr_entity_action(
        request.user, "indonesia-generated-spt", "add"
    ):
        return HttpResponse(status=403)
    initial = {
        "spt_type": TaxSPTType.objects.filter(code=SPT_TYPE_A1_CODE, active=True).first(),
        "tax_year": timezone.localdate().year,
        "period_month": 12,
    }
    form = SPTGenerationForm(
        request.POST or None,
        user=request.user,
        initial=initial,
    )
    if request.method == "POST" and form.is_valid():
        try:
            documents = generate_spt_1721_a1(
                company=form.cleaned_data["company"],
                tax_year=form.cleaned_data["tax_year"],
                month=form.cleaned_data["period_month"],
                employee_ids=form.cleaned_data["employees"].values_list("pk", flat=True),
                actor=request.user,
            )
        except (ValidationError, TaxSPTType.DoesNotExist) as error:
            message = "; ".join(error.messages) if isinstance(error, ValidationError) else str(error)
            form.add_error(None, message)
        else:
            messages.success(request, f"Generated {len(documents)} SPT 1721-A1 document(s).")
            return redirect("entity_list", entity="indonesia-generated-spt")
    return render(request, "gs_hr_id/generate_spt.html", {"form": form})


@login_required
@require_http_methods(["GET", "POST"])
def mass_calculate_pesangon(request):
    if not request.user.has_perm("gs_hr_id.add_pesangonpayslip") or not can_hr_entity_action(
        request.user, "indonesia-pesangon-payslips", "add"
    ):
        return HttpResponse(status=403)
    form = PesangonMassCalculationForm(
        request.POST or None,
        user=request.user,
    )
    results = None
    if request.method == "POST" and form.is_valid():
        try:
            results = calculate_pesangon_batch(
                company=form.cleaned_data["company"],
                employee_ids=form.cleaned_data["employees"].values_list("pk", flat=True),
                actor=request.user,
            )
        except ValidationError as error:
            form.add_error(None, "; ".join(error.messages))
        else:
            calculated_count = sum(row["status"] == "calculated" for row in results)
            error_count = sum(row["status"] == "error" for row in results)
            messages.success(
                request,
                f"Calculated {calculated_count} Pesangon payslip(s); {error_count} error(s).",
            )
    return render(
        request,
        "gs_hr_id/mass_calculate_pesangon.html",
        {"form": form, "results": results},
    )


@login_required
@require_http_methods(["GET", "POST"])
def export_coretax(request, report_type):
    if report_type not in REPORT_CONFIG:
        return HttpResponse(status=404)
    if not request.user.has_perm(
        "gs_hr_id.view_payslipindonesiataxsnapshot"
    ) or not can_hr_entity_action(
        request.user, "indonesia-payslip-tax-snapshots", "view"
    ):
        return HttpResponse(status=403)
    today = timezone.localdate()
    initial_company, initial_period, initial_month = _initial_payroll_period(
        request.user,
        today,
    )
    form = CoretaxExportForm(
        request.POST or None,
        user=request.user,
        report_type=report_type,
        initial={
            "company": initial_company,
            "period": initial_period,
            "month_line": initial_month,
            "withholding_date": today,
        },
    )
    if request.method == "POST" and form.is_valid():
        try:
            export = build_coretax_export(
                report_type=report_type,
                export_format=form.cleaned_data["export_format"],
                company=form.cleaned_data["company"],
                branch=form.cleaned_data["branch"],
                id_tku_source=form.cleaned_data["id_tku_source"],
                period=form.cleaned_data["period"],
                month_line=form.cleaned_data["month_line"],
                withholding_date=form.cleaned_data["withholding_date"],
                employee_ids=form.cleaned_data["employees"].values_list("pk", flat=True),
                for_pesangon=form.cleaned_data["for_pesangon"],
            )
        except ValidationError as error:
            form.add_error(None, "; ".join(error.messages))
        else:
            response = HttpResponse(export["data"], content_type=export["content_type"])
            response["Content-Disposition"] = content_disposition_header(
                True,
                export["filename"],
            )
            response["Content-Length"] = str(len(export["data"]))
            response["X-Content-Type-Options"] = "nosniff"
            return response
    return render(
        request,
        "gs_hr_id/export_coretax.html",
        {"form": form, "report_label": REPORT_CONFIG[report_type]["label"]},
    )


@login_required
@require_http_methods(["GET", "POST"])
def export_bpjs(request, report_type):
    if report_type not in BPJS_REPORT_TYPES:
        return HttpResponse(status=404)
    if not request.user.has_perm("hr.view_payslip") or not can_hr_entity_action(
        request.user, "payslips", "view"
    ):
        return HttpResponse(status=403)
    today = timezone.localdate()
    initial_company, initial_period, initial_month = _initial_payroll_period(
        request.user,
        today,
    )
    form = BpjsReportForm(
        request.POST or None,
        user=request.user,
        report_type=report_type,
        initial={
            "company": initial_company,
            "period": initial_period,
            "month_line": initial_month,
        },
    )
    if request.method == "POST" and form.is_valid():
        try:
            export = build_bpjs_export(
                report_type=report_type,
                company=form.cleaned_data["company"],
                period=form.cleaned_data["period"],
                month_line=form.cleaned_data["month_line"],
                employee_ids=form.cleaned_data["employees"].values_list("pk", flat=True),
            )
        except ValidationError as error:
            form.add_error(None, "; ".join(error.messages))
        else:
            response = HttpResponse(export["data"], content_type=export["content_type"])
            response["Content-Disposition"] = content_disposition_header(
                True,
                export["filename"],
            )
            response["Content-Length"] = str(len(export["data"]))
            response["X-Content-Type-Options"] = "nosniff"
            return response
    return render(
        request,
        "gs_hr_id/export_bpjs.html",
        {"form": form, "report_label": BPJS_REPORT_TYPES[report_type]},
    )


@login_required
@require_http_methods(["GET", "POST"])
def payroll_bank_transfer(request):
    entity = "indonesia-payroll-bank-transfer-exports"
    if not request.user.has_perm("gs_hr_id.add_payrollbanktransferexport") or not can_hr_entity_action(
        request.user, entity, "add"
    ):
        return HttpResponse(status=403)
    today = timezone.localdate()
    initial_company, initial_period, initial_month = _initial_payroll_period(
        request.user,
        today,
    )
    form = PayrollBankTransferForm(
        request.POST or None,
        user=request.user,
        initial={
            "bank_key": "bca",
            "company": initial_company,
            "period": initial_period,
            "month_line": initial_month,
            "transfer_date": today,
        },
    )
    if request.method == "POST" and form.is_valid():
        try:
            export = generate_bank_transfer_export(
                bank_key=form.cleaned_data["bank_key"],
                company=form.cleaned_data["company"],
                period=form.cleaned_data["period"],
                month_line=form.cleaned_data["month_line"],
                employee_ids=form.cleaned_data["employees"].values_list("pk", flat=True),
                source_bank_account=form.cleaned_data["source_bank_account"],
                transfer_date=form.cleaned_data["transfer_date"],
                remark=form.cleaned_data["remark"],
                bni_file_name=form.cleaned_data["bni_file_name"],
                actor=request.user,
            )
        except ValidationError as error:
            form.add_error(None, "; ".join(error.messages))
        else:
            messages.success(request, f"Created bank transfer history {export.reference}.")
            response = HttpResponse(
                verified_export_content(export),
                content_type=export.content_type,
            )
            response["Content-Disposition"] = content_disposition_header(True, export.filename)
            response["Content-Length"] = str(export.file_size)
            response["X-Content-Type-Options"] = "nosniff"
            return response
    return render(request, "gs_hr_id/payroll_bank_transfer.html", {"form": form})


@login_required
def payroll_bank_transfer_download(request, pk):
    entity = "indonesia-payroll-bank-transfer-exports"
    if not request.user.has_perm("gs_hr_id.view_payrollbanktransferexport") or not can_hr_entity_action(
        request.user, entity, "view"
    ):
        return HttpResponse(status=403)
    queryset = scope_hr_queryset(
        request.user,
        entity,
        PayrollBankTransferExport.objects.select_related("company"),
    )
    export = get_object_or_404(queryset, pk=pk)
    try:
        content = verified_export_content(export)
    except ValidationError:
        return HttpResponse("Export integrity verification failed.", status=409)
    response = HttpResponse(content, content_type=export.content_type)
    response["Content-Disposition"] = content_disposition_header(True, export.filename)
    response["Content-Length"] = str(export.file_size)
    response["X-Content-Type-Options"] = "nosniff"
    return response


@login_required
def generated_spt_download(request, pk):
    if not request.user.has_perm("gs_hr_id.view_generatedspt") or not can_hr_entity_action(
        request.user, "indonesia-generated-spt", "view"
    ):
        return HttpResponse(status=403)
    queryset = scope_hr_queryset(
        request.user,
        "indonesia-generated-spt",
        GeneratedSPT.objects.select_related("current_version"),
    )
    document = get_object_or_404(queryset, pk=pk)
    version = document.current_version
    if version is None or not version.pdf_content:
        return HttpResponse(status=404)
    response = HttpResponse(bytes(version.pdf_content), content_type="application/pdf")
    response["Content-Disposition"] = content_disposition_header(True, version.pdf_filename)
    response["Content-Length"] = str(version.pdf_size)
    response["X-Content-Type-Options"] = "nosniff"
    return response
