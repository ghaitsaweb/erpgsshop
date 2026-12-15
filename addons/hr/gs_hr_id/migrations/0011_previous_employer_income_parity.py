from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [
        ("gs_hr_id", "0010_ptkp_change_status"),
    ]

    operations = [
        migrations.AlterModelOptions(
            name="previousemployertaxinput",
            options={"ordering": ["-tax_year", "-id"]},
        ),
        migrations.AlterField(
            model_name="previousemployertaxinput",
            name="previous_employer_npwp",
            field=models.CharField(
                blank=True,
                max_length=64,
                verbose_name="Previous Employer NPWP/NIK",
            ),
        ),
    ]
