from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ('core', '0019_company_logo'),
        ('gsshop_hr', '0062_remove_leaveallocation_unique_leave_allocation_per_year_and_more'),
    ]

    operations = [
        migrations.AddField(
            model_name='employee',
            name='categories',
            field=models.ManyToManyField(blank=True, related_name='employees', to='gsshop_hr.employeecategory'),
        ),
    ]
