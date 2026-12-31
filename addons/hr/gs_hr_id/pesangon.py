from calendar import monthrange
from datetime import date
from decimal import Decimal, ROUND_HALF_UP

from django.core.exceptions import ValidationError
from django.db import connection, transaction
from django.db.models import Q, Sum
from django.utils import timezone

from modules.hr.models import (
    ContractAllowance,
    EmploymentContract,
    PayrollPeriod,
    Payslip,
    PayslipLine,
    SalaryComponent,
    SalaryPackageLine,
    SalaryPayslipType,
)

from .models import (
    PesangonCalculationVersion,
    PesangonDocumentSequence,
    PesangonOverrideLog,
    PesangonPayslip,
    PesangonPayslipLine,
    PesangonSettingLine,
    PesangonTaxBracket,
    PesangonTaxBracketLine,
    PesangonTerminationFactor,
    PesangonUpmkSetting,
    UpmkSettingLine,
)


MONEY = Decimal("0.01")
MAX_PACKAGE_COMPONENTS = 500
MAX_CONTRACT_ALLOWANCE_ROWS = 1_000
MAX_MASS_EMPLOYEES = 500
MAX_BATCH_PACKAGE_ROWS = MAX_MASS_EMPLOYEES * MAX_PACKAGE_COMPONENTS
MAX_BATCH_ALLOWANCE_ROWS = 100_000
MAX_BATCH_PERIODS = 1_000
PESANGON_COMPONENT_DEFINITIONS = {
    "PESANGON": {
        "name": "Pesangon",
        "category": SalaryComponent.Category.OTHER,
        "payslip_category": SalaryComponent.PayslipCategory.INCOME,
        "taxable": True,
        "sequence": 810,
    },
    "UPMK": {
        "name": "UPMK",
        "category": SalaryComponent.Category.OTHER,
        "payslip_category": SalaryComponent.PayslipCategory.INCOME,
        "taxable": True,
        "sequence": 820,
    },
    "UPH": {
        "name": "Uang Penggantian Hak",
        "category": SalaryComponent.Category.OTHER,
        "payslip_category": SalaryComponent.PayslipCategory.INCOME,
        "taxable": True,
        "sequence": 830,
    },
    "PPH21_FINAL": {
        "name": "PPh 21 Final Pesangon",
        "category": SalaryComponent.Category.TAX,
        "payslip_category": SalaryComponent.PayslipCategory.DEDUCTION,
        "taxable": False,
        "sequence": 840,
    },
    "THP": {
        "name": "Take Home Pay Pesangon",
        "category": SalaryComponent.Category.OTHERS,
        "payslip_category": SalaryComponent.PayslipCategory.TAKE_HOME_PAY,
        "taxable": False,
        "sequence": 850,
    },
}
DEFAULT_PESANGON_LINES = tuple((year, year + 1) for year in range(9))
DEFAULT_UPMK_LINES = (
    (0, 1), (3, 2), (6, 3), (9, 4), (12, 5),
    (15, 6), (18, 7), (21, 8), (24, 10),
)


def money(value):
    return Decimal(str(value or 0)).quantize(MONEY, rounding=ROUND_HALF_UP)


def full_service_years(join_date, termination_date):
    if not join_date or not termination_date:
        raise ValidationError("Join Date and Termination Date are required.")
    if termination_date < join_date:
        raise ValidationError("Termination Date cannot be before Join Date.")
    years = termination_date.year - join_date.year
    if (termination_date.month, termination_date.day) < (join_date.month, join_date.day):
        years -= 1
    return max(years, 0)


def service_duration(join_date, termination_date):
    years = full_service_years(join_date, termination_date)
    anchor_year = join_date.year + years
    anchor_day = min(join_date.day, monthrange(anchor_year, join_date.month)[1])
    anchor = date(anchor_year, join_date.month, anchor_day)
    months = (termination_date.year - anchor.year) * 12 + termination_date.month - anchor.month
    if termination_date.day < anchor.day:
        months -= 1
    return years, max(months, 0)


def resolve_multiplier(lines, service_years):
    eligible = [row for row in lines if Decimal(row["years_of_service"]) <= service_years]
    if not eligible:
        raise ValidationError("No multiplier line is eligible for the employee service duration.")
    selected = max(eligible, key=lambda row: Decimal(row["years_of_service"]))
    return money(selected["value"]), selected


def progressive_final_tax(gross, brackets):
    gross = max(money(gross), Decimal("0"))
    total = Decimal("0")
    layers = []
    ordered_brackets = sorted(brackets, key=lambda row: Decimal(row["income_start"]))
    if not ordered_brackets:
        raise ValidationError("At least one Pesangon tax bracket is required.")
    previous_end = None
    for index, bracket in enumerate(ordered_brackets):
        start = money(bracket["income_start"])
        upper = None if bracket.get("is_unlimited") else money(bracket.get("income_end"))
        if index == 0 and start != 0:
            raise ValidationError("Pesangon tax brackets must start at 0.")
        if index and (previous_end is None or start != previous_end + Decimal("1")):
            raise ValidationError("Pesangon tax brackets must be contiguous without gaps.")
        lower = Decimal("0") if start <= 0 else start - Decimal("1")
        portion = max(
            Decimal("0"),
            gross - lower if upper is None else min(gross, upper) - lower,
        )
        tax = portion * Decimal(bracket["tax_rate"]) / Decimal("100")
        if portion:
            layers.append({
                "income_start": start,
                "income_end": upper,
                "portion": portion,
                "rate": Decimal(bracket["tax_rate"]),
                "tax": tax,
            })
        total += tax
        previous_end = upper
        if upper is None or gross <= upper:
            break
    if previous_end is not None and gross > previous_end:
        raise ValidationError("Pesangon tax brackets do not cover the taxable gross amount.")
    return total.quantize(Decimal("1"), rounding=ROUND_HALF_UP), layers


def compute_pesangon(inputs):
    service_years, service_months = service_duration(inputs["join_date"], inputs["termination_date"])
    if inputs.get("override_service_years") is not None:
        service_years = int(inputs["override_service_years"])
        if service_years < 0:
            raise ValidationError("Override Service Years cannot be negative.")
    settings_pesangon_multiplier, pesangon_line = resolve_multiplier(
        inputs["pesangon_lines"], service_years
    )
    settings_upmk_multiplier, upmk_line = resolve_multiplier(inputs["upmk_lines"], service_years)
    pesangon_multiplier = money(
        settings_pesangon_multiplier * money(inputs.get("document_multiplier", 1))
    )
    upmk_multiplier = money(
        settings_upmk_multiplier * money(inputs.get("document_upmk_multiplier", 1))
    )
    component_amounts = inputs.get("component_amounts", {})
    pesangon_component_total = sum(
        (money(component_amounts.get(code, 0)) for code in pesangon_line["component_codes"]),
        Decimal("0"),
    )
    upmk_component_total = sum(
        (money(component_amounts.get(code, 0)) for code in upmk_line["component_codes"]),
        Decimal("0"),
    )
    override_wage_base = inputs.get("override_wage_base")
    fallback_wage_base = money(inputs["wage_base"])
    pesangon_base = money(override_wage_base or pesangon_component_total or fallback_wage_base)
    upmk_base = money(override_wage_base or upmk_component_total or fallback_wage_base)
    factor = money(inputs.get("termination_factor", 1))
    pesangon = money(pesangon_base * pesangon_multiplier * factor)
    upmk = money(upmk_base * upmk_multiplier)
    uph = money(inputs.get("uph_amount", 0))
    taxable_gross = pesangon + upmk + uph
    tax, tax_layers = progressive_final_tax(taxable_gross, inputs["tax_brackets"])
    net = taxable_gross - tax
    return {
        "service_years": service_years,
        "service_months": service_months,
        "pesangon_multiplier": pesangon_multiplier,
        "upmk_multiplier": upmk_multiplier,
        "pesangon_wage_base": pesangon_base,
        "upmk_wage_base": upmk_base,
        "termination_factor": factor,
        "pesangon_gross": pesangon,
        "upmk_gross": upmk,
        "uph_gross": uph,
        "gross_separation": taxable_gross,
        "pph21_final": tax,
        "net_payable": net,
        "tax_layers": tax_layers,
        "pesangon_line": pesangon_line,
        "upmk_line": upmk_line,
    }


def _json_value(value):
    if isinstance(value, Decimal):
        return str(value)
    if isinstance(value, (date,)):
        return value.isoformat()
    if isinstance(value, dict):
        return {str(key): _json_value(item) for key, item in value.items()}
    if isinstance(value, (list, tuple)):
        return [_json_value(item) for item in value]
    return value


def _ensure_components(company):
    codes = set(PESANGON_COMPONENT_DEFINITIONS)
    components = {
        component.code: component
        for component in SalaryComponent.objects.filter(company=company, code__in=codes)
    }
    missing = codes - set(components)
    if missing:
        SalaryComponent.objects.bulk_create([
            SalaryComponent(
                company=company,
                code=code,
                name=PESANGON_COMPONENT_DEFINITIONS[code]["name"],
                localization_country="Indonesia",
                localization_code="ID",
                category=PESANGON_COMPONENT_DEFINITIONS[code]["category"],
                payslip_category=PESANGON_COMPONENT_DEFINITIONS[code]["payslip_category"],
                component_type=(
                    SalaryComponent.ComponentType.DEDUCTION
                    if code == "PPH21_FINAL"
                    else SalaryComponent.ComponentType.EARNING
                ),
                taxable=PESANGON_COMPONENT_DEFINITIONS[code]["taxable"],
                sequence=PESANGON_COMPONENT_DEFINITIONS[code]["sequence"],
                is_system_managed=True,
                active=True,
            )
            for code in sorted(missing)
        ])
        components = {
            component.code: component
            for component in SalaryComponent.objects.filter(company=company, code__in=codes)
        }
    invalid = sorted(
        code for code, component in components.items()
        if not component.active or component.company_id != company.pk
    )
    if invalid:
        raise ValidationError("Pesangon salary components are inactive: " + ", ".join(invalid))
    return components


@transaction.atomic
def ensure_pesangon_setting(company):
    company = type(company).objects.select_for_update().get(pk=company.pk)
    setting = PesangonUpmkSetting.objects.filter(company=company, active=True).order_by("pk").first()
    components = _ensure_components(company)
    if setting is not None:
        return setting, components
    setting = PesangonUpmkSetting.objects.create(company=company)
    pesangon_lines = PesangonSettingLine.objects.bulk_create([
        PesangonSettingLine(
            setting=setting,
            years_of_service=year,
            value=value,
            sequence=sequence,
        )
        for sequence, (year, value) in enumerate(DEFAULT_PESANGON_LINES, start=1)
    ])
    upmk_lines = UpmkSettingLine.objects.bulk_create([
        UpmkSettingLine(
            setting=setting,
            years_of_service=year,
            value=value,
            sequence=sequence,
        )
        for sequence, (year, value) in enumerate(DEFAULT_UPMK_LINES, start=1)
    ])
    basic = SalaryComponent.objects.filter(company=company, code="BASIC", active=True).first()
    if basic is not None:
        pesangon_through = PesangonSettingLine.salary_components.through
        upmk_through = UpmkSettingLine.salary_components.through
        pesangon_through.objects.bulk_create([
            pesangon_through(pesangonsettingline_id=line.pk, salarycomponent_id=basic.pk)
            for line in pesangon_lines
        ])
        upmk_through.objects.bulk_create([
            upmk_through(upmksettingline_id=line.pk, salarycomponent_id=basic.pk)
            for line in upmk_lines
        ])
    return setting, components


def _resolve_period(document):
    if document.period_id and (
        document.period.company_id == document.company_id
        and document.period.date_start <= document.termination_date <= document.period.date_end
    ):
        return document.period
    period = PayrollPeriod.objects.filter(
        company_id=document.company_id,
        date_start__lte=document.termination_date,
        date_end__gte=document.termination_date,
    ).order_by("-date_start", "-pk").first()
    if period is None:
        raise ValidationError("No Payslip Period covers the Termination Date.")
    return period


def _multiplier_rows(setting, relation_name):
    rows = list(getattr(setting, relation_name).prefetch_related("salary_components").all())
    if not rows:
        label = "Pesangon" if relation_name == "pesangon_lines" else "UPMK"
        raise ValidationError(f"At least one {label} line is required.")
    return [
        {
            "years_of_service": row.years_of_service,
            "value": row.value,
            "component_codes": [component.code for component in row.salary_components.all()],
        }
        for row in rows
    ]


def _calculation_inputs(document):
    contract = document.contract
    if contract.employee_id != document.employee_id or contract.company_id != document.company_id:
        raise ValidationError("The selected contract does not belong to this employee and company.")
    if contract.status not in {
        contract.Status.EXPIRED,
        contract.Status.TERMINATED,
    } and contract.end_date is None:
        raise ValidationError("A terminated contract or contract end date is required.")
    join_date = document.employee.join_date or contract.first_contract_date or contract.start_date
    setting, components = ensure_pesangon_setting(document.company)
    package = contract.pesangon_package
    if package is None or not package.active:
        raise ValidationError("An active Pesangon Salary Package is required on the selected contract.")
    package_rows = list(
        SalaryPackageLine.objects.filter(
            salary_package=package,
            component__active=True,
        ).select_related("component").order_by("sequence", "pk")[:MAX_PACKAGE_COMPONENTS + 1]
    )
    if not package_rows or len(package_rows) > MAX_PACKAGE_COMPONENTS:
        raise ValidationError("Pesangon Salary Package must contain between 1 and 500 active components.")
    allowance_totals = list(
        ContractAllowance.objects.filter(
            contract=contract,
            active=True,
            effective_date__lte=document.termination_date,
        ).filter(Q(end_date__isnull=True) | Q(end_date__gte=document.termination_date))
        .order_by().values("component_id").annotate(total=Sum("amount"))[
            :MAX_CONTRACT_ALLOWANCE_ROWS + 1
        ]
    )
    if len(allowance_totals) > MAX_CONTRACT_ALLOWANCE_ROWS:
        raise ValidationError("A contract cannot contribute more than 1,000 active allowance components.")
    allowance_amounts = {
        row["component_id"]: row["total"] or Decimal("0")
        for row in allowance_totals
    }
    component_amounts = {}
    wage_base = Decimal("0")
    for package_row in package_rows:
        component = package_row.component
        if component.category == SalaryComponent.Category.BASIC:
            amount = contract.base_salary
        elif component.category == SalaryComponent.Category.ALLOWANCE:
            amount = allowance_amounts.get(component.pk, component.default_amount)
        else:
            amount = component.default_amount
        component_amounts[component.code] = money(amount)
        if component.category in {SalaryComponent.Category.BASIC, SalaryComponent.Category.ALLOWANCE}:
            wage_base += money(amount)
    if wage_base <= 0 and document.override_wage_base is None:
        raise ValidationError("Monthly Wage Base is empty or zero.")
    brackets = list(
        PesangonTaxBracket.objects.filter(active=True).order_by("income_start", "pk")[:11]
    )
    if not brackets or len(brackets) > 10:
        raise ValidationError("Configure between 1 and 10 active Pesangon tax brackets.")
    period = _resolve_period(document)
    return {
        "join_date": join_date,
        "termination_date": document.termination_date,
        "wage_base": money(wage_base),
        "termination_factor": document.termination_factor,
        "override_service_years": document.override_service_years,
        "override_wage_base": document.override_wage_base,
        "document_multiplier": document.document_multiplier,
        "document_upmk_multiplier": document.document_upmk_multiplier,
        "uph_amount": document.uph_manual_component,
        "component_amounts": component_amounts,
        "pesangon_lines": _multiplier_rows(setting, "pesangon_lines"),
        "upmk_lines": _multiplier_rows(setting, "upmk_lines"),
        "tax_brackets": [
            {
                "income_start": row.income_start,
                "income_end": row.income_end,
                "tax_rate": row.tax_rate,
                "is_unlimited": row.is_unlimited,
            }
            for row in brackets
        ],
        "period": period,
        "components": components,
        "setting_id": setting.pk,
        "package_id": package.pk,
    }


@transaction.atomic
def calculate_pesangon(record, actor):
    document = PesangonPayslip.objects.select_for_update(of=("self",)).select_related(
        "company", "employee", "contract", "contract__pesangon_package", "period"
    ).get(pk=record.pk)
    if document.state in {
        PesangonPayslip.State.FINALIZED,
        PesangonPayslip.State.DISBURSED,
        PesangonPayslip.State.CANCELLED,
    }:
        raise ValidationError("This Pesangon Payslip cannot be calculated in its current state.")
    document.full_clean()
    inputs = _calculation_inputs(document)
    result = compute_pesangon(inputs)
    revision = document.calculation_revision + 1
    components = inputs.pop("components")
    period = inputs.pop("period")
    setting_id = inputs.pop("setting_id")
    package_id = inputs.pop("package_id")
    line_specs = (
        ("PESANGON", result["pesangon_wage_base"], result["pesangon_multiplier"], result["pesangon_gross"], PayslipLine.LineGroup.EARNING),
        ("UPMK", result["upmk_wage_base"], result["upmk_multiplier"], result["upmk_gross"], PayslipLine.LineGroup.EARNING),
        ("UPH", result["uph_gross"], Decimal("1"), result["uph_gross"], PayslipLine.LineGroup.EARNING),
        ("PPH21_FINAL", result["gross_separation"], Decimal("1"), result["pph21_final"], PayslipLine.LineGroup.TAX),
        ("THP", result["net_payable"], Decimal("1"), result["net_payable"], PayslipLine.LineGroup.TAKE_HOME_PAY),
    )
    PesangonPayslipLine.objects.bulk_create([
        PesangonPayslipLine(
            payslip=document,
            revision=revision,
            salary_component=components[code],
            sequence=PESANGON_COMPONENT_DEFINITIONS[code]["sequence"],
            component_code=code,
            component_name=PESANGON_COMPONENT_DEFINITIONS[code]["name"],
            line_group=line_group,
            base=money(base),
            multiplier=money(multiplier),
            gross_amount=money(gross),
            taxable=PESANGON_COMPONENT_DEFINITIONS[code]["taxable"],
            tax_amount=result["pph21_final"] if code == "PPH21_FINAL" else Decimal("0"),
            net_amount=(
                -result["pph21_final"] if code == "PPH21_FINAL" else money(gross)
            ),
            calculation_trace={
                "setting_id": setting_id,
                "package_id": package_id,
                "calculation_revision": revision,
            },
        )
        for code, base, multiplier, gross, line_group in line_specs
    ])
    PesangonTaxBracketLine.objects.bulk_create([
        PesangonTaxBracketLine(
            payslip=document,
            revision=revision,
            sequence=index * 10,
            name=f"Bracket {index}",
            income_start=layer["income_start"],
            income_end=layer["income_end"],
            tax_rate=layer["rate"],
            gross_amount=layer["portion"],
            pph21_amount=money(layer["tax"]),
        )
        for index, layer in enumerate(result["tax_layers"], start=1)
    ])
    snapshot = {
        "revision": revision,
        "setting_id": setting_id,
        "package_id": package_id,
        "contract_id": document.contract_id,
        "period_id": period.pk,
        "inputs": _json_value(inputs),
        "result": _json_value(result),
    }
    PesangonCalculationVersion.objects.create(
        payslip=document,
        revision=revision,
        snapshot=snapshot,
        calculated_by=actor,
    )
    previous_inputs = (document.calculation_snapshot or {}).get("inputs", {})
    override_rows = []
    for field_name in ("override_service_years", "override_wage_base", "uph_amount"):
        new_value = inputs.get(field_name)
        if new_value not in (None, 0, Decimal("0")):
            override_rows.append(PesangonOverrideLog(
                payslip=document,
                field_name=field_name,
                previous_value=str(previous_inputs.get(field_name, "")),
                new_value=str(new_value),
                reason=document.override_reason.strip(),
                created_by=actor,
            ))
    if override_rows:
        PesangonOverrideLog.objects.bulk_create(override_rows)
    now = timezone.now()
    document.period = period
    document.join_date = inputs["join_date"]
    document.service_years = result["service_years"]
    document.service_months = result["service_months"]
    document.monthly_wage_base = result["pesangon_wage_base"]
    document.pesangon_amount = result["pesangon_gross"]
    document.upmk_amount = result["upmk_gross"]
    document.gross_separation = result["gross_separation"]
    document.pph21_final = result["pph21_final"]
    document.net_payable = result["net_payable"]
    document.calculation_snapshot = snapshot
    document.calculation_revision = revision
    document.preview_valid = True
    document.recalculate_required = False
    document.state = PesangonPayslip.State.CALCULATED
    document.calculated_at = now
    document.calculated_by = actor
    document.save(update_fields=[
        "period", "join_date", "service_years", "service_months", "monthly_wage_base",
        "pesangon_amount", "upmk_amount", "gross_separation", "pph21_final", "net_payable",
        "calculation_snapshot", "calculation_revision", "preview_valid", "recalculate_required",
        "state", "calculated_at", "calculated_by", "updated_at",
    ])
    return document


@transaction.atomic
def finalize_pesangon(record, actor):
    document = PesangonPayslip.objects.select_for_update(of=("self",)).select_related(
        "company", "employee", "contract", "contract__pesangon_package", "period", "generated_payslip"
    ).get(pk=record.pk)
    if document.generated_payslip_id:
        if document.state not in {PesangonPayslip.State.FINALIZED, PesangonPayslip.State.DISBURSED}:
            raise ValidationError("The linked Employee Payslip conflicts with this document state.")
        return document
    if document.state != PesangonPayslip.State.CALCULATED or not document.preview_valid:
        raise ValidationError("Complete a valid calculation before finalizing.")
    if document.recalculate_required or document.calculation_revision <= 0:
        raise ValidationError("Recalculate the Pesangon Payslip before finalizing.")
    if PesangonPayslip.objects.filter(
        employee=document.employee,
        state__in={PesangonPayslip.State.FINALIZED, PesangonPayslip.State.DISBURSED},
    ).exclude(pk=document.pk).exists():
        raise ValidationError("A finalized Pesangon Payslip already exists for this employee.")
    payslip_type = SalaryPayslipType.objects.filter(code="PESANGON", active=True).first()
    if payslip_type is None:
        raise ValidationError("Pesangon Payslip Type is not configured.")
    period = document.period
    if period is None or not period.date_start <= document.termination_date <= period.date_end:
        raise ValidationError("The Payslip Period no longer covers the Termination Date.")
    source_lines = list(
        document.lines.filter(revision=document.calculation_revision).select_related(
            "salary_component"
        ).order_by("sequence", "pk")
    )
    if len(source_lines) != len(PESANGON_COMPONENT_DEFINITIONS):
        raise ValidationError("The calculated Pesangon breakdown is incomplete.")
    now = timezone.now()
    payslip = Payslip.objects.create(
        employee=document.employee,
        contract=document.contract,
        company=document.company,
        department=document.employee.department_record,
        job_position=document.employee.job_position,
        payslip_type=payslip_type,
        period=period,
        salary_package=document.contract.pesangon_package,
        number=document.number,
        period_start=period.date_start,
        period_end=document.termination_date,
        payment_date=document.termination_date,
        currency=document.currency,
        final_run=True,
        is_final_computation=True,
        basic_salary=Decimal("0"),
        allowances=document.gross_separation,
        deductions=document.pph21_final,
        generated_at=document.calculated_at,
        approved_at=now,
        status=Payslip.Status.GENERATED,
        calculation_trace={
            "source": "gs_hr_id.pesangon",
            "pesangon_payslip_id": document.pk,
            "calculation_revision": document.calculation_revision,
        },
    )
    PayslipLine.objects.bulk_create([
        PayslipLine(
            payslip=payslip,
            employee=document.employee,
            salary_component=line.salary_component,
            sequence=line.sequence,
            component_code=line.component_code,
            name=line.component_name,
            line_group=line.line_group,
            component_category=(
                SalaryComponent.Category.TAX
                if line.line_group == PayslipLine.LineGroup.TAX
                else SalaryComponent.Category.OTHER
            ),
            payslip_category=(
                SalaryComponent.PayslipCategory.DEDUCTION
                if line.line_group == PayslipLine.LineGroup.TAX
                else SalaryComponent.PayslipCategory.TAKE_HOME_PAY
                if line.line_group == PayslipLine.LineGroup.TAKE_HOME_PAY
                else SalaryComponent.PayslipCategory.INCOME
            ),
            show_on_printout=True,
            source_model="gs_hr_id.pesangonpayslip",
            source_id=document.pk,
            quantity=Decimal("1"),
            rate=line.multiplier,
            amount=line.tax_amount if line.line_group == PayslipLine.LineGroup.TAX else line.gross_amount,
            currency=document.currency,
            calculation_trace={
                **line.calculation_trace,
                "pesangon_line_id": line.pk,
            },
        )
        for line in source_lines
    ])
    payslip.status = Payslip.Status.FINALIZED
    payslip.locked = True
    payslip.finalized_at = now
    payslip.save(update_fields=["status", "locked", "finalized_at", "updated_at"])
    document.generated_payslip = payslip
    document.state = PesangonPayslip.State.FINALIZED
    document.finalized_at = now
    document.finalized_by = actor
    document.save(update_fields=[
        "generated_payslip", "state", "finalized_at", "finalized_by", "updated_at",
    ])
    return document


def _validation_message(error):
    if hasattr(error, "messages"):
        return "; ".join(error.messages)
    return str(error)


@transaction.atomic
def calculate_pesangon_batch(*, company, employee_ids, actor):
    selected_ids = sorted({int(employee_id) for employee_id in employee_ids})
    if not selected_ids:
        raise ValidationError("Select at least one employee.")
    if len(selected_ids) > MAX_MASS_EMPLOYEES:
        raise ValidationError(f"Select at most {MAX_MASS_EMPLOYEES} employees per batch.")

    company_model = type(company)
    locked_company = company_model.objects.select_for_update().get(pk=company.pk)
    employee_model = PesangonPayslip._meta.get_field("employee").remote_field.model
    employees = list(
        employee_model.objects.filter(
            pk__in=selected_ids,
            company=locked_company,
        ).select_related("company").order_by("name", "pk")
    )
    if len(employees) != len(selected_ids):
        raise ValidationError("Every selected employee must belong to the selected company.")
    employee_by_id = {employee.pk: employee for employee in employees}

    setting, components = ensure_pesangon_setting(locked_company)
    pesangon_rows = _multiplier_rows(setting, "pesangon_lines")
    upmk_rows = _multiplier_rows(setting, "upmk_lines")
    tax_brackets = list(
        PesangonTaxBracket.objects.filter(active=True).order_by("income_start", "pk")[:11]
    )
    if not tax_brackets or len(tax_brackets) > 10:
        raise ValidationError("Configure between 1 and 10 active Pesangon tax brackets.")
    tax_rows = [
        {
            "income_start": row.income_start,
            "income_end": row.income_end,
            "tax_rate": row.tax_rate,
            "is_unlimited": row.is_unlimited,
        }
        for row in tax_brackets
    ]

    active_states = (
        PesangonPayslip.State.CALCULATED,
        PesangonPayslip.State.FINALIZED,
        PesangonPayslip.State.DISBURSED,
    )
    blocked_ids = set(
        PesangonPayslip.objects.filter(
            company=locked_company,
            employee_id__in=selected_ids,
            state__in=active_states,
        ).order_by().values_list("employee_id", flat=True)
    )
    blocked_ids.update(
        Payslip.objects.filter(
            company=locked_company,
            employee_id__in=selected_ids,
            payslip_type__code="PESANGON",
            status__in=(
                Payslip.Status.FINALIZED,
                Payslip.Status.DISBURSED,
                Payslip.Status.CONFIRMED,
                Payslip.Status.PAID,
            ),
        ).order_by().values_list("employee_id", flat=True)
    )
    if blocked_ids:
        blocked_names = [employee_by_id[employee_id].name for employee_id in sorted(blocked_ids)]
        raise ValidationError(
            "A calculated or finalized Pesangon Payslip already exists for: "
            + ", ".join(blocked_names)
        )

    contracts_query = EmploymentContract.objects.filter(
        employee_id__in=selected_ids,
        company=locked_company,
    ).filter(
        Q(status=EmploymentContract.Status.EXPIRED) | Q(end_date__isnull=False)
    ).select_related("pesangon_package").order_by(
        "employee_id", "-end_date", "-pk"
    )
    if connection.vendor == "postgresql":
        contracts = list(contracts_query.distinct("employee_id"))
    else:
        latest_contract_by_employee = {}
        for contract in contracts_query.iterator():
            latest_contract_by_employee.setdefault(contract.employee_id, contract)
        contracts = list(latest_contract_by_employee.values())
    contract_by_employee = {contract.employee_id: contract for contract in contracts}
    dated_contracts = [contract for contract in contracts if contract.end_date is not None]
    package_ids = {
        contract.pesangon_package_id
        for contract in dated_contracts
        if contract.pesangon_package_id and contract.pesangon_package.active
    }
    package_rows = list(
        SalaryPackageLine.objects.filter(
            salary_package_id__in=package_ids,
            component__active=True,
        ).select_related("component").order_by(
            "salary_package_id", "sequence", "pk"
        )[:MAX_BATCH_PACKAGE_ROWS + 1]
    )
    if len(package_rows) > MAX_BATCH_PACKAGE_ROWS:
        raise ValidationError("Selected Pesangon packages exceed the 250,000 component-row safety bound.")
    package_rows_by_id = {}
    for package_row in package_rows:
        package_rows_by_id.setdefault(package_row.salary_package_id, []).append(package_row)

    contract_ids = [contract.pk for contract in dated_contracts]
    maximum_termination_date = max(
        (contract.end_date for contract in dated_contracts),
        default=None,
    )
    allowance_rows = []
    if contract_ids and maximum_termination_date:
        allowance_rows = list(
            ContractAllowance.objects.filter(
                contract_id__in=contract_ids,
                active=True,
                effective_date__lte=maximum_termination_date,
            ).order_by("contract_id", "component_id", "effective_date", "pk").values(
                "contract_id", "component_id", "amount", "effective_date", "end_date"
            )[:MAX_BATCH_ALLOWANCE_ROWS + 1]
        )
    if len(allowance_rows) > MAX_BATCH_ALLOWANCE_ROWS:
        raise ValidationError("Selected contracts exceed the 100,000 allowance-row safety bound.")
    allowance_rows_by_contract = {}
    for row in allowance_rows:
        allowance_rows_by_contract.setdefault(row["contract_id"], []).append(row)

    periods = []
    if dated_contracts:
        minimum_termination_date = min(contract.end_date for contract in dated_contracts)
        periods = list(
            PayrollPeriod.objects.filter(
                company=locked_company,
                date_start__lte=maximum_termination_date,
                date_end__gte=minimum_termination_date,
            ).order_by("-date_start", "-pk")[:MAX_BATCH_PERIODS + 1]
        )
    if len(periods) > MAX_BATCH_PERIODS:
        raise ValidationError("More than 1,000 Payroll Periods overlap the selected terminations.")
    configured_factors = dict(
        PesangonTerminationFactor.objects.filter(
            company=locked_company,
            active=True,
        ).order_by().values_list(
            "reason", "factor"
        )
    )

    prepared = []
    results = []
    for employee in employees:
        contract = contract_by_employee.get(employee.pk)
        if contract is None or contract.end_date is None:
            results.append({
                "employee": employee,
                "contract": contract,
                "payslip": None,
                "status": "error",
                "error_message": "No expired contract with a termination date was found.",
            })
            continue
        package = contract.pesangon_package
        rows = package_rows_by_id.get(contract.pesangon_package_id, [])
        if package is None or not package.active or not rows:
            results.append({
                "employee": employee,
                "contract": contract,
                "payslip": None,
                "status": "error",
                "error_message": "An active Pesangon Salary Package with components is required.",
            })
            continue
        if len(rows) > MAX_PACKAGE_COMPONENTS:
            results.append({
                "employee": employee,
                "contract": contract,
                "payslip": None,
                "status": "error",
                "error_message": "Pesangon Salary Package cannot exceed 500 active components.",
            })
            continue
        period = next(
            (
                row for row in periods
                if row.date_start <= contract.end_date <= row.date_end
            ),
            None,
        )
        if period is None:
            results.append({
                "employee": employee,
                "contract": contract,
                "payslip": None,
                "status": "error",
                "error_message": "No Payslip Period covers the contract termination date.",
            })
            continue
        allowance_amounts = {}
        for allowance in allowance_rows_by_contract.get(contract.pk, []):
            if allowance["effective_date"] <= contract.end_date and (
                allowance["end_date"] is None or allowance["end_date"] >= contract.end_date
            ):
                allowance_amounts[allowance["component_id"]] = (
                    allowance_amounts.get(allowance["component_id"], Decimal("0"))
                    + allowance["amount"]
                )
        component_amounts = {}
        wage_base = Decimal("0")
        invalid_component = next(
            (row.component for row in rows if row.component.company_id != locked_company.pk),
            None,
        )
        if invalid_component is not None:
            results.append({
                "employee": employee,
                "contract": contract,
                "payslip": None,
                "status": "error",
                "error_message": f"Salary component {invalid_component.code} belongs to another company.",
            })
            continue
        for package_row in rows:
            component = package_row.component
            if component.category == SalaryComponent.Category.BASIC:
                amount = contract.base_salary
            elif component.category == SalaryComponent.Category.ALLOWANCE:
                amount = allowance_amounts.get(component.pk, component.default_amount)
            else:
                amount = component.default_amount
            component_amounts[component.code] = money(amount)
            if component.category in {
                SalaryComponent.Category.BASIC,
                SalaryComponent.Category.ALLOWANCE,
            }:
                wage_base += money(amount)
        join_date = employee.join_date or contract.first_contract_date or contract.start_date
        inputs = {
            "join_date": join_date,
            "termination_date": contract.end_date,
            "wage_base": money(wage_base),
            "termination_factor": configured_factors.get("phk", Decimal("1")),
            "override_service_years": None,
            "override_wage_base": None,
            "document_multiplier": Decimal("1"),
            "document_upmk_multiplier": Decimal("1"),
            "uph_amount": Decimal("0"),
            "component_amounts": component_amounts,
            "pesangon_lines": pesangon_rows,
            "upmk_lines": upmk_rows,
            "tax_brackets": tax_rows,
        }
        try:
            calculation = compute_pesangon(inputs)
        except ValidationError as error:
            results.append({
                "employee": employee,
                "contract": contract,
                "payslip": None,
                "status": "error",
                "error_message": _validation_message(error),
            })
            continue
        prepared.append({
            "employee": employee,
            "contract": contract,
            "package": package,
            "period": period,
            "inputs": inputs,
            "calculation": calculation,
        })

    if not prepared:
        return results

    termination_years = sorted({item["contract"].end_date.year for item in prepared})
    sequences = {
        row.year: row
        for row in PesangonDocumentSequence.objects.select_for_update().filter(
            company=locked_company,
            year__in=termination_years,
        )
    }
    missing_years = set(termination_years) - set(sequences)
    if missing_years:
        PesangonDocumentSequence.objects.bulk_create(
            [
                PesangonDocumentSequence(
                    company=locked_company,
                    year=year,
                    next_value=1,
                )
                for year in sorted(missing_years)
            ]
        )
        sequences = {
            row.year: row
            for row in PesangonDocumentSequence.objects.select_for_update().filter(
                company=locked_company,
                year__in=termination_years,
            )
        }
    next_number_by_year = {
        year: sequences[year].next_value
        for year in termination_years
    }
    now = timezone.now()
    documents = []
    for item in prepared:
        calculation = item["calculation"]
        inputs = item["inputs"]
        termination_year = item["contract"].end_date.year
        allocated_number = next_number_by_year[termination_year]
        next_number_by_year[termination_year] += 1
        snapshot = {
            "revision": 1,
            "setting_id": setting.pk,
            "package_id": item["package"].pk,
            "contract_id": item["contract"].pk,
            "period_id": item["period"].pk,
            "inputs": _json_value(inputs),
            "result": _json_value(calculation),
        }
        item["snapshot"] = snapshot
        document = PesangonPayslip(
            number=f"PES/{locked_company.code}/{termination_year}/{allocated_number:06d}",
            company=locked_company,
            employee=item["employee"],
            contract=item["contract"],
            period=item["period"],
            termination_date=item["contract"].end_date,
            termination_reason="phk",
            termination_factor=inputs["termination_factor"],
            currency=locked_company.currency or "IDR",
            join_date=inputs["join_date"],
            service_years=calculation["service_years"],
            service_months=calculation["service_months"],
            monthly_wage_base=calculation["pesangon_wage_base"],
            pesangon_amount=calculation["pesangon_gross"],
            upmk_amount=calculation["upmk_gross"],
            gross_separation=calculation["gross_separation"],
            pph21_final=calculation["pph21_final"],
            net_payable=calculation["net_payable"],
            calculation_snapshot=snapshot,
            calculation_revision=1,
            preview_valid=True,
            recalculate_required=False,
            state=PesangonPayslip.State.CALCULATED,
            calculated_at=now,
            calculated_by=actor,
        )
        documents.append(document)
    PesangonPayslip.objects.bulk_create(documents, batch_size=MAX_MASS_EMPLOYEES)
    for year, sequence in sequences.items():
        sequence.next_value = next_number_by_year[year]
        sequence.updated_at = now
    PesangonDocumentSequence.objects.bulk_update(
        list(sequences.values()),
        ["next_value", "updated_at"],
        batch_size=MAX_MASS_EMPLOYEES,
    )

    payslip_lines = []
    tax_lines = []
    versions = []
    for document, item in zip(documents, prepared):
        calculation = item["calculation"]
        inputs = item["inputs"]
        snapshot = item["snapshot"]
        line_specs = (
            ("PESANGON", calculation["pesangon_wage_base"], calculation["pesangon_multiplier"], calculation["pesangon_gross"], PayslipLine.LineGroup.EARNING),
            ("UPMK", calculation["upmk_wage_base"], calculation["upmk_multiplier"], calculation["upmk_gross"], PayslipLine.LineGroup.EARNING),
            ("UPH", calculation["uph_gross"], Decimal("1"), calculation["uph_gross"], PayslipLine.LineGroup.EARNING),
            ("PPH21_FINAL", calculation["gross_separation"], Decimal("1"), calculation["pph21_final"], PayslipLine.LineGroup.TAX),
            ("THP", calculation["net_payable"], Decimal("1"), calculation["net_payable"], PayslipLine.LineGroup.TAKE_HOME_PAY),
        )
        for code, base, multiplier, gross, line_group in line_specs:
            payslip_lines.append(PesangonPayslipLine(
                payslip=document,
                revision=1,
                salary_component=components[code],
                sequence=PESANGON_COMPONENT_DEFINITIONS[code]["sequence"],
                component_code=code,
                component_name=PESANGON_COMPONENT_DEFINITIONS[code]["name"],
                line_group=line_group,
                base=money(base),
                multiplier=money(multiplier),
                gross_amount=money(gross),
                taxable=PESANGON_COMPONENT_DEFINITIONS[code]["taxable"],
                tax_amount=(calculation["pph21_final"] if code == "PPH21_FINAL" else Decimal("0")),
                net_amount=(-calculation["pph21_final"] if code == "PPH21_FINAL" else money(gross)),
                calculation_trace={
                    "setting_id": setting.pk,
                    "package_id": item["package"].pk,
                    "calculation_revision": 1,
                    "mass_calculation": True,
                },
            ))
        for index, layer in enumerate(calculation["tax_layers"], start=1):
            tax_lines.append(PesangonTaxBracketLine(
                payslip=document,
                revision=1,
                sequence=index * 10,
                name=f"Bracket {index}",
                income_start=layer["income_start"],
                income_end=layer["income_end"],
                tax_rate=layer["rate"],
                gross_amount=layer["portion"],
                pph21_amount=money(layer["tax"]),
            ))
        versions.append(PesangonCalculationVersion(
            payslip=document,
            revision=1,
            snapshot=snapshot,
            calculated_by=actor,
        ))
        results.append({
            "employee": item["employee"],
            "contract": item["contract"],
            "payslip": document,
            "status": "calculated",
            "error_message": "Draft created and calculation completed. Ready for review and finalization.",
        })
    PesangonPayslipLine.objects.bulk_create(payslip_lines, batch_size=2_500)
    PesangonTaxBracketLine.objects.bulk_create(tax_lines, batch_size=2_500)
    PesangonCalculationVersion.objects.bulk_create(versions, batch_size=MAX_MASS_EMPLOYEES)
    return sorted(results, key=lambda row: (row["employee"].name, row["employee"].pk))


@transaction.atomic
def transition_pesangon(record, action, actor, request=None):
    if action == "calculate":
        return calculate_pesangon(record, actor)
    if action == "finalize":
        return finalize_pesangon(record, actor)
    document = PesangonPayslip.objects.select_for_update(of=("self",)).select_related(
        "generated_payslip"
    ).get(pk=record.pk)
    if action == "draft" and document.state == PesangonPayslip.State.CALCULATED:
        document.state = PesangonPayslip.State.DRAFT
        document.preview_valid = False
        document.recalculate_required = True
        document.save(update_fields=["state", "preview_valid", "recalculate_required", "updated_at"])
        return document
    if action == "cancel" and document.state in {
        PesangonPayslip.State.DRAFT,
        PesangonPayslip.State.CALCULATED,
    }:
        document.state = PesangonPayslip.State.CANCELLED
        document.preview_valid = False
        document.save(update_fields=["state", "preview_valid", "updated_at"])
        return document
    if action == "disburse" and document.state == PesangonPayslip.State.FINALIZED:
        reference = (request.POST.get("reason", "") if request is not None else "").strip()
        if not reference or len(reference) > 160:
            raise ValidationError("Enter a payment reference of at most 160 characters.")
        if document.generated_payslip_id is None:
            raise ValidationError("No finalized Employee Payslip is linked to this document.")
        now = timezone.now()
        Payslip.objects.filter(
            pk=document.generated_payslip_id,
            status=Payslip.Status.FINALIZED,
        ).update(status=Payslip.Status.DISBURSED, disbursed_at=now, updated_at=now)
        document.state = PesangonPayslip.State.DISBURSED
        document.payment_reference = reference
        document.disbursed_at = now
        document._allow_locked_update = True
        document.save(update_fields=["state", "payment_reference", "disbursed_at", "updated_at"])
        return document
    raise ValidationError("That Pesangon Payslip transition is not available.")
