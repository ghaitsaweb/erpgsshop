import django.db.models.deletion
from django.conf import settings
from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ('gsshop_finance', '0009_paymentallocation_writeoff'),
        ('gsshop_hr', '0063_attendancelatedeductionbracket_and_more'),
        migrations.swappable_dependency(settings.AUTH_USER_MODEL),
    ]

    operations = [
        migrations.AddField(
            model_name='expenseclaim',
            name='payroll_payslip_line',
            field=models.ForeignKey(blank=True, editable=False, null=True, on_delete=django.db.models.deletion.PROTECT, related_name='expense_reimbursement_sources', to='gsshop_hr.payslipline'),
        ),
        migrations.AddField(
            model_name='expenseclaim',
            name='payroll_period',
            field=models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.PROTECT, related_name='expense_reimbursements', to='gsshop_hr.payrollperiod'),
        ),
        migrations.AddField(
            model_name='expenseclaim',
            name='payroll_period_line',
            field=models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.PROTECT, related_name='expense_reimbursements', to='gsshop_hr.payrollperiodline'),
        ),
        migrations.AddField(
            model_name='expenseclaim',
            name='payroll_reserved_at',
            field=models.DateTimeField(blank=True, editable=False, null=True),
        ),
        migrations.AddField(
            model_name='expenseclaim',
            name='payroll_reserved_by',
            field=models.ForeignKey(blank=True, editable=False, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name='expense_payroll_reservations', to=settings.AUTH_USER_MODEL),
        ),
        migrations.AddField(
            model_name='expenseclaim',
            name='payroll_run',
            field=models.ForeignKey(blank=True, editable=False, null=True, on_delete=django.db.models.deletion.PROTECT, related_name='expense_reimbursement_sources', to='gsshop_hr.payrollrun'),
        ),
        migrations.AddField(
            model_name='expenseclaim',
            name='payroll_settled_at',
            field=models.DateTimeField(blank=True, editable=False, null=True),
        ),
        migrations.AddField(
            model_name='expenseclaim',
            name='payroll_state',
            field=models.CharField(choices=[('none', 'Not Scheduled'), ('reserved', 'Reserved for Payroll'), ('generated', 'Payslip Generated'), ('settled', 'Settled through Payroll'), ('cancelled', 'Payroll Reservation Cancelled')], default='none', editable=False, max_length=12),
        ),
        migrations.AddField(
            model_name='expenseclaim',
            name='reimbursement_method',
            field=models.CharField(choices=[('bank', 'Bank / Cash'), ('payroll', 'Payroll')], default='bank', max_length=12),
        ),
        migrations.AlterField(
            model_name='expenseclaim',
            name='status',
            field=models.CharField(choices=[('draft', 'Draft'), ('submitted', 'Submitted'), ('approved', 'Approved'), ('return_due', 'Advance Return Due'), ('paid', 'Paid'), ('closed', 'Closed'), ('reversed', 'Reversed'), ('rejected', 'Rejected'), ('waiting_payroll', 'Waiting for Payroll')], default='draft', max_length=16),
        ),
    ]
