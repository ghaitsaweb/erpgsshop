# Generated manually for the HMX Construction lifecycle parity surface.

from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ("gsshop_construction", "0007_constructionboqitem_procurement_committed_amount_and_more"),
    ]

    operations = [
        migrations.AlterField(
            model_name="constructionboq",
            name="status",
            field=models.CharField(
                choices=[
                    ("draft", "Draft"),
                    ("in_progress", "In Progress"),
                    ("complete", "Complete"),
                    ("superseded", "Superseded"),
                    ("review", "Under Review"),
                    ("approved", "Approved"),
                    ("revised", "Revised"),
                    ("cancelled", "Cancelled"),
                ],
                default="draft",
                max_length=16,
            ),
        ),
        migrations.AlterField(
            model_name="constructioncostsheet",
            name="status",
            field=models.CharField(
                choices=[
                    ("draft", "Draft"),
                    ("in_progress", "In Progress"),
                    ("completed", "Completed"),
                    ("submitted", "Submitted"),
                    ("approved", "Approved"),
                    ("rejected", "Rejected"),
                    ("cancelled", "Cancelled"),
                ],
                default="draft",
                max_length=16,
            ),
        ),
        migrations.AlterField(
            model_name="constructionjoborder",
            name="status",
            field=models.CharField(
                choices=[
                    ("draft", "Draft"),
                    ("planned", "Planned"),
                    ("in_progress", "In Progress"),
                    ("complete", "Complete"),
                    ("done", "Done"),
                    ("on_hold", "On Hold"),
                    ("cancelled", "Cancelled"),
                ],
                default="draft",
                max_length=16,
            ),
        ),
        migrations.AlterField(
            model_name="constructionsubcontractjoborder",
            name="status",
            field=models.CharField(
                choices=[
                    ("draft", "Draft"),
                    ("planned", "Planned"),
                    ("in_progress", "In Progress"),
                    ("complete", "Complete"),
                    ("done", "Done"),
                    ("on_hold", "On Hold"),
                    ("cancelled", "Cancelled"),
                ],
                default="draft",
                max_length=16,
            ),
        ),
        migrations.AlterField(
            model_name="constructionquantitysurvey",
            name="status",
            field=models.CharField(
                choices=[
                    ("draft", "Draft"),
                    ("submitted", "Submitted"),
                    ("approved", "Approved"),
                    ("rejected", "Rejected"),
                    ("cancelled", "Cancelled"),
                    ("validated", "Validated"),
                    ("confirmed", "Confirmed"),
                ],
                default="draft",
                max_length=16,
            ),
        ),
        migrations.AlterField(
            model_name="constructionresourceactualization",
            name="status",
            field=models.CharField(
                choices=[
                    ("draft", "Draft"),
                    ("submitted", "Submitted"),
                    ("approved", "Approved"),
                    ("rejected", "Rejected"),
                    ("cancelled", "Cancelled"),
                    ("validated", "Validated"),
                    ("confirmed", "Confirmed"),
                ],
                default="draft",
                max_length=16,
            ),
        ),
        migrations.AlterField(
            model_name="constructionprogressiveclaim",
            name="status",
            field=models.CharField(
                choices=[
                    ("draft", "Draft"),
                    ("submitted", "Submitted"),
                    ("approved", "Approved"),
                    ("confirmed", "Confirmed"),
                    ("certified", "Certified"),
                    ("invoiced", "Invoiced"),
                    ("paid", "Paid"),
                    ("rejected", "Rejected"),
                    ("cancelled", "Cancelled"),
                ],
                default="draft",
                max_length=16,
            ),
        ),
    ]
