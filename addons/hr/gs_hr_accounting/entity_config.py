from .models import (
    PayrollAccountingConfiguration,
    PayrollComponentAccounting,
    PayrollDisbursementDetail,
    PayrollDisbursementLiabilityLine,
    PayrollLiability,
)


ENTITY_CONFIG = {
    "payroll-accounting-configurations": {
        "model": PayrollAccountingConfiguration,
        "title": "Payroll Accounting Configuration",
        "singular": "Payroll Accounting Configuration",
        "columns": [
            ("company", "Company"), ("accrual_journal", "Accrual Journal"),
            ("employee_salary_payable_account", "Salary Payable"),
            ("default_disbursement_journal", "Payment Journal"),
        ],
        "search": ["company__name", "company__code"],
        "form_fields": [
            "company", "accrual_journal", "salary_expense_account",
            "employer_contribution_expense_account", "employee_salary_payable_account",
            "tax_payable_account", "pension_payable_account", "health_payable_account",
            "employment_payable_account", "other_payable_account",
            "default_disbursement_journal",
        ],
        "select_related": [
            "company", "accrual_journal", "salary_expense_account",
            "employer_contribution_expense_account", "employee_salary_payable_account",
            "tax_payable_account", "pension_payable_account", "health_payable_account",
            "employment_payable_account", "other_payable_account", "default_disbursement_journal",
        ],
    },
    "payroll-component-accounting": {
        "model": PayrollComponentAccounting,
        "title": "Salary Component Accounting",
        "singular": "Salary Component Accounting",
        "columns": [
            ("salary_component", "Salary Component"), ("payable_role", "Payable Role"),
            ("debit_account", "Debit Override"), ("credit_account", "Credit Override"),
            ("active", "Active"),
        ],
        "search": ["salary_component__code", "salary_component__name", "override_reason"],
        "form_fields": [
            "salary_component", "payable_role", "debit_account", "credit_account",
            "override_reason", "active",
        ],
        "select_related": ["salary_component", "debit_account", "credit_account"],
    },
    "payroll-liabilities": {
        "model": PayrollLiability,
        "title": "Payroll Liabilities",
        "singular": "Payroll Liability",
        "columns": [
            ("payroll_run", "Payroll Run"), ("account", "Account"),
            ("payable_role", "Role"), ("original_amount", "Original"),
            ("paid_amount", "Paid"), ("remaining_amount", "Remaining"), ("status", "Status"),
        ],
        "search": ["payroll_run__number", "account__code", "account__name"],
        "select_related": ["payroll_run", "payroll_event", "integration_event", "account"],
        "creatable": False,
        "editable": False,
        "deletable": False,
    },
    "payroll-disbursement-details": {
        "model": PayrollDisbursementDetail,
        "title": "Payroll Disbursement Details",
        "singular": "Payroll Disbursement Detail",
        "columns": [
            ("disbursement", "Disbursement"), ("payment_method", "Method"),
            ("journal", "Journal"), ("proof_name", "Payment Proof"),
        ],
        "search": ["disbursement__reference", "proof_name"],
        "select_related": ["disbursement", "disbursement__payroll_run", "journal", "integration_event"],
        "creatable": False,
        "editable": False,
        "deletable": False,
    },
    "payroll-disbursement-liabilities": {
        "model": PayrollDisbursementLiabilityLine,
        "title": "Payroll Disbursement Liabilities",
        "singular": "Payroll Disbursement Liability",
        "columns": [
            ("detail", "Disbursement"), ("liability", "Liability"),
            ("amount", "Payment Amount"), ("status", "Status"),
        ],
        "search": ["detail__disbursement__reference", "liability__account__code", "liability__account__name"],
        "select_related": ["detail", "detail__disbursement", "liability", "liability__account"],
        "creatable": False,
        "editable": False,
        "deletable": False,
    },
}
