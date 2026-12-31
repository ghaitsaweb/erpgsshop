from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [
        ("gs_master_sale", "0006_promotion_rules_vouchers"),
    ]

    operations = [
        migrations.RemoveConstraint(
            model_name="salesblanketorder",
            name="gs_sale_blanket_reference",
        ),
        migrations.RemoveField(
            model_name="salesblanketorder",
            name="code",
        ),
        migrations.RenameField(
            model_name="salesblanketorder",
            old_name="reference",
            new_name="code",
        ),
        migrations.AlterField(
            model_name="salesblanketorder",
            name="code",
            field=models.CharField(max_length=80),
        ),
        migrations.AlterField(
            model_name="salesblanketorder",
            name="name",
            field=models.CharField(max_length=160),
        ),
        migrations.AddConstraint(
            model_name="salesblanketorder",
            constraint=models.UniqueConstraint(fields=("company", "code"), name="gs_sale_blanket_code"),
        ),
        migrations.RemoveConstraint(
            model_name="salesserviceorder",
            name="gs_sale_service_reference",
        ),
        migrations.RemoveField(
            model_name="salesserviceorder",
            name="code",
        ),
        migrations.RemoveField(
            model_name="salesserviceorder",
            name="name",
        ),
        migrations.RenameField(
            model_name="salesserviceorder",
            old_name="reference",
            new_name="code",
        ),
        migrations.RenameField(
            model_name="salesserviceorder",
            old_name="subject",
            new_name="name",
        ),
        migrations.AlterField(
            model_name="salesserviceorder",
            name="code",
            field=models.CharField(max_length=80),
        ),
        migrations.AlterField(
            model_name="salesserviceorder",
            name="name",
            field=models.CharField(max_length=160),
        ),
        migrations.AddConstraint(
            model_name="salesserviceorder",
            constraint=models.UniqueConstraint(fields=("company", "code"), name="gs_sale_service_code"),
        ),
    ]
