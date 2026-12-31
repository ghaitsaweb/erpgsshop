from collections import defaultdict
from decimal import Decimal

from django.core.exceptions import ValidationError
from django.db import transaction
from django.db.models import Q, Sum
from django.utils import timezone

from modules.hr.access import can_hr_entity_action
from modules.hr.models import PayrollRun, Payslip, PayslipLine, SalaryComponent
from modules.hr.payroll_engine import money
from modules.hr.payroll_runs import _cohort, payroll_run_dates

from .models import (
    EmployeeIndonesiaTaxProfile,
    IndonesiaAnnualTaxSummary,
    IndonesiaTaxBracket,
    IndonesiaPayrollTaxSetting,
    PayslipIndonesiaTaxSnapshot,
    PayslipNaturaSnapshot,
    PreviousEmployerTaxInput,
    SalaryComponentIndonesiaTaxMapping,
    TaxTERRate,
)


PPH21_TER_CODE = "PPH21_TER"
PPH21_TER_ALLOWANCE_CODE = "PPH21_TER_ALW"
PPH21_FINAL_CORRECTION_CODE = "PPH21_FINAL_CORRECTION"
TAX_ALLOWANCE_FINAL_ADJUSTMENT_CODE = "TAX_ALLOWANCE_FINAL_ADJUSTMENT"
TAX_SOURCE_MODEL = "gs_hr_id.pph21_ter"
TAXABLE_BRUTO_CATEGORIES = {"basic", "allowance", "other", "contribution", "others"}
SUPPORTED_METHODS = {"gross", "gross_up", "nett", "mix"}
GROSS_UP_MAX_ITERATIONS = 100
GROSS_UP_TOLERANCE = Decimal("1")
ANNUAL_SETTLEMENT_BATCH_SIZE = 500
PROGRESSIVE_TAX_BRACKET_COUNT = 5
ZERO = Decimal("0")
NATURA_CONSUMED_PAYSLIP_STATUSES = {
    Payslip.Status.FINALIZED,
    Payslip.Status.DISBURSED,
    Payslip.Status.CONFIRMED,
    Payslip.Status.PAID,
}


def _is_month_closer(run):
    is_flexible = bool(run.payslip_type_id and run.payslip_type.is_flexible)
    return bool(run.is_final_computation if is_flexible else run.final_run)


def _enabled_for(run):
    return IndonesiaPayrollTaxSetting.objects.filter(company_id=run.company_id, active=True).exists()


def validate_indonesia_tax_preflight(run):
    """Fail before preview mutation when an Indonesian month closer is incomplete."""
    if not _is_month_closer(run) or not _enabled_for(run):
        return

    invalid_profiles = list(
        _cohort(run).filter(
            Q(indonesia_tax_profile__isnull=True)
            | Q(indonesia_tax_profile__ptkp__active=False)
            | ~Q(indonesia_tax_profile__tax_calculation_method__in=SUPPORTED_METHODS)
        ).order_by("pk").values_list("employee_id", "name")[:6]
    )
    if invalid_profiles:
        sample = ", ".join(f"{code} · {name}" for code, name in invalid_profiles[:5])
        suffix = " and more" if len(invalid_profiles) > 5 else ""
        raise ValidationError(
            f"Complete the Indonesia tax profile, active PTKP, and tax method for: {sample}{suffix}."
        )

    components = set(
        SalaryComponent.objects.filter(
            company_id=run.company_id,
            active=True,
            code__in={PPH21_TER_CODE, PPH21_TER_ALLOWANCE_CODE},
        ).order_by().values_list("code", flat=True)
    )
    required = {PPH21_TER_CODE}
    if _cohort(run).filter(
        indonesia_tax_profile__tax_calculation_method__in={"gross_up", "nett", "mix"}
    ).exists():
        required.add(PPH21_TER_ALLOWANCE_CODE)
    missing_components = sorted(required - components)
    if missing_components:
        raise ValidationError(
            "Missing active Indonesia payroll component(s): " + ", ".join(missing_components)
        )

    ptkp_ids = list(
        _cohort(run).order_by().values_list("indonesia_tax_profile__ptkp_id", flat=True).distinct()
    )
    configured_ptkp_ids = set(
        TaxTERRate.objects.filter(active=True, ptkps__in=ptkp_ids)
        .order_by().values_list("ptkps__pk", flat=True).distinct()
    )
    if set(ptkp_ids) - configured_ptkp_ids:
        raise ValidationError("Every employee PTKP must have an active Indonesia TER rate table.")


def _rates_by_ptkp(ptkp_ids):
    mapped = defaultdict(list)
    rows = TaxTERRate.objects.filter(active=True, ptkps__in=ptkp_ids).order_by(
        "bruto_income_from", "pk"
    ).values(
        "pk",
        "ptkps__pk",
        "bruto_income_from",
        "bruto_income_to",
        "ter_rate",
    )
    for row in rows:
        mapped[row["ptkps__pk"]].append(row)
    return mapped


def _lookup_rate(rates, taxable_bruto):
    matches = [
        row
        for row in rates
        if row["bruto_income_from"] <= taxable_bruto
        and (row["bruto_income_to"] is None or taxable_bruto < row["bruto_income_to"])
    ]
    if not matches:
        raise ValidationError(f"No active TER rate matches taxable bruto {taxable_bruto}.")
    if len(matches) > 1:
        raise ValidationError(f"Multiple active TER rates match taxable bruto {taxable_bruto}.")
    return matches[0]


def _rounded_tax(base, rate):
    return Decimal(round(float(base) * float(rate) / 100))


def _gross_up_tax(base_bruto, rates):
    allowance = ZERO
    for _iteration in range(1, GROSS_UP_MAX_ITERATIONS + 1):
        bruto_with_allowance = base_bruto + allowance
        rate = _lookup_rate(rates, bruto_with_allowance)
        computed_tax = _rounded_tax(bruto_with_allowance, rate["ter_rate"])
        if abs(computed_tax - allowance) <= GROSS_UP_TOLERANCE:
            allowance = computed_tax
            final_bruto = base_bruto + allowance
            return allowance, allowance, _lookup_rate(rates, final_bruto), final_bruto
        allowance = computed_tax
    raise ValidationError("Gross-up PPh21 TER did not converge within 100 iterations.")


def _mixed_tax(gross_income, gross_up_income, rates):
    base_bruto = gross_income + gross_up_income
    initial_rate = _lookup_rate(rates, base_bruto)
    employee_tax = _rounded_tax(gross_income, initial_rate["ter_rate"])
    allowance = ZERO
    for _iteration in range(1, GROSS_UP_MAX_ITERATIONS + 1):
        bruto_with_allowance = base_bruto + allowance
        final_rate = _lookup_rate(rates, bruto_with_allowance)
        total_tax = _rounded_tax(bruto_with_allowance, final_rate["ter_rate"])
        computed_allowance = max(ZERO, total_tax - employee_tax)
        if abs(computed_allowance - allowance) <= GROSS_UP_TOLERANCE:
            allowance = computed_allowance
            final_bruto = base_bruto + allowance
            final_rate = _lookup_rate(rates, final_bruto)
            total_tax = _rounded_tax(final_bruto, final_rate["ter_rate"])
            return allowance, total_tax, final_rate, final_bruto, initial_rate, employee_tax
        allowance = computed_allowance
    raise ValidationError("Mixed PPh21 TER did not converge within 100 iterations.")


def _prior_natura_exempt(run, employee_ids, category_ids):
    if not employee_ids or not category_ids:
        return {}
    _date_start, date_end = payroll_run_dates(run)
    rows = (
        PayslipNaturaSnapshot.objects.filter(
            employee_id__in=employee_ids,
            company_id=run.company_id,
            natura_category_id__in=category_ids,
            payslip_line__payslip__period_end__year=date_end.year,
            payslip_line__payslip__is_final_computation=True,
            payslip_line__payslip__status__in=NATURA_CONSUMED_PAYSLIP_STATUSES,
        )
        .exclude(payslip_line__payslip__payroll_run=run)
        .order_by()
        .values(
            "employee_id",
            "natura_category_id",
            "payslip_line__payslip__period_end__month",
        )
        .annotate(total=Sum("exempt_amount"))
        .iterator(chunk_size=500)
    )
    return {
        (
            row["employee_id"],
            row["natura_category_id"],
            row["payslip_line__payslip__period_end__month"],
        ): row["total"] or ZERO
        for row in rows
    }


def _apply_indonesia_component_mappings(run, employee_ids, results):
    component_ids = {
        row["component"].pk
        for employee_id in employee_ids
        for row in results[employee_id]["components"]
        if row.get("component") is not None
    }
    if not component_ids:
        return
    mappings = {
        mapping.component_id: mapping
        for mapping in SalaryComponentIndonesiaTaxMapping.objects.filter(
            component_id__in=component_ids
        ).select_related(
            "component",
            "spt_category__spt_type",
            "natura_category",
        ).iterator(chunk_size=500)
    }
    if not mappings:
        return
    date_end = payroll_run_dates(run)[1]
    natura_mappings = {
        component_id: mapping
        for component_id, mapping in mappings.items()
        if mapping.is_natura and mapping.natura_category_id
    }
    prior_exempt = _prior_natura_exempt(
        run,
        employee_ids,
        {mapping.natura_category_id for mapping in natura_mappings.values()},
    )
    yearly_prior = defaultdict(lambda: ZERO)
    monthly_prior = defaultdict(lambda: ZERO)
    for (prior_employee_id, prior_category_id, prior_month), amount in prior_exempt.items():
        yearly_prior[(prior_employee_id, prior_category_id)] += amount
        monthly_prior[(prior_employee_id, prior_category_id, prior_month)] += amount
    for employee_id in employee_ids:
        result = results[employee_id]
        grouped = defaultdict(list)
        for row in result["components"]:
            component = row.get("component")
            mapping = mappings.get(component.pk) if component is not None else None
            if mapping is None:
                continue
            trace = dict(row.get("calculation_trace") or {})
            if mapping.spt_category_id:
                trace["indonesia_spt"] = {
                    "category_id": mapping.spt_category_id,
                    "category_code": mapping.spt_category.code,
                    "category_name": mapping.spt_category.name,
                    "spt_type_id": mapping.spt_category.spt_type_id,
                    "spt_type_code": mapping.spt_category.spt_type.code,
                    "spt_type_name": mapping.spt_category.spt_type.name,
                }
            row["calculation_trace"] = trace
            if mapping.is_natura and mapping.natura_category_id:
                grouped[mapping.natura_category_id].append((row, mapping))

        for category_id, entries in grouped.items():
            category = entries[0][1].natura_category
            try:
                for _row, mapping in entries:
                    mapping.clean()
                if not category.is_effective_on(date_end):
                    raise ValidationError(
                        f"Natura Category {category.code} is not effective on {date_end}."
                    )
            except ValidationError as error:
                result["issues"].append(f"Natura: {'; '.join(error.messages)}")
                continue
            prior = (
                yearly_prior[(employee_id, category_id)]
                if category.limit_period == category.LimitPeriod.YEARLY
                else monthly_prior[(employee_id, category_id, date_end.month)]
            )
            remaining = max(ZERO, category.maximum_non_taxable_amount - prior)
            for row, mapping in entries:
                gross = max(ZERO, money(row["amount"]))
                limit_before = remaining
                if category.tax_treatment == category.TaxTreatment.FULLY_TAXABLE:
                    exempt = ZERO
                elif category.tax_treatment == category.TaxTreatment.NON_TAXABLE:
                    exempt = gross
                else:
                    exempt = min(gross, remaining)
                remaining = max(ZERO, remaining - exempt)
                natura_snapshot = {
                    "category_id": category.pk,
                    "category_code": category.code,
                    "category_name": category.name,
                    "tax_treatment": category.tax_treatment,
                    "limit_period": category.limit_period,
                    "gross_amount": str(money(gross)),
                    "exempt_amount": str(money(exempt)),
                    "taxable_amount": str(money(max(ZERO, gross - exempt))),
                    "limit_before": str(money(limit_before)),
                    "limit_after": str(money(remaining)),
                    "spt_category_id": mapping.spt_category_id,
                    "spt_category_code": (
                        mapping.spt_category.code if mapping.spt_category_id else ""
                    ),
                    "spt_category_name": (
                        mapping.spt_category.name if mapping.spt_category_id else ""
                    ),
                }
                row["calculation_trace"] = {
                    **(row.get("calculation_trace") or {}),
                    "natura": natura_snapshot,
                }


def _prior_taxable_gross(run, employee_ids):
    if not _is_month_closer(run):
        return {}
    date_start, date_end = payroll_run_dates(run)
    rows = PayslipLine.objects.filter(
        employee_id__in=employee_ids,
        payslip__company_id=run.company_id,
        payslip__period_start=date_start,
        payslip__period_end=date_end,
        payslip__is_final_computation=False,
        payslip_category=SalaryComponent.PayslipCategory.INCOME,
    ).exclude(
        payslip__status__in={Payslip.Status.CANCELLED, Payslip.Status.REJECTED},
    ).exclude(
        payslip__payroll_run=run,
    ).filter(
        Q(
            salary_component__taxable=True,
            component_category__in=TAXABLE_BRUTO_CATEGORIES,
        )
        | Q(salary_component__isnull=True, component_code__in={"BASIC", "BASIC_SALARY"})
    ).order_by().values("employee_id").annotate(total=Sum("amount"))
    return {row["employee_id"]: row["total"] or ZERO for row in rows}


def _taxable_incomes(components):
    gross_income = gross_up_income = ZERO
    for row in components:
        component = row.get("component")
        if row["component_code"] in {PPH21_TER_CODE, PPH21_TER_ALLOWANCE_CODE}:
            continue
        if component is None:
            if row["component_code"] in {"BASIC", "BASIC_SALARY"}:
                gross_income += row["amount"]
            continue
        if (
            not component.taxable
            or row["component_category"] not in TAXABLE_BRUTO_CATEGORIES
            or row["payslip_category"] != SalaryComponent.PayslipCategory.INCOME
        ):
            continue
        natura_snapshot = (row.get("calculation_trace") or {}).get("natura")
        taxable_amount = (
            Decimal(natura_snapshot["taxable_amount"])
            if isinstance(natura_snapshot, dict) and "taxable_amount" in natura_snapshot
            else row["amount"]
        )
        if component.tax_method == SalaryComponent.TaxMethod.GROSS_UP:
            gross_up_income += taxable_amount
        else:
            gross_income += taxable_amount
    return gross_income, gross_up_income


def _apply_nett_statutory_treatment(profile, components):
    """Keep statutory employee deductions off THP for Nett employees."""
    if profile.tax_calculation_method != EmployeeIndonesiaTaxProfile.TaxCalculationMethod.NETT:
        return
    for row in components:
        if (
            row["component_category"] == SalaryComponent.Category.DEDUCTION
            and row["payslip_category"] == SalaryComponent.PayslipCategory.DEDUCTION
            and row["contribution_category"] != SalaryComponent.ContributionCategory.NONE
        ):
            row["is_employer_borne"] = True


def _tax_line(component, *, amount, line_group, category, payslip_category, trace, employer_borne=False):
    return {
        "component": component,
        "sequence": component.sequence,
        "component_code": component.code,
        "name": component.name,
        "line_group": line_group,
        "component_category": category,
        "payslip_category": payslip_category,
        "contribution_category": "tax" if employer_borne else component.contribution_category,
        "show_on_printout": True,
        "is_employer_borne": employer_borne,
        "source_model": TAX_SOURCE_MODEL,
        "source_id": component.pk,
        "quantity": Decimal("1"),
        "rate": Decimal("1"),
        "amount": money(amount),
        "calculation_trace": {"source": TAX_SOURCE_MODEL, "indonesia_tax": trace},
    }


def apply_indonesia_tax(run, employee_ids, results):
    """Add HMX-compatible PPh21 TER lines to one already-batched preview result."""
    if not _is_month_closer(run) or not _enabled_for(run):
        return results

    profiles = EmployeeIndonesiaTaxProfile.objects.filter(employee_id__in=employee_ids).select_related(
        "employee", "ptkp"
    ).in_bulk(field_name="employee_id")
    rates_by_ptkp = _rates_by_ptkp({profile.ptkp_id for profile in profiles.values()})
    components = {
        row.code: row
        for row in SalaryComponent.objects.filter(
            company_id=run.company_id,
            active=True,
            code__in={PPH21_TER_CODE, PPH21_TER_ALLOWANCE_CODE},
        ).select_related("salary_category")
    }
    prior_gross = _prior_taxable_gross(run, employee_ids)
    _apply_indonesia_component_mappings(run, employee_ids, results)

    for employee_id in employee_ids:
        result = results[employee_id]
        profile = profiles.get(employee_id)
        if profile is None:
            result["issues"].append("Indonesia tax profile is missing.")
            continue
        _apply_nett_statutory_treatment(profile, result["components"])
        rates = rates_by_ptkp.get(profile.ptkp_id, [])
        try:
            gross_income, gross_up_income = _taxable_incomes(result["components"])
            gross_income += prior_gross.get(employee_id, ZERO)
            method = profile.tax_calculation_method
            allowance = employer_tax = employee_tax = ZERO
            base_bruto = gross_income + gross_up_income
            initial_rate_value = ZERO
            if method == EmployeeIndonesiaTaxProfile.TaxCalculationMethod.GROSS:
                rate = _lookup_rate(rates, base_bruto)
                taxable_bruto = base_bruto
                tax_amount = _rounded_tax(taxable_bruto, rate["ter_rate"])
            elif method == EmployeeIndonesiaTaxProfile.TaxCalculationMethod.GROSS_UP:
                allowance, tax_amount, rate, taxable_bruto = _gross_up_tax(base_bruto, rates)
            elif method == EmployeeIndonesiaTaxProfile.TaxCalculationMethod.NETT:
                employer_tax, tax_amount, rate, taxable_bruto = _gross_up_tax(base_bruto, rates)
            elif method == EmployeeIndonesiaTaxProfile.TaxCalculationMethod.MIX:
                allowance, tax_amount, rate, taxable_bruto, initial_rate, employee_tax = _mixed_tax(
                    gross_income,
                    gross_up_income,
                    rates,
                )
                initial_rate_value = initial_rate["ter_rate"]
            else:
                raise ValidationError(f"Unsupported Indonesia tax method: {method or '(not set)' }.")
        except ValidationError as exc:
            result["issues"].append(f"PPh21 TER: {exc}")
            continue

        trace = {
            "method": method,
            "ptkp_status": profile.ptkp.name,
            "ter_rate": str(rate["ter_rate"]),
            "taxable_bruto": str(money(taxable_bruto)),
            "tax_amount": str(money(tax_amount)),
            "tax_allowance": str(money(allowance)),
            "employer_tax": str(money(employer_tax)),
            "gross_income": str(money(gross_income)),
            "gross_up_income": str(money(gross_up_income)),
            "base_bruto": str(money(base_bruto)),
            "initial_ter_rate": str(initial_rate_value),
            "employee_tax": str(money(employee_tax)),
            "prior_taxable_gross": str(money(prior_gross.get(employee_id, ZERO))),
        }
        natura_rows = [
            row["calculation_trace"]["natura"]
            for row in result["components"]
            if isinstance((row.get("calculation_trace") or {}).get("natura"), dict)
        ]
        if natura_rows:
            trace["natura"] = {
                "gross": str(sum((Decimal(row["gross_amount"]) for row in natura_rows), ZERO)),
                "exempt": str(sum((Decimal(row["exempt_amount"]) for row in natura_rows), ZERO)),
                "taxable": str(sum((Decimal(row["taxable_amount"]) for row in natura_rows), ZERO)),
                "rows": natura_rows,
            }
        if method in {"gross_up", "mix"} and allowance > 0:
            result["components"].append(_tax_line(
                components[PPH21_TER_ALLOWANCE_CODE],
                amount=allowance,
                line_group=PayslipLine.LineGroup.EARNING,
                category=SalaryComponent.Category.ALLOWANCE,
                payslip_category=SalaryComponent.PayslipCategory.INCOME,
                trace=trace,
            ))
        if method == "nett":
            result["components"].append(_tax_line(
                components[PPH21_TER_ALLOWANCE_CODE],
                amount=tax_amount,
                line_group=PayslipLine.LineGroup.CONTRIBUTION,
                category=SalaryComponent.Category.CONTRIBUTION,
                payslip_category=SalaryComponent.PayslipCategory.INCOME,
                trace=trace,
                employer_borne=True,
            ))
        else:
            result["components"].append(_tax_line(
                components[PPH21_TER_CODE],
                amount=tax_amount,
                line_group=PayslipLine.LineGroup.TAX,
                category=SalaryComponent.Category.TAX,
                payslip_category=SalaryComponent.PayslipCategory.DEDUCTION,
                trace=trace,
            ))

        earnings = sum(
            (row["amount"] for row in result["components"] if row["line_group"] == PayslipLine.LineGroup.EARNING),
            ZERO,
        )
        deductions = sum((
            row["amount"]
            for row in result["components"]
            if row["line_group"] in {PayslipLine.LineGroup.DEDUCTION, PayslipLine.LineGroup.TAX}
            and not row["is_employer_borne"]
        ), ZERO)
        contributions = sum((
            row["amount"]
            for row in result["components"]
            if row["line_group"] == PayslipLine.LineGroup.CONTRIBUTION or row["is_employer_borne"]
        ), ZERO)
        gross = earnings + contributions
        net = earnings - deductions
        for row in result["components"]:
            if row["line_group"] == PayslipLine.LineGroup.TAKE_HOME_PAY:
                row["amount"] = money(net)
        result.update({
            "components": sorted(result["components"], key=lambda row: (row["sequence"], row["component_code"])),
            "earnings": money(earnings),
            "gross": money(gross),
            "deductions": money(deductions),
            "contributions": money(contributions),
            "net": money(net),
        })
        if net < 0:
            result["issues"].append("Net pay cannot be negative after PPh21 TER.")
    return results


def create_indonesia_tax_snapshots(run, payslips, component_lines):
    tax_by_payslip = {}
    payslips_by_id = {payslip.pk: payslip for payslip in payslips}
    natura_rows = []
    for line in component_lines:
        line_trace = line.calculation_trace or {}
        tax_trace = line_trace.get("indonesia_tax")
        if tax_trace and line.payslip_id not in tax_by_payslip:
            tax_by_payslip[line.payslip_id] = tax_trace
        natura_trace = line_trace.get("natura")
        if isinstance(natura_trace, dict) and natura_trace.get("category_id"):
            payslip = payslips_by_id[line.payslip_id]
            natura_rows.append(PayslipNaturaSnapshot(
                payslip_line=line,
                employee_id=line.employee_id,
                company_id=payslip.company_id,
                natura_category_id=natura_trace["category_id"],
                spt_category_id=natura_trace.get("spt_category_id"),
                component_code=line.component_code,
                component_name=line.name,
                natura_category_code=natura_trace["category_code"],
                natura_category_name=natura_trace["category_name"],
                limit_period=natura_trace["limit_period"],
                gross_amount=Decimal(natura_trace["gross_amount"]),
                exempt_amount=Decimal(natura_trace["exempt_amount"]),
                taxable_amount=Decimal(natura_trace["taxable_amount"]),
                limit_before=Decimal(natura_trace["limit_before"]),
                limit_after=Decimal(natura_trace["limit_after"]),
                calculation_snapshot=natura_trace,
            ))
    previous_by_employee = {
        row.employee_id: row
        for row in PreviousEmployerTaxInput.objects.filter(
            employee_id__in=[payslip.employee_id for payslip in payslips],
            company_id=run.company_id,
            tax_year=payroll_run_dates(run)[1].year,
            status=PreviousEmployerTaxInput.Status.CONFIRMED,
        ).order_by("employee_id", "pk")
    }
    rows = []
    for payslip in payslips:
        trace = tax_by_payslip.get(payslip.pk)
        if not trace:
            continue
        previous = previous_by_employee.get(payslip.employee_id)
        rows.append(PayslipIndonesiaTaxSnapshot(
            payslip=payslip,
            tax_calculation_method=trace["method"],
            ptkp_status=trace["ptkp_status"],
            ter_rate=Decimal(trace["ter_rate"]),
            taxable_bruto=Decimal(trace["taxable_bruto"]),
            tax_amount=Decimal(trace["tax_amount"]),
            tax_allowance=Decimal(trace["tax_allowance"]),
            employer_tax=Decimal(trace["employer_tax"]),
            gross_income=Decimal(trace["gross_income"]),
            gross_up_income=Decimal(trace["gross_up_income"]),
            base_bruto=Decimal(trace["base_bruto"]),
            initial_ter_rate=Decimal(trace["initial_ter_rate"]),
            employee_tax=Decimal(trace["employee_tax"]),
            previous_employer_input=previous,
            previous_employer_name=previous.previous_employer_name if previous else "",
            previous_employer_npwp=previous.previous_employer_npwp if previous else "",
            previous_net_income=previous.previous_net_income if previous else ZERO,
            previous_tax_withheld=previous.previous_tax_withheld if previous else ZERO,
            previous_tax_certificate_no=previous.tax_certificate_no if previous else "",
            calculation_trace=trace,
        ))
    if rows:
        PayslipIndonesiaTaxSnapshot.objects.bulk_create(rows)
    if natura_rows:
        PayslipNaturaSnapshot.objects.bulk_create(natura_rows)


def _progressive_tax(pkp, brackets):
    tax = ZERO
    for bracket in brackets:
        if pkp <= bracket.income_start:
            continue
        upper = pkp if bracket.income_end is None else min(pkp, bracket.income_end)
        taxable = max(ZERO, upper - bracket.income_start)
        tax += taxable * bracket.tax_rate / Decimal("100")
    return Decimal(round(float(tax)))


def _active_progressive_brackets():
    brackets = list(
        IndonesiaTaxBracket.objects.filter(active=True).order_by("sequence")[
            :PROGRESSIVE_TAX_BRACKET_COUNT + 1
        ]
    )
    valid_brackets = (
        len(brackets) == PROGRESSIVE_TAX_BRACKET_COUNT
        and brackets[0].income_start == ZERO
        and brackets[-1].income_end is None
        and all(
            previous.income_end == current.income_start
            for previous, current in zip(brackets, brackets[1:])
        )
    )
    if not valid_brackets:
        raise ValidationError(
            "Indonesia progressive tax brackets must contain five contiguous active bands."
        )
    return brackets


def _recompute_payslip_and_run_totals(run, payslip_ids, *, update_run_totals=True):
    line_rows = PayslipLine.objects.filter(payslip_id__in=payslip_ids).order_by().values(
        "payslip_id",
    ).annotate(
        earnings=Sum("amount", filter=Q(line_group=PayslipLine.LineGroup.EARNING)),
        deductions=Sum(
            "amount",
            filter=Q(line_group__in={PayslipLine.LineGroup.DEDUCTION, PayslipLine.LineGroup.TAX})
            & Q(is_employer_borne=False),
        ),
        contributions=Sum(
            "amount",
            filter=Q(line_group=PayslipLine.LineGroup.CONTRIBUTION) | Q(is_employer_borne=True),
        ),
    )
    totals_by_payslip = {row["payslip_id"]: row for row in line_rows}
    basic_by_payslip = {
        row["payslip_id"]: row["total"] or ZERO
        for row in PayslipLine.objects.filter(
            payslip_id__in=payslip_ids,
            line_group=PayslipLine.LineGroup.EARNING,
        ).filter(
            Q(component_category=SalaryComponent.Category.BASIC)
            | Q(component_code__in={"BASIC", "BASIC_SALARY"})
        ).order_by().values("payslip_id").annotate(total=Sum("amount"))
    }
    payslips = list(Payslip.objects.filter(pk__in=payslip_ids).order_by("pk"))
    now = timezone.now()
    for payslip in payslips:
        values = totals_by_payslip.get(payslip.pk, {})
        earnings = values.get("earnings") or ZERO
        deductions = values.get("deductions") or ZERO
        contributions = values.get("contributions") or ZERO
        gross = earnings + contributions
        payslip.basic_salary = basic_by_payslip.get(payslip.pk, ZERO)
        payslip.allowances = earnings - payslip.basic_salary
        payslip.deductions = deductions
        payslip.employer_contributions = contributions
        payslip.net_salary = earnings - deductions
        payslip.updated_at = now
    if payslips:
        Payslip.objects.bulk_update(
            payslips,
            ["basic_salary", "allowances", "deductions", "employer_contributions", "net_salary", "updated_at"],
        )
    if update_run_totals:
        _recompute_run_totals(run)


def _recompute_run_totals(run):
    aggregates = Payslip.objects.filter(payroll_run=run).order_by().aggregate(
        basic=Sum("basic_salary"),
        allowances=Sum("allowances"),
        deductions=Sum("deductions"),
        contributions=Sum("employer_contributions"),
        net=Sum("net_salary"),
    )
    run.gross_amount = (
        (aggregates["basic"] or ZERO)
        + (aggregates["allowances"] or ZERO)
        + (aggregates["contributions"] or ZERO)
    )
    run.deduction_amount = aggregates["deductions"] or ZERO
    run.contribution_amount = aggregates["contributions"] or ZERO
    run.net_amount = aggregates["net"] or ZERO
    run.save(update_fields=[
        "gross_amount", "deduction_amount", "contribution_amount", "net_amount", "updated_at",
    ])


def _settle_indonesia_annual_tax_batch(
    run,
    current_slips,
    candidate_reason,
    date_end,
    setting,
    brackets,
    components,
):
    employee_ids = list(candidate_reason)
    final_slips = current_slips
    final_slip_ids = [slip.pk for slip in final_slips]
    ytd_slips = list(
        Payslip.objects.filter(
            employee_id__in=employee_ids,
            company_id=run.company_id,
            period_end__year=date_end.year,
        )
        .filter(
            Q(
                status__in={
                    Payslip.Status.APPROVED,
                    Payslip.Status.FINALIZED,
                    Payslip.Status.DISBURSED,
                    Payslip.Status.CONFIRMED,
                    Payslip.Status.PAID,
                }
            )
            | Q(pk__in=final_slip_ids)
        )
        .select_related("employee")
        .order_by("employee_id", "period_end", "pk")
    )
    slips_by_employee = defaultdict(list)
    for slip in ytd_slips:
        slips_by_employee[slip.employee_id].append(slip)
    snapshots = {
        row.payslip_id: row
        for row in PayslipIndonesiaTaxSnapshot.objects.filter(
            payslip_id__in=[slip.pk for slip in ytd_slips]
        ).order_by("payslip_id")
    }
    profiles = EmployeeIndonesiaTaxProfile.objects.filter(employee_id__in=employee_ids).select_related("ptkp").in_bulk(
        field_name="employee_id"
    )
    previous_inputs = {
        row.employee_id: row
        for row in PreviousEmployerTaxInput.objects.filter(
            employee_id__in=employee_ids,
            company_id=run.company_id,
            tax_year=date_end.year,
            status=PreviousEmployerTaxInput.Status.CONFIRMED,
        ).order_by("employee_id", "pk")
    }
    contribution_totals = {
        row["employee_id"]: row["total"] or ZERO
        for row in PayslipLine.objects.filter(
            payslip_id__in=[slip.pk for slip in ytd_slips],
            line_group=PayslipLine.LineGroup.DEDUCTION,
            contribution_category__in={"employment", "pension"},
        ).order_by().values("employee_id").annotate(total=Sum("amount"))
    }
    occupational_rate = setting.biaya_jabatan_rate or Decimal("5")
    monthly_cap = setting.biaya_jabatan_monthly_cap or Decimal("500000")
    annual_cap = setting.biaya_jabatan_annualized_cap or Decimal("6000000")

    existing_summaries = {
        row.employee_id: row
        for row in IndonesiaAnnualTaxSummary.objects.select_for_update().filter(
            employee_id__in=[slip.employee_id for slip in final_slips],
            company_id=run.company_id,
            tax_year=date_end.year,
        )
    }
    IndonesiaAnnualTaxSummary.objects.bulk_create([
        IndonesiaAnnualTaxSummary(
            employee_id=slip.employee_id,
            company_id=run.company_id,
            tax_year=date_end.year,
        )
        for slip in final_slips
        if slip.employee_id not in existing_summaries
    ])
    summaries_by_employee = {
        row.employee_id: row
        for row in IndonesiaAnnualTaxSummary.objects.filter(
            employee_id__in=[slip.employee_id for slip in final_slips],
            company_id=run.company_id,
            tax_year=date_end.year,
        )
    }

    summaries = []
    source_pairs = []
    correction_lines = []
    gross_up_payslip_ids = []
    affected_payslip_ids = [slip.pk for slip in final_slips]
    finalized_at = timezone.now()
    for final_slip in final_slips:
        reason = candidate_reason.get(final_slip.employee_id)
        profile = profiles.get(final_slip.employee_id)
        if profile is None or not profile.ptkp_id:
            raise ValidationError(
                f"Complete the Indonesia tax profile and PTKP for {final_slip.employee.name}."
            )
        sources = slips_by_employee[final_slip.employee_id]
        current_income = sum((snapshots[slip.pk].taxable_bruto for slip in sources if slip.pk in snapshots), ZERO)
        paid_before = sum((
            snapshots[slip.pk].tax_amount
            for slip in sources
            if slip.pk != final_slip.pk and slip.pk in snapshots
        ), ZERO)
        previous = previous_inputs.get(final_slip.employee_id)
        previous_income = previous.previous_net_income if previous else ZERO
        previous_tax = previous.previous_tax_withheld if previous else ZERO
        months_count = date_end.month if reason == "contract_end" else 12
        occupational_expense = Decimal(round(float(min(
            current_income * occupational_rate / Decimal("100"),
            monthly_cap * months_count,
            annual_cap,
        ))))
        deductible_contributions = Decimal(round(float(contribution_totals.get(final_slip.employee_id, ZERO))))
        fiscal_deduction = occupational_expense + deductible_contributions
        ptkp_amount = Decimal(round(float(profile.ptkp.amount * months_count / 12)))
        net_fiscal = max(ZERO, current_income - fiscal_deduction + previous_income)
        pkp = max(ZERO, (net_fiscal - ptkp_amount) // Decimal("1000") * Decimal("1000"))
        final_due = _progressive_tax(pkp, brackets)
        correction = final_due - paid_before - previous_tax

        summary = summaries_by_employee[final_slip.employee_id]
        summary.status = IndonesiaAnnualTaxSummary.Status.FINALIZED
        summary.previous_employer_input = previous
        summary.current_employer_income = current_income
        summary.current_employer_tax_withheld = paid_before + correction
        summary.previous_employer_net_income = previous_income
        summary.previous_employer_tax_withheld = previous_tax
        summary.total_income = current_income + previous_income
        summary.total_tax_withheld = paid_before + correction + previous_tax
        summary.ptkp_status_snapshot = profile.ptkp.name
        summary.ptkp_amount_snapshot = ptkp_amount
        summary.months_count = months_count
        summary.gross_total = current_income + previous_income
        summary.fiscal_deduction_total = fiscal_deduction
        summary.occupational_expense_total = occupational_expense
        summary.deductible_contribution_total = deductible_contributions
        summary.net_fiscal_income = net_fiscal
        summary.pkp_amount = pkp
        summary.final_tax_due = final_due
        summary.current_tax_paid_before_final = paid_before
        summary.final_period_tax_correction = correction
        summary.tax_overpayment = abs(correction) if correction < 0 else ZERO
        summary.final_tax_reason = reason
        summary.finalized_at = finalized_at
        summary.computation_snapshot = {
            "current_income": str(current_income),
            "previous_net_income": str(previous_income),
            "previous_tax_withheld": str(previous_tax),
            "occupational_expense": str(occupational_expense),
            "deductible_contributions": str(deductible_contributions),
            "months_count": months_count,
            "ptkp_amount": str(ptkp_amount),
            "pkp": str(pkp),
            "final_tax_due": str(final_due),
            "tax_paid_before_final": str(paid_before),
            "final_period_tax_correction": str(correction),
        }
        summary.updated_at = finalized_at
        summaries.append(summary)
        source_pairs.extend((summary, slip) for slip in sources)

        if profile.tax_calculation_method == EmployeeIndonesiaTaxProfile.TaxCalculationMethod.GROSS_UP:
            gross_up_payslip_ids.append(final_slip.pk)
            prior_allowance = sum((
                snapshots[slip.pk].tax_allowance
                for slip in sources
                if slip.pk != final_slip.pk and slip.pk in snapshots
            ), ZERO)
            allowance_adjustment = final_due - prior_allowance
            allowance_component = components.get(TAX_ALLOWANCE_FINAL_ADJUSTMENT_CODE)
            if allowance_adjustment and allowance_component:
                correction_lines.append(PayslipLine(
                    payslip=final_slip,
                    employee=final_slip.employee,
                    salary_component=allowance_component,
                    sequence=9010,
                    component_code=allowance_component.code,
                    name=allowance_component.name,
                    line_group=(
                        PayslipLine.LineGroup.EARNING if allowance_adjustment >= 0
                        else PayslipLine.LineGroup.DEDUCTION
                    ),
                    component_category=SalaryComponent.Category.TAX,
                    payslip_category=(
                        SalaryComponent.PayslipCategory.INCOME if allowance_adjustment >= 0
                        else SalaryComponent.PayslipCategory.DEDUCTION
                    ),
                    source_model=IndonesiaAnnualTaxSummary._meta.label_lower,
                    source_id=summary.pk,
                    amount=abs(allowance_adjustment),
                    currency=final_slip.currency,
                    calculation_trace={"annual_tax_summary_id": summary.pk},
                ))
        if correction:
            correction_component = components[PPH21_FINAL_CORRECTION_CODE]
            correction_lines.append(PayslipLine(
                payslip=final_slip,
                employee=final_slip.employee,
                salary_component=correction_component,
                sequence=9020,
                component_code=correction_component.code,
                name=correction_component.name,
                line_group=PayslipLine.LineGroup.TAX,
                component_category=SalaryComponent.Category.TAX,
                payslip_category=SalaryComponent.PayslipCategory.DEDUCTION,
                source_model=IndonesiaAnnualTaxSummary._meta.label_lower,
                source_id=summary.pk,
                amount=correction,
                currency=final_slip.currency,
                calculation_trace={"annual_tax_summary_id": summary.pk},
            ))

    summary_fields = [
        "status", "previous_employer_input", "current_employer_income",
        "current_employer_tax_withheld", "previous_employer_net_income",
        "previous_employer_tax_withheld", "total_income", "total_tax_withheld",
        "ptkp_status_snapshot", "ptkp_amount_snapshot", "months_count", "gross_total",
        "fiscal_deduction_total", "occupational_expense_total",
        "deductible_contribution_total", "net_fiscal_income", "pkp_amount",
        "final_tax_due", "current_tax_paid_before_final", "final_period_tax_correction",
        "tax_overpayment", "final_tax_reason", "finalized_at", "computation_snapshot", "updated_at",
    ]
    IndonesiaAnnualTaxSummary.objects.bulk_update(summaries, summary_fields)
    source_through = IndonesiaAnnualTaxSummary.source_payslips.through
    source_field = IndonesiaAnnualTaxSummary.source_payslips.field.m2m_field_name()
    target_field = IndonesiaAnnualTaxSummary.source_payslips.field.m2m_reverse_field_name()
    source_through.objects.filter(**{f"{source_field}_id__in": [summary.pk for summary in summaries]}).delete()
    source_through.objects.bulk_create([
        source_through(**{
            f"{source_field}_id": summary.pk,
            f"{target_field}_id": slip.pk,
        })
        for summary, slip in source_pairs
    ])

    PayslipLine.objects.filter(
        payslip_id__in=affected_payslip_ids,
        component_code__in={PPH21_TER_CODE, PPH21_FINAL_CORRECTION_CODE},
    ).delete()
    if gross_up_payslip_ids:
        PayslipLine.objects.filter(
            payslip_id__in=gross_up_payslip_ids,
            component_code__in={PPH21_TER_ALLOWANCE_CODE, TAX_ALLOWANCE_FINAL_ADJUSTMENT_CODE},
        ).delete()
    PayslipLine.objects.bulk_create(correction_lines)
    _recompute_payslip_and_run_totals(run, affected_payslip_ids, update_run_totals=False)


def _annual_tax_settlement_config(run):
    setting = IndonesiaPayrollTaxSetting.objects.get(company_id=run.company_id)
    brackets = _active_progressive_brackets()
    components = {
        row.code: row
        for row in SalaryComponent.objects.filter(
            company_id=run.company_id,
            active=True,
            code__in={PPH21_FINAL_CORRECTION_CODE, TAX_ALLOWANCE_FINAL_ADJUSTMENT_CODE},
        )
    }
    if PPH21_FINAL_CORRECTION_CODE not in components:
        raise ValidationError("Missing active Indonesia component PPH21_FINAL_CORRECTION.")
    return setting, brackets, components


@transaction.atomic
def settle_indonesia_annual_tax(run):
    """Replace final-period TER with annual tax in bounded, transaction-safe batches."""
    if not run.final_run or not _enabled_for(run):
        return
    if run.status != PayrollRun.Status.SUBMITTED:
        raise ValidationError("Annual tax settlement requires a submitted Payroll Run.")

    date_start, date_end = payroll_run_dates(run)
    current_slips = (
        Payslip.objects.select_for_update(of=("self",))
        .filter(payroll_run=run)
        .select_related("employee", "contract")
        .order_by("pk")
    )
    last_pk = 0
    settlement_config = None
    processed = False
    while True:
        batch = list(
            current_slips.filter(pk__gt=last_pk)[:ANNUAL_SETTLEMENT_BATCH_SIZE]
        )
        if not batch:
            break
        last_pk = batch[-1].pk
        candidate_reason = {}
        candidates = []
        for slip in batch:
            reason = None
            if date_end.month == 12:
                reason = "december"
            elif (
                slip.contract_id
                and slip.contract.end_date
                and date_start <= slip.contract.end_date <= date_end
            ):
                reason = "contract_end"
            if reason is not None:
                candidate_reason[slip.employee_id] = reason
                candidates.append(slip)
        if not candidates:
            continue
        if settlement_config is None:
            settlement_config = _annual_tax_settlement_config(run)
        setting, brackets, components = settlement_config
        _settle_indonesia_annual_tax_batch(
            run,
            candidates,
            candidate_reason,
            date_end,
            setting,
            brackets,
            components,
        )
        processed = True

    if processed:
        _recompute_run_totals(run)


@transaction.atomic
def transition_previous_employer_tax(record, action, actor, request=None):
    del request
    entity = "indonesia-previous-employer-tax-inputs"
    if (
        not actor
        or not actor.is_authenticated
        or not actor.has_perm("gs_hr_id.change_previousemployertaxinput")
        or not can_hr_entity_action(actor, entity, "change")
    ):
        raise ValidationError("You are not authorized to update Previous Employer Income workflow.")
    row = PreviousEmployerTaxInput.objects.select_for_update().get(pk=record.pk)
    if action == "confirm" and row.status == PreviousEmployerTaxInput.Status.DRAFT:
        row.full_clean()
        row.status = PreviousEmployerTaxInput.Status.CONFIRMED
        row.confirmed_by = actor
        row.confirmed_at = timezone.now()
        row.save(update_fields=["status", "confirmed_by", "confirmed_at", "updated_at"])
    elif action == "cancel" and row.status == PreviousEmployerTaxInput.Status.CONFIRMED:
        row.status = PreviousEmployerTaxInput.Status.CANCELLED
        row.cancelled_by = actor
        row.cancelled_at = timezone.now()
        row.save(update_fields=["status", "cancelled_by", "cancelled_at", "updated_at"])
    elif action == "reset" and row.status == PreviousEmployerTaxInput.Status.CANCELLED:
        row.status = PreviousEmployerTaxInput.Status.DRAFT
        row.save(update_fields=["status", "updated_at"])
    else:
        raise ValidationError("That Previous Employer Tax transition is not available.")
    return row
