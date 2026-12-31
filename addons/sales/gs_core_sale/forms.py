from django import forms

from core.models import Warehouse


class DirectSaleSetupForm(forms.Form):
    warehouse = forms.ModelChoiceField(
        label="Fulfillment Warehouse",
        queryset=Warehouse.objects.filter(active=True).order_by("name", "pk"),
    )
    auto_done_do = forms.BooleanField(
        label="Auto-complete delivery when stock is available",
        required=False,
        initial=True,
    )

    def __init__(self, *args, company_id=None, **kwargs):
        super().__init__(*args, **kwargs)
        if company_id:
            self.fields["warehouse"].queryset = self.fields["warehouse"].queryset.filter(
                company_id=company_id
            )
        if not self.is_bound and not self.initial.get("warehouse"):
            self.initial["warehouse"] = self.fields["warehouse"].queryset.values_list("pk", flat=True).first()

    def clean(self):
        cleaned = super().clean()
        warehouse = cleaned.get("warehouse")
        company_id = self.data.get("company") or self.initial.get("company_id")
        if warehouse and company_id and str(warehouse.company_id) != str(company_id):
            self.add_error("warehouse", "Warehouse must belong to the selected Sales company.")
        return cleaned
