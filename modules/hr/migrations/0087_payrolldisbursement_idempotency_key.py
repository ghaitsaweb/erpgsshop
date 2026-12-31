import uuid

from django.db import migrations, models


def populate_idempotency_keys(apps, schema_editor):
    PayrollDisbursement = apps.get_model("gsshop_hr", "PayrollDisbursement")
    for disbursement in PayrollDisbursement.objects.filter(idempotency_key__isnull=True).iterator(chunk_size=500):
        disbursement.idempotency_key = uuid.uuid4().hex
        disbursement.save(update_fields=["idempotency_key"])


class Migration(migrations.Migration):
    dependencies = [
        ("gsshop_hr", "0086_payrolldisbursement_branch"),
    ]

    operations = [
        migrations.AddField(
            model_name="payrolldisbursement",
            name="idempotency_key",
            field=models.CharField(
                blank=True,
                # Build the index only in the final AlterField below.  Creating
                # it here and then changing the field to unique=True makes
                # PostgreSQL try to create the same *_like index twice.
                db_index=False,
                editable=False,
                max_length=160,
                null=True,
            ),
        ),
        migrations.RunPython(populate_idempotency_keys, migrations.RunPython.noop),
        migrations.AlterField(
            model_name="payrolldisbursement",
            name="idempotency_key",
            field=models.CharField(
                db_index=False,
                default=uuid.uuid4,
                editable=False,
                max_length=160,
                unique=True,
            ),
        ),
    ]
