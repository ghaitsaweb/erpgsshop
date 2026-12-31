"""Explainable HR Intelligence built from native HR transactions.

This is intentionally a read-only analytics owner.  It emits evidence-linked
signals and drill-down URLs; it does not mutate attendance, payroll, or
employee records from a dashboard request.
"""

from datetime import timedelta
from decimal import Decimal

from django.db.models import Count, Q, Sum
from django.urls import reverse
from django.utils import timezone
from django.utils.dateparse import parse_date

from core.models import Attendance, Employee
from modules.finance.models import ExpenseClaim
from .access import scope_hr_queryset
from .dashboard import register_hr_analytics_builder
from .models import (
    ApprovalStatus,
    CashAdvance,
    EmployeeLoanRequest,
    EmploymentContract,
    LeaveRequest,
    LoanInstallment,
    OvertimeRequest,
    PayrollRun,
    RecruitmentApplication,
    TravelRequest,
)


def _scoped(user, entity, model):
    return scope_hr_queryset(user, entity, model.objects.all())


def _period(params):
    params = params or {}
    today = timezone.localdate()
    date_from = parse_date(str(params.get("date_from", ""))) if params.get("date_from") else None
    date_to = parse_date(str(params.get("date_to", ""))) if params.get("date_to") else None
    date_from = date_from or today.replace(day=1)
    date_to = date_to or today
    if date_to < date_from:
        date_from, date_to = date_to, date_from
    return date_from, date_to


def _money(value):
    return f"{Decimal(value or 0):,.2f}"


def _risk(key, severity, title, explanation, count, action, entity, url, evidence):
    return {
        "key": key,
        "severity": severity,
        "title": title,
        "explanation": explanation,
        "count": int(count or 0),
        "action": action,
        "entity": entity,
        "url": url,
        "evidence": evidence,
    }


def build_hr_intelligence(user, params=None):
    date_from, date_to = _period(params)
    today = timezone.localdate()
    active_employees = _scoped(user, "employees", Employee).filter(status=Employee.Status.ACTIVE)
    attendance = _scoped(user, "attendance", Attendance).filter(attendance_date__range=(date_from, date_to))
    leave = _scoped(user, "leave-requests", LeaveRequest).filter(
        start_date__lte=date_to,
        end_date__gte=date_from,
    )
    overtime = _scoped(user, "overtime", OvertimeRequest).filter(
        Q(actual_date_from__lte=date_to) | Q(actual_date_from__isnull=True, date_from__lte=date_to),
        Q(actual_date_to__gte=date_from) | Q(actual_date_to__isnull=True, date_to__gte=date_from),
    )
    contracts = _scoped(user, "contracts", EmploymentContract)
    applications = _scoped(user, "recruitment-applications", RecruitmentApplication)
    payroll_runs = _scoped(user, "payroll-runs", PayrollRun).filter(
        period__date_start__lte=date_to,
        period__date_end__gte=date_from,
    )
    cash_advances = _scoped(user, "cash-advances", CashAdvance)
    expenses = _scoped(user, "expenses", ExpenseClaim)
    loans = _scoped(user, "employee-loan-requests", EmployeeLoanRequest)
    loan_installments = _scoped(user, "loan-installments", LoanInstallment)
    travel = _scoped(user, "travel-requests", TravelRequest)

    attendance_summary = attendance.aggregate(
        total=Count("pk"),
        absent=Count("pk", filter=Q(status=Attendance.Status.ABSENT)),
        leave=Count("pk", filter=Q(status=Attendance.Status.LEAVE)),
        missing_checkout=Count("pk", filter=Q(check_out__isnull=True, status=Attendance.Status.PRESENT)),
    )
    leave_summary = leave.aggregate(
        approved=Count("pk", filter=Q(status=LeaveRequest.Status.APPROVED)),
        pending=Count("pk", filter=Q(status=LeaveRequest.Status.SUBMITTED)),
        days=Sum("days", filter=Q(status=LeaveRequest.Status.APPROVED)),
    )
    overtime_summary = overtime.aggregate(
        approved=Count("pk", filter=Q(status__in=[OvertimeRequest.Status.APPROVED, OvertimeRequest.Status.ACTUAL_RECORDED, OvertimeRequest.Status.DONE])),
        hours=Sum("actual_hours", filter=Q(status__in=[OvertimeRequest.Status.APPROVED, OvertimeRequest.Status.ACTUAL_RECORDED, OvertimeRequest.Status.DONE])),
        pending=Count("pk", filter=Q(status=OvertimeRequest.Status.WAITING_APPROVAL)),
    )
    payroll_summary = payroll_runs.aggregate(
        runs=Count("pk"),
        employees=Sum("employee_count"),
        gross=Sum("gross_amount"),
        net=Sum("net_amount"),
        blockers=Count("pk", filter=Q(status__in=[PayrollRun.Status.FAILED, PayrollRun.Status.CALCULATING, PayrollRun.Status.PREVIEWING])),
    )
    expiring_contracts = contracts.filter(
        status=EmploymentContract.Status.ACTIVE,
        end_date__isnull=False,
        end_date__range=(today, today + timedelta(days=30)),
    ).count()
    overdue_recruitment = applications.filter(
        outcome="active",
        stage_sla_deadline__isnull=False,
        stage_sla_deadline__lt=timezone.now(),
    ).count()
    active_recruitment = applications.filter(outcome="active").count()
    cash_advance_summary = cash_advances.aggregate(
        pending=Count("pk", filter=Q(status__in=[ApprovalStatus.SUBMITTED, ApprovalStatus.DRAFT])),
        settlement=Count("pk", filter=Q(workflow_state__in=[CashAdvance.WorkflowState.SETTLEMENT, CashAdvance.WorkflowState.RETURNED])),
        requested=Sum("amount"),
        disbursed=Sum("disbursed_amount"),
    )
    expense_summary = expenses.aggregate(
        pending=Count("pk", filter=Q(status=ExpenseClaim.Status.SUBMITTED)),
        return_due=Count("pk", filter=Q(status=ExpenseClaim.Status.RETURN_DUE)),
        total=Sum("amount"),
    )
    loan_summary = loans.aggregate(
        active=Count("pk", filter=Q(status__in=[EmployeeLoanRequest.Status.DISBURSED, EmployeeLoanRequest.Status.ACTIVE])),
        outstanding=Sum("installments__principal", filter=Q(installments__status__in=[LoanInstallment.Status.SCHEDULED, LoanInstallment.Status.DUE, LoanInstallment.Status.OVERDUE])),
    )
    overdue_installments = loan_installments.filter(
        due_date__lt=today,
        status__in=[LoanInstallment.Status.SCHEDULED, LoanInstallment.Status.DUE, LoanInstallment.Status.OVERDUE],
    ).count()
    upcoming_travel = travel.filter(
        workflow_state__in=[TravelRequest.WorkflowState.CONFIRMED, TravelRequest.WorkflowState.ON_TRAVEL],
        date_start__gte=today,
        date_start__lte=today + timedelta(days=30),
    ).count()

    present_count = attendance_summary["total"] or 0
    absent_count = attendance_summary["absent"] or 0
    attendance_rate = round(((present_count - absent_count) / present_count * 100), 2) if present_count else 0
    risk_items = []
    if attendance_summary["missing_checkout"]:
        risk_items.append(_risk(
            "attendance-missing-checkout", "High", "Attendance missing check-outs",
            "Present attendance rows have no recorded check-out and may block reliable work-hour and payroll valuation.",
            attendance_summary["missing_checkout"], "Review attendance corrections", "attendance",
            reverse("entity_list", args=["attendance"]),
            {"missing_checkout": attendance_summary["missing_checkout"], "date_from": str(date_from), "date_to": str(date_to)},
        ))
    if absent_count:
        risk_items.append(_risk(
            "attendance-absence", "Medium", "Absence signal",
            "Absence rows are present in the selected period and should be reconciled against approved leave or exceptions.",
            absent_count, "Open attendance analysis", "attendance-analysis",
            reverse("hr_feature", kwargs={"feature": "attendance-analysis"}),
            {"absent": absent_count, "attendance_total": present_count},
        ))
    if leave_summary["pending"]:
        risk_items.append(_risk(
            "leave-pending", "Medium", "Leave requests awaiting decision",
            "Submitted leave requests can change coverage and payroll inputs after the run checklist is prepared.",
            leave_summary["pending"], "Review leave requests", "leave-requests",
            reverse("entity_list", args=["leave-requests"]),
            {"pending": leave_summary["pending"], "approved_days": float(leave_summary["days"] or 0)},
        ))
    if overtime_summary["pending"]:
        risk_items.append(_risk(
            "overtime-pending", "High", "Overtime approval backlog",
            "Waiting overtime records may change gross payroll and should be resolved before payroll generation.",
            overtime_summary["pending"], "Review overtime approvals", "overtime",
            reverse("entity_list", args=["overtime"]),
            {"pending": overtime_summary["pending"], "approved_hours": float(overtime_summary["hours"] or 0)},
        ))
    if payroll_summary["blockers"]:
        risk_items.append(_risk(
            "payroll-readiness", "High", "Payroll readiness blockers",
            "Payroll runs are calculating, previewing, or failed; downstream approval/payment should remain gated.",
            payroll_summary["blockers"], "Open payroll runs", "payroll-runs",
            reverse("entity_list", args=["payroll-runs"]),
            {"blocked_runs": payroll_summary["blockers"], "gross": _money(payroll_summary["gross"])},
        ))
    if expiring_contracts:
        risk_items.append(_risk(
            "contract-expiry", "Medium", "Contracts expiring within 30 days",
            "Active contracts approaching end date need renewal or offboarding decisions before the effective date.",
            expiring_contracts, "Review expiring contracts", "contracts",
            reverse("entity_list", args=["contracts"]),
            {"within_days": 30, "contracts": expiring_contracts},
        ))
    if overdue_recruitment:
        risk_items.append(_risk(
            "recruitment-sla", "Medium", "Recruitment applications over stage SLA",
            "Active applications have passed their configured stage target and need an owner decision or next action.",
            overdue_recruitment, "Open recruitment applications", "recruitment-applications",
            reverse("entity_list", args=["recruitment-applications"]),
            {"overdue": overdue_recruitment, "active": active_recruitment},
        ))
    if cash_advance_summary["settlement"]:
        risk_items.append(_risk(
            "cash-advance-settlement", "High", "Cash advances awaiting settlement",
            "Approved advances have been disbursed but their return or expense settlement is still open.",
            cash_advance_summary["settlement"], "Review advance returns and expense conversion", "cash-advances",
            reverse("entity_list", args=["cash-advances"]),
            {"settlement": cash_advance_summary["settlement"], "disbursed": _money(cash_advance_summary["disbursed"])},
        ))
    if expense_summary["return_due"]:
        risk_items.append(_risk(
            "expense-return-due", "Medium", "Expense claims with advance returns due",
            "Expense claims consumed less than their linked advance and require a recorded return before closure.",
            expense_summary["return_due"], "Review expense settlements", "expenses",
            reverse("entity_list", args=["expenses"]),
            {"return_due": expense_summary["return_due"], "expense_total": _money(expense_summary["total"])},
        ))
    if overdue_installments:
        risk_items.append(_risk(
            "loan-overdue-installments", "High", "Overdue employee-loan installments",
            "Loan installments are past due and may require manual repayment or payroll recovery.",
            overdue_installments, "Review loan repayments", "loan-installments",
            reverse("entity_list", args=["loan-installments"]),
            {"overdue_installments": overdue_installments, "outstanding": _money(loan_summary["outstanding"])},
        ))
    if upcoming_travel:
        risk_items.append(_risk(
            "upcoming-travel", "Low", "Upcoming approved travel",
            "Approved trips in the next 30 days should have their advance and settlement path confirmed.",
            upcoming_travel, "Review travel requests", "travel-requests",
            reverse("entity_list", args=["travel-requests"]),
            {"upcoming_travel": upcoming_travel, "within_days": 30},
        ))

    risk_items.sort(key=lambda item: ({"High": 0, "Medium": 1, "Low": 2}.get(item["severity"], 3), -item["count"]))
    return {
        "template_name": "hr/hr_intelligence.html",
        "view_type": "hr_intelligence",
        "date_from": date_from,
        "date_to": date_to,
        "metrics": [
            {"label": "Active Headcount", "value": active_employees.count(), "detail": "Scoped active employees", "tone": "blue"},
            {"label": "Attendance Reliability", "value": f"{attendance_rate:.2f}%", "detail": f"{present_count} rows in period", "tone": "green" if attendance_rate >= 95 else "amber"},
            {"label": "Approved Leave Days", "value": f"{Decimal(leave_summary['days'] or 0):,.2f}", "detail": f"{leave_summary['approved'] or 0} approved requests", "tone": "amber"},
            {"label": "Overtime Hours", "value": f"{Decimal(overtime_summary['hours'] or 0):,.2f}", "detail": f"{overtime_summary['approved'] or 0} approved records", "tone": "violet"},
            {"label": "Payroll Gross", "value": _money(payroll_summary["gross"]), "detail": f"{payroll_summary['runs'] or 0} overlapping runs", "tone": "green"},
            {"label": "Advance Settlement", "value": cash_advance_summary["settlement"] or 0, "detail": f"{_money(cash_advance_summary['disbursed'])} disbursed", "tone": "red" if cash_advance_summary["settlement"] else "green"},
            {"label": "Loan Overdue", "value": overdue_installments, "detail": f"{_money(loan_summary['outstanding'])} outstanding", "tone": "red" if overdue_installments else "green"},
            {"label": "High-risk Signals", "value": sum(item["severity"] == "High" for item in risk_items), "detail": "Evidence-linked items", "tone": "red" if any(item["severity"] == "High" for item in risk_items) else "green"},
        ],
        "summary": {
            "attendance": attendance_summary,
            "leave": {**leave_summary, "days": float(leave_summary["days"] or 0)},
            "overtime": {**overtime_summary, "hours": float(overtime_summary["hours"] or 0)},
            "payroll": {**payroll_summary, "gross": _money(payroll_summary["gross"]), "net": _money(payroll_summary["net"])},
            "recruitment": {"active": active_recruitment, "overdue": overdue_recruitment},
            "contracts": {"expiring_30_days": expiring_contracts},
            "cash_advances": {**cash_advance_summary, "requested": _money(cash_advance_summary["requested"]), "disbursed": _money(cash_advance_summary["disbursed"])},
            "expenses": {**expense_summary, "total": _money(expense_summary["total"])},
            "loans": {**loan_summary, "outstanding": _money(loan_summary["outstanding"]), "overdue_installments": overdue_installments},
            "travel": {"upcoming_30_days": upcoming_travel},
        },
        "risk_items": risk_items[:50],
        "risk_count": len(risk_items),
        "generated_at": timezone.now(),
    }


register_hr_analytics_builder("hr-intelligence", build_hr_intelligence)
