from django.db import migrations


HMX_PAYSLIP_TYPES = (
    ("EMPLOYEE", "Employee Payslip", 10, False),
    ("THR", "THR Payslip", 20, False),
    ("PESANGON", "Pesangon Payslip", 30, False),
    ("BONUS", "Bonus Payslip", 40, False),
    ("FLEXIBLE", "Flexible Payslip", 50, True),
)


def seed_hmx_payslip_types(apps, schema_editor):
    del schema_editor
    payslip_type = apps.get_model("gsshop_hr", "SalaryPayslipType")
    for code, name, sequence, is_flexible in HMX_PAYSLIP_TYPES:
        payslip_type.objects.get_or_create(
            code=code,
            defaults={
                "name": name,
                "sequence": sequence,
                "active": True,
                "is_flexible": is_flexible,
            },
        )


class Migration(migrations.Migration):
    dependencies = [
        ("gsshop_hr", "0064_payroll_payslip_snapshot_backfill"),
    ]

    operations = [
        migrations.RunPython(seed_hmx_payslip_types, migrations.RunPython.noop),
    ]
