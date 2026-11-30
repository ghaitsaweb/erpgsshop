"""Module-owned HR workspace contributions."""

from modules.apphub.workspaces import register_workspace_contribution, register_workspace_group


SELF_SERVICE_GROUPS = ["HR User", "HR Supervisor"]
ATTENDANCE_MANAGEMENT_GROUPS = [
    "HR Super User",
    "HR Administrator",
    "HR Manager",
    "HR Supervisor",
]
ATTENDANCE_CONFIGURATION_GROUPS = ["HR Super User", "HR Administrator", "HR Manager"]
LIFECYCLE_REPORTING_GROUPS = ["HR Super User", "HR Administrator", "HR Manager"]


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
