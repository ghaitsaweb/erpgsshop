import django.db.models.deletion
from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [("gs_hr_talent_management", "0007_performance_rating_scales")]

    operations = [
        migrations.AddField(
            model_name="talentkpi",
            name="scoring_method",
            field=models.CharField(choices=[("min_max", "Min-Max"), ("likert", "Likert/Class Scaling")], default="min_max", max_length=16),
        ),
        migrations.CreateModel(
            name="TalentKPIScoringClass",
            fields=[
                ("id", models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name="ID")),
                ("created_at", models.DateTimeField(auto_now_add=True)),
                ("updated_at", models.DateTimeField(auto_now=True)),
                ("sequence", models.PositiveIntegerField(default=1)),
                ("name", models.CharField(max_length=255)),
                ("description", models.TextField()),
                ("active", models.BooleanField(default=True)),
                ("kpi", models.ForeignKey(on_delete=django.db.models.deletion.CASCADE, related_name="scoring_classes", to="gs_hr_talent_management.talentkpi")),
            ],
            options={"ordering": ["kpi_id", "sequence", "pk"]},
        ),
        migrations.AddConstraint(
            model_name="talentkpiscoringclass",
            constraint=models.UniqueConstraint(fields=("kpi", "sequence"), name="unique_talent_kpi_scoring_class_sequence"),
        ),
    ]
