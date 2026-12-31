"""Country policy selection for the native HR/payroll boundary.

HMX exposes country HR packs as separate modules.  GSSHOP keeps the same
selection contract in HR and lets a country addon register its calculation
hooks without adding country-specific branches to the payroll kernel.
"""

from dataclasses import dataclass, field
from decimal import Decimal

from django.core.exceptions import ValidationError
from django.utils import timezone

from .models import HRCountryPolicyProfile


@dataclass(frozen=True)
class CountryPolicyAdapter:
    code: str
    label: str
    currency: str
    capabilities: tuple[str, ...] = ()
    settings_defaults: dict = field(default_factory=dict)

    def statutory_components(self, gross: Decimal, settings=None):
        """Return a stable component contract for payroll integrations.

        Country add-ons replace this adapter method when they implement a
        statutory engine.  The native fallback remains explicit and auditable:
        it does not silently invent tax values for a country without a pack.
        """
        del settings
        return {
            "gross": Decimal(gross or 0),
            "employee_tax": Decimal("0.00"),
            "employee_contribution": Decimal("0.00"),
            "employer_contribution": Decimal("0.00"),
            "country_code": self.code,
            "engine": "generic-fallback",
            "complete": False,
        }


POLICY_ADAPTERS = {
    "ID": CountryPolicyAdapter("ID", "Indonesia", "IDR", ("pph21", "bpjs", "bpjs-ketenagakerjaan", "coretax")),
    "SG": CountryPolicyAdapter("SG", "Singapore", "SGD", ("cpf", "iras")),
    "MY": CountryPolicyAdapter("MY", "Malaysia", "MYR", ("epf", "socso", "eis", "pcb")),
    "PH": CountryPolicyAdapter("PH", "Philippines", "PHP", ("sss", "philhealth", "pagibig", "withholding")),
    "TH": CountryPolicyAdapter("TH", "Thailand", "THB", ("social-security", "pit", "pnd1")),
    "AU": CountryPolicyAdapter("AU", "Australia", "AUD", ("superannuation", "payg", "stp")),
    "GEN": CountryPolicyAdapter("GEN", "Generic", "IDR", ()),
}

CURRENCY_TO_COUNTRY = {adapter.currency: code for code, adapter in POLICY_ADAPTERS.items() if code != "GEN"}


def register_country_policy(adapter):
    if not isinstance(adapter, CountryPolicyAdapter) or not adapter.code:
        raise ValidationError("A country policy adapter must define a country code and label.")
    POLICY_ADAPTERS[adapter.code.upper()] = adapter


def country_code_for_company(company):
    profile = (
        HRCountryPolicyProfile.objects.filter(
            company=company,
            active=True,
            effective_date__lte=timezone.localdate(),
        )
        .order_by("-effective_date", "-pk")
        .first()
    )
    if profile:
        return profile.country_code
    return CURRENCY_TO_COUNTRY.get((company.currency or "").upper(), "GEN")


def resolve_country_policy(company):
    code = country_code_for_company(company)
    try:
        return POLICY_ADAPTERS[code]
    except KeyError as exc:
        raise ValidationError(f"No HR country policy adapter is registered for {code}.") from exc


def get_or_create_country_policy(company, *, country_code=None, effective_date=None):
    code = (country_code or country_code_for_company(company)).upper()
    if code not in POLICY_ADAPTERS:
        raise ValidationError(f"Unsupported HR country policy: {code}.")
    effective = effective_date or timezone.localdate()
    profile, _created = HRCountryPolicyProfile.objects.get_or_create(
        company=company,
        effective_date=effective,
        defaults={
            "country_code": code,
            "active": True,
            "policy_settings": POLICY_ADAPTERS[code].settings_defaults,
        },
    )
    return profile


def statutory_component_contract(company, gross, *, settings=None):
    adapter = resolve_country_policy(company)
    return adapter.statutory_components(Decimal(gross or 0), settings=settings)
