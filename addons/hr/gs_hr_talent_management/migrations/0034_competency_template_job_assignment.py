from django.db import migrations, models
import django.db.models.deletion


class Migration(migrations.Migration):
    dependencies = [
        ("gs_hr_talent_management", "0033_kpi_template_job_assignment"),
        ("gsshop_hr", "0001_initial"),
    ]

    operations = [
        migrations.CreateModel(
            name="TalentCompetencyJobTemplateAssignment",
            fields=[
                ("id", models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name="ID")),
                ("created_at", models.DateTimeField(auto_now_add=True)),
                ("updated_at", models.DateTimeField(auto_now=True)),
                ("active", models.BooleanField(default=True)),
                ("company", models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, related_name="talent_competency_job_assignments", to="core.company")),
                ("job_position", models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, related_name="talent_competency_template_assignments", to="gsshop_hr.jobposition")),
                ("template", models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, related_name="job_position_assignments", to="gs_hr_talent_management.competencytemplate")),
            ],
            options={"ordering": ["job_position__name", "pk"]},
        ),
        migrations.AddConstraint(
            model_name="talentcompetencyjobtemplateassignment",
            constraint=models.UniqueConstraint(fields=("company", "job_position"), name="unique_talent_competency_job_assignment"),
        ),
    ]
