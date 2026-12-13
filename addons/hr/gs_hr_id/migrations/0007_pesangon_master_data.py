from decimal import Decimal

from django.db import migrations


PESANGON_TAX_BRACKETS = (
    (1, "0", "50000000", "0"),
    (2, "50000001", "100000000", "5"),
    (3, "100000001", "500000000", "15"),
    (4, "500000001", "999999999999", "25"),
)


def seed_pesangon_master_data(apps, _schema_editor):
    bracket_model = apps.get_model("gs_hr_id", "PesangonTaxBracket")
    payslip_type_model = apps.get_model("gsshop_hr", "SalaryPayslipType")

    payslip_type_model.objects.get_or_create(
        code="PESANGON",
        defaults={
            "name": "Pesangon & UPMK",
            "sequence": 90,
            "active": True,
            "is_flexible": False,
        },
    )
    for sequence, income_start, income_end, tax_rate in PESANGON_TAX_BRACKETS:
        bracket_model.objects.get_or_create(
            sequence=sequence,
            defaults={
                "income_start": Decimal(income_start),
                "income_end": Decimal(income_end),
                "is_unlimited": False,
                "tax_rate": Decimal(tax_rate),
                "active": True,
            },
        )


class Migration(migrations.Migration):
    dependencies = [
        ("gs_hr_id", "0006_pesangonpayslip_pesangonoverridelog_and_more"),
        ("gsshop_hr", "0064_payroll_payslip_snapshot_backfill"),
    ]

    operations = [
        migrations.RunPython(
            seed_pesangon_master_data,
            reverse_code=migrations.RunPython.noop,
        ),
    ]
