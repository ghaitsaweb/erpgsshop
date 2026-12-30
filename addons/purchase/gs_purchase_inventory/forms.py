from django import forms

from .models import PurchaseInventorySetting


class PurchaseInventorySettingForm(forms.ModelForm):
    class Meta:
        model = PurchaseInventorySetting
        fields = (
            "is_pr_stock_check_required",
            "is_pr_stock_reason_required",
            "pr_stock_check_failure_policy",
            "pr_overstock_threshold",
            "is_po_stock_check_required",
        )
        labels = {
            "is_pr_stock_check_required": "Require Stock Check on Purchase Request",
            "is_pr_stock_reason_required": "Require Reason for Stock Warning/Exception",
            "pr_stock_check_failure_policy": "PR Stock Check Failure Policy",
            "pr_overstock_threshold": "PR Overstock Threshold",
            "is_po_stock_check_required": "Require Stock Check on RFQ/PO",
        }
        widgets = {
            "pr_overstock_threshold": forms.NumberInput(attrs={"min": "0", "step": "0.001"}),
        }
