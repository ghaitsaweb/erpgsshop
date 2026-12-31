"""Module-owned HR workspace contributions."""

from modules.apphub.workspaces import (
    register_workspace_contribution,
    register_workspace_entities,
    register_workspace_feature,
    register_workspace_group,
)


SELF_SERVICE_GROUPS = ["HR User", "HR Supervisor"]
ATTENDANCE_MANAGEMENT_GROUPS = [
    "HR Super User",
    "HR Administrator",
    "HR Manager",
    "HR Supervisor",
]
ATTENDANCE_CONFIGURATION_GROUPS = ["HR Super User", "HR Administrator", "HR Manager"]
LIFECYCLE_REPORTING_GROUPS = ["HR Super User", "HR Administrator", "HR Manager"]
LEAVE_MANAGEMENT_GROUPS = ["HR Super User", "HR Administrator", "HR Manager", "HR Supervisor"]


LIFECYCLE_MENU_ITEMS = [
    {"label": "Onboarding Dashboard", "feature": "onboarding-dashboard"},
    {"label": "Offboarding Dashboard", "feature": "offboarding-dashboard"},
    {"label": "Employee Onboarding", "entity": "employee-onboarding"},
    {"label": "Employee Offboarding", "entity": "employee-offboarding"},
    {"label": "Reporting", "children": [
        {
            "label": "Onboarding & Offboarding Analysis",
            "feature": "onboarding-offboarding-analysis",
            "required_groups": LIFECYCLE_REPORTING_GROUPS,
            "allowed_methods": ["GET"],
            "description": (
                "Analyze onboarding and offboarding volume, completion, "
                "progress, and duration."
            ),
        },
    ]},
    {"label": "Configuration", "children": [
        {"label": "Employee Checklists", "entity": "employee-checklists"},
        {"label": "Employee Onboarding Checklists", "entity": "onboarding-checklists"},
        {"label": "Employee Offboarding Checklists", "entity": "offboarding-checklists"},
    ]},
]


ATTENDANCE_MENU_ITEMS = [
    {"label": "My Attendance", "children": [
        {
            "label": "My Raw Attendance",
            "url": "/app/raw-attendance/?scope=mine",
            "permission_entity": "raw-attendance",
            "required_groups": SELF_SERVICE_GROUPS,
        },
        {
            "label": "My Attendance",
            "url": "/app/attendance/?scope=mine",
            "permission_entity": "attendance",
            "required_groups": SELF_SERVICE_GROUPS,
        },
        {
            "label": "My Work Schedule",
            "url": "/app/schedule-assignments/?scope=mine",
            "permission_entity": "schedule-assignments",
            "required_groups": SELF_SERVICE_GROUPS,
        },
        {
            "label": "My Attendance Change Request",
            "url": "/app/attendance-change-requests/?scope=mine",
            "permission_entity": "attendance-change-requests",
            "required_groups": SELF_SERVICE_GROUPS,
        },
        {
            "label": "Working Schedule Exchange",
            "url": "/app/schedule-exchanges/?scope=mine",
            "permission_entity": "schedule-exchanges",
            "required_groups": SELF_SERVICE_GROUPS,
        },
    ]},
    {"label": "Manage Attendance", "children": [
        {"label": "Work Schedule", "entity": "work-schedules", "required_groups": ATTENDANCE_MANAGEMENT_GROUPS},
        {"label": "Schedule Assignment", "entity": "schedule-assignments", "required_groups": ATTENDANCE_CONFIGURATION_GROUPS},
        {"label": "Raw Attendance", "entity": "raw-attendance", "required_groups": ATTENDANCE_MANAGEMENT_GROUPS},
        {"label": "Employee Attendance", "entity": "attendance", "required_groups": ATTENDANCE_MANAGEMENT_GROUPS},
        {"label": "Employee Attendance Change", "entity": "attendance-change-requests", "required_groups": ATTENDANCE_MANAGEMENT_GROUPS},
        {
            "label": "Recompute Attendance",
            "entity": "attendance-recomputes",
            "required_groups": [*ATTENDANCE_MANAGEMENT_GROUPS, "Payroll Admin"],
        },
        {"label": "Live Tracking Sessions", "entity": "live-tracking-sessions", "required_groups": ATTENDANCE_MANAGEMENT_GROUPS},
        {"label": "Live Tracking Policies", "entity": "live-tracking-policies", "required_groups": ATTENDANCE_CONFIGURATION_GROUPS},
        {"label": "Working Schedule Exchange", "entity": "schedule-exchanges", "required_groups": ATTENDANCE_MANAGEMENT_GROUPS},
        {
            "label": "Schedule Exchange to Approve",
            "url": "/app/schedule-exchanges/?status=submitted",
            "permission_entity": "schedule-exchanges",
            "required_groups": ["HR Super User", "HR Manager"],
        },
    ]},
    {"label": "Reporting", "children": [
        {
            "label": "Attendance Analysis",
            "feature": "attendance-analysis",
            "required_groups": ATTENDANCE_CONFIGURATION_GROUPS,
        },
    ]},
    {"label": "Configuration", "children": [
        {"label": "Work Pattern", "entity": "work-patterns", "required_groups": ATTENDANCE_CONFIGURATION_GROUPS},
        {"label": "Shift Master", "entity": "shifts", "required_groups": ATTENDANCE_CONFIGURATION_GROUPS},
    ]},
]


LEAVE_MENU_ITEMS = [
    {"label": "My Leave", "children": [
        {"label": "My Leave Request", "url": "/app/leave-requests/?scope=mine", "permission_entity": "leave-requests"},
        {"label": "My Allocation Request", "url": "/app/leave-allocation-requests/?scope=mine", "permission_entity": "leave-allocation-requests"},
        {"label": "My Leave Balance", "feature": "my-leave-balance"},
    ]},
    {"label": "Manage Leave", "children": [
        {"label": "Leave Request", "entity": "leave-requests", "required_groups": LEAVE_MANAGEMENT_GROUPS},
        {"label": "Bulk Leave", "entity": "leave-bulk-operations", "required_groups": ATTENDANCE_CONFIGURATION_GROUPS},
        {"label": "Leave Allocation", "entity": "leave-allocation-requests", "required_groups": LEAVE_MANAGEMENT_GROUPS},
        {"label": "Allocation Ledger", "entity": "leave-allocations", "required_groups": ATTENDANCE_CONFIGURATION_GROUPS},
        {"label": "Generate Allocations", "feature": "leave-allocation-generation", "required_groups": ATTENDANCE_CONFIGURATION_GROUPS},
        {"label": "Leave Opening Balance", "entity": "leave-opening-balances", "required_groups": ATTENDANCE_CONFIGURATION_GROUPS},
        {"label": "Leave Encashment Requests", "entity": "leave-encashments", "required_groups": LEAVE_MANAGEMENT_GROUPS},
    ]},
    {"label": "Reporting", "children": [
        {"label": "Leave Balance", "feature": "leave-balance", "required_groups": LEAVE_MANAGEMENT_GROUPS},
        {"label": "Leave Count", "feature": "leave-count", "required_groups": LEAVE_MANAGEMENT_GROUPS},
        {"label": "Leave Movement", "feature": "leave-movement", "required_groups": LEAVE_MANAGEMENT_GROUPS},
        {"label": "Leave Analysis", "feature": "leave-analysis", "required_groups": LEAVE_MANAGEMENT_GROUPS},
    ]},
    {"label": "Configuration", "children": [
        {"label": "Leave Types", "entity": "leave-types", "required_groups": ATTENDANCE_CONFIGURATION_GROUPS},
        {"label": "Leave Structure", "entity": "leave-structures", "required_groups": ATTENDANCE_CONFIGURATION_GROUPS},
        {"label": "Leave Structure Lines", "entity": "leave-structure-lines", "required_groups": ATTENDANCE_CONFIGURATION_GROUPS},
        {"label": "Employee Leave Structure Assignments", "entity": "employee-leave-structure-assignments", "required_groups": ATTENDANCE_CONFIGURATION_GROUPS},
    ]},
]


def register_hr_lifecycle_workspace():
    register_workspace_group(
        "hr",
        group_label="Onboarding & Offboarding",
        group_icon="B",
        items=LIFECYCLE_MENU_ITEMS,
        replace=True,
        after="Employees",
    )


def register_hr_attendance_workspace():
    register_workspace_group(
        "hr",
        group_label="Attendance",
        group_icon="A",
        items=ATTENDANCE_MENU_ITEMS,
        replace=True,
        after="Onboarding & Offboarding",
    )


def register_hr_recruitment_workspace():
    register_workspace_group(
        "hr",
        group_label="Recruitment",
        group_icon="R",
        items=[
            {"label": "Candidates", "entity": "candidates", "required_groups": ATTENDANCE_CONFIGURATION_GROUPS},
            {"label": "Candidate Merge History", "entity": "candidate-merge-audits", "required_groups": ATTENDANCE_CONFIGURATION_GROUPS},
            {"label": "Blacklist Entries", "entity": "candidate-blacklist-entries", "required_groups": ATTENDANCE_CONFIGURATION_GROUPS},
            {"label": "Applications", "entity": "recruitment-applications", "required_groups": ATTENDANCE_CONFIGURATION_GROUPS},
            {"label": "Manpower Requisitions", "entity": "manpower-requisitions", "required_groups": ATTENDANCE_CONFIGURATION_GROUPS},
            {"label": "Manpower Plan Periods", "entity": "manpower-plan-periods", "required_groups": ATTENDANCE_CONFIGURATION_GROUPS},
            {"label": "Manpower Plans", "entity": "manpower-plans", "required_groups": ATTENDANCE_CONFIGURATION_GROUPS},
            {"label": "Manpower Plan Lines", "entity": "manpower-plan-lines", "required_groups": ATTENDANCE_CONFIGURATION_GROUPS},
            {"label": "Manpower Fulfillments", "entity": "manpower-requisition-fulfillments", "required_groups": ATTENDANCE_CONFIGURATION_GROUPS},
            {
                "label": "Pipeline Board",
                "url": "/app/recruitment-applications/?layout=kanban",
                "permission_entity": "recruitment-applications",
                "required_groups": ATTENDANCE_CONFIGURATION_GROUPS,
            },
            {
                "label": "Analytics Dashboard",
                "feature": "recruitment-analytics",
                "required_groups": ATTENDANCE_CONFIGURATION_GROUPS,
                "allowed_methods": ["GET"],
                "description": "Track recruitment volume, funnel conversion, sources, and recruiter workload.",
            },
            {"label": "Interviews", "entity": "recruitment-interviews", "required_groups": ATTENDANCE_CONFIGURATION_GROUPS},
            {"label": "Interviewer Availability", "entity": "recruitment-interviewer-availability", "required_groups": ATTENDANCE_CONFIGURATION_GROUPS},
            {"label": "Offers", "entity": "recruitment-offers", "required_groups": ATTENDANCE_CONFIGURATION_GROUPS},
            {"label": "Offering Letters", "entity": "recruitment-offer-letters", "required_groups": ATTENDANCE_CONFIGURATION_GROUPS},
            {"label": "Interview Panels", "entity": "recruitment-interview-panels", "required_groups": ATTENDANCE_CONFIGURATION_GROUPS},
            {"label": "Interviewer Evaluations", "entity": "recruitment-interview-evaluations", "required_groups": ATTENDANCE_CONFIGURATION_GROUPS},
            {"label": "Configuration", "children": [
                {"label": "Scorecard Templates", "entity": "recruitment-scorecard-templates", "required_groups": ATTENDANCE_CONFIGURATION_GROUPS},
                {"label": "Scorecard Criteria", "entity": "recruitment-scorecard-criteria", "required_groups": ATTENDANCE_CONFIGURATION_GROUPS},
                {"label": "Offering Letter Templates", "entity": "recruitment-offer-letter-templates", "required_groups": ATTENDANCE_CONFIGURATION_GROUPS},
                {"label": "Recruitment Pipelines", "entity": "recruitment-pipelines", "required_groups": ATTENDANCE_CONFIGURATION_GROUPS},
                {"label": "Recruitment Stages", "entity": "recruitment-stages", "required_groups": ATTENDANCE_CONFIGURATION_GROUPS},
                {"label": "Stage Assessments", "entity": "recruitment-stage-assessments", "required_groups": ATTENDANCE_CONFIGURATION_GROUPS},
                {"label": "Stage History", "entity": "recruitment-stage-history", "required_groups": ATTENDANCE_CONFIGURATION_GROUPS},
                {"label": "Application Assessments", "entity": "recruitment-application-assessments", "required_groups": ATTENDANCE_CONFIGURATION_GROUPS},
                {"label": "Interview History", "entity": "recruitment-interview-history", "required_groups": ATTENDANCE_CONFIGURATION_GROUPS},
                {"label": "Interview Notifications", "entity": "recruitment-interview-notifications", "required_groups": ATTENDANCE_CONFIGURATION_GROUPS},
                {"label": "Offer Letter Audits", "entity": "recruitment-offer-letter-audits", "required_groups": ATTENDANCE_CONFIGURATION_GROUPS},
            ]},
        ],
        replace=True,
        after="Attendance",
    )
    register_workspace_contribution(
        "hr",
        group_label="Attendance Configuration & Control",
        group_icon="A",
        items=[
            {"entity": "attendance-status-definitions", "label": "Attendance Statuses"},
            {"entity": "attendance-formula-rules", "label": "Attendance Formula Rules"},
            {"entity": "attendance-calculations", "label": "Attendance Calculations"},
            {"entity": "attendance-status-lines", "label": "Attendance Status Lines"},
            {"entity": "attendance-integrity-cases", "label": "Attendance Integrity Cases"},
            {"entity": "attendance-change-request-lines", "label": "Attendance Correction Lines"},
        ],
    )
    register_workspace_feature(
        "hr",
        "recruitment-analytics",
        {
            "slug": "recruitment-analytics",
            "title": "Recruitment Analytics Dashboard",
            "group": "Recruitment",
            "required_groups": ATTENDANCE_CONFIGURATION_GROUPS,
            "allowed_methods": ("GET",),
            "description": "Track recruitment volume, funnel conversion, sources, and recruiter workload.",
            "group_items": (),
        },
    )


def register_hr_leave_workspace():
    register_workspace_group(
        "hr",
        group_label="Leave Management",
        group_icon="L",
        items=LEAVE_MENU_ITEMS,
        replace=True,
        after="Attendance",
    )
    register_workspace_entities(
        "hr",
        [
            "leave-requests", "leave-types", "leave-blackout-periods", "leave-allocations",
            "leave-structures", "leave-structure-lines", "employee-leave-structure-assignments",
            "leave-opening-balances", "leave-movements", "leave-buckets",
            "leave-bucket-consumptions", "leave-encashments", "leave-encashment-buckets",
            "leave-bulk-operations", "leave-allocation-requests",
        ],
        labels={"leave-requests": "Leave Request", "leave-types": "Leave Types", "leave-allocations": "Leave Allocation"},
    )
    for slug, title in (("leave-dashboard", "Leave Dashboard"), ("leave-reporting", "Leave Reporting")):
        register_workspace_feature(
            "hr",
            slug,
            {
                "slug": slug,
                "title": title,
                "group": "Leave",
                "required_groups": (),
                "allowed_methods": ("GET", "POST"),
                "description": f"{title} for records in your permitted HR scope.",
                "group_items": (),
            },
        )


def register_hr_payroll_workspace():
    register_workspace_group(
        "hr",
        group_label="Payroll",
        group_icon="P",
        items=[
            {"label": "Payroll Run", "entity": "payroll-runs"},
            {"label": "Employee Payslip", "entity": "payslips"},
            {"label": "Bonus Payslip", "entity": "bonus-payslips"},
            {"label": "Compensation & Benefits", "entity": "compensation-benefits"},
            {"label": "Reporting", "children": [
                {"label": "Payroll Analysis", "feature": "payroll-analysis"},
                {"label": "Payroll Report", "url": "/app/payroll-report/", "permission_entity": "payslips"},
            ]},
            {"label": "Configuration", "children": [
                {"label": "Payslip Period", "entity": "payroll-periods"},
                {"label": "Payroll Variable", "entity": "payroll-variables"},
                {"label": "Attendance Late Deduction", "entity": "attendance-late-deduction-policies"},
                {"label": "Salary Component", "entity": "salary-components"},
                {"label": "Salary Category", "entity": "salary-categories"},
                {"label": "Salary Package", "entity": "salary-packages"},
                {"label": "Expense & Advance Payroll", "entity": "expense-advance-payroll-configurations"},
                {"label": "Payslip Type", "entity": "salary-payslip-types"},
                {"label": "Payroll Report Template", "entity": "payroll-report-templates"},
            ]},
            {"label": "Payroll Disbursement", "entity": "payroll-disbursements"},
            {"label": "Payroll Accounting Events", "entity": "payroll-accounting-events"},
        ],
        replace=True,
        after="Overtimes",
    )
    register_workspace_entities(
        "hr",
        [
            "payroll-run-checklist", "payroll-run-preview", "payroll-period-lines",
            "payroll-work-data-cutoffs", "salary-package-lines", "payslip-lines",
            "payslip-variable-lines", "payroll-preview-components", "payroll-preview-variables",
            "payslip-location-summaries",
            "payroll-disbursement-lines",
            "payroll-flexible-lines", "bonus-payslip-lines",
            "attendance-late-deduction-brackets", "attendance-late-deduction-intervals",
        ],
    )
