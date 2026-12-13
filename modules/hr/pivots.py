"""Human Resources pivot definitions built on the ERP core pivot engine."""

from core.pivots import register_pivot_definition


LIFECYCLE_ANALYSIS_PIVOT = "hr.onboarding_offboarding_analysis"
ATTENDANCE_ANALYSIS_PIVOT = "hr.attendance_analysis"
PAYROLL_ANALYSIS_PIVOT = "hr.payroll_analysis"


def register_hr_pivots():
    register_pivot_definition(
        PAYROLL_ANALYSIS_PIVOT,
        {
            "title": "Payroll Analysis",
            "description": "Analyze generated payslip salary components by employee and payroll period.",
            "icon": "P",
            "dimensions": [
                {"key": "currency", "label": "Currency"},
                {"key": "employee", "label": "Employee"},
                {"key": "salary_component", "label": "Salary Component"},
                {"key": "payroll_group", "label": "Payroll Group"},
                {"key": "component_category", "label": "Component Category"},
                {"key": "payslip", "label": "Payslip"},
            ],
            "measures": [
                {"key": "component_count", "label": "Salary Component Count", "format": "integer"},
                {"key": "amount", "label": "Amount"},
                {"key": "quantity", "label": "Quantity"},
            ],
            "defaults": {
                "rows": ("currency", "employee"),
                "column": "month",
                "measures": ("component_count", "amount"),
            },
        },
        extends="core.periodic",
    )
    register_pivot_definition(
        ATTENDANCE_ANALYSIS_PIVOT,
        {
            "title": "Attendance Analysis",
            "description": "Analyze employee attendance signals and worked hours by period.",
            "icon": "A",
            "dimensions": [
                {"key": "employee", "label": "Employee"},
            ],
            "measures": [
                {"key": "present", "label": "Present", "format": "integer"},
                {"key": "absence", "label": "Absence", "format": "integer"},
                {"key": "late", "label": "Late", "format": "integer"},
                {"key": "worked_hours", "label": "Work Hour"},
            ],
            "defaults": {
                "rows": ("employee",),
                "column": "month",
                "measures": ("present", "absence", "late", "worked_hours"),
            },
            "filter_template": "hr/_attendance_analysis_filters.html",
        },
        extends="core.periodic",
    )
    register_pivot_definition(
        LIFECYCLE_ANALYSIS_PIVOT,
        {
            "title": "Onboarding & Offboarding Analysis",
            "description": (
                "Analyze onboarding and offboarding volume, completion, "
                "progress, and duration."
            ),
            "icon": "B",
            "dimensions": [
                {"key": "flow", "label": "Flow"},
                {"key": "department", "label": "Department"},
                {"key": "employee", "label": "Employee"},
                {"key": "company", "label": "Company"},
                {"key": "status", "label": "Status"},
                {"key": "start_month", "label": "Start Month"},
            ],
            "measures": [
                {"key": "completed", "label": "Completed", "format": "integer"},
                {
                    "key": "in_progress",
                    "label": "In Progress",
                    "format": "integer",
                },
                {"key": "overdue", "label": "Overdue", "format": "integer"},
                {"key": "cancelled", "label": "Cancelled", "format": "integer"},
                {"key": "progress", "label": "Progress", "format": "percent"},
                {"key": "duration", "label": "Duration (days)"},
            ],
            "defaults": {
                "rows": ("flow", "department"),
                "column": "month",
                "measures": (
                    "completed",
                    "in_progress",
                    "overdue",
                    "cancelled",
                    "progress",
                    "duration",
                ),
            },
            "filter_template": "hr/_onboarding_offboarding_analysis_filters.html",
            "detail_template": "hr/_onboarding_offboarding_analysis_detail.html",
        },
        extends="core.periodic",
    )
