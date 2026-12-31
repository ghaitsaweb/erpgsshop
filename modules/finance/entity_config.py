from .core_parity_config import CORE_PARITY_ENTITY_CONFIG
from .ecosystem_config import ECOSYSTEM_ENTITY_CONFIG
from .localization_config import LOCALIZATION_ENTITY_CONFIG
from .models import (
    AccountCheque,
    AccountDeposit,
    AccountJournal,
    AccountPayment,
    AccountTag,
    AccountingAuditEvent,
    AccountingCostCenter,
    AccountingSettings,
    AccountTax,
    BankStatement,
    BankStatementLine,
    CompanyBankAccount,
    CurrencyRate,
    CurrencyRevaluation,
    CurrencyRevaluationLine,
    FiscalPeriod,
    FiscalPosition,
    FiscalYear,
    InternalBankTransfer,
    InventoryWarehouseAccountingRule,
    PaymentAllocation,
    PaymentTerm,
    Prepayment,
    ReconciliationRule,
    RecurringJournal,
    WithholdingTax,
)
from .parity_config import PARITY_ENTITY_CONFIG


POST_WORKFLOW = {
    "post": {"label": "Post", "from": ["draft"], "to": "posted", "primary": True, "service_controls_state": True},
    "cancel": {"label": "Cancel", "from": ["draft"], "to": "cancelled"},
}

ACCOUNTING_ENTITY_CONFIG = {
    "account-tags": {
        "model": AccountTag, "title": "Account Tags", "singular": "Account Tag",
        "columns": [("code", "Code"), ("name", "Tag"), ("company", "Company"), ("active", "Active")],
        "search": ["code", "name"], "form_fields": ["company", "code", "name", "color", "active"],
        "select_related": ["company"],
    },
    "accounting-cost-centers": {
        "model": AccountingCostCenter, "title": "Cost Centers", "singular": "Cost Center",
        "columns": [("code", "Code"), ("name", "Cost Center"), ("parent", "Parent"), ("company", "Company"), ("active", "Active")],
        "search": ["code", "name"], "form_fields": ["company", "code", "name", "parent", "active"],
        "select_related": ["company", "parent"],
    },
    "account-journals": {
        "model": AccountJournal, "title": "Accounting Journals", "singular": "Accounting Journal",
        "columns": [("code", "Code"), ("name", "Journal"), ("journal_type", "Type"), ("company", "Company"), ("active", "Active")],
        "search": ["code", "name"],
        "form_fields": ["company", "code", "name", "journal_type", "default_debit_account", "default_credit_account", "currency", "sequence_prefix", "active"],
        "select_related": ["company", "default_debit_account", "default_credit_account"],
    },
    "fiscal-years": {
        "model": FiscalYear, "title": "Fiscal Years", "singular": "Fiscal Year",
        "columns": [("name", "Fiscal Year"), ("company", "Company"), ("start_date", "Start"), ("end_date", "End"), ("status", "Status")],
        "search": ["name", "company__name"], "form_fields": ["company", "name", "start_date", "end_date", "status"],
        "select_related": ["company"],
    },
    "fiscal-periods": {
        "model": FiscalPeriod, "title": "Fiscal Periods", "singular": "Fiscal Period",
        "columns": [("name", "Period"), ("fiscal_year", "Fiscal Year"), ("start_date", "Start"), ("end_date", "End"), ("status", "Status")],
        "search": ["name", "fiscal_year__name"], "form_fields": ["fiscal_year", "name", "start_date", "end_date", "status"],
        "select_related": ["fiscal_year", "fiscal_year__company"],
    },
    "fiscal-positions": {
        "model": FiscalPosition, "title": "Fiscal Positions", "singular": "Fiscal Position",
        "columns": [("code", "Code"), ("name", "Fiscal Position"), ("country_code", "Country"), ("company", "Company"), ("active", "Active")],
        "search": ["code", "name", "country_code"], "form_fields": ["company", "code", "name", "country_code", "note", "active"],
        "select_related": ["company"],
    },
    "account-taxes": {
        "model": AccountTax, "title": "Taxes", "singular": "Tax",
        "columns": [("code", "Code"), ("name", "Tax"), ("tax_scope", "Scope"), ("rate", "Rate"), ("account", "Account"), ("active", "Active")],
        "search": ["code", "name", "account__code"],
        "form_fields": ["company", "code", "name", "tax_scope", "method", "rate", "price_included", "account", "refund_account", "active"],
        "select_related": ["company", "account", "refund_account"],
    },
    "withholding-taxes": {
        "model": WithholdingTax, "title": "Withholding Taxes", "singular": "Withholding Tax",
        "columns": [("code", "Code"), ("name", "Withholding Tax"), ("party_type", "Party"), ("rate", "Rate"), ("account", "Account"), ("active", "Active")],
        "search": ["code", "name"],
        "form_fields": ["company", "code", "name", "party_type", "rate", "minimum_base", "account", "active"],
        "select_related": ["company", "account"],
    },
    "payment-terms": {
        "model": PaymentTerm, "title": "Payment Terms", "singular": "Payment Term",
        "columns": [("name", "Payment Term"), ("days", "Days"), ("early_discount_percent", "Discount %"), ("company", "Company"), ("active", "Active")],
        "search": ["name"], "form_fields": ["company", "name", "days", "early_discount_percent", "early_discount_days", "active"],
        "select_related": ["company"],
    },
    "company-bank-accounts": {
        "model": CompanyBankAccount, "title": "Bank Accounts", "singular": "Bank Account",
        "columns": [("bank_name", "Bank"), ("account_number", "Account Number"), ("currency", "Currency"), ("journal", "Journal"), ("active", "Active")],
        "search": ["bank_name", "account_number", "account_holder", "iban"],
        "form_fields": ["company", "journal", "bank_name", "account_number", "account_holder", "currency", "iban", "swift_code", "opening_balance", "receipt_cheque_account", "payment_cheque_account", "active"],
        "select_related": ["company", "journal", "receipt_cheque_account", "payment_cheque_account"],
    },
    "bank-statements": {
        "model": BankStatement, "title": "Bank Statements", "singular": "Bank Statement",
        "columns": [("reference", "Reference"), ("bank_account", "Bank Account"), ("date_from", "From"), ("date_to", "To"), ("closing_balance", "Closing Balance"), ("status", "Status")],
        "search": ["reference", "bank_account__bank_name", "bank_account__account_number"],
        "form_fields": ["company", "bank_account", "reference", "date_from", "date_to", "opening_balance", "closing_balance", "status", "import_source"],
        "select_related": ["company", "bank_account"], "admin_detail": True,
    },
    "bank-statement-lines": {
        "model": BankStatementLine, "title": "Bank Statement Lines", "singular": "Bank Statement Line",
        "columns": [("transaction_date", "Date"), ("statement", "Statement"), ("reference", "Reference"), ("partner_name", "Partner"), ("amount", "Amount"), ("reconciled", "Reconciled")],
        "search": ["reference", "partner_name", "description", "statement__reference"],
        "form_fields": ["statement", "transaction_date", "reference", "partner_name", "description", "amount", "matched_journal_line", "reconciled"],
        "select_related": ["statement", "statement__company", "matched_journal_line"],
    },
    "reconciliation-rules": {
        "model": ReconciliationRule, "title": "Reconciliation Rules", "singular": "Reconciliation Rule",
        "columns": [("sequence", "Sequence"), ("name", "Rule"), ("match_type", "Match Type"), ("match_value", "Match Value"), ("counterpart_account", "Counterpart"), ("active", "Active")],
        "search": ["name", "match_value"],
        "form_fields": ["company", "name", "sequence", "match_type", "match_value", "counterpart_account", "active"],
        "select_related": ["company", "counterpart_account"],
    },
    "account-payments": {
        "model": AccountPayment, "title": "Customer Receipts & Vendor Payments", "singular": "Payment",
        "columns": [("number", "Number"), ("payment_date", "Date"), ("direction", "Type"), ("partner", "Partner"), ("amount", "Amount"), ("status", "Status")],
        "search": ["number", "reference", "partner__name"],
        "form_fields": ["company", "number", "payment_date", "direction", "partner", "journal", "payment_method", "currency", "amount", "reference"],
        "select_related": ["company", "partner", "journal", "journal_entry"], "workflow": POST_WORKFLOW,
        "workflow_locked_statuses": {"posted", "reconciled", "cancelled"},
    },
    "payment-allocations": {
        "model": PaymentAllocation, "title": "Payment Allocations", "singular": "Payment Allocation",
        "columns": [("payment", "Payment"), ("invoice", "Invoice / Bill"), ("amount", "Allocated")],
        "search": ["payment__number", "invoice__number"], "form_fields": ["payment", "invoice", "amount"],
        "select_related": ["payment", "payment__company", "invoice"],
    },
    "account-deposits": {
        "model": AccountDeposit, "title": "Deposits", "singular": "Deposit",
        "columns": [("number", "Number"), ("deposit_date", "Date"), ("deposit_type", "Type"), ("partner", "Partner"), ("amount", "Amount"), ("unapplied_amount", "Unapplied"), ("status", "Status")],
        "search": ["number", "reference", "partner__name"],
        "form_fields": ["company", "number", "deposit_type", "partner", "deposit_date", "amount", "unapplied_amount", "journal", "status", "reference"],
        "select_related": ["company", "partner", "journal"],
    },
    "account-cheques": {
        "model": AccountCheque, "title": "Receipt & Payment Cheques", "singular": "Cheque",
        "columns": [("cheque_number", "Cheque Number"), ("cheque_date", "Date"), ("cheque_type", "Type"), ("partner", "Partner"), ("amount", "Amount"), ("status", "Status")],
        "search": ["cheque_number", "partner__name", "bank_account__bank_name"],
        "form_fields": ["company", "cheque_type", "cheque_number", "partner", "bank_account", "cheque_date", "amount", "status"],
        "select_related": ["company", "partner", "bank_account"],
        "workflow": {
            "issue": {"label": "Issue / Receive", "from": ["draft"], "to": "issued", "primary": True, "service_controls_state": True},
            "clear": {"label": "Clear", "from": ["issued"], "to": "cleared", "primary": True, "service_controls_state": True},
            "bounce": {"label": "Bounce", "from": ["issued"], "to": "bounced", "service_controls_state": True},
            "cancel": {"label": "Cancel", "from": ["draft"], "to": "cancelled"},
        },
    },
    "internal-bank-transfers": {
        "model": InternalBankTransfer, "title": "Internal Bank Transfers", "singular": "Internal Bank Transfer",
        "columns": [("number", "Number"), ("transfer_date", "Date"), ("source_account", "From"), ("destination_account", "To"), ("amount", "Amount"), ("status", "Status")],
        "search": ["number", "reference", "source_account__account_number", "destination_account__account_number"],
        "form_fields": ["company", "number", "transfer_date", "source_account", "destination_account", "amount", "fee_amount", "reference"],
        "select_related": ["company", "source_account", "destination_account", "journal_entry"], "workflow": POST_WORKFLOW,
        "workflow_locked_statuses": {"posted", "cancelled"},
    },
    "recurring-journals": {
        "model": RecurringJournal, "title": "Recurring Journals", "singular": "Recurring Journal",
        "columns": [("name", "Schedule"), ("template_entry", "Template Entry"), ("frequency", "Frequency"), ("next_run_date", "Next Run"), ("auto_post", "Auto Post"), ("active", "Active")],
        "search": ["name", "template_entry__number"],
        "form_fields": ["company", "name", "template_entry", "frequency", "next_run_date", "end_date", "auto_post", "active"],
        "select_related": ["company", "template_entry"],
        "workflow": {
            "run": {"label": "Run Now", "from": [None], "to": None, "primary": True, "service_controls_state": True},
        },
        "workflow_locked_statuses": set(),
    },
    "prepayments": {
        "model": Prepayment, "title": "Customer & Vendor Prepayments", "singular": "Prepayment",
        "columns": [("number", "Number"), ("start_date", "Date"), ("prepayment_type", "Type"), ("partner", "Partner"), ("total_amount", "Total"), ("remaining_amount", "Remaining"), ("status", "Status")],
        "search": ["number", "partner__name"],
        "form_fields": ["company", "number", "prepayment_type", "partner", "account", "start_date", "total_amount", "applied_amount", "status"],
        "select_related": ["company", "partner", "account"],
    },
    "currency-rates": {
        "model": CurrencyRate, "title": "Currency Rates", "singular": "Currency Rate",
        "columns": [("rate_date", "Date"), ("currency", "Currency"), ("rate", "Rate"), ("source", "Source"), ("company", "Company")],
        "search": ["currency", "source"], "form_fields": ["company", "currency", "rate_date", "rate", "source"],
        "select_related": ["company"],
    },
    "currency-revaluations": {
        "model": CurrencyRevaluation, "title": "Currency Revaluations", "singular": "Currency Revaluation",
        "columns": [("number", "Number"), ("revaluation_date", "Date"), ("currency", "Currency"), ("rate", "Rate"), ("unrealized_gain", "Gain"), ("unrealized_loss", "Loss"), ("status", "Status")],
        "search": ["number", "currency"],
        "form_fields": ["company", "number", "revaluation_date", "currency", "rate", "unrealized_gain", "unrealized_loss", "status"],
        "select_related": ["company", "journal_entry"], "admin_detail": True,
    },
    "accounting-settings": {
        "model": AccountingSettings, "title": "Accounting Settings", "singular": "Accounting Settings",
        "columns": [("company", "Company"), ("fiscal_year_start_month", "FY Start Month"), ("tax_rounding_method", "Tax Rounding"), ("lock_date", "Lock Date")],
        "search": ["company__code", "company__name"],
        "form_fields": ["company", "fiscal_year_start_month", "tax_rounding_method", "default_receivable_account", "default_payable_account", "exchange_gain_account", "exchange_loss_account", "retained_earnings_account", "lock_date", "allow_posting_to_closed_period"],
        "select_related": ["company", "default_receivable_account", "default_payable_account"],
    },
    "inventory-warehouse-accounting-rules": {
        "model": InventoryWarehouseAccountingRule,
        "title": "Inventory Warehouse Account Rules",
        "singular": "Inventory Warehouse Account Rule",
        "columns": [
            ("warehouse", "Warehouse"),
            ("inventory_account", "Inventory"),
            ("cogs_account", "COGS"),
            ("variance_account", "Variance"),
            ("active", "Active"),
        ],
        "search": ["warehouse__code", "warehouse__name", "inventory_account__code"],
        "form_fields": ["company", "warehouse", "inventory_account", "cogs_account", "variance_account", "active"],
        "select_related": ["company", "warehouse", "inventory_account", "cogs_account", "variance_account"],
    },
    "accounting-audit-events": {
        "model": AccountingAuditEvent, "title": "Accounting Audit Trail", "singular": "Accounting Audit Event",
        "columns": [("created_at", "Timestamp"), ("event_type", "Event"), ("object_type", "Object"), ("reference", "Reference"), ("actor", "Actor")],
        "search": ["event_type", "object_type", "reference", "actor__username"],
        "form_fields": [], "select_related": ["company", "actor"], "creatable": False, "editable": False, "deletable": False,
    },
}

ACCOUNTING_DOCUMENT_CONFIG = {
    "bank-statements": {
        "line_model": BankStatementLine, "line_relation": "lines",
        "header_fields": ["company", "bank_account", "reference", "date_from", "date_to", "opening_balance", "closing_balance", "status", "import_source"],
        "line_fields": ["transaction_date", "reference", "partner_name", "description", "amount", "matched_journal_line", "reconciled"],
        "line_title": "Statement Transactions", "total_fields": [("Opening", "opening_balance"), ("Closing", "closing_balance")],
        "editable_statuses": ["draft", "imported"], "actions": {
            "imported": {"label": "Mark Imported", "from": ["draft"], "to": "imported", "primary": True},
            "reconcile": {"label": "Reconcile", "from": ["imported"], "to": "reconciled", "primary": True},
            "close": {"label": "Close", "from": ["reconciled"], "to": "closed", "primary": True},
        },
    },
    "currency-revaluations": {
        "line_model": CurrencyRevaluationLine, "line_relation": "lines",
        "header_fields": ["company", "number", "revaluation_date", "currency", "rate"],
        "line_fields": ["account", "partner", "original_amount", "base_amount", "revalued_amount", "gain_loss_amount"],
        "line_title": "Revaluation Lines",
        "total_fields": [("Unrealized Gain", "unrealized_gain"), ("Unrealized Loss", "unrealized_loss")],
        "editable_statuses": ["draft"],
        "actions": {
            "post": {"label": "Post", "from": ["draft"], "to": "posted", "primary": True, "service_controls_state": True},
            "reverse": {"label": "Reverse", "from": ["posted"], "to": "reversed", "service_controls_state": True},
        },
    },
}

# Standard installed-app registry. Legacy sub-configs remain separate for their
# document metadata, while entity discovery consumes this single module contract.
ENTITY_CONFIG = {
    **ACCOUNTING_ENTITY_CONFIG,
    **PARITY_ENTITY_CONFIG,
    **ECOSYSTEM_ENTITY_CONFIG,
    **CORE_PARITY_ENTITY_CONFIG,
    **LOCALIZATION_ENTITY_CONFIG,
}
