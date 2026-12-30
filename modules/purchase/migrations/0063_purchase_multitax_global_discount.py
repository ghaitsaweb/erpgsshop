from django.db import migrations, models
import django.core.validators
import django.db.models.deletion


class Migration(migrations.Migration):
    dependencies = [
        ("gsshop_purchase", "0062_purchase_document_attachments_and_downpayment_method"),
    ]

    operations = [
        migrations.CreateModel(
            name="PurchaseTax",
            fields=[
                ("id", models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name="ID")),
                ("created_at", models.DateTimeField(auto_now_add=True)),
                ("updated_at", models.DateTimeField(auto_now=True)),
                ("code", models.CharField(max_length=32)),
                ("name", models.CharField(max_length=120)),
                ("rate", models.DecimalField(decimal_places=4, max_digits=7, validators=[django.core.validators.MinValueValidator(0), django.core.validators.MaxValueValidator(100)])),
                ("price_include", models.BooleanField(default=False)),
                ("active", models.BooleanField(default=True)),
                ("company", models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, related_name="purchase_taxes", to="core.company")),
            ],
            options={
                "ordering": ["name", "pk"],
                "constraints": [models.UniqueConstraint(fields=("company", "code"), name="unique_purchase_tax_code_per_company")],
            },
        ),
        migrations.AddField(
            model_name="purchasequotation",
            name="global_discount_percent",
            field=models.DecimalField(decimal_places=2, default=0, max_digits=5, validators=[django.core.validators.MinValueValidator(0), django.core.validators.MaxValueValidator(100)], verbose_name="Global Discount (%)"),
        ),
        migrations.AddField(
            model_name="blanketorder",
            name="global_discount_percent",
            field=models.DecimalField(decimal_places=2, default=0, max_digits=5, validators=[django.core.validators.MinValueValidator(0), django.core.validators.MaxValueValidator(100)], verbose_name="Global Discount (%)"),
        ),
        migrations.AddField(
            model_name="purchaseordercontrol",
            name="global_discount_percent",
            field=models.DecimalField(decimal_places=2, default=0, max_digits=5, validators=[django.core.validators.MinValueValidator(0), django.core.validators.MaxValueValidator(100)], verbose_name="Global Discount (%)"),
        ),
        migrations.AddField(
            model_name="purchasequotationline",
            name="taxes",
            field=models.ManyToManyField(blank=True, related_name="quotation_lines", to="gsshop_purchase.purchasetax"),
        ),
        migrations.AddField(
            model_name="purchaseorderlinepricingprovenance",
            name="taxes",
            field=models.ManyToManyField(blank=True, related_name="purchase_order_lines", to="gsshop_purchase.purchasetax"),
        ),
        migrations.AddField(
            model_name="blanketorderline",
            name="taxes",
            field=models.ManyToManyField(blank=True, related_name="blanket_order_lines", to="gsshop_purchase.purchasetax"),
        ),
    ]
