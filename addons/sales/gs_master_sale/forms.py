from django import forms

from core.models import SaleOrder

from .models import SalesLoyaltyReward, SalesOrderSalesperson, SalesPricelist, SalesPromotion, SalesTeam


class PricelistApplyForm(forms.Form):
    pricelist = forms.ModelChoiceField(queryset=SalesPricelist.objects.filter(active=True, status=SalesPricelist.Status.APPROVED).order_by("name", "pk"))

    def __init__(self, *args, company_id=None, **kwargs):
        super().__init__(*args, **kwargs)
        if company_id:
            self.fields["pricelist"].queryset = self.fields["pricelist"].queryset.filter(company_id=company_id)


class PromotionApplyForm(forms.Form):
    promotion = forms.ModelChoiceField(queryset=SalesPromotion.objects.filter(active=True, state__in=[SalesPromotion.State.CONFIRMED, SalesPromotion.State.ACTIVE]).order_by("name", "pk"))
    voucher_code = forms.CharField(required=False, max_length=80)

    def __init__(self, *args, company_id=None, **kwargs):
        super().__init__(*args, **kwargs)
        if company_id:
            self.fields["promotion"].queryset = self.fields["promotion"].queryset.filter(company_id=company_id)


class SalesAssignmentForm(forms.ModelForm):
    team = forms.ModelChoiceField(queryset=SalesTeam.objects.filter(active=True).order_by("name", "pk"), required=False)

    class Meta:
        model = SalesOrderSalesperson
        fields = ["team", "salesperson", "role", "weightage"]

    def __init__(self, *args, company_id=None, **kwargs):
        super().__init__(*args, **kwargs)
        if company_id:
            self.fields["team"].queryset = self.fields["team"].queryset.filter(company_id=company_id)


class LoyaltyRewardRedeemForm(forms.Form):
    reward = forms.ModelChoiceField(queryset=SalesLoyaltyReward.objects.filter(active=True).order_by("name", "pk"))
    order = forms.ModelChoiceField(queryset=SaleOrder.objects.none(), required=False, help_text="Optional draft Sales Order to receive the reward.")

    def __init__(self, *args, program_id=None, customer_id=None, **kwargs):
        super().__init__(*args, **kwargs)
        if program_id:
            self.fields["reward"].queryset = self.fields["reward"].queryset.filter(program_id=program_id)
        if customer_id:
            self.fields["order"].queryset = SaleOrder.objects.filter(
                customer_id=customer_id,
                status=SaleOrder.Status.DRAFT,
            ).order_by("-order_date", "-pk")

