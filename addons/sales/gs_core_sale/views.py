from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.exceptions import ValidationError
from django.core.paginator import Paginator
from django.db import transaction
from django.forms import inlineformset_factory
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.views.decorators.http import require_POST

from core.forms import SaleOrderDocumentForm, SaleOrderLineForm
from core.models import SaleOrder, SaleOrderLine, Warehouse
from core.sales import MAX_SALES_ORDER_LINES, save_sale_order_lines
from core.views import _can, _scope_form, _scope_queryset
from modules.apphub.access import enabled_app_required, is_app_enabled

from .forms import DirectSaleSetupForm
from .models import DirectSale
from .services import confirm_direct_sale


DirectSaleLineFormSet = inlineformset_factory(
    SaleOrder,
    SaleOrderLine,
    form=SaleOrderLineForm,
    fields=[
        "product", "description", "delivery_address", "delivery_date", "quantity", "uom",
        "unit_price", "discount_percent", "tax_percent", "rental_start_date",
        "rental_return_date", "rental_status",
    ],
    extra=1,
    can_delete=True,
    max_num=MAX_SALES_ORDER_LINES,
    validate_max=True,
    absolute_max=MAX_SALES_ORDER_LINES + 20,
)


def _direct_sale_queryset(user):
    return _scope_queryset(
        user,
        "direct-sales",
        DirectSale.objects.select_related(
            "sale_order", "sale_order__customer", "warehouse", "picking", "invoice"
        ),
    )


def direct_sale_collection(*, request, entity, config, queryset, can_add, can_change):
    if not is_app_enabled("gs-core-sale"):
        return redirect("app_workspace", slug="gs-core-sale")
    query = request.GET.get("q", "").strip()
    if query:
        queryset = queryset.filter(
            sale_order__number__icontains=query
        ) | queryset.filter(sale_order__customer__name__icontains=query)
    page = Paginator(queryset.order_by("-created_at", "-pk"), 25).get_page(request.GET.get("page"))
    return render(
        request,
        "gs_core_sale/direct_sales_list.html",
        {
            "config": config,
            "page": page,
            "query": query,
            "can_add": can_add,
            "can_change": can_change,
        },
    )


@enabled_app_required("gs-core-sale")
def direct_sale_create(request, config, scope_form):
    if not _can(request.user, "add", DirectSale, "direct-sales"):
        messages.error(request, "You do not have permission to create a Direct Sale.")
        return redirect("entity_list", entity="direct-sales")
    company_id = request.POST.get("company") or request.GET.get("company")
    sale_form = SaleOrderDocumentForm(request.POST or None, request.FILES or None)
    setup_form = DirectSaleSetupForm(
        request.POST or None,
        company_id=company_id,
    )
    _scope_form(sale_form, request.user, "sales")
    order_instance = sale_form.instance
    line_formset = DirectSaleLineFormSet(request.POST or None, instance=order_instance, prefix="direct_lines")
    for line_form in line_formset.forms:
        _scope_form(line_form, request.user, "sales")

    if request.method == "POST" and sale_form.is_valid() and setup_form.is_valid() and line_formset.is_valid():
        with transaction.atomic():
            order = sale_form.save()
            line_formset.instance = order
            save_sale_order_lines(order, line_formset)
            order.refresh_from_db()
            direct_sale = DirectSale.objects.create(
                company_id=order.company_id,
                sale_order=order,
                warehouse=setup_form.cleaned_data["warehouse"],
                auto_done_do=setup_form.cleaned_data["auto_done_do"],
            )
            order.number = f"SQ-DS-{order.pk:06d}"[:40]
            order.save(update_fields=["number", "updated_at"])
            direct_sale.refresh_from_db()
        messages.success(request, f"Direct Sale {order.number} created.")
        return redirect("entity_edit", entity="sales", pk=order.pk)

    return render(
        request,
        "gs_core_sale/direct_sale_form.html",
        {
            "sale_form": sale_form,
            "setup_form": setup_form,
            "line_formset": line_formset,
            "config": config,
            "mode": "Create",
        },
    )


@enabled_app_required("gs-core-sale")
def direct_sale_edit(request, config, scoped_queryset, pk, **_kwargs):
    direct_sale = get_object_or_404(scoped_queryset, pk=pk)
    return redirect("entity_edit", entity="sales", pk=direct_sale.sale_order_id)


@login_required
@require_POST
@enabled_app_required("gs-core-sale")
def direct_sale_confirm(request, pk):
    if not _can(request.user, "change", DirectSale, "direct-sales"):
        messages.error(request, "You do not have permission to confirm a Direct Sale.")
        return redirect("entity_list", entity="direct-sales")
    direct_sale = get_object_or_404(_direct_sale_queryset(request.user), pk=pk)
    try:
        confirm_direct_sale(direct_sale, request.user)
    except ValidationError as exc:
        messages.error(request, "; ".join(exc.messages))
    else:
        messages.success(request, f"Direct Sale {direct_sale.sale_order.number} confirmed and sent to fulfillment.")
    return redirect("entity_list", entity="direct-sales")
