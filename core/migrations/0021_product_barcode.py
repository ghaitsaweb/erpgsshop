from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [("core", "0020_employee_categories")]

    operations = [
        migrations.SeparateDatabaseAndState(
            database_operations=[
                migrations.RunSQL(
                    "ALTER TABLE core_product ADD COLUMN IF NOT EXISTS barcode varchar(255) NULL;",
                    "ALTER TABLE core_product DROP COLUMN IF EXISTS barcode;",
                ),
                migrations.RunSQL(
                    "CREATE UNIQUE INDEX IF NOT EXISTS core_product_barcode_key "
                    "ON core_product (barcode) WHERE barcode IS NOT NULL;",
                    "DROP INDEX IF EXISTS core_product_barcode_key;",
                ),
            ],
            state_operations=[
                migrations.AddField(
                    model_name="product",
                    name="barcode",
                    field=models.CharField(blank=True, max_length=255, null=True, unique=True),
                ),
            ],
        ),
    ]
