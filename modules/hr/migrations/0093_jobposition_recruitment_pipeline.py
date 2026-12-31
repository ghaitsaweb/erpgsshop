from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [
        ("gsshop_hr", "0092_recruitment_configurable_pipeline"),
    ]

    operations = [
        migrations.AddField(
            model_name="jobposition",
            name="recruitment_pipeline",
            field=models.ForeignKey(
                blank=True,
                null=True,
                on_delete=models.deletion.SET_NULL,
                related_name="job_positions",
                to="gsshop_hr.recruitmentpipeline",
            ),
        ),
    ]
