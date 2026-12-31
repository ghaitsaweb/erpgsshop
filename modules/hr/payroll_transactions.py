"""Payroll reservation, calculation, and settlement for employee transactions."""

from collections import defaultdict
from decimal import Decimal

from django.core.exceptions import ObjectDoesNotExist, ValidationError
from django.db import transaction
from django.db.models import Q
from django.utils import timezone

from modules.finance.models import ExpenseAdvanceSettlement, ExpenseClaim

from .models import (
    ApprovalStatus,
    BonusPayslipLine,
    CashAdvance,
    CashAdvanceDisbursement,
    EmployeeLoanRequest,
    ExpenseAdvancePayrollConfiguration,
    HRExpenseReimbursement,
    LeaveEncashment,
    LoanInstallment,
    LoanRepayment,
    PayrollPaymentMethod,
    PayrollSourceState,
    PayslipLine,
)
from .payroll_runs import payroll_run_dates


ZERO = Decimal("0.00")
PAYROLL_SOURCE_SETTLEMENT_BATCH_SIZE = 500


def _reimbursement_amount(expense):
    try:
        return expense.advance_settlement.reimbursement_amount
    except ObjectDoesNotExist:
        return ZERO


def _matches_run_period(source_period_id, source_period_line_id, run):
    return source_period_id == run.period_id and (
        not source_period_line_id
        or not run.period_line_id
        or source_period_line_id == run.period_line_id
    )


def _expense_advance_config(company_id, *, lock=False):
    queryset = ExpenseAdvancePayrollConfiguration.objects.select_related(
        "cash_advance_component", "expense_reimbursement_component"
    )
    if lock:
        queryset = queryset.select_for_update()
    try:
        return queryset.get(company_id=company_id)
    except ExpenseAdvancePayrollConfiguration.DoesNotExist as exc:
        raise ValidationError("Configure Expense & Advance Payroll before using payroll settlement.") from exc


@transaction.atomic
def stage_cash_advance_payroll(record, actor):
    advance = CashAdvance.objects.select_for_update().select_related(
        "employee", "payroll_period", "payroll_period_line"
    ).get(pk=record.pk)
    if advance.status != ApprovalStatus.SUBMITTED:
        raise ValidationError("Only a submitted Cash Advance can be approved for payroll disbursement.")
    if advance.disbursement_method != PayrollPaymentMethod.PAYROLL:
        raise ValidationError("The Cash Advance disbursement method is not Payroll.")
    advance.full_clean(exclude=["status", "approver"])
    config = _expense_advance_config(advance.employee.company_id, lock=True)
    if not config.enable_payroll_disbursement or not config.cash_advance_component_id:
        raise ValidationError("Enable Cash Advance payroll disbursement and select its earning component.")
    if advance.payroll_state in {PayrollSourceState.GENERATED, PayrollSourceState.SETTLED}:
        raise ValidationError("This Cash Advance is already generated or settled through Payroll.")
    now = timezone.now()
    advance.status = ApprovalStatus.APPROVED
    advance.approver = actor
    advance.payroll_state = PayrollSourceState.RESERVED
    advance.payroll_run = None
    advance.payroll_payslip_line = None
    advance.payroll_reserved_at = now
    advance.payroll_reserved_by = actor
    advance.payroll_settled_at = None
    advance.save(update_fields=[
        "status", "approver", "payroll_state", "payroll_run", "payroll_payslip_line",
        "payroll_reserved_at", "payroll_reserved_by", "payroll_settled_at", "updated_at",
    ])
    return advance


@transaction.atomic
def stage_expense_reimbursement_payroll(record, actor):
    expense = ExpenseClaim.objects.select_for_update().select_related(
        "employee", "payroll_period", "payroll_period_line", "advance_settlement"
    ).get(pk=record.pk)
    if expense.status != ExpenseClaim.Status.APPROVED:
        raise ValidationError("Only an approved Expense Claim can be scheduled for payroll reimbursement.")
    if expense.reimbursement_method != PayrollPaymentMethod.PAYROLL:
        raise ValidationError("The Expense Claim reimbursement method is not Payroll.")
    expense.full_clean(exclude=["status"])
    config = _expense_advance_config(expense.company_id, lock=True)
    if not config.enable_payroll_reimbursement or not config.expense_reimbursement_component_id:
        raise ValidationError("Enable Expense payroll reimbursement and select its earning component.")
    try:
        amount = expense.advance_settlement.reimbursement_amount
    except ExpenseAdvanceSettlement.DoesNotExist as exc:
        raise ValidationError("Recognize the Expense Claim before scheduling reimbursement.") from exc
    if amount <= 0:
        raise ValidationError("This Expense Claim has no reimbursement amount.")
    if expense.payroll_state in {PayrollSourceState.GENERATED, PayrollSourceState.SETTLED}:
        raise ValidationError("This reimbursement is already generated or settled through Payroll.")
    now = timezone.now()
    expense.status = ExpenseClaim.Status.WAITING_FOR_PAYROLL
    expense.payroll_state = PayrollSourceState.RESERVED
    expense.payroll_run = None
    expense.payroll_payslip_line = None
    expense.payroll_reserved_at = now
    expense.payroll_reserved_by = actor
    expense.payroll_settled_at = None
    expense.save(update_fields=[
        "status", "payroll_state", "payroll_run", "payroll_payslip_line",
        "payroll_reserved_at", "payroll_reserved_by", "payroll_settled_at", "updated_at",
    ])
    return expense


@transaction.atomic
def cancel_expense_reimbursement_payroll(record, actor=None):
    del actor
    expense = ExpenseClaim.objects.select_for_update().get(pk=record.pk)
    if expense.status != ExpenseClaim.Status.WAITING_FOR_PAYROLL:
        raise ValidationError("Only a reimbursement waiting for Payroll can be cancelled.")
    if expense.payroll_state != PayrollSourceState.RESERVED or expense.payroll_run_id:
        raise ValidationError("A generated payroll reimbursement cannot be cancelled from the Expense Claim.")
    expense.status = ExpenseClaim.Status.APPROVED
    expense.payroll_state = PayrollSourceState.CANCELLED
    expense.payroll_reserved_at = None
    expense.payroll_reserved_by = None
    expense.save(update_fields=[
        "status", "payroll_state", "payroll_reserved_at", "payroll_reserved_by", "updated_at",
    ])
    return expense


@transaction.atomic
def stage_loan_disbursement_payroll(record, actor):
    loan = EmployeeLoanRequest.objects.select_for_update().select_related(
        "employee", "loan_policy__payroll_disbursement_component",
        "payroll_disbursement_period", "payroll_disbursement_period_line",
    ).get(pk=record.pk)
    if loan.status != EmployeeLoanRequest.Status.CONFIRMED:
        raise ValidationError("Only a confirmed Employee Loan can be scheduled for payroll disbursement.")
    if loan.disbursement_method != PayrollPaymentMethod.PAYROLL:
        raise ValidationError("The Employee Loan disbursement method is not Payroll.")
    loan.full_clean(exclude=["status", "approver"])
    policy = loan.loan_policy
    if not policy or not policy.allow_payroll_disbursement or not policy.payroll_disbursement_component_id:
        raise ValidationError("The Loan Policy is not configured for payroll disbursement.")
    if loan.payroll_disbursement_state in {PayrollSourceState.GENERATED, PayrollSourceState.SETTLED}:
        raise ValidationError("This loan disbursement is already generated or settled through Payroll.")
    now = timezone.now()
    loan.payroll_disbursement_state = PayrollSourceState.RESERVED
    loan.payroll_disbursement_run = None
    loan.payroll_disbursement_payslip_line = None
    loan.payroll_disbursement_reserved_at = now
    loan.payroll_disbursement_reserved_by = actor
    loan.payroll_disbursement_settled_at = None
    loan.save(update_fields=[
        "payroll_disbursement_state", "payroll_disbursement_run",
        "payroll_disbursement_payslip_line", "payroll_disbursement_reserved_at",
        "payroll_disbursement_reserved_by", "payroll_disbursement_settled_at", "updated_at",
    ])
    return loan


@transaction.atomic
def disburse_employee_loan_bank(record, actor=None):
    from .employee_finance import transition_employee_loan_request

    return transition_employee_loan_request(record, "disburse", actor, reference=record.number)


def transition_employee_loan_disbursement(record, action, actor, request=None):
    del request
    if action == "disburse":
        return disburse_employee_loan_bank(record, actor)
    if action == "schedule-payroll":
        return stage_loan_disbursement_payroll(record, actor)
    raise ValidationError("Unsupported Employee Loan disbursement action.")


def transition_employee_loan_workflow(record, action, actor, request=None):
    """Route the legacy entity workflow through the HR loan lifecycle owner."""
    if action in {"disburse", "schedule-payroll"}:
        return transition_employee_loan_disbursement(record, action, actor, request)
    from .employee_finance import transition_employee_loan_request

    action_map = {
        "submit": "submit",
        "confirm": "approve",
        "refuse": "reject",
        "activate": "activate",
        "settle": "settle",
        "cancel": "cancel",
    }
    target_action = action_map.get(action)
    if target_action is None:
        raise ValidationError("Unsupported Employee Loan workflow action.")
    return transition_employee_loan_request(
        record,
        target_action,
        actor,
        reason=request.POST.get("reason", "") if request is not None else "",
        reference=request.POST.get("reference", "") if request is not None else "",
        amount=request.POST.get("amount") if request is not None else None,
    )


def _append_payload(rows, errors, *, employee_id, source, component, amount, name, sequence):
    if component is None or not component.active:
        errors[employee_id].append(f"{name}: payroll Salary Component is missing or inactive.")
        return
    if amount <= 0:
        errors[employee_id].append(f"{name}: payroll amount must be greater than zero.")
        return
    rows[employee_id].append({
        "source": source,
        "component": component,
        "amount": amount,
        "name": name,
        "sequence": sequence,
    })


def payroll_transaction_sources(run, employee_ids):
    """Return bounded source rows for a payroll preview without mutating reservations."""
    employee_ids = list(employee_ids)
    rows, errors = defaultdict(list), defaultdict(list)
    try:
        config = _expense_advance_config(run.company_id)
    except ValidationError:
        config = None

    advances = CashAdvance.objects.filter(
        employee_id__in=employee_ids,
        status=ApprovalStatus.APPROVED,
        disbursement_method=PayrollPaymentMethod.PAYROLL,
        payroll_state=PayrollSourceState.RESERVED,
        payroll_period_id=run.period_id,
    ).filter(
        Q(payroll_period_line__isnull=True)
        | Q(payroll_period_line_id=run.period_line_id)
        | Q(**({"pk__isnull": False} if run.period_line_id is None else {"pk__isnull": True}))
    ).select_related("employee").order_by("employee_id", "pk")
    for advance in advances:
        component = config.cash_advance_component if config and config.enable_payroll_disbursement else None
        _append_payload(
            rows, errors, employee_id=advance.employee_id, source=advance, component=component,
            amount=advance.amount, name=f"Cash Advance {advance.number}", sequence=910,
        )

    expenses = ExpenseClaim.objects.filter(
        employee_id__in=employee_ids,
        company_id=run.company_id,
        status=ExpenseClaim.Status.WAITING_FOR_PAYROLL,
        reimbursement_method=PayrollPaymentMethod.PAYROLL,
        payroll_state=PayrollSourceState.RESERVED,
        payroll_period_id=run.period_id,
    ).filter(
        Q(payroll_period_line__isnull=True)
        | Q(payroll_period_line_id=run.period_line_id)
        | Q(**({"pk__isnull": False} if run.period_line_id is None else {"pk__isnull": True}))
    ).select_related("advance_settlement").order_by("employee_id", "pk")
    for expense in expenses:
        component = config.expense_reimbursement_component if config and config.enable_payroll_reimbursement else None
        amount = _reimbursement_amount(expense)
        _append_payload(
            rows, errors, employee_id=expense.employee_id, source=expense, component=component,
            amount=amount, name=f"Expense Reimbursement {expense.reference}", sequence=920,
        )

    loans = EmployeeLoanRequest.objects.filter(
        employee_id__in=employee_ids,
        status=EmployeeLoanRequest.Status.CONFIRMED,
        disbursement_method=PayrollPaymentMethod.PAYROLL,
        payroll_disbursement_state=PayrollSourceState.RESERVED,
        payroll_disbursement_period_id=run.period_id,
    ).filter(
        Q(payroll_disbursement_period_line__isnull=True)
        | Q(payroll_disbursement_period_line_id=run.period_line_id)
        | Q(**({"pk__isnull": False} if run.period_line_id is None else {"pk__isnull": True}))
    ).select_related("loan_policy__payroll_disbursement_component").order_by("employee_id", "pk")
    for loan in loans:
        policy = loan.loan_policy
        component = policy.payroll_disbursement_component if policy and policy.allow_payroll_disbursement else None
        _append_payload(
            rows, errors, employee_id=loan.employee_id, source=loan, component=component,
            amount=loan.amount, name=f"Loan Disbursement {loan.number}", sequence=930,
        )

    date_start, date_end = payroll_run_dates(run)
    installments = LoanInstallment.objects.filter(
        loan__employee_id__in=employee_ids,
        loan__status__in={EmployeeLoanRequest.Status.DISBURSED, EmployeeLoanRequest.Status.ACTIVE},
        loan__loan_policy__allow_payroll_repayment=True,
        collect_via_payroll=True,
        due_date__range=(date_start, date_end),
        status__in={LoanInstallment.Status.SCHEDULED, LoanInstallment.Status.DUE, LoanInstallment.Status.OVERDUE},
        payroll_state__in={PayrollSourceState.NONE, PayrollSourceState.RESERVED},
        payroll_run__isnull=True,
    ).select_related("loan__loan_policy__payroll_repayment_component").order_by(
        "loan__employee_id", "due_date", "pk"
    )
    for installment in installments:
        policy = installment.loan.loan_policy
        _append_payload(
            rows, errors, employee_id=installment.loan.employee_id, source=installment,
            component=policy.payroll_repayment_component,
            amount=installment.outstanding_amount,
            name=f"Loan Repayment {installment.loan.number} #{installment.sequence}", sequence=940,
        )
    return rows, errors


def _expected_source_values(run, source):
    label = source._meta.label_lower
    if label == CashAdvance._meta.label_lower:
        config = _expense_advance_config(run.company_id)
        valid = (
            source.status == ApprovalStatus.APPROVED
            and source.disbursement_method == PayrollPaymentMethod.PAYROLL
            and source.payroll_state == PayrollSourceState.RESERVED
            and source.payroll_run_id is None
            and config.enable_payroll_disbursement
            and config.cash_advance_component is not None
            and config.cash_advance_component.active
            and _matches_run_period(source.payroll_period_id, source.payroll_period_line_id, run)
        )
        return valid, config.cash_advance_component_id, source.amount
    if label == ExpenseClaim._meta.label_lower:
        config = _expense_advance_config(run.company_id)
        amount = _reimbursement_amount(source)
        valid = (
            source.status == ExpenseClaim.Status.WAITING_FOR_PAYROLL
            and source.reimbursement_method == PayrollPaymentMethod.PAYROLL
            and source.payroll_state == PayrollSourceState.RESERVED
            and source.payroll_run_id is None
            and config.enable_payroll_reimbursement
            and config.expense_reimbursement_component is not None
            and config.expense_reimbursement_component.active
            and _matches_run_period(source.payroll_period_id, source.payroll_period_line_id, run)
        )
        return valid, config.expense_reimbursement_component_id, amount
    if label == EmployeeLoanRequest._meta.label_lower:
        policy = source.loan_policy
        valid = (
            source.status == EmployeeLoanRequest.Status.CONFIRMED
            and source.disbursement_method == PayrollPaymentMethod.PAYROLL
            and source.payroll_disbursement_state == PayrollSourceState.RESERVED
            and source.payroll_disbursement_run_id is None
            and policy is not None
            and policy.allow_payroll_disbursement
            and policy.payroll_disbursement_component is not None
            and policy.payroll_disbursement_component.active
            and _matches_run_period(
                source.payroll_disbursement_period_id,
                source.payroll_disbursement_period_line_id,
                run,
            )
        )
        return valid, policy.payroll_disbursement_component_id if policy else None, source.amount
    policy = source.loan.loan_policy
    date_start, date_end = payroll_run_dates(run)
    valid = (
        source.collect_via_payroll
        and source.payroll_state in {PayrollSourceState.NONE, PayrollSourceState.RESERVED}
        and source.payroll_run_id is None
        and source.status in {LoanInstallment.Status.SCHEDULED, LoanInstallment.Status.DUE, LoanInstallment.Status.OVERDUE}
        and source.loan.status in {EmployeeLoanRequest.Status.DISBURSED, EmployeeLoanRequest.Status.ACTIVE}
        and policy is not None
        and policy.allow_payroll_repayment
        and policy.payroll_repayment_component is not None
        and policy.payroll_repayment_component.active
        and date_start <= source.due_date <= date_end
    )
    return valid, policy.payroll_repayment_component_id if policy else None, source.outstanding_amount


def _preview_source_refs(row, transaction_labels):
    trace = row.calculation_trace if isinstance(row.calculation_trace, dict) else {}
    refs = trace.get("sources", [])
    if isinstance(refs, list):
        valid_refs = [
            (item.get("model"), item.get("id"))
            for item in refs
            if isinstance(item, dict)
            and item.get("model") in transaction_labels
            and isinstance(item.get("id"), int)
        ]
        if valid_refs:
            return valid_refs
    if row.source_model in transaction_labels and row.source_id:
        return [(row.source_model, row.source_id)]
    return []


def lock_payroll_sources(run, preview_components):
    """Lock and revalidate the exact transaction rows copied into a preview batch."""
    ids_by_label = defaultdict(set)
    transaction_labels = {
        CashAdvance._meta.label_lower,
        ExpenseClaim._meta.label_lower,
        EmployeeLoanRequest._meta.label_lower,
        LoanInstallment._meta.label_lower,
    }
    for row in preview_components:
        for label, source_id in _preview_source_refs(row, transaction_labels):
            ids_by_label[label].add(source_id)
    sources = {}
    querysets = {
        CashAdvance._meta.label_lower: CashAdvance.objects.select_for_update().select_related(
            "employee", "payroll_period", "payroll_period_line"
        ),
        ExpenseClaim._meta.label_lower: ExpenseClaim.objects.select_for_update().select_related(
            "advance_settlement", "payroll_period", "payroll_period_line"
        ),
        EmployeeLoanRequest._meta.label_lower: EmployeeLoanRequest.objects.select_for_update().select_related(
            "loan_policy__payroll_disbursement_component",
            "payroll_disbursement_period", "payroll_disbursement_period_line",
        ),
        LoanInstallment._meta.label_lower: LoanInstallment.objects.select_for_update().select_related(
            "loan__loan_policy__payroll_repayment_component"
        ),
    }
    for label, source_ids in ids_by_label.items():
        for source in querysets[label].filter(pk__in=source_ids).order_by("pk"):
            sources[(label, source.pk)] = source
    for row in preview_components:
        refs = _preview_source_refs(row, transaction_labels)
        if not refs:
            continue
        expected_total = ZERO
        for label, source_id in refs:
            source = sources.get((label, source_id))
            if source is None:
                raise ValidationError("A payroll transaction source was removed after preview.")
            valid, component_id, amount = _expected_source_values(run, source)
            if not valid or component_id != row.component_id:
                raise ValidationError("A payroll transaction source changed after preview.")
            expected_total += amount
        if expected_total != row.amount:
            raise ValidationError("A payroll transaction amount changed after preview.")
    return sources


def link_generated_payroll_sources(run, payslip_lines, sources):
    now = timezone.now()
    advances, expenses, loans, installments = [], [], [], []
    transaction_labels = {
        CashAdvance._meta.label_lower,
        ExpenseClaim._meta.label_lower,
        EmployeeLoanRequest._meta.label_lower,
        LoanInstallment._meta.label_lower,
    }
    for line in payslip_lines:
        refs = _preview_source_refs(line, transaction_labels)
        for label, source_id in refs:
            source = sources[(label, source_id)]
            if label == CashAdvance._meta.label_lower:
                source.payroll_state = PayrollSourceState.GENERATED
                source.payroll_run = run
                source.payroll_payslip_line = line
                source.updated_at = now
                advances.append(source)
            elif label == ExpenseClaim._meta.label_lower:
                source.payroll_state = PayrollSourceState.GENERATED
                source.payroll_run = run
                source.payroll_payslip_line = line
                source.updated_at = now
                expenses.append(source)
            elif label == EmployeeLoanRequest._meta.label_lower:
                source.payroll_disbursement_state = PayrollSourceState.GENERATED
                source.payroll_disbursement_run = run
                source.payroll_disbursement_payslip_line = line
                source.updated_at = now
                loans.append(source)
            else:
                source.payroll_state = PayrollSourceState.GENERATED
                source.payroll_run = run
                source.payroll_payslip_line = line
                source.payroll_reserved_at = source.payroll_reserved_at or now
                source.updated_at = now
                installments.append(source)
    if advances:
        CashAdvance.objects.bulk_update(
            advances, ["payroll_state", "payroll_run", "payroll_payslip_line", "updated_at"]
        )
    if expenses:
        ExpenseClaim.objects.bulk_update(
            expenses, ["payroll_state", "payroll_run", "payroll_payslip_line", "updated_at"]
        )
    if loans:
        EmployeeLoanRequest.objects.bulk_update(
            loans,
            ["payroll_disbursement_state", "payroll_disbursement_run", "payroll_disbursement_payslip_line", "updated_at"],
        )
    if installments:
        LoanInstallment.objects.bulk_update(
            installments,
            ["payroll_state", "payroll_run", "payroll_payslip_line", "payroll_reserved_at", "updated_at"],
        )


@transaction.atomic
def release_generated_payroll_sources(run):
    now = timezone.now()
    CashAdvance.objects.select_for_update().filter(
        payroll_run=run, payroll_state=PayrollSourceState.GENERATED
    ).update(
        payroll_state=PayrollSourceState.RESERVED,
        payroll_run=None,
        payroll_payslip_line=None,
        updated_at=now,
    )
    ExpenseClaim.objects.select_for_update().filter(
        payroll_run=run, payroll_state=PayrollSourceState.GENERATED
    ).update(
        payroll_state=PayrollSourceState.RESERVED,
        payroll_run=None,
        payroll_payslip_line=None,
        updated_at=now,
    )
    EmployeeLoanRequest.objects.select_for_update().filter(
        payroll_disbursement_run=run,
        payroll_disbursement_state=PayrollSourceState.GENERATED,
    ).update(
        payroll_disbursement_state=PayrollSourceState.RESERVED,
        payroll_disbursement_run=None,
        payroll_disbursement_payslip_line=None,
        updated_at=now,
    )
    LoanInstallment.objects.select_for_update().filter(
        payroll_run=run, payroll_state=PayrollSourceState.GENERATED
    ).update(
        payroll_state=PayrollSourceState.RESERVED,
        payroll_run=None,
        payroll_payslip_line=None,
        updated_at=now,
    )
    BonusPayslipLine.objects.select_for_update().filter(payroll_run=run).update(
        payroll_run=None,
        generated_payslip_line=None,
        updated_at=now,
    )


@transaction.atomic
def settle_payroll_sources(run):
    """Settle linked sources once the complete Payroll Run payment is posted."""
    now = timezone.now()
    cash_advances = list(CashAdvance.objects.select_for_update().filter(
        payroll_run=run, payroll_state=PayrollSourceState.GENERATED
    ))
    for advance in cash_advances:
        reference = f"PAYROLL-{run.pk}-{advance.number}"
        CashAdvanceDisbursement.objects.get_or_create(
            advance=advance,
            reference=reference,
            defaults={
                "amount": advance.amount,
                "method": CashAdvanceDisbursement.Method.PAYROLL,
                "disbursement_date": now,
                "status": CashAdvanceDisbursement.Status.POSTED,
                "notes": "Settled through payroll disbursement.",
            },
        )
        advance.payroll_state = PayrollSourceState.SETTLED
        advance.payroll_settled_at = now
        advance.disbursed_amount = advance.amount
        advance.disbursement_reference = reference
        advance.disbursement_date = now
        advance.workflow_state = CashAdvance.WorkflowState.DISBURSED
        advance.save(update_fields=[
            "payroll_state", "payroll_settled_at", "disbursed_amount",
            "disbursement_reference", "disbursement_date", "workflow_state", "updated_at",
        ])

    LeaveEncashment.objects.select_for_update().filter(
        payslip__payroll_run=run,
        status=LeaveEncashment.Status.PAYROLL_GENERATED,
    ).update(status=LeaveEncashment.Status.DISBURSED, updated_at=now)

    expense_queryset = ExpenseClaim.objects.select_for_update().filter(
        payroll_run=run,
        payroll_state=PayrollSourceState.GENERATED,
    ).order_by("pk")
    last_expense_pk = 0
    while True:
        expense_ids = list(
            expense_queryset.filter(pk__gt=last_expense_pk)
            .values_list("pk", flat=True)[:PAYROLL_SOURCE_SETTLEMENT_BATCH_SIZE]
        )
        if not expense_ids:
            break
        last_expense_pk = expense_ids[-1]
        ExpenseClaim.objects.filter(pk__in=expense_ids).update(
            payroll_state=PayrollSourceState.SETTLED,
            payroll_settled_at=now,
            status=ExpenseClaim.Status.CLOSED,
            updated_at=now,
        )
        ExpenseAdvanceSettlement.objects.select_for_update().filter(expense_id__in=expense_ids).update(
            status=ExpenseAdvanceSettlement.Status.CLOSED,
            closed_at=now,
            updated_at=now,
        )
        HRExpenseReimbursement.objects.select_for_update().filter(
            expense_id__in=expense_ids,
            method=HRExpenseReimbursement.Method.PAYROLL,
            status=HRExpenseReimbursement.Status.RESERVED,
        ).update(
            status=HRExpenseReimbursement.Status.POSTED,
            payment_date=now,
            updated_at=now,
        )

    payroll_loans = list(EmployeeLoanRequest.objects.select_for_update().filter(
        payroll_disbursement_run=run,
        payroll_disbursement_state=PayrollSourceState.GENERATED,
    ))
    for loan in payroll_loans:
        previous_loan_status = loan.status
        reference = f"PAYROLL-{run.pk}-{loan.number}"
        loan.payroll_disbursement_state = PayrollSourceState.SETTLED
        loan.payroll_disbursement_settled_at = now
        loan.status = EmployeeLoanRequest.Status.DISBURSED
        loan.disbursement_amount = loan.amount
        loan.disbursed_amount = loan.amount
        loan.disbursement_reference = reference
        loan.disbursement_date = now
        loan.save(update_fields=[
            "payroll_disbursement_state", "payroll_disbursement_settled_at", "status",
            "disbursement_amount", "disbursed_amount", "disbursement_reference",
            "disbursement_date", "updated_at",
        ])
        from .employee_finance import _record_loan_history

        _record_loan_history(loan, previous_loan_status, "payroll-disburse", None, "Settled through payroll disbursement.")

    installment_queryset = LoanInstallment.objects.select_for_update().filter(
        payroll_run=run,
        payroll_state=PayrollSourceState.GENERATED,
    ).select_related("loan").order_by("pk")
    last_installment_pk = 0
    payment_date = run.payment_date or payroll_run_dates(run)[1]
    while True:
        installments = list(
            installment_queryset.filter(pk__gt=last_installment_pk)[
                :PAYROLL_SOURCE_SETTLEMENT_BATCH_SIZE
            ]
        )
        if not installments:
            break
        last_installment_pk = installments[-1].pk
        repayments = []
        for installment in installments:
            amount = installment.outstanding_amount
            installment.paid_amount = installment.amount
            installment.status = LoanInstallment.Status.PAID
            installment.payroll_state = PayrollSourceState.SETTLED
            installment.payroll_settled_at = now
            installment.updated_at = now
            repayments.append(LoanRepayment(
                loan=installment.loan,
                installment=installment,
                payment_date=payment_date,
                amount=amount,
                reference=f"PAYROLL-{run.pk}-INSTALLMENT-{installment.pk}",
                status=LoanRepayment.Status.SETTLED,
                notes="Settled through payroll disbursement.",
            ))
        LoanInstallment.objects.bulk_update(
            installments,
            ["paid_amount", "status", "payroll_state", "payroll_settled_at", "updated_at"],
        )
        LoanRepayment.objects.bulk_create(repayments)
