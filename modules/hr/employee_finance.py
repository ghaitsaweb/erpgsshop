"""Native HR employee-finance workflows.

This module owns the HMX-shaped transaction lifecycles for travel, advances,
expense settlement, and employee loans.  The generic entity layer only renders
records and dispatches actions; it does not calculate balances or move money.
"""

from calendar import monthrange
import hashlib
import os
from decimal import Decimal, ROUND_HALF_UP

from django.core.exceptions import ValidationError
from django.db import transaction
from django.db.models import Sum
from django.utils import timezone

from modules.finance.models import ExpenseClaim

from .models import (
    ApprovalStatus,
    CashAdvance,
    CashAdvanceDisbursement,
    CashAdvanceReturn,
    EmployeeLoanRequest,
    EmployeeLoanRequestHistory,
    EmployeeLoanScheduleSnapshot,
    HRExpenseReimbursement,
    HRWorkflowAudit,
    LoanInstallment,
    PayrollPaymentMethod,
    TravelRequest,
)


ZERO = Decimal("0.00")
CENT = Decimal("0.01")


def _money(value):
    return Decimal(value or 0).quantize(CENT, rounding=ROUND_HALF_UP)


def _add_months(day, months):
    month_index = day.month - 1 + months
    year = day.year + month_index // 12
    month = month_index % 12 + 1
    return day.replace(year=year, month=month, day=min(day.day, monthrange(year, month)[1]))


def _audit(company, entity, record_id, action, previous, current, actor, details=None):
    if actor is None:
        return None
    return HRWorkflowAudit.objects.create(
        company=company,
        entity=entity,
        record_id=record_id,
        action=action,
        previous_status=previous or "",
        new_status=current or "",
        actor=actor,
        details=details or {},
    )


def _cash_advance_totals(advance):
    disbursed = advance.disbursements.filter(status=CashAdvanceDisbursement.Status.POSTED).aggregate(total=Sum("amount"))["total"] or ZERO
    returned = advance.returns.filter(status=CashAdvanceReturn.Status.POSTED).aggregate(total=Sum("amount"))["total"] or ZERO
    return _money(disbursed), _money(returned)


@transaction.atomic
def post_cash_advance_disbursement(advance, *, amount, reference, actor=None, method=None, notes=""):
    locked = CashAdvance.objects.select_for_update().select_related("employee__company").get(pk=advance.pk)
    if locked.status != ApprovalStatus.APPROVED:
        raise ValidationError("Only an approved Cash Advance can be disbursed.")
    amount = _money(amount)
    if amount <= ZERO:
        raise ValidationError("Disbursement amount must be greater than zero.")
    disbursed, returned = _cash_advance_totals(locked)
    outstanding = _money(locked.amount - disbursed + returned)
    if amount > outstanding:
        raise ValidationError("Disbursement exceeds the outstanding approved amount.")
    previous = locked.workflow_state
    event = CashAdvanceDisbursement(
        advance=locked,
        amount=amount,
        reference=(reference or "").strip(),
        method=method or CashAdvanceDisbursement.Method.BANK,
        status=CashAdvanceDisbursement.Status.POSTED,
        actor=actor,
        notes=notes or "",
    )
    event.full_clean()
    event.save()
    disbursed, returned = _cash_advance_totals(locked)
    locked.disbursed_amount = disbursed
    locked.returned_amount = returned
    locked.disbursement_reference = event.reference
    locked.disbursement_date = event.disbursement_date
    locked.workflow_state = (
        CashAdvance.WorkflowState.DISBURSED
        if disbursed >= _money(locked.amount)
        else CashAdvance.WorkflowState.PARTIALLY_DISBURSED
    )
    locked.save(update_fields=["disbursed_amount", "returned_amount", "disbursement_reference", "disbursement_date", "workflow_state", "updated_at"])
    _audit(locked.employee.company, "cash-advances", locked.pk, "disburse", previous, locked.workflow_state, actor, {"amount": str(amount), "reference": event.reference})
    return event


@transaction.atomic
def post_cash_advance_return(advance, *, amount, reference, actor=None, return_date=None, notes=""):
    locked = CashAdvance.objects.select_for_update().select_related("employee__company").get(pk=advance.pk)
    disbursed, returned = _cash_advance_totals(locked)
    amount = _money(amount)
    if disbursed <= ZERO:
        raise ValidationError("A Cash Advance must be disbursed before it can be returned.")
    if amount <= ZERO or amount > _money(disbursed - returned):
        raise ValidationError("Return amount exceeds the outstanding disbursed amount.")
    event = CashAdvanceReturn(
        advance=locked,
        amount=amount,
        reference=(reference or "").strip(),
        return_date=return_date or timezone.localdate(),
        status=CashAdvanceReturn.Status.POSTED,
        actor=actor,
        notes=notes or "",
    )
    event.full_clean()
    event.save()
    disbursed, returned = _cash_advance_totals(locked)
    locked.disbursed_amount = disbursed
    locked.returned_amount = returned
    locked.return_date = event.return_date
    fully_returned = returned >= disbursed
    locked.workflow_state = CashAdvance.WorkflowState.RETURNED if fully_returned else CashAdvance.WorkflowState.SETTLEMENT
    locked.closed_at = None
    locked.closed_reason = ""
    locked.save(update_fields=["disbursed_amount", "returned_amount", "return_date", "workflow_state", "closed_at", "closed_reason", "updated_at"])
    _audit(locked.employee.company, "cash-advances", locked.pk, "return", CashAdvance.WorkflowState.DISBURSED, locked.workflow_state, actor, {"amount": str(amount), "reference": event.reference})
    return event


@transaction.atomic
def convert_cash_advance_to_expense(advance, *, reference="", actor=None):
    """Convert a disbursed advance into one draft Expense Claim."""
    locked = CashAdvance.objects.select_for_update().select_related("employee__company").get(pk=advance.pk)
    if locked.status != ApprovalStatus.APPROVED:
        raise ValidationError("Only an approved Cash Advance can be converted to an Expense Claim.")
    existing = ExpenseClaim.objects.filter(cash_advance=locked).first()
    if existing:
        return existing
    disbursed, returned = _cash_advance_totals(locked)
    if disbursed <= ZERO:
        raise ValidationError("Disburse the Cash Advance before converting it to an Expense Claim.")
    if disbursed <= returned:
        raise ValidationError("A fully returned Cash Advance has no expense balance to convert.")
    previous = locked.workflow_state
    expense = ExpenseClaim.objects.create(
        company=locked.employee.company,
        employee=locked.employee,
        cash_advance=locked,
        reference=(reference or f"ADV-{locked.number}").strip(),
        claim_date=timezone.localdate(),
        category="Cash Advance Settlement",
        amount=_money(disbursed - returned),
        description=locked.purpose,
        status=ExpenseClaim.Status.DRAFT,
    )
    locked.workflow_state = CashAdvance.WorkflowState.SETTLEMENT
    locked.save(update_fields=["workflow_state", "updated_at"])
    _audit(locked.employee.company, "cash-advances", locked.pk, "convert-to-expense", previous, locked.workflow_state, actor, {"expense_id": expense.pk})
    return expense


@transaction.atomic
def close_cash_advance(advance, *, reason, actor=None, notes=""):
    locked = CashAdvance.objects.select_for_update().select_related("employee__company").get(pk=advance.pk)
    reason = (reason or "").strip().lower()
    if reason not in {"returned", "written_off", "cancelled"}:
        raise ValidationError("Cash Advance close reason must be returned, written_off, or cancelled.")
    disbursed, returned = _cash_advance_totals(locked)
    if reason == "returned" and returned < disbursed:
        raise ValidationError("Record the full outstanding return before closing the Cash Advance as returned.")
    previous = locked.workflow_state
    locked.workflow_state = CashAdvance.WorkflowState.SETTLED
    locked.closed_at = timezone.now()
    locked.closed_reason = reason
    locked.save(update_fields=["workflow_state", "closed_at", "closed_reason", "updated_at"])
    _audit(locked.employee.company, "cash-advances", locked.pk, "close", previous, locked.workflow_state, actor, {"reason": reason, "notes": notes or ""})
    return locked


@transaction.atomic
def post_expense_reimbursement(expense, *, amount, reference, actor=None, method=None, notes=""):
    locked = ExpenseClaim.objects.select_for_update().select_related("company", "employee").get(pk=expense.pk)
    if locked.status not in {ExpenseClaim.Status.APPROVED, ExpenseClaim.Status.WAITING_FOR_PAYROLL, ExpenseClaim.Status.PAID, ExpenseClaim.Status.CLOSED}:
        raise ValidationError("Only an approved Expense Claim can be reimbursed.")
    amount = _money(amount)
    if amount <= ZERO:
        raise ValidationError("Reimbursement amount must be greater than zero.")
    reserved = locked.hr_reimbursements.filter(status__in={HRExpenseReimbursement.Status.RESERVED, HRExpenseReimbursement.Status.POSTED}).aggregate(total=Sum("amount"))["total"] or ZERO
    if _money(reserved) + amount > _money(locked.amount):
        raise ValidationError("Total reimbursements cannot exceed the Expense Claim amount.")
    reimbursement_method = method or HRExpenseReimbursement.Method.BANK
    is_payroll = reimbursement_method == HRExpenseReimbursement.Method.PAYROLL
    event = HRExpenseReimbursement(
        expense=locked,
        amount=amount,
        reference=(reference or "").strip(),
        method=reimbursement_method,
        status=HRExpenseReimbursement.Status.RESERVED if is_payroll else HRExpenseReimbursement.Status.POSTED,
        payment_date=None if is_payroll else timezone.now(),
        actor=actor,
        notes=notes or "",
    )
    event.full_clean()
    event.save()
    total_paid = locked.hr_reimbursements.filter(status=HRExpenseReimbursement.Status.POSTED).aggregate(total=Sum("amount"))["total"] or ZERO
    if not is_payroll and _money(total_paid) >= _money(locked.amount):
        locked.status = ExpenseClaim.Status.CLOSED
    elif is_payroll:
        locked.status = ExpenseClaim.Status.WAITING_FOR_PAYROLL
    else:
        locked.status = ExpenseClaim.Status.PAID
    locked.save(update_fields=["status", "updated_at"])
    _audit(locked.company, "expenses", locked.pk, "reimburse", "approved", locked.status, actor, {"amount": str(amount), "reference": event.reference, "method": reimbursement_method})
    return event


@transaction.atomic
def add_expense_attachment(expense, *, name, file_content, content_type="", actor=None, line=None):
    """Store one immutable expense/expense-line attachment in the HR ledger."""
    from .models import HRExpenseClaimAttachment

    locked = ExpenseClaim.objects.select_for_update().get(pk=expense.pk)
    if locked.status not in {ExpenseClaim.Status.DRAFT, ExpenseClaim.Status.SUBMITTED}:
        raise ValidationError("Attachments can only be added before an Expense Claim is approved.")
    payload = bytes(file_content or b"")
    if not payload:
        raise ValidationError("Expense attachment cannot be empty.")
    if len(payload) > 10 * 1024 * 1024:
        raise ValidationError("Expense attachment cannot exceed 10 MB.")
    extension = os.path.splitext(name or "")[1].lower()
    if extension not in {".pdf", ".png", ".jpg", ".jpeg", ".webp", ".doc", ".docx", ".xls", ".xlsx"}:
        raise ValidationError("Unsupported expense attachment type.")
    if line is not None and line.expense_id != locked.pk:
        raise ValidationError("Expense attachment line must belong to the Expense Claim.")
    return HRExpenseClaimAttachment.objects.create(
        expense=locked,
        line=line,
        name=(name or "attachment").strip()[:180],
        content_type=content_type or "application/octet-stream",
        file_content=payload,
        file_hash=hashlib.sha256(payload).hexdigest(),
        file_size=len(payload),
        uploaded_by=actor,
    )


@transaction.atomic
def upsert_expense_tax_line(expense, *, code, rate, base_amount, jurisdiction="ID"):
    from .models import HRExpenseClaimTaxLine

    locked = ExpenseClaim.objects.select_for_update().get(pk=expense.pk)
    if locked.status not in {ExpenseClaim.Status.DRAFT, ExpenseClaim.Status.SUBMITTED}:
        raise ValidationError("Expense tax lines cannot change after approval.")
    line, _created = HRExpenseClaimTaxLine.objects.update_or_create(
        expense=locked,
        code=(code or "").strip().upper(),
        defaults={
            "rate": Decimal(rate or 0),
            "base_amount": _money(base_amount),
            "jurisdiction": (jurisdiction or "ID").strip().upper(),
        },
    )
    line.full_clean()
    line.save(update_fields=["rate", "base_amount", "tax_amount", "jurisdiction", "updated_at"])
    return line


def expense_settlement_breakdown(expense):
    """Return the same untaxed/tax/advance/reimbursement contract used by HMX."""
    taxes = expense.hr_tax_lines.aggregate(base=Sum("base_amount"), tax=Sum("tax_amount"))
    reimbursements = expense.hr_reimbursements.filter(status=HRExpenseReimbursement.Status.POSTED).aggregate(total=Sum("amount"))["total"] or ZERO
    advance_amount = expense.cash_advance.amount if expense.cash_advance_id else ZERO
    amount = _money(expense.amount)
    tax = _money(taxes["tax"])
    untaxed = _money(amount - tax)
    return {
        "untaxed_amount": untaxed,
        "tax_amount": tax,
        "total_amount": amount,
        "advance_amount": _money(advance_amount),
        "reimbursed_amount": _money(reimbursements),
        "to_reimburse": _money(max(amount - advance_amount - reimbursements, ZERO)),
        "to_return": _money(max(advance_amount - amount, ZERO)),
    }


def _travel_total(request):
    line_total = request.lines.aggregate(total=Sum("subtotal"))["total"] or ZERO
    return _money(line_total or request.estimated_amount)


@transaction.atomic
def transition_travel_request(request, action, actor=None, *, reason=""):
    locked = TravelRequest.objects.select_for_update().select_related("employee__company", "travel_package").get(pk=request.pk)
    previous = locked.workflow_state
    now = timezone.now()
    if action == "submit":
        if locked.workflow_state != TravelRequest.WorkflowState.DRAFT:
            raise ValidationError("Only a draft Travel Request can be submitted.")
        locked.status = ApprovalStatus.SUBMITTED
        locked.workflow_state = TravelRequest.WorkflowState.WAITING_APPROVAL
    elif action == "approve":
        if locked.workflow_state != TravelRequest.WorkflowState.WAITING_APPROVAL:
            raise ValidationError("Only a Travel Request waiting for approval can be approved.")
        locked.status = ApprovalStatus.APPROVED
        locked.workflow_state = TravelRequest.WorkflowState.CONFIRMED
        locked.approved_at = now
        locked.approver = actor
    elif action == "reject":
        if locked.workflow_state != TravelRequest.WorkflowState.WAITING_APPROVAL:
            raise ValidationError("Only a Travel Request waiting for approval can be rejected.")
        locked.status = ApprovalStatus.REJECTED
        locked.workflow_state = TravelRequest.WorkflowState.REJECTED
        locked.cancel_reason = (reason or "").strip()
    elif action == "cancel":
        if locked.workflow_state not in {TravelRequest.WorkflowState.DRAFT, TravelRequest.WorkflowState.WAITING_APPROVAL, TravelRequest.WorkflowState.CONFIRMED}:
            raise ValidationError("This Travel Request cannot be cancelled in its current state.")
        if locked.cash_advance_id or locked.expense_claim_id:
            raise ValidationError("A Travel Request linked to an Advance or Expense cannot be cancelled.")
        locked.status = ApprovalStatus.CANCELLED
        locked.workflow_state = TravelRequest.WorkflowState.CANCELLED
        locked.cancel_reason = (reason or "").strip()
        locked.cancelled_at = now
    elif action == "start":
        if locked.workflow_state != TravelRequest.WorkflowState.CONFIRMED:
            raise ValidationError("Only an approved Travel Request can start travel.")
        locked.workflow_state = TravelRequest.WorkflowState.ON_TRAVEL
    elif action == "return":
        if locked.workflow_state not in {TravelRequest.WorkflowState.CONFIRMED, TravelRequest.WorkflowState.ON_TRAVEL}:
            raise ValidationError("Only an approved or active Travel Request can be returned.")
        locked.workflow_state = TravelRequest.WorkflowState.RETURNED
        locked.return_date = timezone.localdate()
        locked.returned_at = now
    elif action == "create-cash-advance":
        if locked.workflow_state not in {TravelRequest.WorkflowState.CONFIRMED, TravelRequest.WorkflowState.ON_TRAVEL}:
            raise ValidationError("Create a Cash Advance only after travel approval.")
        if not locked.need_cash_advance:
            raise ValidationError("Cash Advance is disabled for this Travel Request.")
        if not locked.cash_advance_id:
            advance = CashAdvance.objects.create(
                employee=locked.employee,
                number=f"TRAVEL-{locked.number}",
                request_date=timezone.localdate(),
                expected_use_date=locked.expected_use_date or locked.date_start,
                amount=_travel_total(locked),
                purpose=locked.purpose,
                settlement_due_date=locked.expected_settlement_date or locked.date_end,
                status=ApprovalStatus.APPROVED,
                workflow_state=CashAdvance.WorkflowState.CONFIRMED,
                approver=actor,
            )
            locked.cash_advance = advance
        locked.workflow_state = TravelRequest.WorkflowState.CONFIRMED
    elif action == "create-expense":
        if locked.workflow_state not in {TravelRequest.WorkflowState.RETURNED, TravelRequest.WorkflowState.ON_TRAVEL, TravelRequest.WorkflowState.CONFIRMED}:
            raise ValidationError("Create an Expense Claim only for an approved Travel Request.")
        if not locked.need_expense:
            raise ValidationError("Expense Claim is disabled for this Travel Request.")
        if not locked.expense_claim:
            amount = _travel_total(locked)
            if amount <= ZERO:
                raise ValidationError("Add at least one travel amount before creating an Expense Claim.")
            expense = ExpenseClaim.objects.create(
                company=locked.employee.company,
                employee=locked.employee,
                cash_advance=locked.cash_advance,
                reference=f"TRAVEL-{locked.number}",
                claim_date=locked.return_date or timezone.localdate(),
                category="Travel",
                amount=amount,
                description=locked.purpose,
                status=ExpenseClaim.Status.DRAFT,
            )
            locked.expense_claim = expense
        locked.workflow_state = TravelRequest.WorkflowState.EXPENSE_CREATED
    else:
        raise ValidationError("Unsupported Travel Request action.")
    locked.full_clean()
    locked.save(update_fields=["status", "workflow_state", "approved_at", "returned_at", "return_date", "cancel_reason", "cancelled_at", "approver", "cash_advance", "expense_claim", "updated_at"])
    _audit(locked.employee.company, "travel-requests", locked.pk, action, previous, locked.workflow_state, actor, {"reason": reason or ""})
    return locked


def _record_loan_history(request, previous, action, actor=None, reason=""):
    return EmployeeLoanRequestHistory.objects.create(
        request=request,
        from_status=previous or "",
        to_status=request.status,
        action=action,
        actor=actor,
        reason=reason or "",
        snapshot={"number": request.number, "amount": str(request.amount), "term_months": request.term_months},
    )


def _loan_schedule(request):
    principal = _money(request.amount)
    months = max(int(request.term_months or 1), 1)
    rate = Decimal(request.interest_rate or 0) / Decimal("100")
    method = request.loan_type.interest_method if request.loan_type_id else "none"
    rows = []
    remaining = principal
    for sequence in range(1, months + 1):
        if method == "declining":
            interest = _money(remaining * rate / Decimal(months))
        elif method == "flat":
            interest = _money(principal * rate / Decimal(months))
        else:
            interest = ZERO
        principal_part = _money(principal / Decimal(months)) if sequence < months else _money(remaining)
        rows.append({"sequence": sequence, "due_date": _add_months(request.request_date, sequence), "principal": principal_part, "interest": interest, "total": _money(principal_part + interest)})
        remaining = _money(remaining - principal_part)
    return method, rows


@transaction.atomic
def generate_loan_schedule(request, actor=None):
    locked = EmployeeLoanRequest.objects.select_for_update().select_related("employee__company", "loan_type").get(pk=request.pk)
    if locked.status not in {EmployeeLoanRequest.Status.CONFIRMED, EmployeeLoanRequest.Status.DISBURSED, EmployeeLoanRequest.Status.ACTIVE}:
        raise ValidationError("A loan schedule can be generated only after approval.")
    active = locked.installments.filter(status__in={LoanInstallment.Status.PAID, LoanInstallment.Status.DUE, LoanInstallment.Status.OVERDUE}).exists()
    if active:
        raise ValidationError("A loan with paid or due installments cannot have its schedule replaced.")
    locked.installments.exclude(status=LoanInstallment.Status.PAID).delete()
    method, rows = _loan_schedule(locked)
    installments = [
        LoanInstallment(loan=locked, sequence=row["sequence"], due_date=row["due_date"], principal=row["principal"], interest=row["interest"], status=LoanInstallment.Status.SCHEDULED)
        for row in rows
    ]
    LoanInstallment.objects.bulk_create(installments)
    version = (locked.schedule_snapshots.order_by("-version").values_list("version", flat=True).first() or 0) + 1
    total_interest = _money(sum((row["interest"] for row in rows), ZERO))
    total_repayment = _money(sum((row["total"] for row in rows), ZERO))
    snapshot = EmployeeLoanScheduleSnapshot.objects.create(
        request=locked,
        version=version,
        calculation_method=method,
        principal=locked.amount,
        total_interest=total_interest,
        total_repayment=total_repayment,
        generated_by=actor,
        schedule=[{**row, "due_date": row["due_date"].isoformat(), "principal": str(row["principal"]), "interest": str(row["interest"]), "total": str(row["total"])} for row in rows],
    )
    return snapshot


@transaction.atomic
def transition_employee_loan_request(request, action, actor=None, *, reason="", reference="", amount=None):
    locked = EmployeeLoanRequest.objects.select_for_update().select_related("employee__company", "loan_type").get(pk=request.pk)
    previous = locked.status
    now = timezone.now()
    if action == "submit":
        if previous != EmployeeLoanRequest.Status.DRAFT:
            raise ValidationError("Only a draft loan request can be submitted.")
        locked.status = EmployeeLoanRequest.Status.WAITING
    elif action == "approve":
        if previous != EmployeeLoanRequest.Status.WAITING:
            raise ValidationError("Only a loan request waiting for approval can be approved.")
        locked.status = EmployeeLoanRequest.Status.CONFIRMED
        locked.approved_at = now
        locked.disbursement_amount = locked.amount
        locked.approver = actor
    elif action == "reject":
        if previous != EmployeeLoanRequest.Status.WAITING:
            raise ValidationError("Only a loan request waiting for approval can be rejected.")
        locked.status = EmployeeLoanRequest.Status.REFUSED
    elif action == "cancel":
        if previous not in {EmployeeLoanRequest.Status.DRAFT, EmployeeLoanRequest.Status.WAITING, EmployeeLoanRequest.Status.CONFIRMED}:
            raise ValidationError("This loan request cannot be cancelled.")
        locked.status = EmployeeLoanRequest.Status.CANCELLED
    elif action == "disburse":
        if previous != EmployeeLoanRequest.Status.CONFIRMED:
            raise ValidationError("Only an approved loan request can be disbursed.")
        if locked.disbursement_method == PayrollPaymentMethod.PAYROLL:
            raise ValidationError("Use the payroll scheduling action for a Payroll disbursement method.")
        disbursement_amount = _money(amount or locked.amount)
        if disbursement_amount <= ZERO or disbursement_amount > _money(locked.amount):
            raise ValidationError("Disbursement amount must be within the approved loan amount.")
        locked.disbursement_amount = disbursement_amount
        locked.disbursed_amount = disbursement_amount
        locked.disbursement_reference = (reference or locked.number).strip()
        locked.disbursement_date = now
        locked.status = EmployeeLoanRequest.Status.DISBURSED
    elif action == "activate":
        if previous != EmployeeLoanRequest.Status.DISBURSED:
            raise ValidationError("Only a disbursed loan can become active.")
        locked.status = EmployeeLoanRequest.Status.ACTIVE
    elif action == "settle":
        if previous != EmployeeLoanRequest.Status.ACTIVE:
            raise ValidationError("Only an active loan can be settled.")
        if locked.installments.filter(status__in={LoanInstallment.Status.SCHEDULED, LoanInstallment.Status.DUE, LoanInstallment.Status.OVERDUE}).exists():
            raise ValidationError("All loan installments must be paid before settlement.")
        locked.status = EmployeeLoanRequest.Status.SETTLED
        locked.settled_at = now
    else:
        raise ValidationError("Unsupported Employee Loan action.")
    locked.full_clean()
    locked.save(update_fields=["status", "approved_at", "disbursement_amount", "disbursed_amount", "disbursement_reference", "disbursement_date", "settled_at", "approver", "updated_at"])
    if action in {"approve", "disburse", "activate"} and not locked.schedule_snapshots.exists():
        generate_loan_schedule(locked, actor)
    _record_loan_history(locked, previous, action, actor, reason)
    _audit(locked.employee.company, "employee-loan-requests", locked.pk, action, previous, locked.status, actor, {"reason": reason or "", "reference": reference or ""})
    return locked


@transaction.atomic
def record_manual_loan_repayment(request, *, amount, actor=None, reference="", payment_date=None, notes=""):
    locked = EmployeeLoanRequest.objects.select_for_update().select_related("employee__company").get(pk=request.pk)
    previous = locked.status
    if locked.status not in {EmployeeLoanRequest.Status.DISBURSED, EmployeeLoanRequest.Status.ACTIVE}:
        raise ValidationError("Only a disbursed or active loan can receive repayment.")
    remaining = _money(sum((item.outstanding_amount for item in locked.installments.exclude(status=LoanInstallment.Status.CANCELLED)), ZERO))
    amount = _money(amount)
    if amount <= ZERO or amount > remaining:
        raise ValidationError("Repayment amount exceeds the loan outstanding balance.")
    outstanding = amount
    repayments = []
    for installment in locked.installments.select_for_update().filter(status__in={LoanInstallment.Status.SCHEDULED, LoanInstallment.Status.DUE, LoanInstallment.Status.OVERDUE}).order_by("sequence"):
        if outstanding <= ZERO:
            break
        applied = min(outstanding, installment.outstanding_amount)
        installment.paid_amount = _money(installment.paid_amount + applied)
        installment.status = LoanInstallment.Status.PAID if installment.paid_amount >= installment.amount else installment.status
        installment.save(update_fields=["paid_amount", "status", "updated_at"])
        repayments.append(installment)
        outstanding = _money(outstanding - applied)
    from .models import LoanRepayment

    LoanRepayment.objects.create(
        loan=locked,
        installment=repayments[0] if repayments else None,
        payment_date=payment_date or timezone.localdate(),
        amount=amount,
        reference=reference or f"{locked.number}-REPAY",
        status=LoanRepayment.Status.SETTLED,
        notes=notes or "",
    )
    if not locked.installments.filter(status__in={LoanInstallment.Status.SCHEDULED, LoanInstallment.Status.DUE, LoanInstallment.Status.OVERDUE}).exists():
        locked.status = EmployeeLoanRequest.Status.SETTLED
        locked.settled_at = timezone.now()
        locked.save(update_fields=["status", "settled_at", "updated_at"])
    _record_loan_history(locked, previous, "repayment", actor, notes)
    _audit(locked.employee.company, "employee-loan-requests", locked.pk, "repayment", previous, locked.status, actor, {"amount": str(amount), "reference": reference or ""})
    return repayments
