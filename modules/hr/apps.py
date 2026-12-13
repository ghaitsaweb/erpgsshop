from django.apps import AppConfig
from django.db.models.signals import post_migrate
from django.db.models.signals import post_save


class HRConfig(AppConfig):
    default_auto_field = "django.db.models.BigAutoField"
    name = "modules.hr"
    label = "gsshop_hr"
    verbose_name = "GSSHOP Human Resources"

    def ready(self):
        from core.models import Attendance, Company

        from .approval import register_hr_approval_adapters
        from .attendance_engine import ensure_default_attendance_statuses
        from .pivots import register_hr_pivots
        from .payroll_documents import register_hr_payroll_reports
        from .schedules import register_hr_beat_schedule
        from .security import ensure_hr_roles
        from .overtime import flag_overtime_for_attendance_change
        from .workspace import (
            register_hr_attendance_workspace,
            register_hr_leave_workspace,
            register_hr_lifecycle_workspace,
            register_hr_payroll_workspace,
        )

        register_hr_approval_adapters()
        register_hr_pivots()
        register_hr_payroll_reports()
        register_hr_beat_schedule()
        register_hr_lifecycle_workspace()
        register_hr_attendance_workspace()
        register_hr_leave_workspace()
        register_hr_payroll_workspace()
        post_save.connect(
            ensure_default_attendance_statuses,
            sender=Company,
            dispatch_uid="gsshop_hr.ensure_default_attendance_statuses",
        )
        post_save.connect(
            flag_overtime_for_attendance_change,
            sender=Attendance,
            dispatch_uid="gsshop_hr.flag_overtime_for_attendance_change",
        )
        post_migrate.connect(ensure_hr_roles, sender=self, dispatch_uid="gsshop_hr.ensure_roles")
