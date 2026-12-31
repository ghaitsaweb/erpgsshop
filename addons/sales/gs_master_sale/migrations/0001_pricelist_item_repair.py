from django.db import migrations


def create_missing_pricelist_item_table(apps, schema_editor):
    """Repair databases where 0001 was recorded before its item table existed."""
    pricelist_item = apps.get_model("gs_master_sale", "SalesPricelistItem")
    table_names = schema_editor.connection.introspection.table_names()
    if pricelist_item._meta.db_table not in table_names:
        schema_editor.create_model(pricelist_item)


class Migration(migrations.Migration):
    dependencies = [
        ("gs_master_sale", "0001_initial"),
    ]

    operations = [
        migrations.RunPython(
            create_missing_pricelist_item_table,
            migrations.RunPython.noop,
        ),
    ]
