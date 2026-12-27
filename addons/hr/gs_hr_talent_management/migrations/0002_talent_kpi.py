import django.db.models.deletion
from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [("gs_hr_talent_management", "0001_initial")]

    operations = [
        migrations.CreateModel(
            name="TalentKPI",
            fields=[
                ("id", models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name="ID")),
                ("created_at", models.DateTimeField(auto_now_add=True)),
                ("updated_at", models.DateTimeField(auto_now=True)),
                ("code", models.CharField(max_length=100)),
                ("name", models.CharField(max_length=255)),
                ("description", models.TextField(blank=True)),
                ("level", models.CharField(choices=[("company", "Company"), ("team", "Team"), ("individual", "Individual")], default="team", max_length=16)),
                ("unit", models.CharField(default="%", max_length=50)),
                ("lower_bound", models.DecimalField(blank=True, decimal_places=2, max_digits=14, null=True)),
                ("upper_bound", models.DecimalField(blank=True, decimal_places=2, max_digits=14, null=True)),
                ("performance_direction", models.CharField(choices=[("higher", "The Higher the Better"), ("lower", "The Lower the Better")], default="higher", max_length=8)),
                ("active", models.BooleanField(default=True)),
                ("company", models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, related_name="talent_kpis", to="core.company")),
            ],
            options={"ordering": ["name", "code"]},
        ),
        migrations.AddField(
            model_name="performancegoal",
            name="kpi",
            field=models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.PROTECT, related_name="performance_goals", to="gs_hr_talent_management.talentkpi"),
        ),
        migrations.AddConstraint(
            model_name="talentkpi",
            constraint=models.UniqueConstraint(fields=("company", "code"), name="unique_talent_kpi_code"),
        ),
    ]
