import django.db.models.deletion
from django.db import migrations, models


def drop_reconciliation_default(apps, schema_editor):
    if schema_editor.connection.vendor != "postgresql":
        return
    EmploymentContract = apps.get_model("gsshop_hr", "EmploymentContract")
    quote = schema_editor.quote_name
    schema_editor.execute(
        f"ALTER TABLE {quote(EmploymentContract._meta.db_table)} "
        f"ALTER COLUMN {quote('contract_type')} DROP DEFAULT"
    )


class Migration(migrations.Migration):
    dependencies = [
        ("gsshop_hr", "0042_backfill_employment_contract_parity"),
    ]

    operations = [
        migrations.AlterField(
            model_name="employmentcontract",
            name="company",
            field=models.ForeignKey(
                on_delete=django.db.models.deletion.PROTECT,
                related_name="employment_contracts",
                to="core.company",
            ),
        ),
        migrations.RunPython(
            drop_reconciliation_default,
            migrations.RunPython.noop,
        ),
    ]
