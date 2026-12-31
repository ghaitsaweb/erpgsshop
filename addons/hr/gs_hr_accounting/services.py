from collections import defaultdict
from decimal import Decimal, InvalidOperation

from django.core.exceptions import ValidationError
from django.db import transaction
from django.db.models import F, Sum
from django.utils import timezone

from modules.finance.models import Account, AccountingIntegrationEvent, JournalEntry
from modules.finance.services import post_integration_event
from modules.hr.models import (
    PayrollAccountingEvent,
    PayrollDisbursement,
    PayrollRun,
    Payslip,
    PayslipLine,
    SalaryComponent,
)
from modules.hr.payroll_runs import (
    _authorized_payroll_payment,
    _authorized_run,
    payroll_run_dates,
)
from modules.organization.context import get_current_context
from modules.organization.record_scope import default_branch_for_company

from .models import (
    PayrollAccountingConfiguration,
    PayrollComponentAccounting,
    PayrollDisbursementDetail,
    PayrollDisbursementLiabilityLine,
    PayrollLiability,
)


ZERO = Decimal("0.00")
MAX_POSTING_LINES = 1000


def _add_account_total(totals, account_id, *, debit=ZERO, credit=ZERO):
    row = totals.setdefault(account_id, {"debit": ZERO, "credit": ZERO})
    row["debit"] += debit
    row["credit"] += credit


def _default_role(row, component):
    category = row["contribution_category"]
    if row["line_group"] == PayslipLine.LineGroup.TAX or category == "tax":
        return PayrollComponentAccounting.PayableRole.TAX
    if category in {"pension", "health", "employment"}:
        return category
    if row["line_group"] == PayslipLine.LineGroup.CONTRIBUTION:
        return PayrollComponentAccounting.PayableRole.OTHER
    if component and component.component_type == SalaryComponent.ComponentType.DEDUCTION:
        return PayrollComponentAccounting.PayableRole.OTHER
    return PayrollComponentAccounting.PayableRole.OTHER


def _required_payroll_branch(company_id):
    branch = default_branch_for_company(company_id, get_current_context())
    if branch is None or branch.company_id != company_id:
        raise ValidationError("A branch is required for payroll accounting.")
    return branch


def _default_payment_reference(disbursement):
    run_name = str(disbursement.payroll_run)
    roles = list(
        PayrollLiability.objects.filter(
            payroll_run=disbursement.payroll_run,
        ).values_list("payable_role", flat=True)
    )
    labels = []
    for role in roles:
        label = "Employee Salary" if role == PayrollComponentAccounting.PayableRole.EMPLOYEE_SALARY else (
            "Salary Tax" if role == PayrollComponentAccounting.PayableRole.TAX else "Contribution"
        )
        if label not in labels:
            labels.append(label)
    suffix = f" for {' + '.join(labels)}" if labels else ""
    return f'Payroll disbursement for "{run_name}"{suffix}'[:255]


def _accrual_source_snapshots_by_account(run):
    event = (
        PayrollAccountingEvent.objects.filter(
            payroll_run=run,
            event_type=PayrollAccountingEvent.EventType.ACCRUAL,
        )
        .order_by("-pk")
        .first()
    )
    payload = event.payload if event and isinstance(event.payload, dict) else {}
    snapshots = defaultdict(list)
    for source in payload.get("source_snapshots", []):
        if not isinstance(source, dict) or not source.get("account_id"):
            continue
        snapshots[int(source["account_id"])].append(source)
    return {account_id: {"sources": rows} for account_id, rows in snapshots.items()}


def _error_message(error):
    if isinstance(error, ValidationError):
        return "; ".join(error.messages)[:2000]
    return str(error)[:2000]


def _mark_posting_failure(bridge, error):
    """Persist an expected posting failure outside the journal savepoint."""
    message = _error_message(error)
    bridge.refresh_from_db()
    if bridge.status != AccountingIntegrationEvent.Status.FAILED:
        AccountingIntegrationEvent.objects.filter(pk=bridge.pk).update(
            status=AccountingIntegrationEvent.Status.FAILED,
            retry_count=F("retry_count") + 1,
            error_message=message,
            updated_at=timezone.now(),
        )
    elif bridge.error_message != message:
        AccountingIntegrationEvent.objects.filter(pk=bridge.pk).update(
            error_message=message,
            updated_at=timezone.now(),
        )
    bridge.refresh_from_db()
    return message


def _event_payload(event, *, error=None, **updates):
    payload = dict(event.payload) if isinstance(event.payload, dict) else {}
    payload.update(updates)
    if error is None:
        payload.pop("posting_error", None)
    else:
        payload["posting_error"] = error
    return payload


def _validate_bridge_snapshot(
    run,
    event,
    bridge,
    *,
    journal_id,
    debit_type,
    credit_type,
    branch_id=None,
    idempotency_key=None,
):
    if (
        bridge.company_id != run.company_id
        or bridge.source_model != event._meta.label_lower
        or bridge.source_id != event.pk
        or bridge.event_type != event.event_type
        or bridge.reference != event.reference
        or bridge.event_date != event.event_date
        or bridge.amount != event.amount
    ):
        raise ValidationError("The retained accounting snapshot does not belong to this Payroll Run event.")
    payload = bridge.payload if isinstance(bridge.payload, dict) else {}
    if payload.get("journal_id") != journal_id:
        raise ValidationError("The retained accounting snapshot journal no longer matches payroll configuration.")
    if branch_id is not None and payload.get("branch_id") != branch_id:
        raise ValidationError("The retained accounting snapshot branch no longer matches the Payroll Disbursement.")
    if idempotency_key is not None and payload.get("idempotency_key") != idempotency_key:
        raise ValidationError("The retained payment snapshot identity no longer matches the Payroll Disbursement.")
    lines = payload.get("lines")
    if not isinstance(lines, list) or not lines or len(lines) > MAX_POSTING_LINES:
        raise ValidationError(
            f"The retained accounting snapshot requires between 1 and {MAX_POSTING_LINES} lines."
        )
    account_ids = {line.get("account_id") for line in lines if isinstance(line, dict)}
    if None in account_ids or len(account_ids) == 0:
        raise ValidationError("Every retained accounting line requires an account.")
    accounts = Account.objects.filter(pk__in=account_ids).in_bulk()
    if set(accounts) != account_ids:
        raise ValidationError("One or more retained accounting accounts no longer exist.")
    total_debit = total_credit = ZERO
    for line in lines:
        if not isinstance(line, dict):
            raise ValidationError("Every retained accounting line must be an object.")
        try:
            debit = Decimal(str(line.get("debit", 0)))
            credit = Decimal(str(line.get("credit", 0)))
        except (InvalidOperation, TypeError, ValueError) as exc:
            raise ValidationError("Every retained accounting amount must be numeric.") from exc
        if (
            not debit.is_finite()
            or not credit.is_finite()
            or debit < 0
            or credit < 0
            or bool(debit) == bool(credit)
        ):
            raise ValidationError("Every retained accounting line requires one finite positive debit or credit.")
        account = accounts[line["account_id"]]
        expected_type = debit_type if debit else credit_type
        if (
            account.company_id != run.company_id
            or not account.active
            or account.deprecated
            or account.account_type != expected_type
        ):
            raise ValidationError("A retained accounting account is no longer valid for its posting role.")
        total_debit += debit
        total_credit += credit
    if total_debit <= 0 or total_debit != total_credit or total_debit != bridge.amount:
        raise ValidationError("The retained accounting snapshot is no longer balanced to its event amount.")
    return lines


def _create_accrual_liabilities(run, event, bridge, lines, credit_roles):
    amounts_by_account = defaultdict(Decimal)
    for line in lines:
        amount = Decimal(str(line.get("credit", 0)))
        if amount <= 0:
            continue
        amounts_by_account[line["account_id"]] += amount
    liabilities = []
    for account_id, amount in amounts_by_account.items():
        liabilities.append(PayrollLiability(
            payroll_run=run,
            payroll_event=event,
            integration_event=bridge,
            account_id=account_id,
            payable_role=credit_roles.get(
                str(account_id), PayrollComponentAccounting.PayableRole.OTHER
            ),
            original_amount=amount,
        ))
    PayrollLiability.objects.bulk_create(liabilities, ignore_conflicts=True)


def _assert_accrual_journal_set_is_posted(run):
    """Keep disbursement eligibility aligned with HMX's posted-entry guard.

    A posted integration event is not sufficient by itself: Finance can later
    reverse its journal entry. HMX treats that run as having an incomplete
    accrual and blocks payment until the accounting correction is resolved.
    """
    event = (
        PayrollAccountingEvent.objects.filter(
            payroll_run=run,
            event_type=PayrollAccountingEvent.EventType.ACCRUAL,
        )
        .order_by("-pk")
        .first()
    )
    if event is None or event.status != AccountingIntegrationEvent.Status.POSTED:
        raise ValidationError("Payroll accrual must be posted before disbursement.")
    bridge = (
        AccountingIntegrationEvent.objects.filter(
            company_id=run.company_id,
            source_model=event._meta.label_lower,
            source_id=event.pk,
            event_type=event.event_type,
        )
        .select_related("journal_entry")
        .first()
    )
    if bridge is None or bridge.status != AccountingIntegrationEvent.Status.POSTED or not bridge.journal_entry_id:
        raise ValidationError("Payroll accrual accounting bridge is incomplete; resolve it before payment.")
    journal_entry_ids = bridge.payload.get("journal_entry_ids", []) if isinstance(bridge.payload, dict) else []
    journal_entry_ids = [bridge.journal_entry_id, *journal_entry_ids]
    journal_entry_ids = {int(entry_id) for entry_id in journal_entry_ids if str(entry_id).isdigit()}
    posted_count = JournalEntry.objects.filter(
        pk__in=journal_entry_ids,
        company_id=run.company_id,
        status=JournalEntry.Status.POSTED,
        branch_id__isnull=False,
    ).count()
    if posted_count != len(journal_entry_ids):
        raise ValidationError(
            "Payroll accrual is incomplete: one or more accrual journal entries were reversed or cancelled."
        )


@transaction.atomic
def approve_payroll_accrual(record, actor):
    run = PayrollRun.objects.select_for_update().select_related("period").get(pk=record.pk)
    _authorized_run(run, actor)
    if run.status != PayrollRun.Status.SUBMITTED:
        raise ValidationError("Only a submitted Payroll Run can create its accrual.")
    try:
        config = PayrollAccountingConfiguration.objects.select_for_update(of=("self",)).select_related(
            "accrual_journal",
            "salary_expense_account",
            "employer_contribution_expense_account",
            "employee_salary_payable_account",
            "tax_payable_account",
            "pension_payable_account",
            "health_payable_account",
            "employment_payable_account",
            "other_payable_account",
            "default_disbursement_journal__default_credit_account",
        ).get(company_id=run.company_id)
    except PayrollAccountingConfiguration.DoesNotExist as exc:
        raise ValidationError("Configure GS HR Accounting before approving payroll.") from exc

    config.full_clean()
    existing = PayrollAccountingEvent.objects.filter(
        payroll_run=run,
        event_type=PayrollAccountingEvent.EventType.ACCRUAL,
        reference=f"PAYROLL-{run.pk}-ACCRUAL",
    ).first()
    if existing and existing.status == AccountingIntegrationEvent.Status.POSTED:
        bridge = AccountingIntegrationEvent.objects.get(
            company_id=run.company_id,
            source_model=existing._meta.label_lower,
            source_id=existing.pk,
            event_type=PayrollAccountingEvent.EventType.ACCRUAL,
        )
        return {"accounting_event_id": existing.pk, "journal_reference": existing.journal_reference, "bridge_id": bridge.pk}

    posting_branch = _required_payroll_branch(run.company_id)

    slip_summary = Payslip.objects.filter(payroll_run=run).order_by().aggregate(net=Sum("net_salary"))
    slip_count = Payslip.objects.filter(payroll_run=run).count()
    if slip_count != run.generated_count or slip_summary["net"] != run.net_amount:
        raise ValidationError("Generated payslips no longer reconcile to the Payroll Run.")
    if Payslip.objects.filter(payroll_run=run).exclude(
        status__in={Payslip.Status.GENERATED, Payslip.Status.APPROVED, Payslip.Status.FINALIZED}
    ).exists():
        raise ValidationError("Only unchanged generated payslips can be approved.")

    grouped = list(
        PayslipLine.objects.filter(payslip__payroll_run=run).order_by().values(
            "salary_component_id", "line_group", "contribution_category", "is_employer_borne",
            "payslip__employee__branch_id",
        ).annotate(amount=Sum("amount")).iterator(chunk_size=200)
    )

    def grouped_key(row):
        return (
            row["salary_component_id"],
            row["line_group"],
            row["contribution_category"],
            row["is_employer_borne"],
            row["payslip__employee__branch_id"],
        )

    source_rows_by_group = defaultdict(list)
    for source_row in PayslipLine.objects.filter(payslip__payroll_run=run).order_by("pk").values(
        "pk", "salary_component_id", "line_group", "contribution_category", "is_employer_borne",
        "payslip__employee__branch_id", "amount",
    ).iterator(chunk_size=500):
        source_rows_by_group[grouped_key(source_row)].append(source_row)
    component_ids = {row["salary_component_id"] for row in grouped if row["salary_component_id"]}
    components = SalaryComponent.objects.in_bulk(component_ids)
    mapping_rows = list(
        PayrollComponentAccounting.objects.filter(
            salary_component_id__in=component_ids,
            active=True,
        ).select_related("salary_component", "debit_account", "credit_account").iterator(chunk_size=200)
    )
    for item in mapping_rows:
        item.clean()
    mappings = {item.salary_component_id: item for item in mapping_rows}
    totals = {}
    partition_totals = defaultdict(dict)
    line_totals = {}
    partition_line_totals = defaultdict(dict)
    credit_roles = {}
    source_snapshots = []
    gross = deductions = contributions = ZERO

    def record_total(
        branch_id,
        account_id,
        *,
        debit=ZERO,
        credit=ZERO,
        source_rows=(),
        role="",
        canonical_source="COMPANY_CONFIGURATION",
    ):
        _add_account_total(totals, account_id, debit=debit, credit=credit)
        _add_account_total(partition_totals[branch_id], account_id, debit=debit, credit=credit)
        direction = "debit" if debit else "credit"
        bucket = (account_id, role or "other", canonical_source, direction)
        _add_account_total(line_totals, bucket, debit=debit, credit=credit)
        _add_account_total(partition_line_totals[branch_id], bucket, debit=debit, credit=credit)
        for source_row in source_rows:
            source_snapshots.append({
                "payslip_line_id": source_row["pk"],
                "accrual_line_id": source_row["pk"],
                "source_key": f"{role or 'other'}:{account_id}:{source_row['pk']}",
                "component_id": source_row["salary_component_id"],
                "salary_component_id": source_row["salary_component_id"],
                "source_model": "gsshop_hr.payslipline",
                "account_id": account_id,
                "role_key": role,
                "liability_type": role,
                "direction": direction,
                "canonical_source": canonical_source,
                "guard_tier": None,
                "amount": str(source_row["amount"]),
                "branch_id": source_row["payslip__employee__branch_id"] or posting_branch.pk,
                "cost_center_id": None,
            })

    for row in grouped:
        amount = row["amount"] or ZERO
        if not amount:
            continue
        component = components.get(row["salary_component_id"])
        mapping = mappings.get(row["salary_component_id"])
        group = row["line_group"]
        employer_borne = row["is_employer_borne"]
        branch_id = row["payslip__employee__branch_id"] or posting_branch.pk
        source_rows = source_rows_by_group[grouped_key(row)]
        if group == PayslipLine.LineGroup.EARNING:
            if amount < 0:
                continue
            gross += amount
            debit_account_id = mapping.debit_account_id if mapping and mapping.debit_account_id else config.salary_expense_account_id
            record_total(
                branch_id,
                debit_account_id,
                debit=amount,
                source_rows=source_rows,
                role="earning",
                canonical_source="COMPONENT_OVERRIDE" if mapping and mapping.debit_account_id else "COMPANY_CONFIGURATION",
            )
        elif group in {PayslipLine.LineGroup.DEDUCTION, PayslipLine.LineGroup.TAX} and not employer_borne:
            deductions += amount
            role = mapping.payable_role if mapping else _default_role(row, component)
            account_id = mapping.credit_account_id if mapping and mapping.credit_account_id else config.payable_account_id(role)
            if amount > 0:
                record_total(
                    branch_id,
                    account_id,
                    credit=amount,
                    source_rows=source_rows,
                    role=role,
                    canonical_source="COMPONENT_OVERRIDE" if mapping and mapping.credit_account_id else "COMPANY_CONFIGURATION",
                )
                credit_roles[account_id] = role
            else:
                record_total(
                    branch_id,
                    account_id,
                    debit=-amount,
                    source_rows=source_rows,
                    role=role,
                    canonical_source="COMPONENT_OVERRIDE" if mapping and mapping.credit_account_id else "COMPANY_CONFIGURATION",
                )
        elif group == PayslipLine.LineGroup.CONTRIBUTION or employer_borne:
            if amount < 0:
                continue
            contributions += amount
            debit_account_id = (
                mapping.debit_account_id if mapping and mapping.debit_account_id
                else config.employer_contribution_expense_account_id
            )
            role = mapping.payable_role if mapping else _default_role(row, component)
            account_id = mapping.credit_account_id if mapping and mapping.credit_account_id else config.payable_account_id(role)
            record_total(
                branch_id,
                debit_account_id,
                debit=amount,
                source_rows=source_rows,
                role="employer_contribution_expense",
                canonical_source="COMPONENT_OVERRIDE" if mapping and mapping.debit_account_id else "COMPANY_CONFIGURATION",
            )
            record_total(
                branch_id,
                account_id,
                credit=amount,
                source_rows=source_rows,
                role=role,
                canonical_source="COMPONENT_OVERRIDE" if mapping and mapping.credit_account_id else "COMPANY_CONFIGURATION",
            )
            credit_roles[account_id] = role

    net_payable = gross - deductions
    if net_payable != run.net_amount or net_payable != (slip_summary["net"] or ZERO):
        raise ValidationError("THP lock failed: salary payable must equal the sum of payslip net pay.")
    branch_net_rows = Payslip.objects.filter(payroll_run=run).order_by().values(
        "employee__branch_id",
    ).annotate(amount=Sum("net_salary"))
    for branch_row in branch_net_rows:
        branch_net = branch_row["amount"] or ZERO
        if branch_net:
            record_total(
                branch_row["employee__branch_id"] or posting_branch.pk,
                config.employee_salary_payable_account_id,
                credit=branch_net,
                role=PayrollComponentAccounting.PayableRole.EMPLOYEE_SALARY,
            )
            source_snapshots.append({
                "source_model": "gsshop_hr.payslip",
                "account_id": config.employee_salary_payable_account_id,
                "role_key": PayrollComponentAccounting.PayableRole.EMPLOYEE_SALARY,
                "liability_type": PayrollComponentAccounting.PayableRole.EMPLOYEE_SALARY,
                "direction": "credit",
                "canonical_source": "COMPANY_CONFIGURATION",
                "guard_tier": None,
                "amount": str(branch_net),
                "branch_id": branch_row["employee__branch_id"] or posting_branch.pk,
                "cost_center_id": None,
            })
    credit_roles[config.employee_salary_payable_account_id] = PayrollComponentAccounting.PayableRole.EMPLOYEE_SALARY
    branch_ids = {posting_branch.pk, *(branch_id for branch_id in partition_totals if branch_id)}
    from modules.organization.models import Branch

    if Branch.objects.filter(pk__in=branch_ids, company_id=run.company_id).count() != len(branch_ids):
        raise ValidationError("Every payroll accounting branch must belong to the Payroll Run company.")
    total_debit = sum((row["debit"] for row in totals.values()), ZERO)
    total_credit = sum((row["credit"] for row in totals.values()), ZERO)
    if total_debit <= 0 or total_debit != total_credit:
        raise ValidationError("Payroll accrual accounts are not balanced.")

    def lines_for(values):
        return [
            {
                "account_id": bucket[0],
                "debit": str(item["debit"]),
                "credit": str(item["credit"]),
                "description": f"Payroll accrual · {bucket[1]}",
                "role_key": bucket[1],
                "canonical_source": bucket[2],
            }
            for bucket, item in sorted(values.items())
            if item["debit"] or item["credit"]
        ]

    lines = lines_for(line_totals)
    partitions = [
        {"branch_id": branch_id, "lines": lines_for(partition_line_totals[branch_id])}
        for branch_id, values in sorted(
            partition_totals.items(),
            key=lambda item: (item[0] is not None, item[0] or 0),
        )
        if values
    ]
    if len(lines) > MAX_POSTING_LINES:
        raise ValidationError(
            f"Payroll accrual requires more than the supported {MAX_POSTING_LINES} accounting lines."
        )
    credit_role_snapshot = {
        str(account_id): credit_roles.get(
            account_id, PayrollComponentAccounting.PayableRole.OTHER
        )
        for account_id, values in totals.items()
        if values["credit"] > 0
    }
    event, _created = PayrollAccountingEvent.objects.get_or_create(
        payroll_run=run,
        event_type=PayrollAccountingEvent.EventType.ACCRUAL,
        reference=f"PAYROLL-{run.pk}-ACCRUAL",
        defaults={
            "event_date": payroll_run_dates(run)[1],
            "amount": total_debit,
            "payload": {
                "lines": lines,
                "partitions": partitions,
                "source_snapshots": source_snapshots,
                "net_payable": str(net_payable),
                "credit_roles": credit_role_snapshot,
            },
        },
    )
    if event.amount != total_debit:
        raise ValidationError("Existing payroll accrual differs from the approved calculation.")
    bridge, _created = AccountingIntegrationEvent.objects.get_or_create(
        company_id=run.company_id,
        source_model=event._meta.label_lower,
        source_id=event.pk,
        event_type=PayrollAccountingEvent.EventType.ACCRUAL,
        defaults={
            "source_module": "gs_hr_accounting",
            "reference": event.reference,
            "event_date": event.event_date,
            "amount": total_debit,
            "payload": {"journal_id": config.accrual_journal_id, "lines": lines, "partitions": partitions},
        },
    )
    if (
        bridge.amount != total_debit
        or bridge.payload.get("lines") != lines
        or bridge.payload.get("partitions") != partitions
    ):
        raise ValidationError("Existing accounting bridge differs from the payroll accrual.")
    if bridge.status != AccountingIntegrationEvent.Status.POSTED:
        try:
            bridge = post_integration_event(bridge, actor)
        except ValidationError as error:
            message = _mark_posting_failure(bridge, error)
            event.status = AccountingIntegrationEvent.Status.FAILED
            event.journal_reference = ""
            event.payload = _event_payload(
                event,
                error=message,
                lines=lines,
                partitions=partitions,
                source_snapshots=source_snapshots,
                net_payable=str(net_payable),
                credit_roles=credit_role_snapshot,
                bridge_id=bridge.pk,
            )
            event.save(update_fields=["status", "journal_reference", "payload", "updated_at"])
            return {
                "accounting_event_id": event.pk,
                "bridge_id": bridge.pk,
                "status": event.status,
                "posting_error": message,
            }
    event.status = bridge.status
    event.journal_reference = bridge.journal_entry.number if bridge.journal_entry_id else ""
    event.payload = _event_payload(
        event,
        lines=lines,
        partitions=partitions,
        source_snapshots=source_snapshots,
        net_payable=str(net_payable),
        credit_roles=credit_role_snapshot,
        bridge_id=bridge.pk,
    )
    event.save(update_fields=["status", "journal_reference", "payload", "updated_at"])
    if bridge.status != AccountingIntegrationEvent.Status.POSTED:
        raise ValidationError("Payroll accrual must be posted before approval can finish.")

    _create_accrual_liabilities(run, event, bridge, lines, credit_role_snapshot)
    return {
        "accounting_event_id": event.pk,
        "journal_reference": event.journal_reference,
        "bridge_id": bridge.pk,
        "gross": str(gross),
        "deductions": str(deductions),
        "employer_contributions": str(contributions),
        "net_payable": str(net_payable),
    }


@transaction.atomic
def retry_payroll_accrual(record, actor):
    run = PayrollRun.objects.select_for_update(of=("self",)).get(pk=record.pk)
    _authorized_run(run, actor)
    if run.status not in {PayrollRun.Status.APPROVED, PayrollRun.Status.FINALIZED}:
        raise ValidationError("Only an approved or finalized Payroll Run can retry its accrual.")
    try:
        event = PayrollAccountingEvent.objects.select_for_update(of=("self",)).get(
            payroll_run=run,
            event_type=PayrollAccountingEvent.EventType.ACCRUAL,
            reference=f"PAYROLL-{run.pk}-ACCRUAL",
            status=AccountingIntegrationEvent.Status.FAILED,
        )
    except PayrollAccountingEvent.DoesNotExist as exc:
        raise ValidationError("This Payroll Run has no failed accrual to retry.") from exc
    try:
        bridge = AccountingIntegrationEvent.objects.select_for_update(of=("self",)).get(
            company_id=run.company_id,
            source_model=event._meta.label_lower,
            source_id=event.pk,
            event_type=PayrollAccountingEvent.EventType.ACCRUAL,
        )
    except AccountingIntegrationEvent.DoesNotExist as exc:
        raise ValidationError("The failed payroll accrual has no retained accounting snapshot.") from exc
    if bridge.status != AccountingIntegrationEvent.Status.FAILED:
        raise ValidationError("Only a failed accounting bridge can be retried.")
    config = PayrollAccountingConfiguration.objects.select_for_update(of=("self",)).select_related(
        "accrual_journal",
        "salary_expense_account",
        "employer_contribution_expense_account",
        "employee_salary_payable_account",
        "tax_payable_account",
        "pension_payable_account",
        "health_payable_account",
        "employment_payable_account",
        "other_payable_account",
        "default_disbursement_journal__default_credit_account",
    ).get(company_id=run.company_id)
    config.full_clean()
    _required_payroll_branch(run.company_id)
    lines = _validate_bridge_snapshot(
        run,
        event,
        bridge,
        journal_id=config.accrual_journal_id,
        debit_type=Account.AccountType.EXPENSE,
        credit_type=Account.AccountType.LIABILITY,
    )
    try:
        bridge = post_integration_event(bridge, actor)
    except ValidationError as error:
        message = _mark_posting_failure(bridge, error)
        event.payload = _event_payload(event, error=message)
        event.save(update_fields=["payload", "updated_at"])
        return {
            "accounting_event_id": event.pk,
            "bridge_id": bridge.pk,
            "status": event.status,
            "posting_error": message,
        }
    event.status = bridge.status
    event.journal_reference = bridge.journal_entry.number
    event.payload = _event_payload(event)
    event.save(update_fields=["status", "journal_reference", "payload", "updated_at"])
    credit_roles = event.payload.get("credit_roles", {})
    if not isinstance(credit_roles, dict):
        raise ValidationError("The retained payroll liability role snapshot is invalid.")
    _create_accrual_liabilities(run, event, bridge, lines, credit_roles)
    return {
        "accounting_event_id": event.pk,
        "journal_reference": event.journal_reference,
        "bridge_id": bridge.pk,
        "status": event.status,
    }


def _disbursement_posting_snapshot(disbursement, detail, rows, payment_reference):
    if not rows:
        raise ValidationError("Select at least one payroll liability for payment.")
    liability_totals = defaultdict(lambda: ZERO)
    total = ZERO
    for row in rows:
        if row.status != PayrollDisbursementLiabilityLine.Status.PREPARED:
            raise ValidationError("A payroll liability payment line was already processed.")
        if row.amount < 0 or row.amount > row.liability.remaining_amount:
            raise ValidationError("A payment amount exceeds its outstanding payroll liability.")
        if row.amount == 0:
            continue
        if (
            row.liability.account.company_id != disbursement.payroll_run.company_id
            or not row.liability.account.active
            or row.liability.account.deprecated
            or row.liability.account.account_type != Account.AccountType.LIABILITY
        ):
            raise ValidationError("Every payroll liability must use an active company Liability account.")
        liability_totals[row.liability.account_id] += row.amount
        total += row.amount
    liquidity_account_id = detail.journal.default_credit_account_id
    if not liquidity_account_id:
        raise ValidationError("The selected payment journal has no default credit account.")
    if total <= 0:
        raise ValidationError("Select at least one payroll liability with an outstanding balance.")
    lines = [
        {
            "account_id": account_id,
            "debit": str(amount),
            "credit": "0",
            "description": "Payroll liability payment",
        }
        for account_id, amount in sorted(liability_totals.items())
    ]
    lines.append({
        "account_id": liquidity_account_id,
        "debit": "0",
        "credit": str(total),
        "description": f"Payroll payment {payment_reference}",
    })
    if len(lines) > MAX_POSTING_LINES:
        raise ValidationError(
            f"Payroll disbursement requires more than the supported {MAX_POSTING_LINES} accounting lines."
        )
    return total, lines


def _disbursement_account_snapshot(
    disbursement,
    detail,
    event,
    total,
    payment_reference,
    lines,
    *,
    bridge=None,
):
    accrual_event_id = PayrollAccountingEvent.objects.filter(
        payroll_run=disbursement.payroll_run,
        event_type=PayrollAccountingEvent.EventType.ACCRUAL,
    ).order_by("-pk").values_list("pk", flat=True).first()
    return {
        "accrual_event_id": accrual_event_id,
        "payment_event_id": event.pk,
        "payment_journal_id": detail.journal_id,
        "payment_journal_entry_id": bridge.journal_entry_id if bridge else None,
        "liquidity_account_id": detail.journal.default_credit_account_id,
        "payment_method": detail.payment_method,
        "payment_date": str(disbursement.disbursement_date),
        "total_amount": str(total),
        "payment_reference": payment_reference,
        "lines": lines,
    }


def _complete_disbursement(
    disbursement,
    detail,
    event,
    bridge,
    rows,
    total,
    payment_reference,
    *,
    confirmed_by=None,
):
    event.status = bridge.status
    event.journal_reference = bridge.journal_entry.number
    event.payload = _event_payload(event)
    event.save(update_fields=["status", "journal_reference", "payload", "updated_at"])
    now = timezone.now()
    liabilities = []
    paid_rows = [row for row in rows if row.amount > 0]
    for row in paid_rows:
        row.status = PayrollDisbursementLiabilityLine.Status.PAID
        row.paid_at = now
        row.updated_at = now
        liability = row.liability
        liability.paid_amount += row.amount
        liability.status = (
            PayrollLiability.Status.PAID
            if liability.paid_amount == liability.original_amount
            else PayrollLiability.Status.PARTIAL
        )
        liability.updated_at = now
        liabilities.append(liability)
    PayrollDisbursementLiabilityLine.objects.bulk_update(paid_rows, ["status", "paid_at", "updated_at"])
    PayrollLiability.objects.bulk_update(liabilities, ["paid_amount", "status", "updated_at"])
    detail.integration_event = bridge
    detail.save(update_fields=["integration_event", "updated_at"])
    settlement_sync_error = ""
    if not PayrollLiability.objects.filter(payroll_run=disbursement.payroll_run).exclude(
        status=PayrollLiability.Status.PAID
    ).exists():
        PayrollRun.objects.filter(pk=disbursement.payroll_run_id).update(
            status=PayrollRun.Status.DISBURSED,
            updated_at=now,
        )
        Payslip.objects.filter(
            payroll_run_id=disbursement.payroll_run_id,
            status=Payslip.Status.FINALIZED,
        ).update(status=Payslip.Status.DISBURSED, disbursed_at=now, updated_at=now)
        from modules.hr.payroll_transactions import settle_payroll_sources

        try:
            with transaction.atomic():
                settle_payroll_sources(disbursement.payroll_run)
        except Exception as error:
            # Keep the posted cash durable; source reconciliation can be
            # retried from this explicit audit field without reposting cash.
            settlement_sync_error = str(error)[:2000]
    disbursement.amount = total
    disbursement.payment_reference = payment_reference
    disbursement.payment_event = event
    disbursement.status = PayrollDisbursement.Status.COMPLETED
    disbursement.response_message = ""
    disbursement.account_snapshot = _disbursement_account_snapshot(
        disbursement,
        detail,
        event,
        total,
        payment_reference,
        event.payload.get("lines", []) if isinstance(event.payload, dict) else [],
        bridge=bridge,
    )
    disbursement.posted_at = now
    disbursement.settlement_sync_error = settlement_sync_error
    if confirmed_by is not None:
        disbursement.confirmed_by = confirmed_by
    disbursement.save(update_fields=[
        "amount", "payment_reference", "payment_event", "status",
        "response_message", "account_snapshot", "posted_at", "settlement_sync_error",
        "confirmed_by", "updated_at",
    ])
    return disbursement


@transaction.atomic
def prepare_disbursement(record, actor):
    run = PayrollRun.objects.select_for_update().get(pk=record.pk)
    _authorized_run(run, actor)
    if run.status not in {PayrollRun.Status.APPROVED, PayrollRun.Status.FINALIZED}:
        raise ValidationError("Approve the Payroll Run before preparing a disbursement.")
    _assert_accrual_journal_set_is_posted(run)
    config = PayrollAccountingConfiguration.objects.select_for_update(of=("self",)).select_related(
        "accrual_journal",
        "salary_expense_account",
        "employer_contribution_expense_account",
        "employee_salary_payable_account",
        "tax_payable_account",
        "pension_payable_account",
        "health_payable_account",
        "employment_payable_account",
        "other_payable_account",
        "default_disbursement_journal__default_credit_account",
    ).get(company_id=run.company_id)
    config.full_clean()
    liabilities = list(
        PayrollLiability.objects.select_for_update().filter(payroll_run=run).exclude(
            status=PayrollLiability.Status.PAID
        ).select_related("account").order_by("account__code", "pk").iterator(chunk_size=200)
    )
    outstanding = [(item, item.remaining_amount) for item in liabilities if item.remaining_amount > 0]
    if not outstanding:
        raise ValidationError("This Payroll Run has no outstanding accounting liabilities.")
    branch = _required_payroll_branch(run.company_id)
    sequence = PayrollDisbursement.objects.filter(payroll_run=run).count() + 1
    amount = sum((value for _item, value in outstanding), ZERO)
    disbursement = PayrollDisbursement.objects.create(
        payroll_run=run,
        branch=branch,
        reference=f"PAY-{run.pk}-{sequence:03d}",
        disbursement_date=timezone.localdate(),
        amount=amount,
        payment_reference="",
        prepared_count=len(outstanding),
        prepared_at=timezone.now(),
        status=PayrollDisbursement.Status.GENERATED,
    )
    detail = PayrollDisbursementDetail.objects.create(
        disbursement=disbursement,
        payment_method=config.default_disbursement_journal.journal_type,
        journal=config.default_disbursement_journal,
    )
    source_snapshots = _accrual_source_snapshots_by_account(run)
    PayrollDisbursementLiabilityLine.objects.bulk_create([
        PayrollDisbursementLiabilityLine(
            detail=detail,
            liability=liability,
            amount=value,
            source_snapshot=source_snapshots.get(liability.account_id, {}),
        )
        for liability, value in outstanding
    ])
    disbursement.payment_reference = _default_payment_reference(disbursement)
    disbursement.save(update_fields=["payment_reference", "updated_at"])
    return disbursement


@transaction.atomic
def confirm_disbursement(record, actor, *, payment_reference):
    disbursement = PayrollDisbursement.objects.select_for_update(of=("self",)).select_related(
        "payroll_run", "accounting_detail__journal__default_credit_account"
    ).get(pk=record.pk)
    _authorized_payroll_payment(disbursement.payroll_run, actor)
    if disbursement.status == PayrollDisbursement.Status.COMPLETED:
        return disbursement
    if disbursement.status != PayrollDisbursement.Status.GENERATED:
        raise ValidationError("Only a prepared disbursement can be confirmed.")
    if not disbursement.branch_id:
        raise ValidationError("A branch is required for payroll disbursement.")
    _assert_accrual_journal_set_is_posted(disbursement.payroll_run)
    detail = disbursement.accounting_detail
    detail.clean()
    payment_reference = (
        payment_reference or disbursement.payment_reference or _default_payment_reference(disbursement)
    ).strip()
    if len(payment_reference) > 255:
        raise ValidationError("Enter a payment reference of at most 255 characters.")
    rows = list(
        PayrollDisbursementLiabilityLine.objects.select_for_update().filter(detail=detail)
        .select_related("liability__account").order_by("pk").iterator(chunk_size=200)
    )
    total, lines = _disbursement_posting_snapshot(
        disbursement, detail, rows, payment_reference
    )
    event = PayrollAccountingEvent.objects.create(
        payroll_run=disbursement.payroll_run,
        event_type=PayrollAccountingEvent.EventType.PAYMENT,
        reference=f"PAYROLL-{disbursement.payroll_run_id}-PAYMENT-{disbursement.pk}",
        event_date=disbursement.disbursement_date,
        amount=total,
        payload={
            "lines": lines,
            "payment_reference": payment_reference,
            "idempotency_key": disbursement.idempotency_key,
            "internal_note": detail.internal_note,
        },
    )
    bridge = AccountingIntegrationEvent.objects.create(
        company_id=disbursement.payroll_run.company_id,
        source_module="gs_hr_accounting",
        source_model=event._meta.label_lower,
        source_id=event.pk,
        event_type=PayrollAccountingEvent.EventType.PAYMENT,
        reference=event.reference,
        event_date=event.event_date,
        amount=total,
        payload={
            "journal_id": detail.journal_id,
            "branch_id": disbursement.branch_id,
            "lines": lines,
            "idempotency_key": disbursement.idempotency_key,
            "internal_note": detail.internal_note,
        },
    )
    try:
        bridge = post_integration_event(bridge, actor)
    except ValidationError as error:
        message = _mark_posting_failure(bridge, error)
        event.status = AccountingIntegrationEvent.Status.FAILED
        event.payload = _event_payload(event, error=message)
        event.save(update_fields=["status", "payload", "updated_at"])
        detail.integration_event = bridge
        detail.save(update_fields=["integration_event", "updated_at"])
        disbursement.amount = total
        disbursement.payment_reference = payment_reference
        disbursement.payment_event = event
        disbursement.confirmed_by = actor
        disbursement.status = PayrollDisbursement.Status.FAILED
        disbursement.response_message = message
        disbursement.account_snapshot = _disbursement_account_snapshot(
            disbursement, detail, event, total, payment_reference, lines, bridge=bridge
        )
        disbursement.save(update_fields=[
            "amount", "payment_reference", "payment_event", "status",
            "response_message", "account_snapshot", "confirmed_by", "updated_at",
        ])
        return disbursement
    return _complete_disbursement(
        disbursement,
        detail,
        event,
        bridge,
        rows,
        total,
        payment_reference,
        confirmed_by=actor,
    )


@transaction.atomic
def retry_disbursement(record, actor):
    disbursement = PayrollDisbursement.objects.select_for_update(of=("self",)).select_related(
        "payroll_run", "payment_event", "accounting_detail__journal__default_credit_account",
        "accounting_detail__integration_event",
    ).get(pk=record.pk)
    _authorized_payroll_payment(disbursement.payroll_run, actor)
    if disbursement.status != PayrollDisbursement.Status.FAILED:
        raise ValidationError("Only a failed payroll disbursement can be retried.")
    _assert_accrual_journal_set_is_posted(disbursement.payroll_run)
    event = disbursement.payment_event
    detail = disbursement.accounting_detail
    bridge = detail.integration_event
    if not event or event.status != AccountingIntegrationEvent.Status.FAILED:
        raise ValidationError("The failed payroll disbursement has no failed payment event.")
    if not bridge or bridge.status != AccountingIntegrationEvent.Status.FAILED:
        raise ValidationError("The failed payroll disbursement has no retained accounting snapshot.")
    detail.clean()
    payment_reference = (disbursement.payment_reference or _default_payment_reference(disbursement)).strip()
    retained_event_payload = event.payload if isinstance(event.payload, dict) else {}
    if retained_event_payload.get("idempotency_key") not in {None, disbursement.idempotency_key}:
        raise ValidationError("The retained payment event identity no longer matches the Payroll Disbursement.")
    rows = list(
        PayrollDisbursementLiabilityLine.objects.select_for_update().filter(detail=detail)
        .select_related("liability__account").order_by("pk").iterator(chunk_size=200)
    )
    total, lines = _disbursement_posting_snapshot(
        disbursement, detail, rows, payment_reference
    )
    if event.amount != total or retained_event_payload.get("lines") != lines:
        raise ValidationError("The retained payment event differs from its prepared liability snapshot.")
    retained_lines = _validate_bridge_snapshot(
        disbursement.payroll_run,
        event,
        bridge,
        journal_id=detail.journal_id,
        debit_type=Account.AccountType.LIABILITY,
        credit_type=Account.AccountType.ASSET,
        branch_id=disbursement.branch_id,
        idempotency_key=disbursement.idempotency_key,
    )
    if retained_lines != lines:
        raise ValidationError("The retained accounting bridge differs from its prepared liability snapshot.")
    try:
        bridge = post_integration_event(bridge, actor)
    except ValidationError as error:
        message = _mark_posting_failure(bridge, error)
        event.payload = _event_payload(event, error=message)
        event.save(update_fields=["payload", "updated_at"])
        disbursement.response_message = message
        disbursement.confirmed_by = actor
        disbursement.account_snapshot = _disbursement_account_snapshot(
            disbursement, detail, event, total, payment_reference, lines, bridge=bridge
        )
        disbursement.save(update_fields=[
            "response_message", "account_snapshot", "confirmed_by", "updated_at",
        ])
        return disbursement
    return _complete_disbursement(
        disbursement,
        detail,
        event,
        bridge,
        rows,
        total,
        payment_reference,
        confirmed_by=actor,
    )


@transaction.atomic
def retry_settlement_sync(record, actor):
    """Retry linked payroll-source reconciliation without reposting cash."""
    disbursement = PayrollDisbursement.objects.select_for_update(of=("self",)).select_related(
        "payroll_run",
    ).get(pk=record.pk)
    _authorized_payroll_payment(disbursement.payroll_run, actor)
    if disbursement.status != PayrollDisbursement.Status.COMPLETED:
        raise ValidationError("Only a completed payroll disbursement can retry source reconciliation.")
    if not disbursement.settlement_sync_error:
        return disbursement
    try:
        with transaction.atomic():
            from modules.hr.payroll_transactions import settle_payroll_sources

            settle_payroll_sources(disbursement.payroll_run)
    except Exception as error:
        message = str(error)[:2000]
        PayrollDisbursement.objects.filter(pk=disbursement.pk).update(
            settlement_sync_error=message,
            updated_at=timezone.now(),
        )
        disbursement.settlement_sync_error = message
        return disbursement
    PayrollDisbursement.objects.filter(pk=disbursement.pk).update(
        settlement_sync_error="",
        updated_at=timezone.now(),
    )
    disbursement.settlement_sync_error = ""
    return disbursement
