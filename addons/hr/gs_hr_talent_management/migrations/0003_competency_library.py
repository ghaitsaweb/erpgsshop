import django.core.validators
import django.db.models.deletion
from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [("gs_hr_talent_management", "0002_talent_kpi")]

    operations = [
        migrations.CreateModel(
            name="CompetencyCategory",
            fields=[
                ("id", models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name="ID")),
                ("created_at", models.DateTimeField(auto_now_add=True)),
                ("updated_at", models.DateTimeField(auto_now=True)),
                ("code", models.CharField(max_length=64)),
                ("name", models.CharField(max_length=255)),
                ("active", models.BooleanField(default=True)),
                ("company", models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, related_name="talent_competency_categories", to="core.company")),
            ],
            options={"ordering": ["name", "code"]},
        ),
        migrations.CreateModel(
            name="Competency",
            fields=[
                ("id", models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name="ID")),
                ("created_at", models.DateTimeField(auto_now_add=True)),
                ("updated_at", models.DateTimeField(auto_now=True)),
                ("code", models.CharField(max_length=64)),
                ("name", models.CharField(max_length=255)),
                ("description", models.TextField(blank=True)),
                ("scoring_method", models.CharField(choices=[("min_max", "Min-Max"), ("likert", "Likert/Class Scaling")], default="min_max", max_length=16)),
                ("active", models.BooleanField(default=True)),
                ("category", models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, related_name="competencies", to="gs_hr_talent_management.competencycategory")),
                ("company", models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, related_name="talent_competencies", to="core.company")),
            ],
            options={"ordering": ["name", "code"]},
        ),
        migrations.CreateModel(
            name="CompetencyLevel",
            fields=[
                ("id", models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name="ID")),
                ("created_at", models.DateTimeField(auto_now_add=True)),
                ("updated_at", models.DateTimeField(auto_now=True)),
                ("sequence", models.PositiveIntegerField(default=1)),
                ("name", models.CharField(max_length=255)),
                ("minimum_score", models.DecimalField(blank=True, decimal_places=2, max_digits=4, null=True)),
                ("description", models.TextField()),
                ("active", models.BooleanField(default=True)),
                ("competency", models.ForeignKey(on_delete=django.db.models.deletion.CASCADE, related_name="levels", to="gs_hr_talent_management.competency")),
            ],
            options={"ordering": ["competency_id", "sequence", "pk"]},
        ),
        migrations.CreateModel(
            name="PerformanceReviewCompetency",
            fields=[
                ("id", models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name="ID")),
                ("created_at", models.DateTimeField(auto_now_add=True)),
                ("updated_at", models.DateTimeField(auto_now=True)),
                ("rating", models.DecimalField(blank=True, decimal_places=2, max_digits=4, null=True, validators=[django.core.validators.MinValueValidator(0), django.core.validators.MaxValueValidator(5)])),
                ("note", models.TextField(blank=True)),
                ("competency", models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, related_name="review_ratings", to="gs_hr_talent_management.competency")),
                ("level", models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.PROTECT, related_name="review_ratings", to="gs_hr_talent_management.competencylevel")),
                ("review", models.ForeignKey(on_delete=django.db.models.deletion.CASCADE, related_name="competency_ratings", to="gs_hr_talent_management.performancereview")),
            ],
            options={"ordering": ["competency__name", "pk"]},
        ),
        migrations.AddConstraint(
            model_name="competencycategory",
            constraint=models.UniqueConstraint(fields=("company", "code"), name="unique_talent_competency_category_code"),
        ),
        migrations.AddConstraint(
            model_name="competency",
            constraint=models.UniqueConstraint(fields=("company", "code"), name="unique_talent_competency_code"),
        ),
        migrations.AddConstraint(
            model_name="competencylevel",
            constraint=models.UniqueConstraint(fields=("competency", "sequence"), name="unique_talent_competency_level_sequence"),
        ),
        migrations.AddConstraint(
            model_name="performancereviewcompetency",
            constraint=models.UniqueConstraint(fields=("review", "competency"), name="unique_performance_review_competency"),
        ),
    ]
