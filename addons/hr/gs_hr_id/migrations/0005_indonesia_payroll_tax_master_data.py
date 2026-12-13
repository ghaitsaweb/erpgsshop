from decimal import Decimal

from django.db import migrations


def seed_indonesia_payroll_tax_masters(apps, _schema_editor):
    from addons.hr.gs_hr_id.seed_data import (
        PROGRESSIVE_BRACKETS,
        PTKP_DAILY_RANGES,
        PTKP_ROWS,
        TER_BANDS,
    )

    ptkp_model = apps.get_model("gs_hr_id", "TaxPTKP")
    daily_model = apps.get_model("gs_hr_id", "TaxPTKPDaily")
    bracket_model = apps.get_model("gs_hr_id", "IndonesiaTaxBracket")
    category_model = apps.get_model("gs_hr_id", "TaxTERCategory")
    rate_model = apps.get_model("gs_hr_id", "TaxTERRate")

    ptkps_by_category = {"A": [], "B": [], "C": []}
    for code, name, amount, ter_category in PTKP_ROWS:
        ptkp, _created = ptkp_model.objects.get_or_create(
            code=code,
            defaults={
                "name": name,
                "amount": Decimal(amount),
                "active": True,
            },
        )
        if ter_category:
            ptkps_by_category[ter_category].append(ptkp)

    for daily_ptkp, income_start, income_end, rate, penalty_rate in PTKP_DAILY_RANGES:
        daily_model.objects.get_or_create(
            cumulative_income_start=Decimal(income_start),
            defaults={
                "daily_income_ptkp": int(daily_ptkp),
                "cumulative_income_end": Decimal(income_end),
                "tax_rate": Decimal(rate),
                "tax_penalty_rate": Decimal(penalty_rate),
                "active": True,
            },
        )

    for sequence, (income_start, income_end, rate, penalty_rate) in enumerate(
        PROGRESSIVE_BRACKETS,
        start=1,
    ):
        bracket_model.objects.get_or_create(
            sequence=sequence,
            defaults={
                "income_start": Decimal(income_start),
                "income_end": Decimal(income_end) if income_end is not None else None,
                "tax_rate": Decimal(rate),
                "tax_penalty_rate": Decimal(penalty_rate),
                "active": True,
            },
        )

    for category_code, bands in TER_BANDS.items():
        category, _created = category_model.objects.get_or_create(
            code=category_code,
            defaults={
                "name": f"Category {category_code}",
                "active": True,
            },
        )
        lower_bound = Decimal("0")
        for upper_bound, rate in bands:
            ter_rate, _created = rate_model.objects.get_or_create(
                category=category,
                bruto_income_from=lower_bound,
                defaults={
                    "bruto_income_to": Decimal(upper_bound) if upper_bound is not None else None,
                    "ter_rate": Decimal(rate),
                    "active": True,
                },
            )
            ter_rate.ptkps.add(*ptkps_by_category[category_code])
            if upper_bound is not None:
                lower_bound = Decimal(upper_bound)


class Migration(migrations.Migration):

    dependencies = [
        ("gs_hr_id", "0004_sptdocumentsequence_generatedspt_generatedsptversion_and_more"),
    ]

    operations = [
        migrations.RunPython(
            seed_indonesia_payroll_tax_masters,
            reverse_code=migrations.RunPython.noop,
        ),
    ]
