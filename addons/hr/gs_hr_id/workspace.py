from modules.apphub.workspaces import register_workspace_contribution

from .security import HR_INDONESIA_AUTHORITY_GROUPS


def register_hr_indonesia_workspace():
    register_workspace_contribution(
        "hr",
        group_label="Employees",
        group_icon="E",
        items=[
            {"label": "PTKP Change Status", "entity": "indonesia-ptkp-change-statuses"},
        ],
    )
    register_workspace_contribution(
        "hr",
        group_label="Payroll",
        group_icon="P",
        items=[
            {
                "label": "Generate SPT",
                "url": "/app/indonesia-spt/generate/",
                "permission_entity": "indonesia-generated-spt",
            },
            {"label": "Generated SPT", "entity": "indonesia-generated-spt"},
            {
                "label": "Mass Pesangon Payslip",
                "url": "/app/indonesia-pesangon/mass/",
                "permission_entity": "indonesia-pesangon-payslips",
            },
            {"label": "Pesangon & UPMK", "entity": "indonesia-pesangon-payslips"},
            {"label": "Previous Employer Income", "entity": "indonesia-previous-employer-tax-inputs"},
            {"label": "Payroll Bank Transfer", "url": "/app/indonesia-payroll-bank-transfer/generate/", "permission_entity": "indonesia-payroll-bank-transfer-exports"},
            {"label": "Bank Transfer History", "entity": "indonesia-payroll-bank-transfer-exports"},
            {"label": "BPJS Reports", "children": [
                {"label": "BPJS Ketenagakerjaan", "url": "/app/indonesia-bpjs/ketenagakerjaan/", "permission_entity": "payslips"},
                {"label": "BPJS Kesehatan", "url": "/app/indonesia-bpjs/kesehatan/", "permission_entity": "payslips"},
            ]},
            {"label": "Coretax", "children": [
                {"label": "BPMP", "url": "/app/indonesia-coretax/bpmp/", "permission_entity": "indonesia-payslip-tax-snapshots"},
                {"label": "BPA1", "url": "/app/indonesia-coretax/bpa1/", "permission_entity": "indonesia-payslip-tax-snapshots"},
                {"label": "BPA2", "url": "/app/indonesia-coretax/bpa2/", "permission_entity": "indonesia-payslip-tax-snapshots"},
                {"label": "BP21", "url": "/app/indonesia-coretax/bp21/", "permission_entity": "indonesia-payslip-tax-snapshots"},
                {"label": "BP26", "url": "/app/indonesia-coretax/bp26/", "permission_entity": "indonesia-payslip-tax-snapshots"},
            ]},
            {"label": "Tax Configuration", "children": [
                {"label": "Employee Tax Information", "entity": "indonesia-employee-tax-profiles"},
                {"label": "Indonesia Payroll Tax Settings", "entity": "indonesia-payroll-tax-settings"},
                {"label": "PTKP", "entity": "indonesia-tax-ptkp"},
                {
                    "label": "PTKP Harian Lepas",
                    "entity": "indonesia-tax-ptkp-daily",
                    "required_groups": HR_INDONESIA_AUTHORITY_GROUPS,
                },
                {"label": "Tax Bracket", "entity": "indonesia-tax-brackets"},
                {"label": "PPH21 TER Category", "entity": "indonesia-tax-ter-rates"},
                {"label": "SPT Type", "entity": "indonesia-tax-spt-types"},
                {"label": "SPT Category", "entity": "indonesia-tax-spt-categories"},
                {"label": "Natura Tax Category", "entity": "indonesia-tax-natura-categories"},
                {"label": "Salary Component Tax Mapping", "entity": "indonesia-salary-component-tax-mappings"},
                {"label": "Tax Facility", "entity": "indonesia-tax-facilities"},
                {"label": "Tax Document", "entity": "indonesia-tax-documents"},
                {"label": "Tax Object Code", "entity": "indonesia-tax-object-codes"},
                {"label": "KPP", "entity": "indonesia-tax-kpps"},
                {"label": "Coretax Identities", "entity": "indonesia-coretax-identities"},
                {"label": "Payroll Source Bank Accounts", "entity": "indonesia-payroll-source-accounts"},
            ]},
            {"label": "Pesangon Configuration", "children": [
                {"label": "Pesangon & UPMK Settings", "entity": "indonesia-pesangon-settings"},
                {"label": "Pesangon Multiplier Lines", "entity": "indonesia-pesangon-setting-lines"},
                {"label": "UPMK Multiplier Lines", "entity": "indonesia-upmk-setting-lines"},
                {"label": "PPh 21 Final Brackets", "entity": "indonesia-pesangon-tax-brackets"},
                {"label": "Termination Factors", "entity": "indonesia-pesangon-termination-factors"},
                {"label": "Calculation Versions", "entity": "indonesia-pesangon-calculation-versions"},
                {"label": "Override Logs", "entity": "indonesia-pesangon-override-logs"},
            ]},
            {"label": "Payslip Natura Snapshots", "entity": "indonesia-payslip-natura-snapshots"},
        ],
    )
