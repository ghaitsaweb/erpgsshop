import django.db.models.deletion
from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [("gs_hr_talent_management", "0006_goal_check_ins")]

    operations = [
        migrations.CreateModel(
            name="PerformanceRatingScale",
            fields=[
                ("id", models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name="ID")),
                ("created_at", models.DateTimeField(auto_now_add=True)),
                ("updated_at", models.DateTimeField(auto_now=True)),
                ("code", models.CharField(max_length=64)),
                ("name", models.CharField(max_length=255)),
                ("description", models.TextField(blank=True)),
                ("maximum_score", models.DecimalField(decimal_places=2, default=5, max_digits=6)),
                ("active", models.BooleanField(default=True)),
                ("company", models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, related_name="performance_rating_scales", to="core.company")),
            ],
            options={"ordering": ["name", "code"]},
        ),
        migrations.CreateModel(
            name="PerformanceRatingBand",
            fields=[
                ("id", models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name="ID")),
                ("created_at", models.DateTimeField(auto_now_add=True)),
                ("updated_at", models.DateTimeField(auto_now=True)),
                ("sequence", models.PositiveIntegerField(default=10)),
                ("name", models.CharField(max_length=120)),
                ("min_score", models.DecimalField(decimal_places=2, default=0, max_digits=6)),
                ("max_score", models.DecimalField(decimal_places=2, default=0, max_digits=6)),
                ("color", models.CharField(default="#43938F", max_length=9)),
                ("scale", models.ForeignKey(on_delete=django.db.models.deletion.CASCADE, related_name="bands", to="gs_hr_talent_management.performanceratingscale")),
            ],
            options={"ordering": ["scale_id", "sequence", "min_score", "pk"]},
        ),
        migrations.AddConstraint(
            model_name="performanceratingscale",
            constraint=models.UniqueConstraint(fields=("company", "code"), name="unique_performance_rating_scale_code"),
        ),
        migrations.AddConstraint(
            model_name="performanceratingband",
            constraint=models.UniqueConstraint(fields=("scale", "sequence"), name="unique_performance_rating_band_sequence"),
        ),
    ]
