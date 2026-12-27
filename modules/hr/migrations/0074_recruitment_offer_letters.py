import django.db.models.deletion
import uuid
from django.conf import settings
from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ("gsshop_hr", "0073_candidate_merge"),
    ]

    operations = [
        migrations.CreateModel(
            name="RecruitmentOfferLetterTemplate",
            fields=[
                ("id", models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name="ID")),
                ("created_at", models.DateTimeField(auto_now_add=True)),
                ("updated_at", models.DateTimeField(auto_now=True)),
                ("code", models.CharField(max_length=40)),
                ("name", models.CharField(max_length=160)),
                ("description", models.TextField(blank=True)),
                ("document_content", models.TextField(blank=True)),
                ("email_subject", models.CharField(blank=True, max_length=255)),
                ("email_body", models.TextField(blank=True)),
                ("active", models.BooleanField(default=True)),
                (
                    "company",
                    models.ForeignKey(
                        on_delete=django.db.models.deletion.PROTECT,
                        related_name="recruitment_offer_letter_templates",
                        to="core.company",
                    ),
                ),
            ],
            options={"ordering": ["name", "pk"]},
        ),
        migrations.CreateModel(
            name="RecruitmentOfferLetter",
            fields=[
                ("id", models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name="ID")),
                ("created_at", models.DateTimeField(auto_now_add=True)),
                ("updated_at", models.DateTimeField(auto_now=True)),
                ("number", models.UUIDField(default=uuid.uuid4, editable=False, unique=True)),
                ("status", models.CharField(choices=[("draft", "Draft"), ("waiting_approval", "Waiting for Approval"), ("approved", "Approved"), ("rejected", "Rejected"), ("finalized", "Finalized"), ("sent", "Sent"), ("cancelled", "Cancelled")], default="draft", max_length=20)),
                ("offered_salary", models.DecimalField(blank=True, decimal_places=2, max_digits=18, null=True)),
                ("currency", models.CharField(blank=True, default="IDR", max_length=3)),
                ("pay_frequency", models.CharField(blank=True, max_length=12)),
                ("proposed_joining_date", models.DateField(blank=True, null=True)),
                ("contract_type", models.CharField(blank=True, choices=[("permanent", "Permanent"), ("fixed_term", "Fixed Term"), ("contractor", "Contractor"), ("intern", "Intern")], max_length=20)),
                ("benefits", models.TextField(blank=True)),
                ("other_compensation", models.TextField(blank=True)),
                ("offer_expiration_date", models.DateField(blank=True, null=True)),
                ("document_content", models.TextField(blank=True)),
                ("email_subject", models.CharField(blank=True, max_length=255)),
                ("email_body", models.TextField(blank=True)),
                ("approval_snapshot", models.JSONField(blank=True, default=dict, editable=False)),
                ("rejection_reason", models.TextField(blank=True, editable=False)),
                ("finalized_html_snapshot", models.TextField(blank=True, editable=False)),
                ("finalized_email_subject", models.CharField(blank=True, editable=False, max_length=255)),
                ("finalized_email_body", models.TextField(blank=True, editable=False)),
                ("finalized_at", models.DateTimeField(blank=True, editable=False, null=True)),
                ("sent_at", models.DateTimeField(blank=True, editable=False, null=True)),
                (
                    "application",
                    models.ForeignKey(
                        on_delete=django.db.models.deletion.PROTECT,
                        related_name="offer_letters",
                        to="gsshop_hr.recruitmentapplication",
                    ),
                ),
                (
                    "company",
                    models.ForeignKey(
                        on_delete=django.db.models.deletion.PROTECT,
                        related_name="recruitment_offer_letters",
                        to="core.company",
                    ),
                ),
                (
                    "template",
                    models.ForeignKey(
                        on_delete=django.db.models.deletion.PROTECT,
                        related_name="offer_letters",
                        to="gsshop_hr.recruitmentofferlettertemplate",
                    ),
                ),
            ],
            options={"ordering": ["-created_at", "-pk"]},
        ),
        migrations.CreateModel(
            name="RecruitmentOfferLetterAudit",
            fields=[
                ("id", models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name="ID")),
                ("created_at", models.DateTimeField(auto_now_add=True)),
                ("updated_at", models.DateTimeField(auto_now=True)),
                ("event", models.CharField(max_length=40)),
                ("status_before", models.CharField(blank=True, max_length=20)),
                ("status_after", models.CharField(max_length=20)),
                ("reason", models.TextField(blank=True)),
                ("snapshot", models.JSONField(blank=True, default=dict)),
                (
                    "actor",
                    models.ForeignKey(
                        blank=True,
                        null=True,
                        on_delete=django.db.models.deletion.SET_NULL,
                        related_name="recruitment_offer_letter_audits",
                        to=settings.AUTH_USER_MODEL,
                    ),
                ),
                (
                    "company",
                    models.ForeignKey(
                        on_delete=django.db.models.deletion.PROTECT,
                        related_name="recruitment_offer_letter_audits",
                        to="core.company",
                    ),
                ),
                (
                    "letter",
                    models.ForeignKey(
                        on_delete=django.db.models.deletion.PROTECT,
                        related_name="audits",
                        to="gsshop_hr.recruitmentofferletter",
                    ),
                ),
            ],
            options={"ordering": ["-created_at", "-pk"]},
        ),
        migrations.AddConstraint(
            model_name="recruitmentofferlettertemplate",
            constraint=models.UniqueConstraint(fields=("company", "code"), name="unique_recruit_offer_letter_template_code"),
        ),
        migrations.AddConstraint(
            model_name="recruitmentofferletter",
            constraint=models.UniqueConstraint(
                condition=models.Q(status__in=["draft", "waiting_approval", "approved", "finalized", "sent"]),
                fields=("application",),
                name="unique_active_recruit_offer_letter_application",
            ),
        ),
        migrations.AddIndex(
            model_name="recruitmentofferlettertemplate",
            index=models.Index(fields=["company", "active", "name"], name="hr_offer_letter_tpl_idx"),
        ),
        migrations.AddIndex(
            model_name="recruitmentofferletter",
            index=models.Index(fields=["company", "status", "created_at"], name="hr_offer_letter_status_idx"),
        ),
        migrations.AddIndex(
            model_name="recruitmentofferletteraudit",
            index=models.Index(fields=["company", "letter", "created_at"], name="hr_offer_letter_audit_idx"),
        ),
    ]
