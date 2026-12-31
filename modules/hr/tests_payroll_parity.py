from datetime import date
from decimal import Decimal
from types import SimpleNamespace
from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.core.exceptions import ValidationError
from django.test import SimpleTestCase, TestCase

from core.models import Company, Employee

from .models import (
    EmployeeCategory,
    EmploymentContract,
    PayrollPeriod,
    PayrollPeriodLine,
    PayrollReportTemplate,
    PayrollRun,
    PayrollVariable,
    Payslip,
    PayslipLine,
    SalaryCategory,
    SalaryComponent,
    SalaryPackage,
    SalaryPackageLine,
    SalaryPayslipType,
)
from .payroll_engine import (
    SafeNamespace,
    _attendance_value,
    _category_values,
    evaluate_advanced_script,
    line_group,
    safe_formula,
)
from .payroll_forms import PayrollRunForm, PayrollVariableForm, SalaryComponentForm
from .payroll_documents import _render_payslip, generate_payslip_pdf_password
from .payroll_reports import PayrollReportForm
from .payroll_runs import _cohort, payroll_run_dates


class PayrollExpressionParityTests(SimpleTestCase):
    @patch("modules.hr.payroll_documents.secrets.randbelow", return_value=42)
    def test_generated_payslip_pdf_password_is_six_numeric_digits(self, _randbelow):
        password = generate_payslip_pdf_password()

        self.assertEqual(password, "000042")
        self.assertTrue(password.isdigit())

    def test_formula_builder_resolves_hmx_namespaces_and_functions(self):
        value = safe_formula(
            "IF(AND(CONTRACT.WAGE > 5000000, JOIN_MID_PERIOD == 0), "
            "COMPONENT.BASIC + TOTAL_BY_CATEGORY('ALLOWANCE') + ROUND(VARIABLE.OVERTIME, 2), 0)",
            {
                "CONTRACT": SafeNamespace(wage=Decimal("6000000")),
                "COMPONENT": SafeNamespace(basic=Decimal("5000000")),
                "CATEGORIES": SafeNamespace(allowance=Decimal("750000")),
                "VARIABLE": SafeNamespace(overtime=Decimal("125000.125")),
                "JOIN_MID_PERIOD": Decimal("0"),
            },
        )

        self.assertEqual(value, Decimal("5875000.13"))

    def test_formula_builder_is_attached_to_payroll_formula_fields(self):
        self.assertEqual(
            SalaryComponentForm().fields["formula"].widget.attrs["data-formula-builder"],
            "true",
        )
        self.assertEqual(
            PayrollVariableForm().fields["formula"].widget.attrs["data-formula-builder"],
            "true",
        )

    def test_formula_builder_blocks_python_execution(self):
        with self.assertRaises(ValidationError):
            safe_formula("__import__('os').system('id')", {})

    def test_advanced_script_matches_hmx_sandbox_contract(self):
        value = evaluate_advanced_script(
            "result = 0\n"
            "if CONTRACT.wage >= 5000000 and VARIABLE.WORK100 > 0:\n"
            "    result = COMPONENT.BASIC + VARIABLE.OVERTIME\n",
            {
                "CONTRACT": SafeNamespace(wage=Decimal("6000000")),
                "VARIABLE": SafeNamespace(work100=Decimal("20"), overtime=Decimal("125000")),
                "COMPONENT": SafeNamespace(basic=Decimal("5000000")),
            },
        )

        self.assertEqual(value, Decimal("5125000"))

    def test_advanced_script_rejects_calls_and_imports(self):
        self.assertEqual(evaluate_advanced_script("import os\nresult = 1", {}), Decimal("0"))
        self.assertEqual(evaluate_advanced_script("result = open('/tmp/x')", {}), Decimal("0"))

    def test_salary_category_totals_keep_deduction_amount_positive(self):
        category = SimpleNamespace(code="DEDUCTION")
        component = SimpleNamespace(
            salary_category_id=1,
            salary_category=category,
            category="deduction",
        )

        totals = _category_values([{
            "component": component,
            "line_group": "deduction",
            "amount": Decimal("250000"),
        }])

        self.assertEqual(totals["DEDUCTION"], Decimal("250000"))

    def test_thp_effect_follows_payslip_category_like_hmx(self):
        tax_income = SimpleNamespace(
            payslip_category=SalaryComponent.PayslipCategory.INCOME,
            category=SalaryComponent.Category.TAX,
            is_employer_borne=False,
        )
        tax_deduction = SimpleNamespace(
            payslip_category=SalaryComponent.PayslipCategory.DEDUCTION,
            category=SalaryComponent.Category.TAX,
            is_employer_borne=False,
        )
        employer_contribution = SimpleNamespace(
            payslip_category=SalaryComponent.PayslipCategory.INCOME,
            category=SalaryComponent.Category.CONTRIBUTION,
            is_employer_borne=False,
        )

        self.assertEqual(line_group(tax_income), "earning")
        self.assertEqual(line_group(tax_deduction), "deduction")
        self.assertEqual(line_group(employer_contribution), "contribution")


class PayrollAttendanceVariableParityTests(SimpleTestCase):
    @staticmethod
    def _run():
        period = SimpleNamespace(date_start=date(2026, 8, 1), date_end=date(2026, 8, 2))
        return SimpleNamespace(period_line_id=None, period=period)

    @staticmethod
    def _row(work_date, *, late_minutes, analysis_category):
        status = SimpleNamespace(analysis_category=analysis_category)
        status_line = SimpleNamespace(status_definition_id=1, status_definition=status)
        return SimpleNamespace(
            attendance_date=work_date,
            calculation=SimpleNamespace(late_minutes=late_minutes, break_minutes=0),
            status_lines=SimpleNamespace(all=lambda: [status_line]),
        )

    @staticmethod
    def _facts(rows):
        employee = SimpleNamespace(pk=1, department_record_id=None, job_position_id=None)
        return {
            "employees": {1: employee},
            "attendance": {1: rows},
            "contracts": {},
            "schedules": {},
            "holidays": set(),
            "leave": {},
            "policies": [],
            "policy_targets": {},
            "policy_errors": [],
            "late_tolerance_minutes": 0,
        }

    def test_numeric_attendance_sum_applies_category_filter_before_sum(self):
        work = self._row(date(2026, 8, 1), late_minutes=10, analysis_category="work")
        leave = self._row(date(2026, 8, 2), late_minutes=99, analysis_category="leave")
        variable = SimpleNamespace(
            period_reference=PayrollVariable.PeriodReference.PAYSLIP_RANGE,
            period_cutoff=PayrollVariable.PeriodCutoff.NONE,
            attendance_status_id=None,
            attendance_status_category="work",
            attendance_metric=PayrollVariable.AttendanceMetric.SUM_NUMERIC_FIELD,
            attendance_numeric_field="check_in_late_minutes",
            attendance_count_logic="",
        )

        value, trace = _attendance_value(variable, self._run(), self._facts([work, leave]), 1)

        self.assertEqual(value, Decimal("10"))
        self.assertEqual(trace["rows"], 1)

    def test_late_deduction_subtracts_company_tolerance_per_attendance_row(self):
        row = self._row(date(2026, 8, 1), late_minutes=20, analysis_category="work")
        brackets = [
            SimpleNamespace(pk=1, min_minutes=0, max_minutes=10, amount=Decimal("5000")),
            SimpleNamespace(pk=2, min_minutes=11, max_minutes=30, amount=Decimal("15000")),
        ]
        policy = SimpleNamespace(
            pk=1,
            effective_from=date(2026, 1, 1),
            effective_to=None,
            apply_to="all",
            ApplyTo=SimpleNamespace(ALL="all", DEPARTMENT="department", JOB="job"),
            policy_type="bracket",
            PolicyType=SimpleNamespace(INTERVAL="interval"),
            intervals=SimpleNamespace(all=lambda: []),
            brackets=SimpleNamespace(all=lambda: brackets),
        )
        variable = SimpleNamespace(
            period_reference=PayrollVariable.PeriodReference.PAYSLIP_RANGE,
            period_cutoff=PayrollVariable.PeriodCutoff.NONE,
            attendance_status_id=None,
            attendance_status_category="",
            attendance_metric=PayrollVariable.AttendanceMetric.LATE_DEDUCTION_AMOUNT,
            attendance_numeric_field="",
            attendance_count_logic="",
        )
        facts = self._facts([row])
        facts.update({
            "policies": [policy],
            "policy_targets": {1: {"departments": set(), "jobs": set(), "employees": set()}},
            "late_tolerance_minutes": 10,
        })

        value, trace = _attendance_value(variable, self._run(), facts, 1)

        self.assertEqual(value, Decimal("5000.00"))
        self.assertEqual(trace["rows"][0]["raw_late_minutes"], 20)
        self.assertEqual(trace["rows"][0]["effective_late_minutes"], 10)


class PayrollReportParityTests(TestCase):
    def test_yearly_report_ignores_month_selection(self):
        user = get_user_model().objects.create_superuser(
            username="payroll-report-parity",
            email="payroll-report-parity@example.test",
            password="test-password-123",
        )
        company = Company.objects.create(code="RPT", name="Payroll Report Company")
        period = PayrollPeriod.objects.create(
            company=company,
            name="Report 2026",
            date_start=date(2026, 1, 1),
            date_end=date(2026, 12, 31),
            cutoff_date=date(2026, 12, 20),
        )
        january = PayrollPeriodLine.objects.create(
            period=period,
            year=2026,
            month=1,
            date_start=date(2026, 1, 1),
            date_end=date(2026, 1, 31),
        )
        PayrollReportTemplate.objects.create(
            company=company,
            code="MONTHLY",
            name="Monthly Template",
        )

        form = PayrollReportForm(data={
            "company": company.pk,
            "report_type": "yearly",
            "period": period.pk,
            "period_line": january.pk,
            "component_source": "all",
            "states": ["generated"],
            "file_type": "xlsx",
        }, user=user)

        self.assertTrue(form.is_valid(), form.errors)
        self.assertIsNone(form.cleaned_data["period_line"])


class PayrollDocumentParityTests(TestCase):
    def test_printout_rejects_legacy_mixed_line_currencies(self):
        company = Company.objects.create(code="PDF", name="Payslip PDF Company", currency="IDR")
        employee = Employee.objects.create(
            company=company,
            employee_id="PDF-001",
            name="Payslip PDF Employee",
            join_date=date(2026, 1, 1),
        )
        payslip = Payslip.objects.create(
            employee=employee,
            number="PDF-PAYSLIP-001",
            period_start=date(2026, 1, 1),
            period_end=date(2026, 1, 31),
            currency="IDR",
            status=Payslip.Status.GENERATED,
        )
        line = PayslipLine.objects.create(
            payslip=payslip,
            employee=employee,
            component_code="BASIC",
            name="Basic Salary",
            line_group=PayslipLine.LineGroup.EARNING,
            amount=Decimal("5000000"),
            currency="IDR",
        )
        PayslipLine.objects.filter(pk=line.pk).update(currency="USD")

        with self.assertRaisesMessage(
            ValidationError,
            "Every printable payslip line must use the payslip snapshot currency.",
        ):
            _render_payslip(payslip)


class PayrollConfigurationParityTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.company = Company.objects.create(code="PAY", name="Payroll Company")
        cls.other_company = Company.objects.create(code="OTH", name="Other Company")
        cls.period = PayrollPeriod.objects.create(
            company=cls.company,
            name="Payroll 2026",
            code="PAY-2026",
            date_start=date(2026, 1, 1),
            date_end=date(2026, 12, 31),
            cutoff_date=date(2026, 12, 20),
            status=PayrollPeriod.Status.OPEN,
        )
        cls.january = PayrollPeriodLine.objects.create(
            period=cls.period,
            year=2026,
            month=1,
            date_start=date(2026, 1, 1),
            date_end=date(2026, 1, 31),
            status=PayrollPeriodLine.Status.OPEN,
        )
        cls.february = PayrollPeriodLine.objects.create(
            period=cls.period,
            year=2026,
            month=2,
            date_start=date(2026, 2, 1),
            date_end=date(2026, 2, 28),
            status=PayrollPeriodLine.Status.OPEN,
        )
        cls.standard_type, _ = SalaryPayslipType.objects.get_or_create(
            code="STANDARD",
            defaults={"name": "Standard"},
        )
        cls.flexible_type, _ = SalaryPayslipType.objects.get_or_create(
            code="FLEXIBLE",
            defaults={"name": "Flexible Payslip", "is_flexible": True},
        )
        cls.tag = EmployeeCategory.objects.create(company=cls.company, code="OPS", name="Operations")
        cls.other_tag = EmployeeCategory.objects.create(
            company=cls.other_company,
            code="OPS",
            name="Other Operations",
        )
        cls.tagged_employee = Employee.objects.create(
            company=cls.company,
            employee_id="EMP-001",
            name="Tagged Employee",
            join_date=date(2025, 1, 1),
        )
        cls.tagged_employee.categories.add(cls.tag)
        cls.untagged_employee = Employee.objects.create(
            company=cls.company,
            employee_id="EMP-002",
            name="Untagged Employee",
            join_date=date(2025, 1, 1),
        )

    def test_payroll_variable_defaults_match_hmx(self):
        variable = PayrollVariable(company=self.company, code="WORKDAYS", name="Working Days")

        self.assertEqual(variable.source_type, PayrollVariable.SourceType.CALENDAR)
        self.assertEqual(variable.variable_kind, PayrollVariable.VariableKind.WORKED_DAY)
        self.assertEqual(variable.unit, PayrollVariable.Unit.DAYS)

    def test_monthly_period_line_is_the_authoritative_run_range(self):
        run = PayrollRun(
            company=self.company,
            period=self.period,
            period_line=self.february,
            number="RUN-FEB-2026",
        )

        self.assertEqual(payroll_run_dates(run), (date(2026, 2, 1), date(2026, 2, 28)))

    def test_employee_tag_scope_only_includes_matching_company_employee(self):
        run = PayrollRun.objects.create(
            company=self.company,
            period=self.period,
            period_line=self.january,
            number="RUN-TAG-2026",
            selection_mode=PayrollRun.SelectionMode.EMPLOYEE_TAG,
        )
        run.selected_employee_categories.add(self.tag)

        self.assertEqual(list(_cohort(run)), [self.tagged_employee])

    def test_salary_component_matrix_and_internal_type_are_consistent(self):
        deduction = SalaryComponent(
            company=self.company,
            code="LOAN",
            name="Loan Deduction",
            category=SalaryComponent.Category.DEDUCTION,
            payslip_category=SalaryComponent.PayslipCategory.INCOME,
        )
        with self.assertRaises(ValidationError):
            deduction.full_clean()

        deduction.payslip_category = SalaryComponent.PayslipCategory.DEDUCTION
        deduction.full_clean()
        deduction.save()
        self.assertEqual(deduction.component_type, SalaryComponent.ComponentType.DEDUCTION)

    def test_salary_category_tokens_report_the_actual_expression_field(self):
        SalaryCategory.objects.create(code="ALLOWANCE", name="Allowance")
        component = SalaryComponent(
            company=self.company,
            code="SAFE",
            name="Safe Component",
            category=SalaryComponent.Category.ALLOWANCE,
            condition_expression="CATEGORIES.UNKNOWN > 0",
            apply_on=SalaryComponent.ApplyOn.CONDITION,
        )

        with self.assertRaises(ValidationError) as caught:
            component.full_clean()

        self.assertIn("condition_expression", caught.exception.message_dict)
        self.assertNotIn("formula", caught.exception.message_dict)

    def test_package_dependency_must_appear_earlier(self):
        base = SalaryComponent.objects.create(
            company=self.company,
            code="BASIC",
            name="Basic Salary",
            category=SalaryComponent.Category.BASIC,
        )
        percentage = SalaryComponent.objects.create(
            company=self.company,
            code="ALLOWANCE_PCT",
            name="Percentage Allowance",
            computation_mode=SalaryComponent.ComputationMode.PERCENTAGE,
            percentage=Decimal("10"),
            percentage_base_component=base,
        )
        package = SalaryPackage.objects.create(
            company=self.company,
            code="STANDARD",
            name="Standard Package",
        )
        SalaryPackageLine.objects.create(salary_package=package, sequence=20, component=base)
        invalid_line = SalaryPackageLine(
            salary_package=package,
            sequence=10,
            component=percentage,
        )

        with self.assertRaises(ValidationError):
            invalid_line.full_clean()

        valid_line = SalaryPackageLine(
            salary_package=package,
            sequence=30,
            component=percentage,
        )
        valid_line.full_clean()

    def test_salary_package_company_can_change_before_transaction_use(self):
        package = SalaryPackage.objects.create(
            company=self.company,
            code="REASSIGNABLE",
            name="Reassignable Company Package",
        )

        package.company = self.other_company
        package.save()

        package.refresh_from_db()
        self.assertEqual(package.company, self.other_company)

    def test_salary_package_company_cannot_change_after_contract_use(self):
        package = SalaryPackage.objects.create(
            company=self.company,
            code="CONTRACT_PACKAGE",
            name="Contract Package",
        )
        EmploymentContract.objects.create(
            employee=self.tagged_employee,
            company=self.company,
            salary_package=package,
            contract_type=EmploymentContract.ContractType.PERMANENT,
            start_date=date(2026, 1, 1),
        )

        package.company = self.other_company
        with self.assertRaisesMessage(ValidationError, "already used"):
            package.save()

        package.refresh_from_db()
        self.assertEqual(package.company, self.company)

    def test_salary_component_company_can_change_before_transaction_use(self):
        component = SalaryComponent.objects.create(
            company=self.company,
            code="REASSIGNABLE_COMPONENT",
            name="Reassignable Component",
        )

        component.company = self.other_company
        component.save()

        component.refresh_from_db()
        self.assertEqual(component.company, self.other_company)

    def test_salary_component_company_cannot_change_after_payslip_line_use(self):
        component = SalaryComponent.objects.create(
            company=self.company,
            code="USED_IN_PAYSLIP",
            name="Used In Payslip",
        )
        payslip = Payslip.objects.create(
            employee=self.tagged_employee,
            number="PS-GUARD-001",
            period_start=date(2026, 1, 1),
            period_end=date(2026, 1, 31),
        )
        PayslipLine.objects.create(
            payslip=payslip,
            employee=self.tagged_employee,
            salary_component=component,
            component_code=component.code,
            name=component.name,
            line_group=PayslipLine.LineGroup.EARNING,
        )

        component.company = self.other_company
        with self.assertRaisesMessage(ValidationError, "already used"):
            component.save()

        component.refresh_from_db()
        self.assertEqual(component.company, self.company)

    def test_salary_package_rejects_inactive_components(self):
        component = SalaryComponent.objects.create(
            company=self.company,
            code="INACTIVE",
            name="Inactive Component",
            active=False,
        )
        package = SalaryPackage.objects.create(
            company=self.company,
            code="ACTIVE_ONLY",
            name="Active Components Only",
        )

        with self.assertRaises(ValidationError):
            SalaryPackageLine.objects.create(
                salary_package=package,
                sequence=10,
                component=component,
            )

        self.assertFalse(package.lines.exists())

    def test_saved_package_dependency_cannot_be_reordered_or_removed(self):
        base = SalaryComponent.objects.create(
            company=self.company,
            code="ORDER_BASE",
            name="Ordered Base",
            category=SalaryComponent.Category.BASIC,
        )
        percentage = SalaryComponent.objects.create(
            company=self.company,
            code="ORDER_ALLOWANCE",
            name="Ordered Allowance",
            computation_mode=SalaryComponent.ComputationMode.PERCENTAGE,
            percentage=Decimal("10"),
            percentage_base_component=base,
        )
        package = SalaryPackage.objects.create(
            company=self.company,
            code="ORDERED",
            name="Ordered Package",
        )
        base_line = SalaryPackageLine.objects.create(
            salary_package=package,
            sequence=10,
            component=base,
        )
        SalaryPackageLine.objects.create(
            salary_package=package,
            sequence=20,
            component=percentage,
        )

        base_line.sequence = 30
        with self.assertRaises(ValidationError):
            base_line.save()
        base_line.refresh_from_db()
        self.assertEqual(base_line.sequence, 10)

        base_line_pk = base_line.pk
        with self.assertRaises(ValidationError):
            base_line.delete()
        self.assertTrue(SalaryPackageLine.objects.filter(pk=base_line_pk).exists())

    def test_component_formula_change_revalidates_existing_packages(self):
        base = SalaryComponent.objects.create(
            company=self.company,
            code="FORMULA_BASE",
            name="Formula Base",
            category=SalaryComponent.Category.BASIC,
        )
        formula = SalaryComponent.objects.create(
            company=self.company,
            code="FORMULA_ALLOWANCE",
            name="Formula Allowance",
            computation_mode=SalaryComponent.ComputationMode.FORMULA,
            formula="COMPONENT.FORMULA_BASE * 0.1",
        )
        package = SalaryPackage.objects.create(
            company=self.company,
            code="FORMULA_PACKAGE",
            name="Formula Package",
        )
        SalaryPackageLine.objects.create(
            salary_package=package,
            sequence=10,
            component=base,
        )
        SalaryPackageLine.objects.create(
            salary_package=package,
            sequence=20,
            component=formula,
        )

        formula.formula = "COMPONENT.MISSING_BASE * 0.1"
        with self.assertRaises(ValidationError):
            formula.save()

        formula.refresh_from_db()
        self.assertEqual(formula.formula, "COMPONENT.FORMULA_BASE * 0.1")

    def test_payroll_run_form_uses_one_final_computation_toggle_per_type(self):
        base_data = {
            "company": self.company.pk,
            "period": self.period.pk,
            "period_line": self.january.pk,
            "number": "RUN-FORM-2026",
            "currency": "IDR",
            "selection_mode": PayrollRun.SelectionMode.ALL,
        }
        flexible = PayrollRunForm(data={
            **base_data,
            "payslip_type": self.flexible_type.pk,
            "final_run": "on",
        })
        self.assertFalse(flexible.is_valid())
        self.assertIn("final_run", flexible.errors)

        standard = PayrollRunForm(data={
            **base_data,
            "number": "RUN-FORM-STANDARD-2026",
            "payslip_type": self.standard_type.pk,
            "is_final_computation": "on",
        })
        self.assertFalse(standard.is_valid())
        self.assertIn("is_final_computation", standard.errors)

        flexible_ids = flexible.fields["payslip_type"].widget.attrs["data-flexible-payslip-type-ids"]
        self.assertIn(str(self.flexible_type.pk), flexible_ids.split(","))
