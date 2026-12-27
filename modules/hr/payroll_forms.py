"""Forms with cross-row validation for payroll configuration masters."""

from datetime import date

from django import forms
from django.db.models import Q

from core.forms import StyledModelForm

from .models import AttendanceLateDeductionPolicy, PayrollRun, PayrollVariable, SalaryCategory, SalaryComponent


class SalaryComponentForm(StyledModelForm):
    class Meta:
        model = SalaryComponent
        fields = [
            "company", "code", "name", "description", "sequence", "category",
            "payslip_category", "source_type", "salary_category", "localization_country", "localization_code",
            "payslip_types", "apply_on", "employee_categories", "departments", "job_positions",
            "contracts", "condition_expression", "computation_mode", "default_amount", "percentage",
            "percentage_base_component", "payroll_variable", "formula", "advanced_script",
            "show_on_payslip_printout", "computed_component", "exclude_from_thp", "taxable",
            "tax_method", "include_in_contribution_base", "contribution_category",
            "is_employer_borne", "active",
        ]

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["formula"].widget.attrs.update({
            "data-formula-builder": "true",
            "data-formula-builder-kind": "salary-component",
        })

    def clean(self):
        cleaned = super().clean()
        company = cleaned.get("company")
        category = cleaned.get("category")
        if category and not cleaned.get("salary_category"):
            cleaned["salary_category"] = SalaryCategory.objects.filter(
                code=str(category).upper(),
                active=True,
            ).first()
        apply_on = cleaned.get("apply_on")
        target_fields = {
            SalaryComponent.ApplyOn.TAGS: "employee_categories",
            SalaryComponent.ApplyOn.DEPARTMENTS: "departments",
            SalaryComponent.ApplyOn.JOBS: "job_positions",
            SalaryComponent.ApplyOn.CONTRACTS: "contracts",
        }
        selected = {
            field_name: list(cleaned.get(field_name) or [])
            for field_name in target_fields.values()
        }
        required = target_fields.get(apply_on)
        if required and not selected[required]:
            self.add_error(required, "Select at least one target for this Apply On value.")
        for field_name, records in selected.items():
            if field_name != required and records:
                self.add_error(field_name, "Clear targets that do not match the selected Apply On value.")
            if company and any(record.company_id != company.pk for record in records):
                self.add_error(field_name, "Every applicability target must belong to the component company.")
        return cleaned


class PayrollVariableForm(StyledModelForm):
    configuration_summary = forms.CharField(
        label="Configuration Summary",
        required=False,
        disabled=True,
    )

    class Meta:
        model = PayrollVariable
        fields = [
            "company", "code", "name", "unit", "variable_kind", "sequence", "active",
            "visible_in_payslip", "configuration_summary", "description", "source_type",
            "calendar_metric", "period_reference", "period_cutoff",
            "attendance_metric", "attendance_numeric_field", "attendance_status",
            "attendance_status_category", "attendance_count_logic", "compare_against",
            "exclude_weekends", "exclude_public_holidays", "leave_metric", "leave_type",
            "auto_generate_from_leave_type_code", "overtime_metric", "formula", "query_label",
            "expected_result", "output_column", "fallback_value", "sql_query",
        ]
        labels = {
            "formula": "Safe Expression",
            "attendance_status": "Attendance Status",
            "leave_type": "Leave Type",
        }
        help_texts = {
            "formula": "Approved payroll functions only. ORM, imports, filesystem, network, and database writes are blocked.",
            "sql_query": "Single read-only SELECT statement. Runtime uses the controlled fallback until an approved SQL executor is configured.",
        }

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["code"].required = False
        self.fields["formula"].widget.attrs.update({
            "data-formula-builder": "true",
            "data-formula-builder-kind": "payroll-variable",
        })
        if self.instance and self.instance.pk:
            self.fields["configuration_summary"].initial = self.instance.configuration_summary

    def clean(self):
        cleaned = super().clean()
        company = cleaned.get("company")
        source_type = cleaned.get("source_type")
        leave_type = cleaned.get("leave_type")
        code = (cleaned.get("code") or "").strip()
        if not code:
            if (
                source_type == PayrollVariable.SourceType.LEAVE
                and cleaned.get("auto_generate_from_leave_type_code")
                and leave_type
            ):
                cleaned["code"] = f"LEAVE_{leave_type.code}"
            else:
                self.add_error("code", "Variable Code is required.")
        for field_name in ("attendance_status", "leave_type"):
            record = cleaned.get(field_name)
            if record and company and record.company_id != company.pk:
                self.add_error(field_name, f"{self.fields[field_name].label} must belong to the variable company.")
        return cleaned


class PayrollRunForm(StyledModelForm):
    class Meta:
        model = PayrollRun
        fields = [
            "company", "period", "period_line", "payslip_type", "salary_package", "number",
            "currency", "payment_date", "selection_mode", "selected_employees",
            "selected_departments", "selected_job_positions", "selected_employee_categories",
            "final_run", "is_final_computation", "pending_transaction_bypass",
            "pending_transaction_bypass_reason", "notes",
        ]

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        flexible_ids = self.fields["payslip_type"].queryset.filter(
            active=True,
            is_flexible=True,
        ).order_by().values_list("pk", flat=True)
        self.fields["payslip_type"].widget.attrs["data-flexible-payslip-type-ids"] = ",".join(
            str(pk) for pk in flexible_ids
        )

    def clean(self):
        cleaned = super().clean()
        company = cleaned.get("company")
        selection_mode = cleaned.get("selection_mode")
        target_fields = {
            PayrollRun.SelectionMode.EMPLOYEE: "selected_employees",
            PayrollRun.SelectionMode.DEPARTMENT: "selected_departments",
            PayrollRun.SelectionMode.JOB_POSITION: "selected_job_positions",
            PayrollRun.SelectionMode.EMPLOYEE_TAG: "selected_employee_categories",
        }
        selected = {
            field_name: list(cleaned.get(field_name) or [])
            for field_name in target_fields.values()
        }
        required = target_fields.get(selection_mode)
        if required and not selected[required]:
            self.add_error(required, "Select at least one target for this Selection Mode.")
        for field_name, records in selected.items():
            if field_name != required and records:
                self.add_error(field_name, "Clear targets that do not match the selected Selection Mode.")
            if company and any(record.company_id != company.pk for record in records):
                self.add_error(field_name, "Every selected target must belong to the payroll company.")
        payslip_type = cleaned.get("payslip_type")
        if payslip_type:
            if payslip_type.is_flexible and cleaned.get("final_run"):
                self.add_error("final_run", "Flexible Payroll uses Final Computation instead of Final Run.")
            if not payslip_type.is_flexible and cleaned.get("is_final_computation"):
                self.add_error("is_final_computation", "Final Computation is only available for Flexible Payroll.")
        return cleaned


class AttendanceLateDeductionPolicyForm(StyledModelForm):
    class Meta:
        model = AttendanceLateDeductionPolicy
        fields = [
            "company", "name", "policy_type", "apply_to", "departments", "job_positions",
            "employees", "effective_from", "effective_to", "active",
        ]

    def clean(self):
        cleaned = super().clean()
        company = cleaned.get("company")
        apply_to = cleaned.get("apply_to")
        effective_from = cleaned.get("effective_from")
        effective_to = cleaned.get("effective_to")
        target_fields = {
            AttendanceLateDeductionPolicy.ApplyTo.DEPARTMENT: "departments",
            AttendanceLateDeductionPolicy.ApplyTo.JOB: "job_positions",
            AttendanceLateDeductionPolicy.ApplyTo.EMPLOYEE: "employees",
        }
        selected_by_field = {
            field_name: list(cleaned.get(field_name) or [])
            for field_name in target_fields.values()
        }
        required_field = target_fields.get(apply_to)
        if required_field and not selected_by_field[required_field]:
            self.add_error(required_field, "Select at least one target for this Apply To value.")
        for field_name, records in selected_by_field.items():
            if field_name != required_field and records:
                self.add_error(field_name, "Clear targets that do not match the selected Apply To value.")
            if company and any(record.company_id != company.pk for record in records):
                self.add_error(field_name, "Every target must belong to the policy company.")
        if not all((company, apply_to, effective_from)) or self.errors:
            return cleaned
        overlaps = AttendanceLateDeductionPolicy.objects.filter(
            company=company,
            active=True,
            apply_to=apply_to,
            effective_from__lte=effective_to or date.max,
        ).filter(Q(effective_to__isnull=True) | Q(effective_to__gte=effective_from))
        if self.instance.pk:
            overlaps = overlaps.exclude(pk=self.instance.pk)
        if apply_to == AttendanceLateDeductionPolicy.ApplyTo.ALL:
            if overlaps.exists():
                self.add_error("effective_from", "Another all-employee policy overlaps this effective period.")
            return cleaned
        selected_ids = {record.pk for record in selected_by_field[required_field]}
        relation_name = required_field
        if overlaps.filter(**{f"{relation_name}__in": selected_ids}).exists():
            self.add_error(required_field, "A selected target already has an overlapping active policy.")
        return cleaned
