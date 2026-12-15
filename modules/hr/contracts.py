"""Guard the local employment-contract and compensation lifecycle."""

from datetime import timedelta
from decimal import Decimal
import re

from django.core.exceptions import ValidationError
from django.db import transaction
from django.db.models import Q, Sum
from django.utils import timezone

from core.models import Employee

from .models import (
    ApprovalStatus,
    CompensationBenefit,
    CompensationBenefitLine,
    ContractAllowance,
    ContractAllowanceHistory,
    ContractLetter,
    ContractOvertimeComponent,
    EmploymentContract,
    EmploymentContractSequence,
    SalaryComponent,
)


CONTRACT_TRANSITIONS = {
    "submit": ({EmploymentContract.Status.DRAFT}, EmploymentContract.Status.SUBMITTED),
    "activate": ({EmploymentContract.Status.SUBMITTED}, EmploymentContract.Status.ACTIVE),
    "reject": ({EmploymentContract.Status.SUBMITTED}, EmploymentContract.Status.REJECTED),
    "cancel": ({EmploymentContract.Status.DRAFT, EmploymentContract.Status.SUBMITTED}, EmploymentContract.Status.CANCELLED),
    "reset": ({EmploymentContract.Status.REJECTED, EmploymentContract.Status.CANCELLED}, EmploymentContract.Status.DRAFT),
    "expire": (EmploymentContract.Status.ACTIVE, EmploymentContract.Status.EXPIRED),
    "terminate": (EmploymentContract.Status.ACTIVE, EmploymentContract.Status.TERMINATED),
}

CONTRACT_STATE_BATCH_SIZE = 500


@transaction.atomic
def allocate_contract_number(company_id, contract_date=None):
    """Allocate one company/year contract number under a row lock."""
    if not company_id:
        raise ValidationError("A company is required before allocating a contract number.")
    contract_date = contract_date or timezone.localdate()
    sequence, _created = EmploymentContractSequence.objects.select_for_update().get_or_create(
        company_id=company_id,
        year=contract_date.year,
        defaults={"next_number": 1},
    )
    value = sequence.next_number
    sequence.next_number = value + 1
    sequence.save(update_fields=["next_number", "updated_at"])
    company_code = sequence.company.code.upper()
    return f"CON/{company_code}/{contract_date.year}/{value:05d}"


def _overtime_source_values(contract):
    basic_salary = _basic_salary(contract)
    sources = [
        {
            "sequence": 10,
            "source_type": ContractOvertimeComponent.SourceType.CONTRACT_FIELD,
            "component_key": "field:wage",
            "code": "WAGE",
            "name": "Wage",
            "rate_basis": ContractOvertimeComponent.RateBasis.MONTHLY,
            "source_amount": basic_salary,
            "status": (
                ContractOvertimeComponent.Status.INCLUDED
                if basic_salary else ContractOvertimeComponent.Status.NOT_INCLUDED
            ),
        },
        {
            "sequence": 20,
            "source_type": ContractOvertimeComponent.SourceType.CONTRACT_FIELD,
            "component_key": "field:wage_daily",
            "code": "WAGE_DAILY",
            "name": "Daily Wage",
            "rate_basis": ContractOvertimeComponent.RateBasis.DAILY,
            "source_amount": contract.daily_wage or Decimal("0.00"),
            "status": (
                ContractOvertimeComponent.Status.INCLUDED
                if not basic_salary and contract.daily_wage and not contract.hourly_wage
                else ContractOvertimeComponent.Status.NOT_INCLUDED
            ),
        },
        {
            "sequence": 30,
            "source_type": ContractOvertimeComponent.SourceType.CONTRACT_FIELD,
            "component_key": "field:wage_hourly",
            "code": "WAGE_HOURLY",
            "name": "Hourly Wage",
            "rate_basis": ContractOvertimeComponent.RateBasis.HOURLY,
            "source_amount": contract.hourly_wage or Decimal("0.00"),
            "status": (
                ContractOvertimeComponent.Status.INCLUDED
                if not basic_salary and contract.hourly_wage
                else ContractOvertimeComponent.Status.NOT_INCLUDED
            ),
        },
    ]
    current_allowances = {}
    allowance_rows = (
        ContractAllowance.objects.filter(contract=contract, active=True)
        .select_related("component")
        .order_by("component_id", "-effective_date", "-pk")
        .iterator(chunk_size=500)
    )
    for allowance in allowance_rows:
        current_allowances.setdefault(allowance.component_id, allowance)
    for index, allowance in enumerate(current_allowances.values(), start=1):
        sources.append(
            {
                "sequence": 100 + index,
                "source_type": ContractOvertimeComponent.SourceType.ALLOWANCE,
                "component_key": f"allowance:{allowance.component_id}",
                "code": allowance.component.code,
                "name": allowance.component.name,
                "rate_basis": ContractOvertimeComponent.RateBasis.MONTHLY,
                "source_amount": allowance.amount,
                "status": ContractOvertimeComponent.Status.NOT_INCLUDED,
            }
        )
    return sources


@transaction.atomic
def sync_contract_overtime_components(contract):
    """Synchronize HMX-derived overtime sources while preserving user inclusion choices."""
    sources = _overtime_source_values(contract)
    source_by_key = {source["component_key"]: source for source in sources}
    existing = list(
        ContractOvertimeComponent.objects.select_for_update()
        .filter(contract=contract)
        .exclude(source_type=ContractOvertimeComponent.SourceType.MANUAL)
        .order_by("pk")
        .iterator(chunk_size=500)
    )
    existing_by_key = {line.component_key: line for line in existing}
    to_update = []
    to_create = []
    update_fields = ["sequence", "source_type", "code", "name", "rate_basis", "source_amount", "updated_at"]
    now = timezone.now()
    for key, source in source_by_key.items():
        line = existing_by_key.get(key)
        if line is None:
            to_create.append(ContractOvertimeComponent(contract=contract, **source))
            continue
        for field_name in update_fields[:-1]:
            setattr(line, field_name, source[field_name])
        line.updated_at = now
        to_update.append(line)
    obsolete_ids = [line.pk for line in existing if line.component_key not in source_by_key]
    if obsolete_ids:
        ContractOvertimeComponent.objects.filter(pk__in=obsolete_ids).delete()
    if to_update:
        ContractOvertimeComponent.objects.bulk_update(to_update, update_fields, batch_size=500)
    if to_create:
        ContractOvertimeComponent.objects.bulk_create(to_create, batch_size=500)
    return len(to_update), len(to_create), len(obsolete_ids)


def _allowance_total(contract, effective_date):
    """Aggregate effective earning allowances in one bounded SQL query."""
    return (
        ContractAllowance.objects.filter(
            contract=contract,
            component__component_type=SalaryComponent.ComponentType.EARNING,
            active=True,
            effective_date__lte=effective_date,
        )
        .filter(Q(end_date__isnull=True) | Q(end_date__gte=effective_date))
        .aggregate(total=Sum("amount"))["total"]
        or Decimal("0.00")
    )


def _basic_salary(contract):
    """Resolve the contract salary without another query for selected packages."""
    package_salary = contract.salary_package.base_salary if contract.salary_package_id else Decimal("0.00")
    return contract.base_salary or package_salary


@transaction.atomic
def refresh_contract_compensation(contract, actor, effective_date=None):
    """Create a traceable compensation snapshot from the effective contract terms."""
    effective_date = effective_date or contract.start_date
    existing_snapshot = (
        CompensationBenefit.objects.select_for_update()
        .filter(contract=contract, effective_date=effective_date)
        .only("pk", "payroll_locked_at")
        .first()
    )
    if existing_snapshot and existing_snapshot.payroll_locked_at:
        raise ValidationError(
            "This compensation snapshot is locked by approved payroll; create a new effective-date version."
        )
    allowances = list(
        ContractAllowance.objects.filter(
            contract=contract,
            component__component_type=SalaryComponent.ComponentType.EARNING,
            active=True,
            effective_date__lte=effective_date,
        )
        .filter(Q(end_date__isnull=True) | Q(end_date__gte=effective_date))
        .select_related("component")
        .order_by("component__name", "pk")
        .iterator(chunk_size=500)
    )
    basic_salary = _basic_salary(contract)
    allowance_total = sum((line.amount for line in allowances), Decimal("0.00"))
    snapshot, _created = CompensationBenefit.objects.update_or_create(
        contract=contract,
        effective_date=effective_date,
        defaults={
            "employee_id": contract.employee_id,
            "basic_salary": basic_salary,
            "allowance_amount": allowance_total,
            "deduction_amount": Decimal("0.00"),
            "status": ApprovalStatus.APPROVED,
            "approver": actor,
            "notes": f"Generated from active contract {contract.number}.",
        },
    )
    # A snapshot has its own frozen rows, so later allowance revisions do not
    # rewrite the component trail for a previous effective date.
    snapshot.component_lines.all().delete()
    component_lines = [
        CompensationBenefitLine(
            benefit=snapshot,
            category=CompensationBenefitLine.Category.BASIC,
            label="Basic salary",
            amount=basic_salary,
            sequence=10,
        )
    ]
    component_lines.extend(
        CompensationBenefitLine(
            benefit=snapshot,
            component=line.component,
            category=CompensationBenefitLine.Category.ALLOWANCE,
            label=line.component.name,
            amount=line.amount,
            sequence=20 + index,
        )
        for index, line in enumerate(allowances, start=1)
    )
    CompensationBenefitLine.objects.bulk_create(component_lines, batch_size=500)
    return snapshot


def _render_contract_letter(contract):
    template = contract.letter_template
    if template is None:
        return ""
    values = {
        "company_name": contract.employee.company.name,
        "contract_number": contract.number,
        "employee_id": contract.employee.employee_id,
        "employee_name": contract.employee.name,
        "start_date": contract.start_date.isoformat(),
        "end_date": contract.end_date.isoformat() if contract.end_date else "Open ended",
        "base_salary": f"{_basic_salary(contract):,.2f}",
    }

    def replace(match):
        return values[match.group(1)]

    return re.sub(r"{{\s*([a-z_][a-z0-9_]*)\s*}}", replace, template.content)


def generate_contract_letter(contract, actor):
    """Persist an immutable rendered letter snapshot for an active contract."""
    if not contract.letter_template_id:
        return None
    letter, _created = ContractLetter.objects.get_or_create(
        contract=contract,
        letter_number=f"{contract.number}-LETTER",
        defaults={
            "template": contract.letter_template,
            "letter_type": contract.letter_template.letter_type,
            "issued_date": timezone.localdate(),
            "content": _render_contract_letter(contract),
            "generated_by": actor,
            "notes": "Generated when the employment contract was activated.",
        },
    )
    return letter


@transaction.atomic
def add_contract_allowance_version(*, contract, component, amount, effective_date, end_date, actor, reason):
    """Append an audited allowance version without rewriting active history."""
    contract = EmploymentContract.objects.select_for_update(of=("self",)).select_related(
        "employee", "salary_package"
    ).get(pk=contract.pk)
    if contract.status != EmploymentContract.Status.ACTIVE:
        raise ValidationError("Allowance versioning is available only for active contracts.")
    if effective_date < timezone.localdate():
        raise ValidationError("An active-contract allowance change cannot be backdated.")

    versions = ContractAllowance.objects.select_for_update().filter(
        contract=contract,
        component=component,
    )
    if versions.filter(effective_date__gte=effective_date).exists():
        raise ValidationError("A current or future allowance version already exists for this component.")
    previous = (
        versions.filter(active=True, effective_date__lt=effective_date)
        .filter(Q(end_date__isnull=True) | Q(end_date__gte=effective_date))
        .order_by("-effective_date", "-pk")
        .first()
    )
    previous_amount = previous.amount if previous else Decimal("0.00")
    if previous:
        previous.end_date = effective_date - timedelta(days=1)
        previous.full_clean()
        previous.save(update_fields=["end_date", "updated_at"])

    allowance = ContractAllowance(
        contract=contract,
        component=component,
        amount=amount,
        effective_date=effective_date,
        end_date=end_date,
        active=True,
    )
    allowance.full_clean()
    allowance.save()
    ContractAllowanceHistory.objects.create(
        contract=contract,
        allowance=allowance,
        previous_amount=previous_amount,
        new_amount=amount,
        effective_date=effective_date,
        changed_by=actor,
        reason=reason,
    )
    refresh_contract_compensation(contract, actor, effective_date=effective_date)
    sync_contract_overtime_components(contract)
    return allowance


@transaction.atomic
def transition_employment_contract(contract, action, actor=None):
    """Change one locked contract after checking dates and employee overlap."""
    transition = CONTRACT_TRANSITIONS.get(action)
    if transition is None or contract.status not in transition[0]:
        raise ValidationError("That contract action is not available for the current status.")

    if action in {"submit", "activate"}:
        employee = Employee.objects.select_for_update().get(pk=contract.employee_id)
        contract.full_clean()
        if employee.status != Employee.Status.ACTIVE:
            raise ValidationError("An inactive employee cannot have a new active contract.")
        if contract.end_date and contract.end_date < timezone.localdate():
            raise ValidationError("A contract that has already ended cannot be activated.")
        overlaps = EmploymentContract.objects.filter(
            employee_id=contract.employee_id,
            status=EmploymentContract.Status.ACTIVE,
        ).exclude(pk=contract.pk).filter(Q(end_date__isnull=True) | Q(end_date__gte=contract.start_date))
        if contract.end_date:
            overlaps = overlaps.filter(start_date__lte=contract.end_date)
        if overlaps.exists():
            raise ValidationError("This employee already has an active contract for the same date range.")
        if (
            action == "activate"
            and contract.previous_contract_id
            and contract.previous_contract.status == EmploymentContract.Status.ACTIVE
        ):
            raise ValidationError(
                "Cannot set this contract to Running because the previous contract is still Running. "
                "Please expire the previous contract first."
            )
    elif action == "expire":
        contract.end_date = timezone.localdate()

    contract.status = transition[1]
    update_fields = ["status", "updated_at"]
    if action == "expire":
        update_fields.append("end_date")
    contract.save(update_fields=update_fields)
    if action in {"submit", "activate"}:
        sync_contract_overtime_components(contract)
    if action == "activate":
        compensation = refresh_contract_compensation(contract, actor)
        letter = generate_contract_letter(contract, actor) if actor is not None else None
        contract._workflow_audit_details = {
            "compensation_benefit_id": compensation.pk,
            "contract_letter_id": letter.pk if letter else None,
        }
    return contract


@transaction.atomic
def update_due_contract_states(today=None, batch_size=CONTRACT_STATE_BATCH_SIZE):
    """Advance due contracts in a bounded, retry-safe cron batch."""
    today = today or timezone.localdate()
    batch_size = max(1, min(int(batch_size), CONTRACT_STATE_BATCH_SIZE))
    submitted_ids = list(
        EmploymentContract.objects.filter(
            status=EmploymentContract.Status.SUBMITTED,
            start_date__lte=today,
        )
        .order_by("start_date", "pk")
        .values_list("pk", flat=True)[:batch_size]
    )
    running_ids = list(
        EmploymentContract.objects.filter(
            status=EmploymentContract.Status.ACTIVE,
            end_date__isnull=False,
            end_date__lte=today,
        )
        .order_by("end_date", "pk")
        .values_list("pk", flat=True)[:batch_size]
    )
    activated = EmploymentContract.objects.filter(
        pk__in=submitted_ids,
        status=EmploymentContract.Status.SUBMITTED,
    ).update(status=EmploymentContract.Status.ACTIVE, updated_at=timezone.now())
    expired = EmploymentContract.objects.filter(
        pk__in=running_ids,
        status=EmploymentContract.Status.ACTIVE,
    ).update(status=EmploymentContract.Status.EXPIRED, updated_at=timezone.now())
    return {"activated": activated, "expired": expired}
