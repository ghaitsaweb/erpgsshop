from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ("gsshop_hr", "0075_recruitment_interviewer_availability"),
    ]

    operations = [
        migrations.AddField(
            model_name="recruitmentintervieweravailability",
            name="availability_date",
            field=models.DateField(blank=True, null=True),
        ),
        migrations.AddField(
            model_name="recruitmentintervieweravailability",
            name="availability_type",
            field=models.CharField(
                choices=[("weekly", "Weekly"), ("date_specific", "Date Specific")],
                default="weekly",
                max_length=16,
            ),
        ),
    ]
