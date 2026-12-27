import django.db.models.deletion
from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [("gs_hr_talent_management", "0014_calibration_range_classes")]

    operations = [
        migrations.CreateModel(
            name="CalibrationBoxClass",
            fields=[
                ("id", models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name="ID")),
                ("created_at", models.DateTimeField(auto_now_add=True)),
                ("updated_at", models.DateTimeField(auto_now=True)),
                ("x_index", models.PositiveSmallIntegerField(default=0)),
                ("y_index", models.PositiveSmallIntegerField(default=0)),
                ("name", models.CharField(max_length=120)),
                ("description", models.CharField(blank=True, max_length=255)),
                ("color", models.CharField(default="#43938F", max_length=9)),
                ("sequence", models.PositiveIntegerField(default=10)),
                ("framework", models.ForeignKey(on_delete=django.db.models.deletion.CASCADE, related_name="box_classes", to="gs_hr_talent_management.calibrationframework")),
            ],
            options={"ordering": ["framework_id", "y_index", "x_index", "sequence", "pk"]},
        ),
        migrations.AddField(
            model_name="calibrationresult",
            name="box_color",
            field=models.CharField(blank=True, editable=False, max_length=9),
        ),
        migrations.AddConstraint(
            model_name="calibrationboxclass",
            constraint=models.UniqueConstraint(fields=("framework", "x_index", "y_index"), name="unique_calibration_box_cell"),
        ),
    ]
