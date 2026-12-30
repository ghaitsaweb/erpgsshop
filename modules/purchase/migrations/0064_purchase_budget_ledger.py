from django.db import migrations, models
import django.db.models.deletion
import django.utils.timezone


class Migration(migrations.Migration):
    dependencies = [
        ("gsshop_purchase", "0063_purchase_multitax_global_discount"),
    ]

    operations = [
        migrations.AddField(
            model_name="productbudget",
            name="committed_amount",
            field=models.DecimalField(decimal_places=2, default=0, max_digits=18),
        ),
        migrations.AlterField(
            model_name="productbudgetmovement",
            name="requested_by",
            field=models.ForeignKey(
                blank=True,
                null=True,
                on_delete=django.db.models.deletion.PROTECT,
                related_name="purchase_budget_movements",
                to="auth.user",
            ),
        ),
        migrations.AddField(
            model_name="purchaseorderlinepricingprovenance",
            name="purchase_request_line",
            field=models.ForeignKey(
                blank=True,
                null=True,
                on_delete=django.db.models.deletion.SET_NULL,
                related_name="purchase_order_budget_provenance",
                to="gsshop_purchase.purchaserequestline",
            ),
        ),
        migrations.CreateModel(
            name="PurchaseBudgetReservation",
            fields=[
                ("id", models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name="ID")),
                ("created_at", models.DateTimeField(auto_now_add=True)),
                ("updated_at", models.DateTimeField(auto_now=True)),
                ("amount", models.DecimalField(decimal_places=2, default=0, max_digits=18)),
                ("status", models.CharField(choices=[("reserved", "Reserved"), ("converted", "Converted to PO"), ("released", "Released")], default="reserved", max_length=16)),
                ("reserved_at", models.DateTimeField(default=django.utils.timezone.now, editable=False)),
                ("released_at", models.DateTimeField(blank=True, editable=False, null=True)),
                ("release_reason", models.CharField(blank=True, editable=False, max_length=80)),
                ("budget", models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, related_name="purchase_request_reservations", to="gsshop_purchase.productbudget")),
                ("purchase_request", models.ForeignKey(on_delete=django.db.models.deletion.CASCADE, related_name="budget_reservations", to="gsshop_purchase.purchaserequest")),
            ],
            options={
                "ordering": ["purchase_request_id", "budget_id", "pk"],
                "indexes": [
                    models.Index(fields=["purchase_request", "status"], name="purchase_budget_res_pr_status"),
                    models.Index(fields=["budget", "status"], name="pb_res_budget_status"),
                ],
                "constraints": [
                    models.UniqueConstraint(fields=("purchase_request", "budget"), name="unique_purchase_budget_reservation"),
                ],
            },
        ),
        migrations.CreateModel(
            name="PurchaseBudgetCommitment",
            fields=[
                ("id", models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name="ID")),
                ("created_at", models.DateTimeField(auto_now_add=True)),
                ("updated_at", models.DateTimeField(auto_now=True)),
                ("original_amount", models.DecimalField(decimal_places=2, default=0, editable=False, max_digits=18)),
                ("amount", models.DecimalField(decimal_places=2, default=0, max_digits=18)),
                ("status", models.CharField(choices=[("open", "Open"), ("released", "Released"), ("closed", "Closed")], default="open", max_length=16)),
                ("committed_at", models.DateTimeField(default=django.utils.timezone.now, editable=False)),
                ("released_at", models.DateTimeField(blank=True, editable=False, null=True)),
                ("release_reason", models.CharField(blank=True, editable=False, max_length=80)),
                ("budget", models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, related_name="purchase_order_commitments", to="gsshop_purchase.productbudget")),
                ("purchase_order", models.ForeignKey(on_delete=django.db.models.deletion.CASCADE, related_name="budget_commitments", to="core.purchaseorder")),
                ("source_request", models.ForeignKey(blank=True, editable=False, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name="budget_commitments", to="gsshop_purchase.purchaserequest")),
            ],
            options={
                "ordering": ["purchase_order_id", "budget_id", "pk"],
                "indexes": [
                    models.Index(fields=["purchase_order", "status"], name="purchase_budget_com_po_status"),
                    models.Index(fields=["budget", "status"], name="pb_com_budget_status"),
                ],
                "constraints": [
                    models.UniqueConstraint(fields=("purchase_order", "budget"), name="unique_purchase_budget_commitment"),
                ],
            },
        ),
    ]
