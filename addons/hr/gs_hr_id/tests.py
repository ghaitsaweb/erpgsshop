from decimal import Decimal
from copy import deepcopy
from datetime import timedelta
from types import SimpleNamespace

from django.core.exceptions import ValidationError
from django.test import SimpleTestCase, TestCase
from django.utils import timezone

from core.models import Company, Employee
from modules.hr.models import PayrollPeriod, PayrollRun, Payslip, PayslipLine, SalaryComponent

from .models import (
    PayslipNaturaSnapshot,
    SalaryComponentIndonesiaTaxMapping,
    TaxDocument,
    TaxFacility,
    TaxKPP,
    TaxNaturaCategory,
    TaxObjectCode,
    TaxPTKPDaily,
    TaxSPTCategory,
    TaxSPTType,
)
from .seed_data import PROGRESSIVE_BRACKETS, PTKP_DAILY_RANGES, TER_BANDS
from .services import (
    _apply_indonesia_component_mappings,
    _gross_up_tax,
    _lookup_rate,
    _mixed_tax,
    _progressive_tax,
    _taxable_incomes,
    create_indonesia_tax_snapshots,
)


def _rates(category):
    lower = Decimal("0")
    rows = []
    for pk, (upper, rate) in enumerate(TER_BANDS[category], start=1):
        rows.append({
            "pk": pk,
            "bruto_income_from": lower,
            "bruto_income_to": Decimal(upper) if upper is not None else None,
            "ter_rate": Decimal(rate),
        })
        if upper is not None:
            lower = Decimal(upper)
    return rows


class IndonesiaTERCalculationTests(SimpleTestCase):
    def test_official_rate_tables_are_complete_and_contiguous(self):
        self.assertEqual({key: len(value) for key, value in TER_BANDS.items()}, {"A": 44, "B": 40, "C": 41})
        for category in TER_BANDS:
            rows = _rates(category)
            self.assertEqual(rows[0]["bruto_income_from"], Decimal("0"))
            self.assertIsNone(rows[-1]["bruto_income_to"])
            for previous, current in zip(rows, rows[1:]):
                self.assertEqual(previous["bruto_income_to"], current["bruto_income_from"])

    def test_hmx_half_open_boundary_selects_the_next_rate(self):
        rate = _lookup_rate(_rates("A"), Decimal("5400000"))
        self.assertEqual(rate["ter_rate"], Decimal("0.25"))

    def test_category_a_high_income_bands_do_not_have_hmx_seed_gap(self):
        self.assertEqual(_lookup_rate(_rates("A"), Decimal("100000000"))["ter_rate"], Decimal("24"))
        self.assertEqual(_lookup_rate(_rates("A"), Decimal("1000000000"))["ter_rate"], Decimal("33"))

    def test_gross_up_matches_hmx_iteration_contract(self):
        rates = [{
            "pk": 1,
            "bruto_income_from": Decimal("0"),
            "bruto_income_to": None,
            "ter_rate": Decimal("10"),
        }]
        allowance, tax_amount, _rate, taxable_bruto = _gross_up_tax(Decimal("1000"), rates)
        self.assertEqual((allowance, tax_amount, taxable_bruto), (Decimal("111"), Decimal("111"), Decimal("1111")))

    def test_mix_only_gross_up_bucket_receives_allowance(self):
        rates = [{
            "pk": 1,
            "bruto_income_from": Decimal("0"),
            "bruto_income_to": None,
            "ter_rate": Decimal("10"),
        }]
        allowance, tax_amount, _rate, taxable_bruto, _initial, employee_tax = _mixed_tax(
            Decimal("1000"),
            Decimal("1000"),
            rates,
        )
        self.assertEqual(employee_tax, Decimal("100"))
        self.assertEqual(allowance, Decimal("111"))
        self.assertEqual(tax_amount, Decimal("211"))
        self.assertEqual(taxable_bruto, Decimal("2111"))


class IndonesiaAnnualTaxCalculationTests(SimpleTestCase):
    @staticmethod
    def _brackets():
        return [
            SimpleNamespace(
                income_start=Decimal(income_start),
                income_end=Decimal(income_end) if income_end is not None else None,
                tax_rate=Decimal(rate),
            )
            for income_start, income_end, rate, _penalty_rate in PROGRESSIVE_BRACKETS
        ]

    def test_official_progressive_brackets_are_contiguous_and_open_ended(self):
        self.assertEqual(len(PROGRESSIVE_BRACKETS), 5)
        self.assertEqual(PROGRESSIVE_BRACKETS[0][0], "0")
        self.assertIsNone(PROGRESSIVE_BRACKETS[-1][1])
        for previous, current in zip(PROGRESSIVE_BRACKETS, PROGRESSIVE_BRACKETS[1:]):
            self.assertEqual(previous[1], current[0])

    def test_progressive_tax_for_one_hundred_million_pkp(self):
        self.assertEqual(
            _progressive_tax(Decimal("100000000"), self._brackets()),
            Decimal("9000000"),
        )

    def test_progressive_tax_uses_all_five_bands(self):
        self.assertEqual(
            _progressive_tax(Decimal("6000000000"), self._brackets()),
            Decimal("1794000000"),
        )


class IndonesiaTaxReferenceValidationTests(SimpleTestCase):
    def test_tax_object_code_display_matches_hmx(self):
        row = TaxObjectCode(
            tax_object_code="21-100-01",
            tax_object_name="Pegawai Tetap",
            deemed=Decimal("100"),
            tarif="TER",
        )

        row.clean()

        self.assertEqual(str(row), "21-100-01 - Pegawai Tetap")

    def test_tax_object_code_rejects_invalid_deemed_percentage(self):
        row = TaxObjectCode(
            tax_object_code="21-100-01",
            tax_object_name="Pegawai Tetap",
            deemed=Decimal("101"),
            tarif="TER",
        )

        with self.assertRaises(ValidationError):
            row.clean()

    def test_seeded_tax_facility_and_document_require_hmx_fields(self):
        with self.assertRaises(ValidationError):
            TaxFacility(name="   ").clean()
        with self.assertRaises(ValidationError):
            TaxDocument(name="Form 1721 A1", document_reference="").clean()

    def test_kpp_requires_company_name_and_address(self):
        with self.assertRaises(ValidationError) as caught:
            TaxKPP(name="", address="").clean()

        self.assertEqual(
            set(caught.exception.message_dict),
            {"company", "name", "address"},
        )


class IndonesiaDailyPTKPTests(SimpleTestCase):
    def test_seed_rows_match_hmx(self):
        self.assertEqual(
            PTKP_DAILY_RANGES,
            (
                ("450000", "0", "450000", "0", "0"),
                ("450000", "450001", "2500000", "0.5", "0.5"),
            ),
        )

    def test_string_representation_matches_hmx(self):
        row = TaxPTKPDaily(
            daily_income_ptkp=450000,
            cumulative_income_start=Decimal("450001"),
            cumulative_income_end=Decimal("2500000"),
            tax_rate=Decimal("0.5"),
            tax_penalty_rate=Decimal("0.5"),
        )

        self.assertEqual(str(row), "450,001 - 2,500,000")

    def test_invalid_values_fail_before_overlap_query(self):
        row = TaxPTKPDaily(
            daily_income_ptkp=-1,
            cumulative_income_start=Decimal("10"),
            cumulative_income_end=Decimal("10"),
            tax_rate=Decimal("101"),
            tax_penalty_rate=Decimal("1"),
        )

        with self.assertRaises(ValidationError) as caught:
            row.clean()

        self.assertEqual(
            set(caught.exception.message_dict),
            {"daily_income_ptkp", "cumulative_income_end", "tax_rate", "tax_penalty_rate"},
        )


class IndonesiaSPTNaturaTests(TestCase):
    def setUp(self):
        self.company = Company.objects.create(code="IDN", name="Indonesia Natura", currency="IDR")
        self.employee = Employee.objects.create(
            company=self.company,
            employee_id="IDN-001",
            name="Natura Employee",
            join_date=timezone.localdate(),
        )
        start = timezone.localdate().replace(day=1)
        self.period = PayrollPeriod.objects.create(
            company=self.company,
            name="Natura Period",
            code="NATURA-PERIOD",
            date_start=start,
            date_end=start + timedelta(days=27),
            cutoff_date=start + timedelta(days=27),
            status=PayrollPeriod.Status.OPEN,
        )
        self.run = PayrollRun.objects.create(
            company=self.company,
            period=self.period,
            number="IDN-NATURA-001",
            final_run=True,
        )
        self.basic = SalaryComponent.objects.create(
            company=self.company,
            code="BASIC_NATURA",
            name="Basic Natura Test",
            component_type=SalaryComponent.ComponentType.EARNING,
            category=SalaryComponent.Category.BASIC,
            taxable=True,
            default_amount=Decimal("1000"),
            sequence=10,
        )
        self.natura_a = self._component("NATURA_A", "1500", 20)
        self.natura_b = self._component("NATURA_B", "1000", 30)
        self.spt_type = TaxSPTType.objects.create(name="1721 A1 TEST")
        self.spt_category = TaxSPTCategory.objects.create(
            spt_type=self.spt_type,
            name="Natura / Kenikmatan Test",
        )
        self.natura_category = TaxNaturaCategory.objects.create(
            code="NATURA_TEST",
            name="Natura Test",
            tax_treatment=TaxNaturaCategory.TaxTreatment.PARTIALLY_TAXABLE,
            limit_period=TaxNaturaCategory.LimitPeriod.MONTHLY,
            maximum_non_taxable_amount=Decimal("2000"),
        )
        for component in (self.natura_a, self.natura_b):
            SalaryComponentIndonesiaTaxMapping.objects.create(
                component=component,
                spt_category=self.spt_category,
                is_natura=True,
                natura_category=self.natura_category,
            )

    def _component(self, code, amount, sequence):
        return SalaryComponent.objects.create(
            company=self.company,
            code=code,
            name=code.replace("-", " ").title(),
            component_type=SalaryComponent.ComponentType.EARNING,
            category=SalaryComponent.Category.ALLOWANCE,
            payslip_category=SalaryComponent.PayslipCategory.INCOME,
            computation_mode=SalaryComponent.ComputationMode.FIXED,
            taxable=True,
            default_amount=Decimal(amount),
            sequence=sequence,
        )

    @staticmethod
    def _line(component, amount):
        return {
            "component": component,
            "sequence": component.sequence,
            "component_code": component.code,
            "name": component.name,
            "line_group": PayslipLine.LineGroup.EARNING,
            "component_category": component.category,
            "payslip_category": component.payslip_category,
            "contribution_category": component.contribution_category,
            "show_on_printout": True,
            "is_employer_borne": False,
            "source_model": "test.natura",
            "source_id": component.pk,
            "quantity": Decimal("1"),
            "rate": Decimal("1"),
            "amount": Decimal(amount),
            "calculation_trace": {},
        }

    def _results(self, employee_ids):
        template = {
            "components": [
                self._line(self.basic, "1000"),
                self._line(self.natura_a, "1500"),
                self._line(self.natura_b, "1000"),
            ],
            "issues": [],
        }
        return {employee_id: deepcopy(template) for employee_id in employee_ids}

    def test_spt_code_and_natura_mapping_validation_match_hmx_contract(self):
        self.assertEqual(TaxSPTType.format_code("1721 A-1/2"), "1721_A1_2")
        self.assertEqual(TaxSPTCategory.format_code("PPh21 Dipotong"), "PPH21_DIPOTONG")
        self.natura_a.computation_mode = SalaryComponent.ComputationMode.PERCENTAGE
        mapping = SalaryComponentIndonesiaTaxMapping.objects.get(component=self.natura_a)
        mapping.component = self.natura_a
        with self.assertRaises(ValidationError):
            mapping.clean()

    def test_natura_limit_is_consumed_in_component_order_and_reduces_taxable_bruto(self):
        results = self._results([self.employee.pk])
        _apply_indonesia_component_mappings(self.run, [self.employee.pk], results)

        snapshots = [
            row["calculation_trace"]["natura"]
            for row in results[self.employee.pk]["components"]
            if "natura" in row["calculation_trace"]
        ]
        self.assertEqual(
            [(row["exempt_amount"], row["taxable_amount"]) for row in snapshots],
            [("1500.00", "0.00"), ("500.00", "500.00")],
        )
        gross, gross_up = _taxable_incomes(results[self.employee.pk]["components"])
        self.assertEqual(gross, Decimal("1500.00"))
        self.assertEqual(gross_up, Decimal("0"))

    def test_natura_mapping_query_count_does_not_grow_with_employee_batch(self):
        with self.assertNumQueries(2):
            _apply_indonesia_component_mappings(self.run, [1], self._results([1]))
        employee_ids = list(range(1, 21))
        with self.assertNumQueries(2):
            _apply_indonesia_component_mappings(self.run, employee_ids, self._results(employee_ids))

    def test_generated_natura_snapshot_is_immutable(self):
        results = self._results([self.employee.pk])
        _apply_indonesia_component_mappings(self.run, [self.employee.pk], results)
        payslip = Payslip.objects.create(
            employee=self.employee,
            payroll_run=self.run,
            company=self.company,
            number="PS-NATURA-001",
            period_start=self.period.date_start,
            period_end=self.period.date_end,
            currency="IDR",
            final_run=True,
            is_final_computation=True,
            status=Payslip.Status.GENERATED,
        )
        component_lines = []
        for row in results[self.employee.pk]["components"]:
            component_lines.append(PayslipLine.objects.create(
                payslip=payslip,
                employee=self.employee,
                salary_component=row["component"],
                sequence=row["sequence"],
                component_code=row["component_code"],
                name=row["name"],
                line_group=row["line_group"],
                component_category=row["component_category"],
                payslip_category=row["payslip_category"],
                contribution_category=row["contribution_category"],
                source_model=row["source_model"],
                source_id=row["source_id"],
                amount=row["amount"],
                currency="IDR",
                calculation_trace=row["calculation_trace"],
            ))

        create_indonesia_tax_snapshots(self.run, [payslip], component_lines)

        snapshots = list(PayslipNaturaSnapshot.objects.filter(employee=self.employee))
        self.assertEqual(len(snapshots), 2)
        self.assertEqual(sum((row.taxable_amount for row in snapshots), Decimal("0")), Decimal("500"))
        snapshots[0].gross_amount = Decimal("999")
        with self.assertRaises(ValidationError):
            snapshots[0].save()
