"""Human Resources pivot definitions built on the ERP core pivot engine."""

from core.pivots import register_pivot_definition


LIFECYCLE_ANALYSIS_PIVOT = "hr.onboarding_offboarding_analysis"


def register_hr_pivots():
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
