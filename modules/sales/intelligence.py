"""Bounded Sales Intelligence views matching the HMX sales reporting surface."""

from decimal import Decimal

from django.db.models import Count, DecimalField, ExpressionWrapper, F, Q, Sum
from django.db.models.functions import Coalesce
from django.utils import timezone

from core.models import Invoice, SaleOrder, SaleOrderLine
from modules.organization.context import get_current_context, scope_queryset

from .dashboard import _money, _parse_period


INTELLIGENCE_PANELS = (
    ("overview", "Sales Overview"),
    ("ai-insights", "AI Insights"),
    ("quote-pipeline", "Quote Pipeline"),
    ("billing-coverage", "Billing Coverage"),
    ("quote-follow-up", "Quote Follow-up"),
    ("blocked-revenue", "Blocked Revenue"),
    ("top-products", "Top Products"),
    ("promotion-performance", "Promotion Performance"),
    ("promotion-planner", "Promotion Planner"),
    ("targets-commission", "Targets & Commission"),
    ("salesperson-opportunity", "Salesperson Opportunity"),
    ("credit-limit", "Credit Limit"),
    ("customer-target", "Customer Target"),
)


def build_sales_intelligence(params, *, context=None, panel="overview", today=None):
    context = context or get_current_context()
    today = today or timezone.localdate()
    start, end, filter_error = _parse_period(params, today=today)
    if context is None:
        return {
            "panel": panel,
            "panels": INTELLIGENCE_PANELS,
            "date_from": start,
            "date_to": end,
            "filter_error": filter_error,
            "metrics": [],
            "quote_pipeline": [],
            "billing": {},
            "follow_up": [],
            "blocked_revenue": [],
            "top_products": [],
            "salespeople": [],
            "insights": [],
        }

    orders = scope_queryset(SaleOrder.objects.select_related("customer"), context=context)
    period_orders = orders.filter(order_date__range=(start, end))
    confirmed = period_orders.filter(status__in=(SaleOrder.Status.SALE, SaleOrder.Status.CLOSED))
    quotations = period_orders.filter(status__in=(SaleOrder.Status.DRAFT, SaleOrder.Status.SENT, SaleOrder.Status.TO_APPROVE))
    total_confirmed = confirmed.aggregate(value=Sum("total"))["value"] or Decimal("0")
    total_quotes = quotations.aggregate(value=Sum("total"))["value"] or Decimal("0")
    invoice_total = (
        confirmed.filter(invoice_accounting__settlement_invoice__status__in=(Invoice.Status.POSTED, Invoice.Status.PAID))
        .aggregate(value=Sum("invoice_accounting__settlement_invoice__total"))["value"]
        or Decimal("0")
    )
    paid_total = (
        confirmed.filter(invoice_accounting__settlement_invoice__status=Invoice.Status.PAID)
        .aggregate(value=Sum("invoice_accounting__settlement_invoice__paid_amount"))["value"]
        or Decimal("0")
    )
    quote_pipeline = list(
        quotations.values("status")
        .annotate(count=Count("pk"), value=Sum("total"))
        .order_by("status")
    )
    follow_up = list(
        orders.filter(
            status__in=(SaleOrder.Status.DRAFT, SaleOrder.Status.SENT, SaleOrder.Status.TO_APPROVE),
            validity_date__lte=today,
        ).order_by("validity_date", "pk")[:8]
    )
    blocked_revenue = list(
        confirmed.filter(
            Q(invoice_accounting__isnull=True)
            | Q(invoice_accounting__settlement_invoice__status__in=(Invoice.Status.DRAFT, Invoice.Status.POSTED))
        ).order_by("-total", "pk")[:8]
    )
    top_products = list(
        SaleOrderLine.objects.filter(
            order_id__in=confirmed.values("pk"),
            display_type="",
            product_id__isnull=False,
        )
        .values("product__sku", "product__name")
        .annotate(
            value=Sum(
                ExpressionWrapper(
                    F("quantity") * F("unit_price"),
                    output_field=DecimalField(max_digits=18, decimal_places=2),
                )
            ),
            quantity=Sum("quantity"),
        )
        .order_by("-value", "product__name")[:8]
    )
    salespeople = list(
        confirmed.exclude(salesperson_name="")
        .values("salesperson_name")
        .annotate(value=Sum("total"), order_count=Count("pk"))
        .order_by("-value", "salesperson_name")[:8]
    )
    billing_gap = max(total_confirmed - invoice_total, Decimal("0"))
    insights = []
    if billing_gap:
        insights.append(f"{_money(billing_gap)} of confirmed revenue still needs billing coverage.")
    if follow_up:
        insights.append(f"{len(follow_up)} quotation(s) reached their follow-up date.")
    if salespeople:
        insights.append(f"{salespeople[0]['salesperson_name']} currently leads confirmed revenue.")
    if not insights:
        insights.append("No exception was detected in the selected Sales period.")
    return {
        "panel": panel,
        "panels": INTELLIGENCE_PANELS,
        "date_from": start,
        "date_to": end,
        "filter_error": filter_error,
        "metrics": [
            {"label": "Confirmed Revenue", "value": _money(total_confirmed)},
            {"label": "Open Quotation Value", "value": _money(total_quotes)},
            {"label": "Billed Value", "value": _money(invoice_total)},
            {"label": "Paid Value", "value": _money(paid_total)},
        ],
        "quote_pipeline": [
            {**row, "label": dict(SaleOrder.Status.choices).get(row["status"], row["status"]), "value_label": _money(row["value"])}
            for row in quote_pipeline
        ],
        "billing": {
            "confirmed": _money(total_confirmed),
            "billed": _money(invoice_total),
            "gap": _money(billing_gap),
        },
        "follow_up": follow_up,
        "blocked_revenue": blocked_revenue,
        "top_products": [{**row, "value_label": _money(row["value"])} for row in top_products],
        "salespeople": [{**row, "value_label": _money(row["value"])} for row in salespeople],
        "insights": insights,
    }
