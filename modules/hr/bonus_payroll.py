from collections import defaultdict
from decimal import Decimal, ROUND_HALF_UP

from dateutil.relativedelta import relativedelta
from django.core.exceptions import ValidationError
from django.db import transaction
from django.db.models import OuterRef, Subquery
from django.utils import timezone

from core.models import Employee

from .models import (
    ApprovalStatus,
    BonusPayslip,
    BonusPayslipLine,
    CompensationBenefit,
)
from .payroll_runs import payroll_run_dates


MONEY = Decimal("0.01")
ZERO = Decimal("0.00")
BONUS_BATCH_SIZE = 500


def _money(value):
    return Decimal(value or 0).quantize(MONEY, rounding=ROUND_HALF_UP)


def _eligible_population(header):
    cutoff = header.eligibility_cutoff or header.cycle_end
    latest_join_date = cutoff - relativedelta(months=header.minimum_service_months)
    return Employee.objects.filter(
        company_id=header.company_id,
        status=Employee.Status.ACTIVE,
        join_date__lte=latest_join_date,
    ).order_by("pk")


def _selected_population(header):
    if header.mode == BonusPayslip.Mode.ADVANCE:
        return _eligible_population(header)
    return Employee.objects.filter(
        pk__in=header.employees.values("pk"),
        company_id=header.company_id,
    ).order_by("pk")


def _compensation_history(employee_ids, header):
    history = defaultdict(list)
    reference_start = header.eligibility_cutoff - relativedelta(months=header.reference_months)
    rows = CompensationBenefit.objects.filter(
        employee_id__in=employee_ids,
        status=ApprovalStatus.APPROVED,
        effective_date__lte=header.eligibility_cutoff,
    ).filter(
        effective_date__gte=reference_start,
    ).select_related("contract").order_by("employee_id", "effective_date", "pk")
    for row in rows:
        history[row.employee_id].append(row)

    missing = set(employee_ids) - set(history)
    if missing:
        latest = CompensationBenefit.objects.filter(
            employee_id=OuterRef("pk"),
            status=ApprovalStatus.APPROVED,
            effective_date__lte=header.eligibility_cutoff,
        ).order_by("-effective_date", "-pk").values("pk")[:1]
        fallback_ids = Employee.objects.filter(pk__in=missing).annotate(
            compensation_pk=Subquery(latest)
        ).values_list("compensation_pk", flat=True)
        fallback = CompensationBenefit.objects.filter(
            pk__in=[pk for pk in fallback_ids if pk is not None],
        ).select_related("contract").order_by("employee_id", "-effective_date", "-pk")
        for row in fallback:
            if row.employee_id not in history:
                history[row.employee_id].append(row)
    return history


def _basis_for(header, rows):
    if not rows:
        return ZERO, None, 0, ""
    current = max(rows, key=lambda row: (row.effective_date, row.pk))
    if header.wage_basis == BonusPayslip.WageBasis.CURRENT:
        return _money(current.basic_salary), current.contract, 1, current.effective_date.strftime("%Y-%m")
    samples = list(rows)[-header.reference_months:]
    amount = sum((row.basic_salary for row in samples), ZERO) / Decimal(len(samples))
    months = ", ".join(row.effective_date.strftime("%Y-%m") for row in samples)
    return _money(amount), current.contract, len(samples), months


@transaction.atomic
def compute_bonus_payslip(record, actor, *, recompute=False):
    header = BonusPayslip.objects.select_for_update().get(pk=record.pk)
    if recompute:
        if header.state != BonusPayslip.State.COMPUTED:
            raise ValidationError("Only a computed Bonus Payslip can be recomputed.")
        header.revision += 1
    elif header.state != BonusPayslip.State.DRAFT:
        raise ValidationError("Only a Draft Bonus Payslip can be computed.")

    population = _selected_population(header)
    if not population.exists():
        raise ValidationError("Select at least one eligible employee for this bonus cycle.")
    if BonusPayslipLine.objects.filter(bonus_payslip=header, payroll_run__isnull=False).exists():
        raise ValidationError("A Bonus Payslip already included in payroll cannot be recomputed.")
    if header.mode == BonusPayslip.Mode.ADVANCE:
        header.employees.clear()
    BonusPayslipLine.objects.filter(bonus_payslip=header).update(active=False, updated_at=timezone.now())
    total = ZERO
    cursor = 0
    while True:
        batch = list(population.filter(pk__gt=cursor).values(
            "pk", "employee_id", "name", "email", "join_date", "department_record_id", "job_position_id"
        )[:BONUS_BATCH_SIZE])
        if not batch:
            break
        cursor = batch[-1]["pk"]
        employee_ids = [row["pk"] for row in batch]
        if header.mode == BonusPayslip.Mode.ADVANCE:
            header.employees.add(*employee_ids)
        existing = {
            line.employee_id: line
            for line in BonusPayslipLine.objects.select_for_update().filter(
                bonus_payslip=header, employee_id__in=employee_ids
            )
        }
        new_lines = [
            BonusPayslipLine(
                bonus_payslip=header,
                employee_id=employee["pk"],
                employee_name_snapshot=employee["name"],
                employee_id_snapshot=employee["employee_id"],
                department_id=employee["department_record_id"],
                job_position_id=employee["job_position_id"],
                joining_date_snapshot=employee["join_date"],
                wage_basis=header.wage_basis,
                multiplier=header.multiplier,
                currency=header.currency,
                recipient_email=employee["email"],
                revision=header.revision,
            )
            for employee in batch if employee["pk"] not in existing
        ]
        if new_lines:
            BonusPayslipLine.objects.bulk_create(new_lines)
            existing.update({line.employee_id: line for line in new_lines})
        histories = _compensation_history(employee_ids, header)
        updated = []
        for employee_id in employee_ids:
            line = existing[employee_id]
            if header.mode == BonusPayslip.Mode.BASIC:
                basis = _money(line.basis_amount)
                contract = line.basis_contract
                months_counted = line.basis_months_counted
                sample_months = line.basis_sample_months
                amount = basis
            else:
                basis, contract, months_counted, sample_months = _basis_for(
                    header, histories.get(employee_id, [])
                )
                amount = _money(basis * header.multiplier)
            line.wage_basis = header.wage_basis
            line.basis_amount = basis
            line.basis_contract = contract
            line.basis_months_counted = months_counted
            line.basis_sample_months = sample_months
            line.multiplier = header.multiplier
            line.bonus_amount = amount
            line.currency = header.currency
            line.revision = header.revision
            line.active = True
            if amount > 0:
                line.eligibility_result = BonusPayslipLine.Eligibility.ELIGIBLE
                line.eligibility_reason = "Eligible for the configured bonus cycle."
                total += amount
            else:
                line.eligibility_result = BonusPayslipLine.Eligibility.ZERO_AMOUNT
                line.eligibility_reason = "No eligible salary basis or final bonus amount."
            line.updated_at = timezone.now()
            updated.append(line)
        BonusPayslipLine.objects.bulk_update(updated, [
            "wage_basis", "basis_amount", "basis_contract", "basis_months_counted",
            "basis_sample_months", "multiplier", "bonus_amount", "currency", "revision",
            "active", "eligibility_result", "eligibility_reason", "updated_at",
        ])
    header.state = BonusPayslip.State.COMPUTED
    header.computed_on = timezone.now()
    header.computed_by = actor
    header.computed_total = total
    header.save(update_fields=[
        "state", "revision", "computed_on", "computed_by", "computed_total", "updated_at",
    ])
    return header


def transition_bonus_payslip(record, action, actor, request=None):
    if action == "compute":
        return compute_bonus_payslip(record, actor)
    if action == "recompute":
        return compute_bonus_payslip(record, actor, recompute=True)
    raise ValidationError("Unsupported Bonus Payslip action.")


def bonus_lines_for_payroll(run, employee_ids):
    date_start, date_end = payroll_run_dates(run)
    rows = BonusPayslipLine.objects.filter(
        employee_id__in=employee_ids,
        bonus_payslip__company_id=run.company_id,
        bonus_payslip__currency=run.currency,
        bonus_payslip__state=BonusPayslip.State.COMPUTED,
        bonus_payslip__payment_date__range=(date_start, date_end),
        eligibility_result=BonusPayslipLine.Eligibility.ELIGIBLE,
        active=True,
        bonus_amount__gt=0,
        currency=run.currency,
        payroll_run__isnull=True,
    ).select_related("bonus_payslip").order_by("employee_id", "bonus_payslip__payment_date", "pk")
    return rows
