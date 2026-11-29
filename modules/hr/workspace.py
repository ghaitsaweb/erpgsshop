"""Module-owned HR workspace contributions."""

from modules.apphub.workspaces import register_workspace_contribution


def register_hr_attendance_workspace():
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
