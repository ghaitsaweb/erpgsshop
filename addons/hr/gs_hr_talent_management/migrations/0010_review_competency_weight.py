from django.core.validators import MaxValueValidator, MinValueValidator
from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [("gs_hr_talent_management", "0009_competency_templates")]

    operations = [
        migrations.AddField(
            model_name="performancereviewcompetency",
            name="weight",
            field=models.DecimalField(decimal_places=2, default=0, max_digits=5, validators=[MinValueValidator(0), MaxValueValidator(100)]),
        ),
    ]
