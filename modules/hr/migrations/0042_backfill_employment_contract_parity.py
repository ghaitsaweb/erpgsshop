from django.db import migrations


CONTRACT_BATCH_SIZE = 500


def backfill_contract_companies(apps, schema_editor):
    EmploymentContract = apps.get_model("gsshop_hr", "EmploymentContract")
    alias = schema_editor.connection.alias
    last_pk = 0
    while True:
        rows = list(
            EmploymentContract.objects.using(alias)
            .filter(pk__gt=last_pk)
            .order_by("pk")
            .values("pk", "employee__company_id")[:CONTRACT_BATCH_SIZE]
        )
        if not rows:
            break
        if any(row["employee__company_id"] is None for row in rows):
            raise RuntimeError("Every employment contract must belong to an employee company.")
        EmploymentContract.objects.using(alias).bulk_update(
            [
                EmploymentContract(
                    pk=row["pk"],
                    company_id=row["employee__company_id"],
                )
                for row in rows
            ],
            ["company"],
            batch_size=CONTRACT_BATCH_SIZE,
        )
        last_pk = rows[-1]["pk"]


def backfill_reconciled_contract_types(apps, schema_editor):
    if schema_editor.connection.vendor != "postgresql":
        return
    EmploymentContract = apps.get_model("gsshop_hr", "EmploymentContract")
    ContractType = apps.get_model("gsshop_hr", "ContractType")
    quote = schema_editor.quote_name
    contract_table = quote(EmploymentContract._meta.db_table)
    contract_type_table = quote(ContractType._meta.db_table)
    schema_editor.execute(
        f"UPDATE {contract_table} AS contract "
        f"SET {quote('contract_type')} = contract_type.{quote('code')} "
        f"FROM {contract_type_table} AS contract_type "
        f"WHERE contract.{quote('contract_type_record_id')} = contract_type.{quote('id')} "
        f"AND contract.{quote('contract_type')} = ''"
    )
    with schema_editor.connection.cursor() as cursor:
        cursor.execute(
            f"SELECT count(*) FROM {contract_table} "
            f"WHERE {quote('contract_type')} = '' "
            f"AND {quote('contract_type_record_id')} IS NOT NULL"
        )
        unresolved = cursor.fetchone()[0]
    if unresolved:
        raise RuntimeError(
            f"Cannot reconcile Contract Type for {unresolved} employment contract(s)."
        )


class Migration(migrations.Migration):
    dependencies = [
        ("gsshop_hr", "0041_employmentcontractsequence_and_more"),
    ]

    operations = [
        migrations.RunPython(backfill_contract_companies, migrations.RunPython.noop),
        migrations.RunPython(
            backfill_reconciled_contract_types,
            migrations.RunPython.noop,
        ),
    ]
