from django.db.models import Count, Q, Sum

from .models import (
    BonusPayslipLine,
    PayrollRunFlexibleLine,
    PayrollRunChecklistItem,
    PayrollRunPreviewLine,
    PayslipLine,
    PayslipLocationSummary,
    PayslipVariableLine,
)
from .payroll_ui_extensions import payslip_ui_extension_context


PAYROLL_RUN_STEPS = (
    ("draft", "Draft"), ("checked", "Checked"), ("previewed", "Previewed"),
    ("generated", "Generated"), ("submitted", "Waiting Approval"),
    ("approved", "Approved"), ("finalized", "Finalized"), ("disbursed", "Disbursed"),
)

PAYROLL_PREPARATION_STEPS = (
    ("setup", "Period & Mode"),
    ("scope", "Choose Employees"),
    ("checklist", "Checklist"),
    ("preview", "Preview"),
    ("generate", "Generate"),
)


def payroll_run_detail_context(request, run):
    checklist = list(
        PayrollRunChecklistItem.objects.filter(run=run).order_by("code", "pk")[:51]
    )
    previews = list(
        PayrollRunPreviewLine.objects.filter(run=run).select_related("employee")
        .order_by("employee__name", "pk")[:101]
    )
    status_order = [code for code, _label in PAYROLL_RUN_STEPS]
    current_index = status_order.index(run.status) if run.status in status_order else -1
    preparation_complete = {
        "setup": bool(run.company_id and run.period_id and run.number),
        "scope": bool(run.employee_count or run.checklist_checked_at),
        "checklist": bool(run.checklist_checked_at),
        "preview": bool(run.preview_count),
        "generate": bool(run.generated_count),
    }
    first_pending = next(
        (code for code, _label in PAYROLL_PREPARATION_STEPS if not preparation_complete[code]),
        "generate",
    )
    return {
        "payroll_tab": request.GET.get("tab", "overview"),
        "payroll_run_steps": [
            {"code": code, "label": label, "complete": index <= current_index, "current": index == current_index}
            for index, (code, label) in enumerate(PAYROLL_RUN_STEPS)
        ],
        "payroll_preparation_steps": [
            {
                "code": code,
                "label": label,
                "complete": preparation_complete[code],
                "current": code == first_pending,
            }
            for code, label in PAYROLL_PREPARATION_STEPS
        ],
        "payroll_checklist": checklist[:50],
        "payroll_checklist_has_more": len(checklist) > 50,
        "payroll_previews": previews[:100],
        "payroll_previews_has_more": len(previews) > 100,
        "payroll_payslip_summary": run.generated_payslips.order_by().aggregate(
            count=Count("pk"), gross=Sum("basic_salary") + Sum("allowances") + Sum("employer_contributions"),
            deductions=Sum("deductions"), net=Sum("net_salary"),
        ),
        "payroll_flexible_lines": list(
            PayrollRunFlexibleLine.objects.filter(payroll_run=run)
            .select_related("component").order_by("sequence", "pk")[:201]
        ),
        "payroll_bypass_rows": [
            {
                "code": code,
                "count": details.get("record_count", len(details.get("record_ids", []))),
            }
            for code, details in (run.pending_transaction_bypass_snapshot or {}).items()
            if isinstance(details, dict)
        ],
    }


def payslip_detail_context(request, payslip):
    lines = list(
        PayslipLine.objects.filter(payslip=payslip).select_related("salary_component")
        .order_by("sequence", "pk")[:201]
    )
    variables = list(
        PayslipVariableLine.objects.filter(payslip=payslip).select_related("variable")
        .order_by("sequence", "pk")[:101]
    )
    context = {
        "payroll_tab": request.GET.get("tab", "components"),
        "payslip_component_lines": lines[:200],
        "payslip_component_lines_has_more": len(lines) > 200,
        "payslip_variable_lines": variables[:100],
        "payslip_variable_lines_has_more": len(variables) > 100,
        "payslip_location_summaries": list(
            PayslipLocationSummary.objects.filter(payslip=payslip)
            .select_related("work_location").order_by("sequence", "pk")[:101]
        ),
    }
    context.update(payslip_ui_extension_context(request, payslip, context))
    return context


def payroll_period_detail_context(request, period):
    return {
        "payroll_tab": request.GET.get("tab", "months"),
        "payroll_period_lines": list(period.lines.order_by("date_start", "pk")[:121]),
        "payroll_cutoff_lines": list(period.work_data_cutoffs.order_by("component_type")[:21]),
    }


def salary_package_detail_context(request, package):
    return {
        "salary_package_lines": list(
            package.lines.select_related("component").order_by("sequence", "pk")[:201]
        ),
    }


def compensation_detail_context(request, compensation):
    return {
        "compensation_lines": list(
            compensation.component_lines.select_related("component").order_by("sequence", "pk")[:201]
        ),
    }


def bonus_payslip_detail_context(request, bonus_payslip):
    queryset = BonusPayslipLine.objects.filter(bonus_payslip=bonus_payslip)
    lines = list(
        queryset
        .select_related("employee", "department", "job_position", "payroll_run")
        .order_by("employee__name", "pk")[:501]
    )
    summary = queryset.order_by().aggregate(
        eligible=Count(
            "pk",
            filter=Q(eligibility_result=BonusPayslipLine.Eligibility.ELIGIBLE),
        )
    )
    return {
        "bonus_tab": request.GET.get("tab", "setup"),
        "bonus_lines": lines[:500],
        "bonus_lines_has_more": len(lines) > 500,
        "bonus_eligible_count": summary["eligible"],
    }
