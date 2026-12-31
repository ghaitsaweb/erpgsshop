from dataclasses import replace

from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.http import Http404
from django.shortcuts import get_object_or_404, redirect, render

from core.models import SaleOrder
from modules.apphub.access import can_access_app
from modules.apphub.models import ERPApp
from modules.apphub.workspaces import find_menu_feature
from modules.organization.models import Branch

from .dashboard import build_sales_dashboard
from .intelligence import build_sales_intelligence


def _all_company_branches(context):
    """Use every permitted branch in the selected companies for this dashboard."""
    if context is None:
        return None
    branch_ids = tuple(
        Branch.objects.filter(
            pk__in=context.allowed_branch_ids,
            company_id__in=context.active_company_ids,
            active=True,
        )
        .order_by("company__name", "-is_main", "sequence", "name", "pk")
        .values_list("pk", flat=True)
    )
    if not branch_ids:
        return context
    primary_branch_id = context.branch_id if context.branch_id in branch_ids else branch_ids[0]
    return replace(
        context,
        branch_id=primary_branch_id,
        selected_branch_ids=branch_ids,
    )


def _access_denied(request):
    messages.error(
        request,
        "You do not have access to Sales analytics. Ask an administrator to assign Sales Order access.",
    )
    return redirect("dashboard")


@login_required
def dashboard(request, feature):
    group, item = find_menu_feature("sales", feature)
    if item is None or feature not in {"dashboard", "sales-flow", "sales-intelligence"}:
        raise Http404("Sales feature not found.")

    app = get_object_or_404(ERPApp, slug="sales")
    if not can_access_app(request.user, app.slug):
        return _access_denied(request)

    from core.views import _can

    if not _can(request.user, "view", SaleOrder, "sales"):
        return _access_denied(request)
    request.session["active_erp_app"] = "sales"
    if not app.enabled:
        messages.info(request, "Install Sales to open this feature.")
        return redirect("app_workspace", slug="sales")

    context = _all_company_branches(getattr(request, "organization_context", None))
    if feature == "sales-flow":
        from core.models import Invoice
        from modules.inventory.models import InventoryPicking
        from modules.organization.context import scope_queryset

        visible_orders = scope_queryset(SaleOrder.objects.all(), context=context)
        visible_invoices = scope_queryset(Invoice.objects.all(), context=context)
        visible_pickings = scope_queryset(InventoryPicking.objects.all(), context=context)
        flow = [
            {"label": "Quotations", "count": visible_orders.filter(status__in=(SaleOrder.Status.DRAFT, SaleOrder.Status.SENT, SaleOrder.Status.TO_APPROVE)).count(), "url": "/app/sales/?sales_view=quotations", "tone": "indigo"},
            {"label": "Confirmed Sales Orders", "count": visible_orders.filter(status__in=(SaleOrder.Status.SALE, SaleOrder.Status.CLOSED)).count(), "url": "/app/sales/?sales_view=orders", "tone": "emerald"},
            {"label": "Deliveries", "count": visible_pickings.exclude(status=InventoryPicking.Status.CANCELLED).count(), "url": "/app/stock-moves/", "tone": "amber"},
            {"label": "Customer Invoices", "count": visible_invoices.filter(invoice_type=Invoice.InvoiceType.CUSTOMER).exclude(status=Invoice.Status.CANCELLED).count(), "url": "/app/invoices/", "tone": "violet"},
        ]
        return render(request, "sales/sales_flow.html", {"app": app, "feature": {"slug": feature, "title": item["label"], "group": group["label"]}, "flow": flow})
    if feature == "sales-intelligence":
        analytics = build_sales_intelligence(
            request.GET,
            context=context,
            panel=request.GET.get("panel", "overview"),
        )
        return render(request, "sales/intelligence.html", {"app": app, "feature": {"slug": feature, "title": item["label"], "group": group["label"]}, "analytics": analytics})
    analytics = build_sales_dashboard(request.user, request.GET, context=context)
    return render(
        request,
        "sales/dashboard.html",
        {
            "app": app,
            "feature": {"slug": feature, "title": item["label"], "group": group["label"]},
            "analytics": analytics,
            "can_add_sale": _can(request.user, "add", SaleOrder, "sales"),
        },
    )
