"""Forms for the module-owned Overtime Rules workspace."""

from django import forms
from django.forms import BaseInlineFormSet, inlineformset_factory

from core.forms import StyledModelForm

from .models import (
    OvertimeBreakTier,
    OvertimeFixedLine,
    OvertimeFlatLine,
    OvertimeMealTier,
    OvertimeRoundingTier,
    OvertimeRule,
    OvertimeRuleTier,
)


OVERTIME_RULE_DETAIL_LIMIT = 100


class OvertimeRuleForm(StyledModelForm):
    class Meta:
        model = OvertimeRule
        fields = [
            "name",
            "code",
            "company",
            "minimum_time",
            "compensation_method",
            "compensation_interval",
            "use_overtime_rounding",
            "use_overtime_break",
            "deduct_break_from_ot",
            "use_overtime_meal",
            "use_ot_limitation",
            "ot_max_daily",
            "ot_max_weekly",
            "ot_max_monthly",
        ]


class OvertimeRuleTierForm(StyledModelForm):
    class Meta:
        model = OvertimeRuleTier
        fields = ["sequence", "name", "day_type", "hour_to", "multiplier"]


class OvertimeBreakTierForm(StyledModelForm):
    class Meta:
        model = OvertimeBreakTier
        fields = ["min_hours", "break_duration"]


class OvertimeMealTierForm(StyledModelForm):
    class Meta:
        model = OvertimeMealTier
        fields = ["min_hours", "allowance_amount"]


class OvertimeRoundingTierForm(StyledModelForm):
    class Meta:
        model = OvertimeRoundingTier
        fields = ["sequence", "minute_from", "minute_to", "rounded_to"]


class OvertimeFixedLineForm(StyledModelForm):
    class Meta:
        model = OvertimeFixedLine
        fields = ["day_type", "amount"]


class OvertimeFlatLineForm(StyledModelForm):
    class Meta:
        model = OvertimeFlatLine
        fields = ["day_type", "amount"]


class OvertimeRuleInlineFormSet(BaseInlineFormSet):
    """Reject forged detail IDs before the atomic save begins."""

    def clean(self):
        super().clean()
        posted_ids = []
        for form in self.forms:
            value = str(form.data.get(form.add_prefix("id"), "")).strip()
            if value:
                posted_ids.append(value)
        if len(posted_ids) != len(set(posted_ids)) or any(not value.isdecimal() for value in posted_ids):
            raise forms.ValidationError("Invalid overtime rule detail references.")
        allowed_ids = set()
        if self.instance.pk and posted_ids:
            allowed_ids = set(
                self.model.objects.filter(
                    overtime_rule_id=self.instance.pk,
                    pk__in=[int(value) for value in posted_ids],
                ).values_list("pk", flat=True)
            )
        if {int(value) for value in posted_ids} != allowed_ids:
            raise forms.ValidationError("An overtime rule detail belongs to another record.")

    def candidate_rows(self):
        return [
            form.cleaned_data
            for form in self.forms
            if form.cleaned_data and not form.cleaned_data.get("DELETE")
        ]


def _factory(model, form):
    return inlineformset_factory(
        OvertimeRule,
        model,
        form=form,
        formset=OvertimeRuleInlineFormSet,
        extra=1,
        can_delete=True,
        max_num=OVERTIME_RULE_DETAIL_LIMIT,
        validate_max=True,
        absolute_max=OVERTIME_RULE_DETAIL_LIMIT,
    )


OvertimeRateTierFormSet = _factory(OvertimeRuleTier, OvertimeRuleTierForm)
OvertimeFixedLineFormSet = _factory(OvertimeFixedLine, OvertimeFixedLineForm)
OvertimeFlatLineFormSet = _factory(OvertimeFlatLine, OvertimeFlatLineForm)
OvertimeRoundingTierFormSet = _factory(OvertimeRoundingTier, OvertimeRoundingTierForm)
OvertimeBreakTierFormSet = _factory(OvertimeBreakTier, OvertimeBreakTierForm)
OvertimeMealTierFormSet = _factory(OvertimeMealTier, OvertimeMealTierForm)


OVERTIME_RULE_FORMSET_SPECS = (
    ("rate_tiers", "rate", OvertimeRateTierFormSet),
    ("fixed_lines", "fixed", OvertimeFixedLineFormSet),
    ("flat_lines", "flat", OvertimeFlatLineFormSet),
    ("rounding_tiers", "rounding", OvertimeRoundingTierFormSet),
    ("break_tiers", "break", OvertimeBreakTierFormSet),
    ("meal_tiers", "meal", OvertimeMealTierFormSet),
)


def build_overtime_rule_formsets(data=None, *, instance, include_blank=True):
    formsets = {
        key: formset_class(data=data, instance=instance, prefix=prefix)
        for key, prefix, formset_class in OVERTIME_RULE_FORMSET_SPECS
    }
    if not include_blank:
        for formset in formsets.values():
            formset.extra = 0
    return formsets
