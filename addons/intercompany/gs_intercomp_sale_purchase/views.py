from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.exceptions import ValidationError
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse

from core.models import Company, Contact, PurchaseOrder, SaleOrder, Warehouse
from modules.organization.context import scope_queryset
from modules.purchase.access import can_purchase_entity_action

from .services import create_intercompany_purchase_request, create_intercompany_sale_order


@login_required
def create_intercompany_purchase(request, pk):
    if not can_purchase_entity_action(request.user, "purchase-requests", "add"):
        messages.error(request, "You do not have permission to create Purchase Requests.")
        return redirect("entity_edit", entity="sales", pk=pk)
    source = get_object_or_404(scope_queryset(SaleOrder.objects.select_related("company")), pk=pk)
    company_ids = set(request.user.employee_profiles.values_list("company_id", flat=True))
    companies = Company.objects.filter(active=True).exclude(pk=source.company_id)
    if not request.user.is_superuser:
        companies = companies.filter(pk__in=company_ids)
    companies = companies.order_by("name")[:100]
    warehouses = Warehouse.objects.filter(company_id__in=companies.values("pk"), active=True).order_by("company__name", "name")[:500]
    if request.method == "POST":
        try:
            purchase_request = create_intercompany_purchase_request(
                source,
                target_company_id=request.POST.get("target_company"),
                warehouse_id=request.POST.get("warehouse"),
                actor=request.user,
            )
        except ValidationError as exc:
            messages.error(request, "; ".join(exc.messages))
        else:
            messages.success(request, f"Intercompany Purchase Request {purchase_request.number} is ready for review.")
            return redirect("entity_edit", entity="purchase-requests", pk=purchase_request.pk)
    return render(
        request,
        "gs_intercomp_sale_purchase/create_purchase.html",
        {
            "source": source,
            "companies": companies,
            "warehouses": warehouses,
            "cancel_url": reverse("entity_edit", args=["sales", source.pk]),
        },
    )


@login_required
def create_intercompany_sale(request, pk):
    if not can_purchase_entity_action(request.user, "purchases", "change"):
        messages.error(request, "You do not have permission to create a counterpart Sale Order.")
        return redirect("entity_edit", entity="purchases", pk=pk)
    source = get_object_or_404(scope_queryset(PurchaseOrder.objects.select_related("company")), pk=pk)
    company_ids = set(request.user.employee_profiles.values_list("company_id", flat=True))
    companies = Company.objects.filter(active=True).exclude(pk=source.company_id)
    if not request.user.is_superuser:
        companies = companies.filter(pk__in=company_ids)
    companies = companies.order_by("name")[:100]
    customers = Contact.objects.filter(
        company_id__in=companies.values("pk"),
        contact_type__in=[Contact.ContactType.CUSTOMER, Contact.ContactType.BOTH],
        active=True,
    ).order_by("company__name", "name")[:500]
    if request.method == "POST":
        try:
            sale = create_intercompany_sale_order(
                source,
                target_company_id=request.POST.get("target_company"),
                customer_id=request.POST.get("customer"),
                actor=request.user,
            )
        except ValidationError as exc:
            messages.error(request, "; ".join(exc.messages))
        else:
            messages.success(request, f"Intercompany Sales Order {sale.number} is ready for review.")
            return redirect("entity_edit", entity="sales", pk=sale.pk)
    return render(
        request,
        "gs_intercomp_sale_purchase/create_sale.html",
        {
            "source": source,
            "companies": companies,
            "customers": customers,
            "cancel_url": reverse("entity_edit", args=["purchases", source.pk]),
        },
    )
