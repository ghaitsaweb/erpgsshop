from django.urls import reverse

from modules.finance.models import AccountJournal, AccountingIntegrationEvent
from modules.hr.models import PayrollAccountingEvent, PayrollDisbursement

from .models import PayrollDisbursementDetail, PayrollLiability


def payroll_run_accounting_detail_context(_request, run, _base_context):
    event = (
        PayrollAccountingEvent.objects.filter(
            payroll_run=run,
            event_type=PayrollAccountingEvent.EventType.ACCRUAL,
        )
        .order_by("-pk")
        .first()
    )
    if event is None:
        return {}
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
    error = bridge.error_message if bridge else "Accounting bridge is missing."
    context = {
        "detail_sections": [
            {
                "title": "Payroll Accounting",
                "rows": [
                    ("Accrual status", event.status.title()),
                    ("Accounting reference", event.journal_reference or "—"),
                    ("Posting error", error or "—"),
                ],
            }
        ],
    }
    if event.status == AccountingIntegrationEvent.Status.FAILED:
        context["detail_tables"] = [
            {
                "title": "Accounting Recovery",
                "headers": ["Event", "Action"],
                "rows": [
                    [
                        event.reference,
                        {
                            "actions": [
                                {
                                    "label": "Retry Accrual Posting",
                                    "url": reverse("gs_payroll_accrual_retry", args=[run.pk]),
                                    "primary": True,
                                }
                            ]
                        },
                    ]
                ],
            }
        ]
    liabilities = list(
        PayrollLiability.objects.filter(payroll_run=run)
        .select_related("account")
        .order_by("account__code", "pk")[:201]
    )
    if liabilities:
        context.setdefault("detail_tables", []).append(
            {
                "title": "Payroll Liabilities",
                "headers": ["Account", "Role", "Original", "Paid", "Outstanding", "Status"],
                "rows": [
                    [
                        row.account,
                        row.get_payable_role_display(),
                        row.original_amount,
                        row.paid_amount,
                        row.remaining_amount,
                        row.get_status_display(),
                    ]
                    for row in liabilities[:200]
                ],
                "notice": "Showing the first 200 liabilities." if len(liabilities) > 200 else "",
            }
        )
    return context


def payroll_disbursement_accounting_detail_context(_request, disbursement, _base_context):
    try:
        detail = PayrollDisbursementDetail.objects.select_related(
            "journal", "integration_event"
        ).get(disbursement=disbursement)
    except PayrollDisbursementDetail.DoesNotExist:
        return {}
    context = {
        "detail": detail,
        "payment_journals": AccountJournal.objects.filter(
            company_id=disbursement.payroll_run.company_id,
            active=True,
            journal_type__in=[AccountJournal.JournalType.BANK, AccountJournal.JournalType.CASH],
        ).select_related("default_credit_account").order_by("journal_type", "code", "pk"),
        "detail_sections": [
            {
                "title": "Payment Posting",
                "rows": [
                    ("Status", disbursement.get_status_display()),
                    ("Payment reference", disbursement.payment_reference or "—"),
                    ("Posting error", disbursement.response_message or "—"),
                    ("Settlement sync error", disbursement.settlement_sync_error or "—"),
                ],
            }
        ],
    }
    if disbursement.status == PayrollDisbursement.Status.FAILED:
        context["detail_tables"] = [
            {
                "title": "Payment Recovery",
                "headers": ["Disbursement", "Action"],
                "rows": [
                    [
                        disbursement.reference,
                        {
                            "actions": [
                                {
                                    "label": "Retry Payment Posting",
                                    "url": reverse(
                                        "gs_payroll_disbursement_retry", args=[disbursement.pk]
                                    ),
                                    "primary": True,
                                }
                            ]
                        },
                    ]
                ],
            }
        ]
    elif disbursement.settlement_sync_error:
        context.setdefault("detail_tables", []).append(
            {
                "title": "Settlement Recovery",
                "headers": ["Disbursement", "Action"],
                "rows": [
                    [
                        disbursement.reference,
                        {
                            "actions": [
                                {
                                    "label": "Retry Source Reconciliation",
                                    "url": reverse(
                                        "gs_payroll_disbursement_settlement_retry", args=[disbursement.pk]
                                    ),
                                    "primary": True,
                                }
                            ]
                        },
                    ]
                ],
            }
        )
    return context
