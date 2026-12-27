from django.db import migrations, models
import django.db.models.deletion


class Migration(migrations.Migration):
    dependencies = [
        ("gs_hr_talent_management", "0031_questionnaire_template_comments"),
    ]

    operations = [
        migrations.CreateModel(
            name="TalentKPITemplate",
            fields=[
                ("id", models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name="ID")),
                ("created_at", models.DateTimeField(auto_now_add=True)),
                ("updated_at", models.DateTimeField(auto_now=True)),
                ("code", models.CharField(max_length=100)),
                ("name", models.CharField(max_length=255)),
                ("description", models.TextField(blank=True)),
                ("level", models.CharField(choices=[("company", "Company"), ("team", "Team"), ("individual", "Individual")], default="team", max_length=16)),
                ("scoring_method", models.CharField(choices=[("min_max", "Min-Max"), ("likert", "Likert/Class Scaling")], default="min_max", max_length=16)),
                ("active", models.BooleanField(default=True)),
                ("company", models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, related_name="talent_kpi_templates", to="core.company")),
            ],
            options={"ordering": ["name", "code"]},
        ),
        migrations.CreateModel(
            name="TalentKPITemplateLine",
            fields=[
                ("id", models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name="ID")),
                ("created_at", models.DateTimeField(auto_now_add=True)),
                ("updated_at", models.DateTimeField(auto_now=True)),
                ("sequence", models.PositiveIntegerField(default=10)),
                ("weight", models.DecimalField(decimal_places=2, default=0, max_digits=5)),
                ("kpi_target", models.DecimalField(decimal_places=2, default=0, max_digits=14)),
                ("description", models.TextField(blank=True)),
                ("line_description", models.TextField(blank=True)),
                ("mandatory_attachment", models.BooleanField(default=False)),
                ("hint", models.CharField(blank=True, max_length=255)),
                ("active", models.BooleanField(default=True)),
                ("kpi", models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, related_name="template_lines", to="gs_hr_talent_management.talentkpi")),
                ("target_level", models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.PROTECT, related_name="kpi_template_target_lines", to="gs_hr_talent_management.talentkpiscoringclass")),
                ("template", models.ForeignKey(on_delete=django.db.models.deletion.CASCADE, related_name="lines", to="gs_hr_talent_management.talentkpitemplate")),
            ],
            options={"ordering": ["template_id", "sequence", "pk"]},
        ),
        migrations.AddConstraint(
            model_name="talentkpitemplate",
            constraint=models.UniqueConstraint(fields=("company", "code"), name="unique_talent_kpi_template_code"),
        ),
        migrations.AddConstraint(
            model_name="talentkpitemplateline",
            constraint=models.UniqueConstraint(fields=("template", "kpi"), name="unique_talent_kpi_template_line"),
        ),
    ]
