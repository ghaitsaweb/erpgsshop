from calendar import month_name

from django.db.models import Q, Sum

from modules.hr.models import Payslip, PayslipLine

from .models import (
    IndonesiaAnnualTaxSummary,
    PayslipIndonesiaTaxSnapshot,
    PayslipNaturaSnapshot,
)


_HISTORY_STATUSES = (
    Payslip.Status.APPROVED,
    Payslip.Status.FINALIZED,
    Payslip.Status.DISBURSED,
    Payslip.Status.CONFIRMED,
    Payslip.Status.PAID,
)
_FINAL_REASON_LABELS = {
    "december": "December",
    "contract_end": "Contract End",
    "resign": "Resignation",
}


def payslip_indonesia_detail_context(_request, payslip, base_context):
    indonesia_tax_snapshot = PayslipIndonesiaTaxSnapshot.objects.filter(
        payslip=payslip
    ).select_related("previous_employer_input").first()
    indonesia_annual_tax_summary = IndonesiaAnnualTaxSummary.objects.filter(
        source_payslips=payslip
    ).order_by("-tax_year").first()
    component_breakdown = []
    natura_queryset = PayslipNaturaSnapshot.objects.filter(
        payslip_line__payslip=payslip
    )
    natura_totals = natura_queryset.aggregate(
        gross=Sum("gross_amount"),
        exempt=Sum("exempt_amount"),
        taxable=Sum("taxable_amount"),
    )
    indonesia_natura_snapshots = list(
        natura_queryset
        .select_related("natura_category", "spt_category")
        .order_by("payslip_line__sequence", "pk")[:101]
    )
    if indonesia_tax_snapshot is not None and indonesia_tax_snapshot.tax_calculation_method == "mix":
        for line in base_context["payslip_component_lines"]:
            if line.line_group != PayslipLine.LineGroup.EARNING:
                continue
            component = line.salary_component
            treatment_key = "non_taxable"
            treatment_label = "Non-taxable"
            if component is not None and component.taxable:
                treatment_key = "gross_up" if component.tax_method == "gross_up" else "gross"
                treatment_label = "Gross-Up" if treatment_key == "gross_up" else "Gross"
            component_breakdown.append({
                "component": line.name,
                "component_code": line.component_code,
                "amount": line.amount,
                "treatment_key": treatment_key,
                "treatment_label": treatment_label,
            })

    history_queryset = Payslip.objects.filter(
        employee_id=payslip.employee_id,
        company_id=payslip.company_id,
        period_end__year=payslip.period_end.year,
        period_end__lte=payslip.period_end,
        status__in=_HISTORY_STATUSES,
    )
    history_totals = history_queryset.aggregate(
        ytd_gross=Sum(
            "lines__amount",
            filter=Q(lines__line_group=PayslipLine.LineGroup.EARNING),
        ),
        ytd_tax=Sum(
            "lines__amount",
            filter=Q(
                lines__line_group=PayslipLine.LineGroup.TAX,
                lines__is_employer_borne=False,
            ),
        ),
    )
    history = list(
        history_queryset.annotate(
            indonesia_ui_gross=Sum(
                "lines__amount",
                filter=Q(lines__line_group=PayslipLine.LineGroup.EARNING),
            ),
            indonesia_ui_tax=Sum(
                "lines__amount",
                filter=Q(
                    lines__line_group=PayslipLine.LineGroup.TAX,
                    lines__is_employer_borne=False,
                ),
            ),
        ).order_by("period_end", "pk")[:101]
    )
    final_payslip_id = None
    if (
        indonesia_annual_tax_summary is not None
        and indonesia_annual_tax_summary.status == IndonesiaAnnualTaxSummary.Status.FINALIZED
    ):
        final_payslip_id = indonesia_annual_tax_summary.source_payslips.order_by(
            "-period_end", "-pk"
        ).values_list("pk", flat=True).first()
    progression = [{
        "id": row.pk,
        "number": row.number,
        "month": row.period_end.month,
        "month_name": month_name[row.period_end.month],
        "gross": row.indonesia_ui_gross or 0,
        "tax": row.indonesia_ui_tax or 0,
        "is_current": row.pk == payslip.pk,
        "is_final": row.pk == final_payslip_id,
    } for row in history[:100]]
    indonesia_tax_summary = None
    if indonesia_tax_snapshot is not None or indonesia_annual_tax_summary is not None or history:
        ptkp_status = ""
        ptkp_amount = 0
        if indonesia_annual_tax_summary is not None:
            ptkp_status = indonesia_annual_tax_summary.ptkp_status_snapshot
            ptkp_amount = indonesia_annual_tax_summary.ptkp_amount_snapshot
        elif indonesia_tax_snapshot is not None:
            ptkp_status = indonesia_tax_snapshot.ptkp_status
        indonesia_tax_summary = {
            "tax_year": payslip.period_end.year,
            "current_month": payslip.period_end.month,
            "current_month_name": month_name[payslip.period_end.month],
            "is_final": payslip.pk == final_payslip_id,
            "final_reason_label": _FINAL_REASON_LABELS.get(
                indonesia_annual_tax_summary.final_tax_reason,
                indonesia_annual_tax_summary.final_tax_reason.replace("_", " ").title(),
            ) if indonesia_annual_tax_summary is not None else "",
            "ptkp_status": ptkp_status,
            "ptkp_amount": ptkp_amount,
            "ytd_gross": history_totals["ytd_gross"] or 0,
            "ytd_tax": history_totals["ytd_tax"] or 0,
            "monthly_slips": progression,
            "monthly_slips_has_more": len(history) > 100,
            "summary": indonesia_annual_tax_summary,
        }
    return {
        "indonesia_tax_snapshot": indonesia_tax_snapshot,
        "indonesia_annual_tax_summary": indonesia_annual_tax_summary,
        "indonesia_tax_summary": indonesia_tax_summary,
        "indonesia_tax_component_breakdown": component_breakdown,
        "indonesia_natura_summary": {
            "gross": natura_totals["gross"] or 0,
            "exempt": natura_totals["exempt"] or 0,
            "taxable": natura_totals["taxable"] or 0,
        },
        "indonesia_natura_snapshots": indonesia_natura_snapshots[:100],
        "indonesia_natura_snapshots_has_more": len(indonesia_natura_snapshots) > 100,
    }
