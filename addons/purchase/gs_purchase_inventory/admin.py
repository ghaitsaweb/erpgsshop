from django.contrib import admin

from .models import PurchaseInventorySetting


@admin.register(PurchaseInventorySetting)
class PurchaseInventorySettingAdmin(admin.ModelAdmin):
    list_display = (
        "company",
        "is_pr_stock_check_required",
        "is_pr_stock_reason_required",
        "pr_stock_check_failure_policy",
        "pr_overstock_threshold",
        "is_po_stock_check_required",
    )
    list_filter = (
        "is_pr_stock_check_required",
        "is_pr_stock_reason_required",
        "pr_stock_check_failure_policy",
        "is_po_stock_check_required",
    )
    search_fields = ("company__code", "company__name")
