from django.db import migrations


class Migration(migrations.Migration):

    dependencies = [
        ("gsshop_hr", "0060_leave_allocation_requests"),
    ]

    operations = [
        migrations.RemoveField(model_name="overtimerule", name="maximum_hours"),
        migrations.RemoveField(model_name="overtimerule", name="minimum_minutes"),
        migrations.RemoveField(model_name="overtimerule", name="weekday_multiplier"),
        migrations.RemoveField(model_name="overtimerule", name="weekend_multiplier"),
    ]
