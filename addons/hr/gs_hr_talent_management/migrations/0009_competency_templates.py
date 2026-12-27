import django.db.models.deletion
from django.core.validators import MaxValueValidator, MinValueValidator
from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [("gs_hr_talent_management", "0008_kpi_scoring_classes")]

    operations = [
        migrations.CreateModel(
            name="CompetencyTemplate",
            fields=[
                ("id", models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name="ID")),
                ("created_at", models.DateTimeField(auto_now_add=True)),
                ("updated_at", models.DateTimeField(auto_now=True)),
                ("code", models.CharField(max_length=64)),
                ("name", models.CharField(max_length=255)),
                ("description", models.TextField(blank=True)),
                ("scoring_method", models.CharField(choices=[("min_max", "Min-Max"), ("likert", "Likert/Class Scaling")], default="min_max", max_length=16)),
                ("state", models.CharField(choices=[("draft", "Draft"), ("active", "Active")], default="draft", max_length=16)),
                ("active", models.BooleanField(default=True)),
                ("company", models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, related_name="competency_templates", to="core.company")),
            ],
            options={"ordering": ["name", "code"]},
        ),
        migrations.CreateModel(
            name="CompetencyTemplateLine",
            fields=[
                ("id", models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name="ID")),
                ("created_at", models.DateTimeField(auto_now_add=True)),
                ("updated_at", models.DateTimeField(auto_now=True)),
                ("sequence", models.PositiveIntegerField(default=10)),
                ("weight", models.DecimalField(decimal_places=2, default=0, max_digits=5, validators=[MinValueValidator(0), MaxValueValidator(100)])),
                ("description", models.TextField(blank=True)),
                ("active", models.BooleanField(default=True)),
                ("competency", models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, related_name="template_lines", to="gs_hr_talent_management.competency")),
                ("target_level", models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.PROTECT, related_name="template_lines", to="gs_hr_talent_management.competencylevel")),
                ("template", models.ForeignKey(on_delete=django.db.models.deletion.CASCADE, related_name="lines", to="gs_hr_talent_management.competencytemplate")),
            ],
            options={"ordering": ["template_id", "sequence", "pk"]},
        ),
        migrations.AddField(
            model_name="performancecycle",
            name="competency_template",
            field=models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.PROTECT, related_name="performance_cycles", to="gs_hr_talent_management.competencytemplate"),
        ),
        migrations.AddConstraint(
            model_name="competencytemplate",
            constraint=models.UniqueConstraint(fields=("company", "code"), name="unique_competency_template_code"),
        ),
        migrations.AddConstraint(
            model_name="competencytemplateline",
            constraint=models.UniqueConstraint(fields=("template", "competency"), name="unique_competency_template_line"),
        ),
    ]
