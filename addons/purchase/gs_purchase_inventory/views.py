from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.http import Http404
from django.shortcuts import redirect, render
from django.views.decorators.http import require_http_methods

from core.models import Company
from modules.purchase.access import can_purchase_entity_action

from .forms import PurchaseInventorySettingForm
from .models import PurchaseInventorySetting


def _active_company(request):
    company = getattr(request, "active_company", None)
    if company is not None and company.active:
        return company
    allowed_ids = getattr(getattr(request, "organization_context", None), "active_company_ids", ())
    if allowed_ids:
        return Company.objects.filter(active=True, pk__in=allowed_ids).order_by("name", "pk").first()
    if request.user.is_superuser:
        return Company.objects.filter(active=True).order_by("name", "pk").first()
    company_id = request.user.employee_profiles.values_list("company_id", flat=True).first()
    return Company.objects.filter(active=True, pk=company_id).first()


@login_required
@require_http_methods(["GET", "POST"])
def purchase_inventory_settings(request):
    if not can_purchase_entity_action(request.user, "purchase-settings", "change"):
        raise Http404
    company = _active_company(request)
    if company is None:
        messages.error(request, "Select an active company before editing Purchase Inventory Settings.")
        return redirect("app_workspace", slug="purchase")
    setting = PurchaseInventorySetting.objects.filter(company_id=company.pk).first()
    if setting is None:
        setting = PurchaseInventorySetting(company=company)
    if request.method == "POST":
        form = PurchaseInventorySettingForm(request.POST, instance=setting)
        if form.is_valid():
            saved = form.save(commit=False)
            saved.company = company
            saved.save()
            messages.success(request, f"Purchase Inventory Settings saved for {company.name}.")
            return redirect("purchase_inventory_settings")
    else:
        form = PurchaseInventorySettingForm(instance=setting)
    return render(
        request,
        "purchase_inventory/settings.html",
        {"form": form, "company": company},
    )
