from django.core.exceptions import ValidationError

from modules.apphub.workflow_hooks import register_before_workflow_hook
from modules.finance.models import CountryTaxProfile


def validate_singapore_purchase_order(*, instance, action, actor):
    del actor
    if action != "request-approval":
        return
    profile = (
        CountryTaxProfile.objects.filter(
            company_id=instance.company_id,
            country_code__iexact="SG",
            active=True,
        )
        .only("registration_number", "configuration")
        .first()
    )
    if profile is None:
        return
    configuration = profile.configuration if isinstance(profile.configuration, dict) else {}
    expected_currency = str(configuration.get("purchase_currency") or "SGD").upper()
    if str(instance.currency or "").upper() != expected_currency:
        raise ValidationError(
            f"Singapore Purchase Orders must use {expected_currency} when an active SG tax profile is configured."
        )
    if not profile.registration_number:
        raise ValidationError("An active Singapore Purchase Order requires the company GST registration number.")
    instance._sg_purchase_localization = {
        "country_code": "SG",
        "registration_number": profile.registration_number,
        "gst_currency": expected_currency,
        "tax_code_set": str(configuration.get("purchase_tax_code_set") or "GST"),
    }


def register_purchase_sg_workflow_hooks():
    register_before_workflow_hook(
        "core.purchaseorder",
        "request-approval",
        validate_singapore_purchase_order,
    )
