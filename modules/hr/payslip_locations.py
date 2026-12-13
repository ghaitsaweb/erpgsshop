"""Snapshot multi-location attendance summaries on employee payslips."""

import re
from collections import defaultdict
from decimal import Decimal

from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.exceptions import PermissionDenied, ValidationError
from django.db import transaction
from django.shortcuts import get_object_or_404, redirect
from django.views.decorators.http import require_POST

from core.models import Attendance
from modules.organization.context import access_scope

from .access import FULL_HR_GROUPS, PAYROLL_ADMIN
from .models import Payslip, PayslipLine, PayslipLocationSummary


ZERO = Decimal("0.00")


def _location_amount(location_code, lines):
    if not location_code or location_code == "NO_LOCATION":
        return ZERO
    code = str(location_code).strip().upper()
    expression = re.compile(
        rf"\bLOCATION_DAYS\.{re.escape(code)}\b|"
        rf"\bLOCATION_DAYS\(\s*['\"]{re.escape(code)}['\"]\s*\)|"
        rf"\bMULTI_LOC\.{re.escape(code)}\b|"
        rf"\bWORK_LOCATION\.{re.escape(code)}\b|"
        rf"\bGET_DAYS\(\s*['\"]{re.escape(code)}['\"]\s*\)"
    )
    total = ZERO
    for line in lines:
        formula = (getattr(line.salary_component, "formula", "") or "").strip().upper()
        line_code = (line.component_code or "").strip().upper()
        if (formula and expression.search(formula)) or (
            line_code and (code == line_code or f"_{code}" in line_code or f"{code}_" in line_code)
        ):
            total += line.amount
    return total


@transaction.atomic
def rebuild_payslip_location_summaries(payslip_ids):
    payslip_ids = list(dict.fromkeys(payslip_ids))
    if not payslip_ids:
        return 0
    payslips = list(
        Payslip.objects.select_for_update(of=("self",)).filter(pk__in=payslip_ids)
        .select_related("employee__work_location", "company")
        .order_by("pk")
    )
    if len(payslips) != len(payslip_ids):
        raise ValidationError("Every requested payslip must exist.")
    if any(payslip.locked for payslip in payslips):
        raise ValidationError("Finalized payslip location summaries are immutable.")
    employee_ids = [payslip.employee_id for payslip in payslips]
    date_start = min(payslip.period_start for payslip in payslips)
    date_end = max(payslip.period_end for payslip in payslips)
    attendance_by_employee = defaultdict(list)
    attendance_rows = Attendance.objects.filter(
        employee_id__in=employee_ids,
        attendance_date__range=(date_start, date_end),
        status=Attendance.Status.PRESENT,
    ).select_related(
        "calculation__check_in_work_location",
        "calculation__check_out_work_location",
    ).order_by("employee_id", "attendance_date", "pk")
    for attendance in attendance_rows.iterator(chunk_size=1000):
        attendance_by_employee[attendance.employee_id].append(attendance)
    lines_by_payslip = defaultdict(list)
    for line in PayslipLine.objects.filter(payslip_id__in=payslip_ids).select_related(
        "salary_component"
    ).order_by("payslip_id", "sequence", "pk"):
        lines_by_payslip[line.payslip_id].append(line)

    PayslipLocationSummary.objects.filter(payslip_id__in=payslip_ids).delete()
    summaries = []
    source_ids_by_key = {}
    for payslip in payslips:
        by_location = defaultdict(lambda: {"dates": set(), "attendance_ids": []})
        for attendance in attendance_by_employee[payslip.employee_id]:
            if not payslip.period_start <= attendance.attendance_date <= payslip.period_end:
                continue
            calculation = getattr(attendance, "calculation", None)
            location = (
                calculation.check_in_work_location
                if calculation and calculation.check_in_work_location_id
                else calculation.check_out_work_location
                if calculation and calculation.check_out_work_location_id
                else None
            )
            location_id = location.pk if location else None
            row = by_location[location_id]
            row["location"] = location
            row["dates"].add(attendance.attendance_date)
            row["attendance_ids"].append(attendance.pk)
        sequence = 10
        for location_id, details in sorted(
            by_location.items(), key=lambda item: (item[0] is None, item[0] or 0)
        ):
            location = details.get("location")
            if location is None:
                code = "NO_LOCATION"
                name = "No Location Specified"
                exception_type = PayslipLocationSummary.ExceptionType.NO_LOCATION
                exception_count = len(details["attendance_ids"])
            else:
                code = location.code or location.name
                assigned_location_id = payslip.employee.work_location_id
                invalid = bool(assigned_location_id and assigned_location_id != location_id)
                name = f"{location.name} (Disallowed)" if invalid else location.name
                exception_type = (
                    PayslipLocationSummary.ExceptionType.INVALID_LOCATION if invalid else ""
                )
                exception_count = len(details["attendance_ids"]) if invalid else 0
            summary = PayslipLocationSummary(
                payslip=payslip,
                employee_id=payslip.employee_id,
                company_id=payslip.company_id,
                work_location=location,
                sequence=sequence,
                location_code=code,
                location_name=name,
                number_of_days=Decimal(len(details["dates"])),
                amount=_location_amount(code, lines_by_payslip[payslip.pk]),
                exception_count=exception_count,
                exception_type=exception_type,
            )
            summaries.append(summary)
            source_ids_by_key[(payslip.pk, code)] = details["attendance_ids"]
            sequence += 10
    created = PayslipLocationSummary.objects.bulk_create(summaries)
    through = PayslipLocationSummary.source_attendances.through
    summary_field = next(
        field for field in through._meta.fields
        if getattr(field.remote_field, "model", None) is PayslipLocationSummary
    )
    attendance_field = next(
        field for field in through._meta.fields
        if getattr(field.remote_field, "model", None) is Attendance
    )
    through_rows = []
    for summary in created:
        for attendance_id in source_ids_by_key[(summary.payslip_id, summary.location_code)]:
            through_rows.append(through(**{
                summary_field.attname: summary.pk,
                attendance_field.attname: attendance_id,
            }))
    through.objects.bulk_create(through_rows, ignore_conflicts=True)
    return len(created)


@login_required
@require_POST
def recompute_payslip_locations(request, pk):
    if not (
        request.user.is_superuser
        or request.user.groups.filter(name__in=FULL_HR_GROUPS | {PAYROLL_ADMIN}).exists()
    ):
        raise PermissionDenied("Only HR or payroll managers can recompute payslip locations.")
    payslip = get_object_or_404(
        Payslip.objects.filter(company_id__in=access_scope(request.user)[0]),
        pk=pk,
    )
    if payslip.locked or payslip.status in {
        Payslip.Status.FINALIZED,
        Payslip.Status.DISBURSED,
        Payslip.Status.PAID,
    }:
        raise ValidationError("Finalized payslip location summaries cannot be recomputed.")
    count = rebuild_payslip_location_summaries([payslip.pk])
    messages.success(request, f"Recomputed {count} payslip location summary row(s).")
    return redirect("entity_edit", entity="payslips", pk=payslip.pk)
