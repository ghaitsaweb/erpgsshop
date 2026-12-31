from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.exceptions import ValidationError
from decimal import Decimal, InvalidOperation
from django.shortcuts import get_object_or_404, redirect, render
from django.views.decorators.http import require_http_methods, require_POST

from core.models import SaleOrder
from core.views import _can, _scope_form, _scope_queryset
from modules.apphub.access import enabled_app_required

from .forms import LoyaltyRewardRedeemForm, PricelistApplyForm, PromotionApplyForm, SalesAssignmentForm
from .models import SalesBlanketOrder, SalesOrderSalesperson
from .models import SalesLoyaltyAccount
from .services import apply_sales_pricelist, apply_sales_promotion, can_manage_sales_team, redeem_loyalty_reward, release_blanket_order_action


def _sale_order(user, pk):
    return get_object_or_404(
        _scope_queryset(user, "sales", SaleOrder.objects.select_related("company", "customer")),
        pk=pk,
    )


@login_required
@enabled_app_required("gs-master-sale")
@require_http_methods(["GET", "POST"])
def apply_pricelist(request, pk):
    order = _sale_order(request.user, pk)
    if not _can(request.user, "change", SaleOrder, "sales"):
        messages.error(request, "You do not have permission to change Sales Orders.")
        return redirect("entity_edit", entity="sales", pk=pk)
    form = PricelistApplyForm(request.POST or None, company_id=order.company_id)
    if request.method == "POST" and form.is_valid():
        try:
            apply_sales_pricelist(order, form.cleaned_data["pricelist"], request.user)
        except ValidationError as exc:
            form.add_error(None, "; ".join(exc.messages))
        else:
            messages.success(request, "Pricelist applied to the Sales quotation.")
            return redirect("entity_edit", entity="sales", pk=pk)
    return render(request, "gs_master_sale/apply_sales_rule.html", {"form": form, "title": "Apply Pricelist", "back_url": request.META.get("HTTP_REFERER") or "/app/sales/"})


@login_required
@enabled_app_required("gs-master-sale")
@require_http_methods(["GET", "POST"])
def apply_promotion(request, pk):
    order = _sale_order(request.user, pk)
    if not _can(request.user, "change", SaleOrder, "sales"):
        messages.error(request, "You do not have permission to change Sales Orders.")
        return redirect("entity_edit", entity="sales", pk=pk)
    form = PromotionApplyForm(request.POST or None, company_id=order.company_id)
    if request.method == "POST" and form.is_valid():
        try:
            apply_sales_promotion(
                order,
                form.cleaned_data["promotion"],
                request.user,
                form.cleaned_data.get("voucher_code", ""),
            )
        except ValidationError as exc:
            form.add_error(None, "; ".join(exc.messages))
        else:
            messages.success(request, "Promotion applied to the Sales quotation.")
            return redirect("entity_edit", entity="sales", pk=pk)
    return render(request, "gs_master_sale/apply_sales_rule.html", {"form": form, "title": "Apply Promotion", "back_url": request.META.get("HTTP_REFERER") or "/app/sales/"})


@login_required
@enabled_app_required("gs-master-sale")
@require_http_methods(["GET", "POST"])
def sales_assignments(request, pk):
    order = _sale_order(request.user, pk)
    if not _can(request.user, "change", SaleOrder, "sales"):
        messages.error(request, "You do not have permission to change Sales Order assignments.")
        return redirect("entity_edit", entity="sales", pk=pk)
    form = SalesAssignmentForm(request.POST or None, company_id=order.company_id)
    if request.method == "POST" and form.is_valid():
        assignment = form.save(commit=False)
        assignment.order = order
        team = form.cleaned_data.get("team")
        if team and not can_manage_sales_team(request.user, team):
            form.add_error("team", "You do not have access to manage this Sales Team.")
        elif team and not team.members.filter(salesperson_id=assignment.salesperson_id, active=True).exists():
            form.add_error("salesperson", "The selected salesperson is not an active member of this Sales Team.")
        else:
            assignment.save()
            messages.success(request, "Salesperson assignment saved.")
            return redirect("gs_sales_assignments", pk=pk)
    assignments = order.sales_assignments.select_related("salesperson").order_by("-weightage", "pk")
    return render(request, "gs_master_sale/sales_assignments.html", {"order": order, "form": form, "assignments": assignments})


@login_required
@enabled_app_required("gs-master-sale")
@require_POST
def delete_sales_assignment(request, pk, assignment_pk):
    order = _sale_order(request.user, pk)
    if not _can(request.user, "change", SaleOrder, "sales"):
        messages.error(request, "You do not have permission to change Sales Order assignments.")
        return redirect("entity_edit", entity="sales", pk=pk)
    SalesOrderSalesperson.objects.filter(pk=assignment_pk, order_id=order.pk).delete()
    return redirect("gs_sales_assignments", pk=pk)


@login_required
@enabled_app_required("gs-master-sale")
@require_http_methods(["GET", "POST"])
def release_blanket(request, pk):
    blanket = get_object_or_404(
        _scope_queryset(request.user, "sales-blanket-orders", SalesBlanketOrder.objects.select_related("customer")),
        pk=pk,
    )
    if not _can(request.user, "change", SalesBlanketOrder, "sales-blanket-orders"):
        messages.error(request, "You do not have permission to release this Blanket Order.")
        return redirect("entity_edit", entity="sales-blanket-orders", pk=pk)
    lines = list(blanket.lines.select_related("product").order_by("pk"))
    form_errors = []
    if request.method == "POST":
        quantities = {}
        for line in lines:
            raw = request.POST.get(f"quantity_{line.pk}", "0").strip()
            try:
                quantities[line.pk] = Decimal(raw or "0")
            except (InvalidOperation, ValueError):
                form_errors.append(f"Invalid quantity for {line.product}.")
        if not form_errors:
            try:
                released = release_blanket_order_action(blanket, request.user, quantities)
            except ValidationError as exc:
                form_errors.extend(exc.messages)
            else:
                messages.success(request, f"Blanket release created for Sales Order #{released._released_order_id}.")
                return redirect("entity_edit", entity="sales-blanket-orders", pk=pk)
    return render(
        request,
        "gs_master_sale/release_blanket.html",
        {"blanket": blanket, "lines": lines, "form_errors": form_errors, "back_url": request.META.get("HTTP_REFERER") or "/app/sales/"},
    )


@login_required
@enabled_app_required("gs-master-sale")
@require_http_methods(["GET", "POST"])
def redeem_loyalty(request, pk):
    account = get_object_or_404(
        _scope_queryset(request.user, "sales-loyalty-accounts", SalesLoyaltyAccount.objects.select_related("program", "customer")),
        pk=pk,
    )
    if not _can(request.user, "change", SalesLoyaltyAccount, "sales-loyalty-accounts"):
        messages.error(request, "You do not have permission to redeem Loyalty points.")
        return redirect("entity_edit", entity="sales-loyalty-accounts", pk=pk)
    form = LoyaltyRewardRedeemForm(request.POST or None, program_id=account.program_id, customer_id=account.customer_id)
    if request.method == "POST" and form.is_valid():
        try:
            _account, voucher = redeem_loyalty_reward(
                account,
                form.cleaned_data["reward"],
                request.user,
                form.cleaned_data.get("order"),
            )
        except ValidationError as exc:
            form.add_error(None, "; ".join(exc.messages))
        else:
            messages.success(request, f"Loyalty reward redeemed.{f' Voucher: {voucher}' if voucher else ''}")
            return redirect("entity_edit", entity="sales-loyalty-accounts", pk=pk)
    return render(
        request,
        "gs_master_sale/redeem_loyalty.html",
        {"account": account, "form": form, "title": "Redeem Loyalty Reward", "back_url": request.META.get("HTTP_REFERER") or "/app/sales/"},
    )
