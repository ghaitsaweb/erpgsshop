from modules.apphub.workspaces import register_workspace_contribution


def register_hr_accounting_workspace():
    register_workspace_contribution(
        "hr",
        group_label="Payroll",
        group_icon="P",
        items=[
            {"label": "Payroll Liabilities", "entity": "payroll-liabilities"},
            {"label": "Disbursement Details", "entity": "payroll-disbursement-details"},
            {"label": "Disbursement Liability Lines", "entity": "payroll-disbursement-liabilities"},
            {"label": "Payroll Accounting Configuration", "entity": "payroll-accounting-configurations"},
            {"label": "Salary Component Accounting", "entity": "payroll-component-accounting"},
        ],
    )
