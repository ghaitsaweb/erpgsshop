"""Small action endpoints for HR employee-finance workflows."""

from django.contrib.auth.decorators import login_required
from django.core.exceptions import ValidationError
from django.shortcuts import get_object_or_404, redirect
from django.utils.dateparse import parse_date
from django.views.decorators.http import require_POST

from modules.finance.models import ExpenseClaim, ExpenseClaimLine

from .access import can_hr_entity_action, scope_hr_queryset
from .employee_finance import (
    add_expense_attachment,
    close_cash_advance,
    convert_cash_advance_to_expense,
    generate_loan_schedule,
    post_expense_reimbursement,
    post_cash_advance_disbursement,
    post_cash_advance_return,
    record_manual_loan_repayment,
    transition_employee_loan_request,
    transition_travel_request,
    upsert_expense_tax_line,
)
from .models import CashAdvance, EmployeeLoanRequest, TravelRequest


def _redirect_entity(entity, pk):
    return redirect("entity_edit", entity=entity, pk=pk)


@login_required
@require_POST
def cash_advance_disburse(request, pk):
    if not can_hr_entity_action(request.user, "cash-advances", "change"):
        return redirect("dashboard")
    advance = get_object_or_404(scope_hr_queryset(request.user, "cash-advances", CashAdvance), pk=pk)
    try:
        post_cash_advance_disbursement(
            advance,
            amount=request.POST.get("amount"),
            reference=request.POST.get("reference", ""),
            method=request.POST.get("method") or None,
            notes=request.POST.get("notes", ""),
            actor=request.user,
        )
    except (ValidationError, ValueError):
        return _redirect_entity("cash-advances", pk)
    return _redirect_entity("cash-advances", pk)


@login_required
@require_POST
def cash_advance_return(request, pk):
    if not can_hr_entity_action(request.user, "cash-advances", "change"):
        return redirect("dashboard")
    advance = get_object_or_404(scope_hr_queryset(request.user, "cash-advances", CashAdvance), pk=pk)
    try:
        post_cash_advance_return(
            advance,
            amount=request.POST.get("amount"),
            reference=request.POST.get("reference", ""),
            notes=request.POST.get("notes", ""),
            actor=request.user,
        )
    except (ValidationError, ValueError):
        return _redirect_entity("cash-advances", pk)
    return _redirect_entity("cash-advances", pk)


@login_required
@require_POST
def cash_advance_settle(request, pk, action):
    if not can_hr_entity_action(request.user, "cash-advances", "change"):
        return redirect("dashboard")
    advance = get_object_or_404(scope_hr_queryset(request.user, "cash-advances", CashAdvance), pk=pk)
    try:
        if action == "convert":
            convert_cash_advance_to_expense(advance, reference=request.POST.get("reference", ""), actor=request.user)
        elif action == "close":
            close_cash_advance(advance, reason=request.POST.get("reason", ""), notes=request.POST.get("notes", ""), actor=request.user)
        else:
            raise ValidationError("Unsupported Cash Advance settlement action.")
    except ValidationError:
        pass
    return _redirect_entity("cash-advances", pk)


@login_required
@require_POST
def travel_request_action(request, pk, action):
    if not can_hr_entity_action(request.user, "travel-requests", "change"):
        return redirect("dashboard")
    travel = get_object_or_404(scope_hr_queryset(request.user, "travel-requests", TravelRequest), pk=pk)
    try:
        transition_travel_request(travel, action, request.user, reason=request.POST.get("reason", ""))
    except ValidationError:
        return _redirect_entity("travel-requests", pk)
    return _redirect_entity("travel-requests", pk)


@login_required
@require_POST
def employee_loan_action(request, pk, action):
    if not can_hr_entity_action(request.user, "employee-loan-requests", "change"):
        return redirect("dashboard")
    loan = get_object_or_404(scope_hr_queryset(request.user, "employee-loan-requests", EmployeeLoanRequest), pk=pk)
    try:
        transition_employee_loan_request(
            loan,
            action,
            request.user,
            reason=request.POST.get("reason", ""),
            reference=request.POST.get("reference", ""),
            amount=request.POST.get("amount") or None,
        )
    except (ValidationError, ValueError):
        return _redirect_entity("employee-loan-requests", pk)
    return _redirect_entity("employee-loan-requests", pk)


@login_required
@require_POST
def expense_claim_attachment(request, pk):
    if not can_hr_entity_action(request.user, "expenses", "change"):
        return redirect("dashboard")
    expense = get_object_or_404(scope_hr_queryset(request.user, "expenses", ExpenseClaim), pk=pk)
    upload = request.FILES.get("file")
    line = None
    line_id = request.POST.get("line_id", "")
    if line_id.isdecimal():
        line = get_object_or_404(ExpenseClaimLine, pk=int(line_id), expense_id=expense.pk)
    if upload:
        try:
            add_expense_attachment(
                expense,
                name=upload.name,
                file_content=upload.read(),
                content_type=upload.content_type,
                actor=request.user,
                line=line,
            )
        except ValidationError:
            pass
    return _redirect_entity("expenses", pk)


@login_required
@require_POST
def expense_claim_reimburse(request, pk):
    if not can_hr_entity_action(request.user, "expenses", "change"):
        return redirect("dashboard")
    expense = get_object_or_404(scope_hr_queryset(request.user, "expenses", ExpenseClaim), pk=pk)
    try:
        post_expense_reimbursement(
            expense,
            amount=request.POST.get("amount"),
            reference=request.POST.get("reference", ""),
            method=request.POST.get("method") or None,
            notes=request.POST.get("notes", ""),
            actor=request.user,
        )
    except (ValidationError, ValueError):
        pass
    return _redirect_entity("expenses", pk)


@login_required
@require_POST
def expense_claim_tax_line(request, pk):
    if not can_hr_entity_action(request.user, "expenses", "change"):
        return redirect("dashboard")
    expense = get_object_or_404(scope_hr_queryset(request.user, "expenses", ExpenseClaim), pk=pk)
    try:
        upsert_expense_tax_line(
            expense,
            code=request.POST.get("code", ""),
            rate=request.POST.get("rate", "0"),
            base_amount=request.POST.get("base_amount", "0"),
            jurisdiction=request.POST.get("jurisdiction", "ID"),
        )
    except (ValidationError, ValueError):
        pass
    return _redirect_entity("expenses", pk)


@login_required
@require_POST
def employee_loan_schedule(request, pk):
    if not can_hr_entity_action(request.user, "employee-loan-requests", "change"):
        return redirect("dashboard")
    loan = get_object_or_404(scope_hr_queryset(request.user, "employee-loan-requests", EmployeeLoanRequest), pk=pk)
    try:
        generate_loan_schedule(loan, request.user)
    except ValidationError:
        pass
    return _redirect_entity("employee-loan-requests", pk)


@login_required
@require_POST
def employee_loan_repay(request, pk):
    if not can_hr_entity_action(request.user, "employee-loan-requests", "change"):
        return redirect("dashboard")
    loan = get_object_or_404(scope_hr_queryset(request.user, "employee-loan-requests", EmployeeLoanRequest), pk=pk)
    try:
        record_manual_loan_repayment(
            loan,
            amount=request.POST.get("amount"),
            reference=request.POST.get("reference", ""),
            payment_date=parse_date(request.POST.get("payment_date", "")) or None,
            notes=request.POST.get("notes", ""),
            actor=request.user,
        )
    except (ValidationError, ValueError):
        pass
    return _redirect_entity("employee-loan-requests", pk)
