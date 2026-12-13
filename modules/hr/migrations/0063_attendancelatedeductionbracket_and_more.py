import django.core.validators
import django.db.models.deletion
import django.utils.timezone
from django.conf import settings
from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ('core', '0020_employee_categories'),
        ('gsshop_hr', '0062_remove_leaveallocation_unique_leave_allocation_per_year_and_more'),
        migrations.swappable_dependency(settings.AUTH_USER_MODEL),
    ]

    operations = [
        migrations.CreateModel(
            name='AttendanceLateDeductionBracket',
            fields=[
                ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
                ('created_at', models.DateTimeField(auto_now_add=True)),
                ('updated_at', models.DateTimeField(auto_now=True)),
                ('min_minutes', models.PositiveIntegerField()),
                ('max_minutes', models.PositiveIntegerField(blank=True, null=True)),
                ('amount', models.DecimalField(decimal_places=2, default=0, max_digits=18)),
            ],
            options={
                'ordering': ['min_minutes', 'pk'],
            },
        ),
        migrations.CreateModel(
            name='AttendanceLateDeductionInterval',
            fields=[
                ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
                ('created_at', models.DateTimeField(auto_now_add=True)),
                ('updated_at', models.DateTimeField(auto_now=True)),
                ('minutes', models.PositiveIntegerField(validators=[django.core.validators.MinValueValidator(1)])),
                ('amount', models.DecimalField(decimal_places=2, default=0, max_digits=18)),
                ('multiply', models.BooleanField(default=False)),
                ('maximum_minutes', models.PositiveIntegerField(blank=True, null=True)),
            ],
            options={
                'ordering': ['minutes', 'pk'],
            },
        ),
        migrations.CreateModel(
            name='AttendanceLateDeductionPolicy',
            fields=[
                ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
                ('created_at', models.DateTimeField(auto_now_add=True)),
                ('updated_at', models.DateTimeField(auto_now=True)),
                ('name', models.CharField(max_length=128)),
                ('effective_from', models.DateField(default=django.utils.timezone.localdate)),
                ('effective_to', models.DateField(blank=True, null=True)),
                ('policy_type', models.CharField(choices=[('bracket', 'Bracket'), ('interval', 'Interval')], default='bracket', max_length=16)),
                ('apply_to', models.CharField(choices=[('all', 'All Employees'), ('department', 'Department'), ('job', 'Job Position'), ('employee', 'Employee')], default='all', max_length=16)),
                ('active', models.BooleanField(default=True)),
            ],
            options={
                'ordering': ['-effective_from', 'pk'],
            },
        ),
        migrations.CreateModel(
            name='BonusPayslip',
            fields=[
                ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
                ('created_at', models.DateTimeField(auto_now_add=True)),
                ('updated_at', models.DateTimeField(auto_now=True)),
                ('reference', models.CharField(max_length=64)),
                ('name', models.CharField(max_length=256)),
                ('currency', models.CharField(default='IDR', max_length=3)),
                ('cycle_start', models.DateField()),
                ('cycle_end', models.DateField()),
                ('payment_date', models.DateField()),
                ('mode', models.CharField(choices=[('basic', 'Basic'), ('advance', 'Advance')], default='basic', max_length=20)),
                ('minimum_service_months', models.PositiveIntegerField(default=0)),
                ('eligibility_cutoff', models.DateField(default=django.utils.timezone.localdate)),
                ('wage_basis', models.CharField(choices=[('average', 'Average Basic Salary'), ('current', 'Current Basic Salary')], default='average', max_length=20)),
                ('reference_months', models.PositiveSmallIntegerField(default=6, validators=[django.core.validators.MinValueValidator(1), django.core.validators.MaxValueValidator(24)])),
                ('multiplier', models.DecimalField(decimal_places=4, default=1, max_digits=9)),
                ('state', models.CharField(choices=[('draft', 'Draft'), ('computed', 'Computed')], default='draft', max_length=20)),
                ('revision', models.PositiveIntegerField(default=0)),
                ('computed_on', models.DateTimeField(blank=True, editable=False, null=True)),
                ('computed_total', models.DecimalField(decimal_places=2, default=0, editable=False, max_digits=18)),
            ],
            options={
                'ordering': ['-cycle_start', '-pk'],
            },
        ),
        migrations.CreateModel(
            name='BonusPayslipLine',
            fields=[
                ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
                ('created_at', models.DateTimeField(auto_now_add=True)),
                ('updated_at', models.DateTimeField(auto_now=True)),
                ('employee_name_snapshot', models.CharField(max_length=256)),
                ('employee_id_snapshot', models.CharField(max_length=64)),
                ('joining_date_snapshot', models.DateField(blank=True, null=True)),
                ('eligibility_result', models.CharField(choices=[('eligible', 'Eligible'), ('ineligible', 'Ineligible'), ('zero_amount', 'Zero Amount')], default='eligible', max_length=20)),
                ('eligibility_reason', models.TextField(blank=True)),
                ('wage_basis', models.CharField(choices=[('average', 'Average Basic Salary'), ('current', 'Current Basic Salary')], max_length=20)),
                ('basis_amount', models.DecimalField(decimal_places=2, default=0, max_digits=18)),
                ('basis_months_counted', models.PositiveSmallIntegerField(default=0)),
                ('basis_sample_months', models.CharField(blank=True, max_length=128)),
                ('multiplier', models.DecimalField(decimal_places=4, default=1, max_digits=9)),
                ('bonus_amount', models.DecimalField(decimal_places=2, default=0, max_digits=18)),
                ('currency', models.CharField(default='IDR', max_length=3)),
                ('recipient_email', models.EmailField(blank=True, max_length=254)),
                ('send_status', models.CharField(choices=[('not_sent', 'Not Sent'), ('queued', 'Queued'), ('sending', 'Sending'), ('sent', 'Sent'), ('skipped', 'Skipped'), ('failed', 'Failed')], default='not_sent', max_length=12)),
                ('sent_at', models.DateTimeField(blank=True, editable=False, null=True)),
                ('send_error', models.TextField(blank=True, editable=False)),
                ('active', models.BooleanField(default=True)),
                ('revision', models.PositiveIntegerField(default=0)),
            ],
            options={
                'ordering': ['bonus_payslip_id', 'employee__name', 'pk'],
            },
        ),
        migrations.CreateModel(
            name='ExpenseAdvancePayrollConfiguration',
            fields=[
                ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
                ('created_at', models.DateTimeField(auto_now_add=True)),
                ('updated_at', models.DateTimeField(auto_now=True)),
                ('enable_payroll_disbursement', models.BooleanField(default=False)),
                ('enable_payroll_reimbursement', models.BooleanField(default=False)),
            ],
            options={
                'ordering': ['company__name'],
            },
        ),
        migrations.CreateModel(
            name='PayrollPeriodLine',
            fields=[
                ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
                ('created_at', models.DateTimeField(auto_now_add=True)),
                ('updated_at', models.DateTimeField(auto_now=True)),
                ('year', models.PositiveSmallIntegerField()),
                ('month', models.PositiveSmallIntegerField(validators=[django.core.validators.MinValueValidator(1), django.core.validators.MaxValueValidator(12)])),
                ('date_start', models.DateField()),
                ('date_end', models.DateField()),
                ('status', models.CharField(choices=[('draft', 'Draft'), ('open', 'Open'), ('closed', 'Closed')], default='draft', max_length=10)),
            ],
            options={
                'ordering': ['date_start', 'pk'],
            },
        ),
        migrations.CreateModel(
            name='PayrollRunFlexibleLine',
            fields=[
                ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
                ('created_at', models.DateTimeField(auto_now_add=True)),
                ('updated_at', models.DateTimeField(auto_now=True)),
                ('sequence', models.PositiveIntegerField(default=10)),
                ('component_code', models.CharField(editable=False, max_length=64)),
                ('component_name', models.CharField(editable=False, max_length=120)),
                ('component_category', models.CharField(editable=False, max_length=20)),
                ('component_payslip_category', models.CharField(blank=True, editable=False, max_length=20)),
                ('amount', models.DecimalField(decimal_places=2, default=0, editable=False, help_text='Frozen representative amount; employee-specific C&B values are resolved at calculation time.', max_digits=18)),
            ],
            options={
                'ordering': ['payroll_run_id', 'sequence', 'pk'],
            },
        ),
        migrations.CreateModel(
            name='PayrollRunPreviewComponent',
            fields=[
                ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
                ('created_at', models.DateTimeField(auto_now_add=True)),
                ('updated_at', models.DateTimeField(auto_now=True)),
                ('sequence', models.PositiveIntegerField(default=10)),
                ('component_code', models.CharField(max_length=64)),
                ('name', models.CharField(max_length=120)),
                ('line_group', models.CharField(choices=[('earning', 'Earning'), ('deduction', 'Deduction'), ('contribution', 'Employer Contribution'), ('tax', 'Tax'), ('take_home_pay', 'Take Home Pay')], max_length=20)),
                ('component_category', models.CharField(blank=True, max_length=20)),
                ('payslip_category', models.CharField(blank=True, max_length=20)),
                ('contribution_category', models.CharField(blank=True, max_length=20)),
                ('show_on_printout', models.BooleanField(default=True)),
                ('is_employer_borne', models.BooleanField(default=False)),
                ('source_model', models.CharField(blank=True, max_length=80)),
                ('source_id', models.PositiveBigIntegerField(blank=True, null=True)),
                ('quantity', models.DecimalField(decimal_places=4, default=1, max_digits=18)),
                ('rate', models.DecimalField(decimal_places=6, default=1, max_digits=18)),
                ('amount', models.DecimalField(decimal_places=2, default=0, max_digits=18)),
                ('calculation_trace', models.JSONField(blank=True, default=dict)),
            ],
            options={
                'ordering': ['preview_line_id', 'sequence', 'pk'],
            },
        ),
        migrations.CreateModel(
            name='PayrollRunPreviewVariable',
            fields=[
                ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
                ('created_at', models.DateTimeField(auto_now_add=True)),
                ('updated_at', models.DateTimeField(auto_now=True)),
                ('sequence', models.PositiveIntegerField(default=10)),
                ('code', models.CharField(max_length=64)),
                ('name', models.CharField(max_length=120)),
                ('variable_kind', models.CharField(blank=True, max_length=20)),
                ('source_type', models.CharField(blank=True, max_length=20)),
                ('unit', models.CharField(blank=True, max_length=20)),
                ('value', models.DecimalField(decimal_places=6, default=0, max_digits=18)),
                ('hours', models.DecimalField(decimal_places=4, default=0, max_digits=18)),
                ('amount', models.DecimalField(decimal_places=2, default=0, max_digits=18)),
                ('visible_in_payslip', models.BooleanField(default=True)),
                ('calculation_trace', models.JSONField(blank=True, default=dict)),
            ],
            options={
                'ordering': ['preview_line_id', 'sequence', 'pk'],
            },
        ),
        migrations.CreateModel(
            name='PayrollWorkDataCutoff',
            fields=[
                ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
                ('created_at', models.DateTimeField(auto_now_add=True)),
                ('updated_at', models.DateTimeField(auto_now=True)),
                ('component_type', models.CharField(choices=[('attendance', 'Attendance'), ('overtime', 'Overtime')], max_length=20)),
                ('date_from', models.DateField()),
                ('date_to', models.DateField()),
                ('cutoff_period_based_on', models.CharField(choices=[('date_start', 'Start Date'), ('date_end', 'End Date')], default='date_end', max_length=20)),
            ],
            options={
                'ordering': ['period_id', 'component_type'],
            },
        ),
        migrations.CreateModel(
            name='PayslipLine',
            fields=[
                ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
                ('created_at', models.DateTimeField(auto_now_add=True)),
                ('updated_at', models.DateTimeField(auto_now=True)),
                ('sequence', models.PositiveIntegerField(default=10)),
                ('component_code', models.CharField(max_length=64)),
                ('name', models.CharField(max_length=120)),
                ('line_group', models.CharField(choices=[('earning', 'Earning'), ('deduction', 'Deduction'), ('contribution', 'Employer Contribution'), ('tax', 'Tax'), ('take_home_pay', 'Take Home Pay')], max_length=20)),
                ('component_category', models.CharField(blank=True, max_length=20)),
                ('payslip_category', models.CharField(blank=True, max_length=20)),
                ('contribution_category', models.CharField(blank=True, max_length=20)),
                ('show_on_printout', models.BooleanField(default=True)),
                ('is_employer_borne', models.BooleanField(default=False)),
                ('source_model', models.CharField(blank=True, max_length=80)),
                ('source_id', models.PositiveBigIntegerField(blank=True, null=True)),
                ('quantity', models.DecimalField(decimal_places=4, default=1, max_digits=18)),
                ('rate', models.DecimalField(decimal_places=6, default=1, max_digits=18)),
                ('amount', models.DecimalField(decimal_places=2, default=0, max_digits=18)),
                ('currency', models.CharField(default='IDR', max_length=3)),
                ('warning_message', models.TextField(blank=True)),
                ('calculation_trace', models.JSONField(blank=True, default=dict)),
            ],
            options={
                'ordering': ['payslip_id', 'sequence', 'pk'],
            },
        ),
        migrations.CreateModel(
            name='PayslipLocationSummary',
            fields=[
                ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
                ('created_at', models.DateTimeField(auto_now_add=True)),
                ('updated_at', models.DateTimeField(auto_now=True)),
                ('sequence', models.PositiveIntegerField(default=10)),
                ('location_code', models.CharField(max_length=64)),
                ('location_name', models.CharField(max_length=255)),
                ('number_of_days', models.DecimalField(decimal_places=2, default=0, max_digits=12)),
                ('amount', models.DecimalField(decimal_places=2, default=0, max_digits=18)),
                ('calculation_mode', models.CharField(choices=[('distinct_date', 'Distinct Working Date'), ('attendance_record', 'Attendance Record')], default='distinct_date', max_length=24)),
                ('exception_count', models.PositiveIntegerField(default=0)),
                ('exception_type', models.CharField(blank=True, choices=[('', 'None'), ('no_location', 'No Location'), ('invalid_location', 'Invalid Location')], max_length=24)),
            ],
            options={
                'ordering': ['payslip_id', 'sequence', 'pk'],
            },
        ),
        migrations.CreateModel(
            name='PayslipVariableLine',
            fields=[
                ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
                ('created_at', models.DateTimeField(auto_now_add=True)),
                ('updated_at', models.DateTimeField(auto_now=True)),
                ('sequence', models.PositiveIntegerField(default=10)),
                ('code', models.CharField(max_length=64)),
                ('name', models.CharField(max_length=120)),
                ('variable_kind', models.CharField(blank=True, max_length=20)),
                ('source_type', models.CharField(blank=True, max_length=20)),
                ('unit', models.CharField(blank=True, max_length=20)),
                ('value', models.DecimalField(decimal_places=6, default=0, max_digits=18)),
                ('hours', models.DecimalField(decimal_places=4, default=0, max_digits=18)),
                ('amount', models.DecimalField(decimal_places=2, default=0, max_digits=18)),
                ('visible_in_payslip', models.BooleanField(default=True)),
                ('status', models.CharField(default='snapshotted', max_length=20)),
                ('calculation_trace', models.JSONField(blank=True, default=dict)),
            ],
            options={
                'ordering': ['payslip_id', 'sequence', 'pk'],
            },
        ),
        migrations.CreateModel(
            name='SalaryCategory',
            fields=[
                ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
                ('created_at', models.DateTimeField(auto_now_add=True)),
                ('updated_at', models.DateTimeField(auto_now=True)),
                ('code', models.CharField(max_length=32, unique=True)),
                ('name', models.CharField(max_length=120)),
                ('sequence', models.PositiveIntegerField(default=10)),
                ('active', models.BooleanField(default=True)),
                ('is_system_managed', models.BooleanField(default=False, editable=False)),
                ('description', models.TextField(blank=True)),
            ],
            options={
                'ordering': ['sequence', 'code'],
            },
        ),
        migrations.CreateModel(
            name='SalaryPackageLine',
            fields=[
                ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
                ('created_at', models.DateTimeField(auto_now_add=True)),
                ('updated_at', models.DateTimeField(auto_now=True)),
                ('sequence', models.PositiveIntegerField(default=10)),
            ],
            options={
                'ordering': ['salary_package_id', 'sequence', 'pk'],
            },
        ),
        migrations.CreateModel(
            name='SalaryPayslipType',
            fields=[
                ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
                ('created_at', models.DateTimeField(auto_now_add=True)),
                ('updated_at', models.DateTimeField(auto_now=True)),
                ('code', models.CharField(max_length=32, unique=True)),
                ('name', models.CharField(max_length=120)),
                ('sequence', models.PositiveIntegerField(default=10)),
                ('active', models.BooleanField(default=True)),
                ('is_flexible', models.BooleanField(default=False)),
            ],
            options={
                'ordering': ['sequence', 'name'],
            },
        ),
        migrations.AlterModelOptions(
            name='payrollvariable',
            options={'ordering': ['sequence', 'code', '-effective_date']},
        ),
        migrations.AlterModelOptions(
            name='salarycomponent',
            options={'ordering': ['sequence', 'code']},
        ),
        migrations.RemoveConstraint(
            model_name='payrollvariable',
            name='unique_payroll_variable_effective_date',
        ),
        migrations.AddField(
            model_name='cashadvance',
            name='disbursement_method',
            field=models.CharField(choices=[('bank', 'Bank / Cash'), ('payroll', 'Payroll')], default='bank', max_length=12),
        ),
        migrations.AddField(
            model_name='cashadvance',
            name='payroll_period',
            field=models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.PROTECT, related_name='cash_advance_disbursements', to='gsshop_hr.payrollperiod'),
        ),
        migrations.AddField(
            model_name='cashadvance',
            name='payroll_reserved_at',
            field=models.DateTimeField(blank=True, editable=False, null=True),
        ),
        migrations.AddField(
            model_name='cashadvance',
            name='payroll_reserved_by',
            field=models.ForeignKey(blank=True, editable=False, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name='cash_advance_payroll_reservations', to=settings.AUTH_USER_MODEL),
        ),
        migrations.AddField(
            model_name='cashadvance',
            name='payroll_run',
            field=models.ForeignKey(blank=True, editable=False, null=True, on_delete=django.db.models.deletion.PROTECT, related_name='cash_advance_sources', to='gsshop_hr.payrollrun'),
        ),
        migrations.AddField(
            model_name='cashadvance',
            name='payroll_settled_at',
            field=models.DateTimeField(blank=True, editable=False, null=True),
        ),
        migrations.AddField(
            model_name='cashadvance',
            name='payroll_state',
            field=models.CharField(choices=[('none', 'Not Scheduled'), ('reserved', 'Reserved for Payroll'), ('generated', 'Payslip Generated'), ('settled', 'Settled through Payroll'), ('cancelled', 'Payroll Reservation Cancelled')], default='none', editable=False, max_length=12),
        ),
        migrations.AddField(
            model_name='employeeloanrequest',
            name='disbursement_method',
            field=models.CharField(choices=[('bank', 'Bank / Cash'), ('payroll', 'Payroll')], default='bank', max_length=12),
        ),
        migrations.AddField(
            model_name='employeeloanrequest',
            name='loan_policy',
            field=models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.PROTECT, related_name='requests', to='gsshop_hr.loanpolicy'),
        ),
        migrations.AddField(
            model_name='employeeloanrequest',
            name='payroll_disbursement_period',
            field=models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.PROTECT, related_name='loan_disbursements', to='gsshop_hr.payrollperiod'),
        ),
        migrations.AddField(
            model_name='employeeloanrequest',
            name='payroll_disbursement_reserved_at',
            field=models.DateTimeField(blank=True, editable=False, null=True),
        ),
        migrations.AddField(
            model_name='employeeloanrequest',
            name='payroll_disbursement_reserved_by',
            field=models.ForeignKey(blank=True, editable=False, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name='loan_payroll_disbursement_reservations', to=settings.AUTH_USER_MODEL),
        ),
        migrations.AddField(
            model_name='employeeloanrequest',
            name='payroll_disbursement_run',
            field=models.ForeignKey(blank=True, editable=False, null=True, on_delete=django.db.models.deletion.PROTECT, related_name='loan_disbursement_sources', to='gsshop_hr.payrollrun'),
        ),
        migrations.AddField(
            model_name='employeeloanrequest',
            name='payroll_disbursement_settled_at',
            field=models.DateTimeField(blank=True, editable=False, null=True),
        ),
        migrations.AddField(
            model_name='employeeloanrequest',
            name='payroll_disbursement_state',
            field=models.CharField(choices=[('none', 'Not Scheduled'), ('reserved', 'Reserved for Payroll'), ('generated', 'Payslip Generated'), ('settled', 'Settled through Payroll'), ('cancelled', 'Payroll Reservation Cancelled')], default='none', editable=False, max_length=12),
        ),
        migrations.AddField(
            model_name='loaninstallment',
            name='collect_via_payroll',
            field=models.BooleanField(default=False),
        ),
        migrations.AddField(
            model_name='loaninstallment',
            name='payroll_reserved_at',
            field=models.DateTimeField(blank=True, editable=False, null=True),
        ),
        migrations.AddField(
            model_name='loaninstallment',
            name='payroll_run',
            field=models.ForeignKey(blank=True, editable=False, null=True, on_delete=django.db.models.deletion.PROTECT, related_name='loan_installment_sources', to='gsshop_hr.payrollrun'),
        ),
        migrations.AddField(
            model_name='loaninstallment',
            name='payroll_settled_at',
            field=models.DateTimeField(blank=True, editable=False, null=True),
        ),
        migrations.AddField(
            model_name='loaninstallment',
            name='payroll_state',
            field=models.CharField(choices=[('none', 'Not Scheduled'), ('reserved', 'Reserved for Payroll'), ('generated', 'Payslip Generated'), ('settled', 'Settled through Payroll'), ('cancelled', 'Payroll Reservation Cancelled')], default='none', editable=False, max_length=12),
        ),
        migrations.AddField(
            model_name='loanpolicy',
            name='allow_payroll_disbursement',
            field=models.BooleanField(default=False),
        ),
        migrations.AddField(
            model_name='loanpolicy',
            name='allow_payroll_repayment',
            field=models.BooleanField(default=False),
        ),
        migrations.AddField(
            model_name='loanpolicy',
            name='payroll_disbursement_component',
            field=models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.PROTECT, related_name='loan_disbursement_policies', to='gsshop_hr.salarycomponent'),
        ),
        migrations.AddField(
            model_name='loanpolicy',
            name='payroll_repayment_component',
            field=models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.PROTECT, related_name='loan_repayment_policies', to='gsshop_hr.salarycomponent'),
        ),
        migrations.AddField(
            model_name='payrollperiod',
            name='code',
            field=models.CharField(blank=True, max_length=20),
        ),
        migrations.AddField(
            model_name='payrollperiod',
            name='period_based_on',
            field=models.CharField(choices=[('date_start', 'Start Date'), ('date_end', 'End Date')], default='date_start', max_length=20),
        ),
        migrations.AddField(
            model_name='payrollreporttemplate',
            name='salary_components',
            field=models.ManyToManyField(blank=True, help_text='Leave empty only when the report should include every salary component.', related_name='payroll_report_templates', to='gsshop_hr.salarycomponent'),
        ),
        migrations.AddField(
            model_name='payrollrun',
            name='approval_rejection_reason',
            field=models.TextField(blank=True, editable=False),
        ),
        migrations.AddField(
            model_name='payrollrun',
            name='approval_status',
            field=models.CharField(choices=[('not_required', 'Approval Not Required'), ('pending', 'Pending'), ('approved', 'Approved'), ('rejected', 'Rejected')], default='not_required', max_length=20),
        ),
        migrations.AddField(
            model_name='payrollrun',
            name='approved_at',
            field=models.DateTimeField(blank=True, editable=False, null=True),
        ),
        migrations.AddField(
            model_name='payrollrun',
            name='contribution_amount',
            field=models.DecimalField(decimal_places=2, default=0, max_digits=18),
        ),
        migrations.AddField(
            model_name='payrollrun',
            name='currency',
            field=models.CharField(default='IDR', max_length=3),
        ),
        migrations.AddField(
            model_name='payrollrun',
            name='final_run',
            field=models.BooleanField(default=False),
        ),
        migrations.AddField(
            model_name='payrollrun',
            name='is_final_computation',
            field=models.BooleanField(default=False),
        ),
        migrations.AddField(
            model_name='payrollrun',
            name='payment_date',
            field=models.DateField(blank=True, null=True),
        ),
        migrations.AddField(
            model_name='payrollrun',
            name='pending_transaction_bypass',
            field=models.BooleanField(default=False),
        ),
        migrations.AddField(
            model_name='payrollrun',
            name='pending_transaction_bypass_reason',
            field=models.TextField(blank=True),
        ),
        migrations.AddField(
            model_name='payrollrun',
            name='pending_transaction_bypass_snapshot',
            field=models.JSONField(blank=True, default=dict, editable=False),
        ),
        migrations.AddField(
            model_name='payrollrun',
            name='pending_transaction_bypassed_at',
            field=models.DateTimeField(blank=True, editable=False, null=True),
        ),
        migrations.AddField(
            model_name='payrollrun',
            name='pending_transaction_bypassed_by',
            field=models.ForeignKey(blank=True, editable=False, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name='bypassed_payroll_runs', to=settings.AUTH_USER_MODEL),
        ),
        migrations.AddField(
            model_name='payrollrun',
            name='salary_package',
            field=models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.PROTECT, related_name='flexible_payroll_runs', to='gsshop_hr.salarypackage'),
        ),
        migrations.AddField(
            model_name='payrollrun',
            name='selected_departments',
            field=models.ManyToManyField(blank=True, related_name='selected_payroll_runs', to='gsshop_hr.department'),
        ),
        migrations.AddField(
            model_name='payrollrun',
            name='selected_employee_categories',
            field=models.ManyToManyField(blank=True, related_name='selected_payroll_runs', to='gsshop_hr.employeecategory'),
        ),
        migrations.AddField(
            model_name='payrollrun',
            name='selected_employees',
            field=models.ManyToManyField(blank=True, related_name='selected_payroll_runs', to='core.employee'),
        ),
        migrations.AddField(
            model_name='payrollrun',
            name='selected_job_positions',
            field=models.ManyToManyField(blank=True, related_name='selected_payroll_runs', to='gsshop_hr.jobposition'),
        ),
        migrations.AddField(
            model_name='payrollrun',
            name='selection_mode',
            field=models.CharField(choices=[('employee', 'By Employee'), ('department', 'By Department'), ('job_position', 'By Job Position'), ('employee_tag', 'By Employee Tag'), ('all', 'All Eligible Employees')], default='all', max_length=20),
        ),
        migrations.AddField(
            model_name='payrollvariable',
            name='attendance_count_logic',
            field=models.CharField(blank=True, choices=[('no_record', 'Count days with no attendance record'), ('has_record', 'Count days with attendance record'), ('meets_minimum', 'Count days meeting minimum hours'), ('below_minimum', 'Count days below minimum hours')], max_length=30),
        ),
        migrations.AddField(
            model_name='payrollvariable',
            name='attendance_metric',
            field=models.CharField(choices=[('status_rows', 'Attendance rows matching status/category'), ('paid_scheduled_days', 'Paid scheduled workdays'), ('sum_numeric_field', 'Sum numeric attendance field'), ('late_deduction_amount', 'Late deduction amount by policy brackets')], default='status_rows', max_length=30),
        ),
        migrations.AddField(
            model_name='payrollvariable',
            name='attendance_numeric_field',
            field=models.CharField(blank=True, choices=[('break_late_minutes', 'Break Late Minutes'), ('check_in_late_minutes', 'Check-in Late Minutes')], max_length=64),
        ),
        migrations.AddField(
            model_name='payrollvariable',
            name='attendance_status',
            field=models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name='payroll_variables', to='gsshop_hr.attendancestatusdefinition'),
        ),
        migrations.AddField(
            model_name='payrollvariable',
            name='attendance_status_category',
            field=models.CharField(blank=True, choices=[('work', 'Work'), ('leave', 'Leave'), ('absence', 'Absence'), ('day_off', 'Day Off'), ('travel', 'Travel')], max_length=20),
        ),
        migrations.AddField(
            model_name='payrollvariable',
            name='auto_generate_from_leave_type_code',
            field=models.BooleanField(default=False),
        ),
        migrations.AddField(
            model_name='payrollvariable',
            name='calendar_metric',
            field=models.CharField(blank=True, choices=[('calendar_days', 'Total calendar days in period'), ('working_days', 'Total working days by schedule'), ('saturdays', 'Total Saturdays'), ('sundays', 'Total Sundays'), ('scheduled_hours', 'Total scheduled working hours'), ('public_holidays', 'Total public holidays')], max_length=30),
        ),
        migrations.AddField(
            model_name='payrollvariable',
            name='compare_against',
            field=models.CharField(choices=[('working_schedule', 'Working schedule'), ('calendar_days', 'Calendar days'), ('contract_days', 'Contract working days')], default='working_schedule', max_length=30),
        ),
        migrations.AddField(
            model_name='payrollvariable',
            name='default_behavior_key',
            field=models.CharField(blank=True, editable=False, max_length=80),
        ),
        migrations.AddField(
            model_name='payrollvariable',
            name='description',
            field=models.TextField(blank=True),
        ),
        migrations.AddField(
            model_name='payrollvariable',
            name='exclude_public_holidays',
            field=models.BooleanField(default=False),
        ),
        migrations.AddField(
            model_name='payrollvariable',
            name='exclude_weekends',
            field=models.BooleanField(default=False),
        ),
        migrations.AddField(
            model_name='payrollvariable',
            name='expected_result',
            field=models.CharField(blank=True, choices=[('single_value', 'Single Value'), ('single_row', 'Single Row'), ('aggregated', 'Aggregated Value')], max_length=20),
        ),
        migrations.AddField(
            model_name='payrollvariable',
            name='fallback_value',
            field=models.CharField(blank=True, max_length=64),
        ),
        migrations.AddField(
            model_name='payrollvariable',
            name='formula',
            field=models.TextField(blank=True),
        ),
        migrations.AddField(
            model_name='payrollvariable',
            name='is_system_default',
            field=models.BooleanField(default=False, editable=False),
        ),
        migrations.AddField(
            model_name='payrollvariable',
            name='leave_metric',
            field=models.CharField(choices=[('validated_leave_days', 'Validated leave days'), ('remaining_balance', 'Remaining leave balance')], default='validated_leave_days', max_length=30),
        ),
        migrations.AddField(
            model_name='payrollvariable',
            name='leave_type',
            field=models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name='payroll_variables', to='gsshop_hr.leavetype'),
        ),
        migrations.AddField(
            model_name='payrollvariable',
            name='output_column',
            field=models.CharField(blank=True, max_length=64),
        ),
        migrations.AddField(
            model_name='payrollvariable',
            name='overtime_metric',
            field=models.CharField(choices=[('approved_hours', 'Approved overtime hours')], default='approved_hours', max_length=30),
        ),
        migrations.AddField(
            model_name='payrollvariable',
            name='period_cutoff',
            field=models.CharField(choices=[('none', 'No cutoff'), ('contract_end', 'Cap at contract end date')], default='none', max_length=30),
        ),
        migrations.AddField(
            model_name='payrollvariable',
            name='period_reference',
            field=models.CharField(choices=[('payslip_range', 'Payslip date range'), ('full_month', 'Full calendar month')], default='payslip_range', max_length=30),
        ),
        migrations.AddField(
            model_name='payrollvariable',
            name='query_label',
            field=models.CharField(blank=True, max_length=120),
        ),
        migrations.AddField(
            model_name='payrollvariable',
            name='sequence',
            field=models.PositiveIntegerField(default=10),
        ),
        migrations.AddField(
            model_name='payrollvariable',
            name='source_config',
            field=models.JSONField(blank=True, default=dict),
        ),
        migrations.AddField(
            model_name='payrollvariable',
            name='source_type',
            field=models.CharField(choices=[('calendar', 'Calendar'), ('attendance', 'Attendance'), ('leave', 'Leave'), ('overtime', 'Overtime'), ('formula', 'Custom Formula'), ('sql', 'Read-only SQL')], default='calendar', max_length=20),
        ),
        migrations.AddField(
            model_name='payrollvariable',
            name='sql_query',
            field=models.TextField(blank=True),
        ),
        migrations.AddField(
            model_name='payrollvariable',
            name='unit',
            field=models.CharField(choices=[('days', 'Days'), ('hours', 'Hours'), ('count', 'Count'), ('minutes', 'Minutes')], default='days', max_length=20),
        ),
        migrations.AddField(
            model_name='payrollvariable',
            name='variable_kind',
            field=models.CharField(choices=[('worked_day', 'Worked Day'), ('custom', 'Custom')], default='worked_day', max_length=20),
        ),
        migrations.AddField(
            model_name='payrollvariable',
            name='visible_in_payslip',
            field=models.BooleanField(default=True),
        ),
        migrations.AddField(
            model_name='payslip',
            name='approved_at',
            field=models.DateTimeField(blank=True, editable=False, null=True),
        ),
        migrations.AddField(
            model_name='payslip',
            name='calculation_trace',
            field=models.JSONField(blank=True, default=dict, editable=False),
        ),
        migrations.AddField(
            model_name='payslip',
            name='company',
            field=models.ForeignKey(blank=True, editable=False, null=True, on_delete=django.db.models.deletion.PROTECT, related_name='employee_payslips', to='core.company'),
        ),
        migrations.AddField(
            model_name='payslip',
            name='compensation',
            field=models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.PROTECT, related_name='payslips', to='gsshop_hr.compensationbenefit'),
        ),
        migrations.AddField(
            model_name='payslip',
            name='currency',
            field=models.CharField(default='IDR', max_length=3),
        ),
        migrations.AddField(
            model_name='payslip',
            name='currency_snapshot',
            field=models.JSONField(blank=True, default=dict, editable=False),
        ),
        migrations.AddField(
            model_name='payslip',
            name='department',
            field=models.ForeignKey(blank=True, editable=False, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name='employee_payslips', to='gsshop_hr.department'),
        ),
        migrations.AddField(
            model_name='payslip',
            name='disbursed_at',
            field=models.DateTimeField(blank=True, editable=False, null=True),
        ),
        migrations.AddField(
            model_name='payslip',
            name='email_delivery_error',
            field=models.TextField(blank=True, editable=False),
        ),
        migrations.AddField(
            model_name='payslip',
            name='email_delivery_status',
            field=models.CharField(choices=[('not_sent', 'Not Sent'), ('sending', 'Sending'), ('sent', 'Sent'), ('failed', 'Failed')], default='not_sent', editable=False, max_length=12),
        ),
        migrations.AddField(
            model_name='payslip',
            name='email_pdf_password',
            field=models.CharField(blank=True, editable=False, max_length=80),
        ),
        migrations.AddField(
            model_name='payslip',
            name='email_sent',
            field=models.BooleanField(default=False, editable=False),
        ),
        migrations.AddField(
            model_name='payslip',
            name='email_sent_at',
            field=models.DateTimeField(blank=True, editable=False, null=True),
        ),
        migrations.AddField(
            model_name='payslip',
            name='email_sent_to',
            field=models.EmailField(blank=True, editable=False, max_length=254),
        ),
        migrations.AddField(
            model_name='payslip',
            name='employer_contributions',
            field=models.DecimalField(decimal_places=2, default=0, max_digits=18),
        ),
        migrations.AddField(
            model_name='payslip',
            name='final_run',
            field=models.BooleanField(default=False),
        ),
        migrations.AddField(
            model_name='payslip',
            name='finalized_at',
            field=models.DateTimeField(blank=True, editable=False, null=True),
        ),
        migrations.AddField(
            model_name='payslip',
            name='flexible_gross_amount',
            field=models.DecimalField(decimal_places=2, default=0, max_digits=18),
        ),
        migrations.AddField(
            model_name='payslip',
            name='generated_at',
            field=models.DateTimeField(blank=True, editable=False, null=True),
        ),
        migrations.AddField(
            model_name='payslip',
            name='is_final_computation',
            field=models.BooleanField(default=False),
        ),
        migrations.AddField(
            model_name='payslip',
            name='is_flexible',
            field=models.BooleanField(default=False),
        ),
        migrations.AddField(
            model_name='payslip',
            name='job_position',
            field=models.ForeignKey(blank=True, editable=False, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name='employee_payslips', to='gsshop_hr.jobposition'),
        ),
        migrations.AddField(
            model_name='payslip',
            name='locked',
            field=models.BooleanField(default=False, editable=False),
        ),
        migrations.AddField(
            model_name='payslip',
            name='payment_date',
            field=models.DateField(blank=True, null=True),
        ),
        migrations.AddField(
            model_name='payslip',
            name='payslip_references',
            field=models.ManyToManyField(blank=True, related_name='referenced_by_payslips', to='gsshop_hr.payslip'),
        ),
        migrations.AddField(
            model_name='payslip',
            name='period',
            field=models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name='payslips', to='gsshop_hr.payrollperiod'),
        ),
        migrations.AddField(
            model_name='payslip',
            name='salary_package',
            field=models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name='payslips', to='gsshop_hr.salarypackage'),
        ),
        migrations.AddField(
            model_name='salarycomponent',
            name='advanced_script',
            field=models.TextField(blank=True),
        ),
        migrations.AddField(
            model_name='salarycomponent',
            name='apply_on',
            field=models.CharField(choices=[('all', 'All Employees'), ('tags', 'Employee Tags'), ('departments', 'Departments'), ('jobs', 'Job Positions'), ('contracts', 'Contracts'), ('condition', 'Custom Condition')], default='all', max_length=20),
        ),
        migrations.AddField(
            model_name='salarycomponent',
            name='category',
            field=models.CharField(choices=[('basic', 'Basic'), ('allowance', 'Allowance'), ('other', 'Other Earning'), ('deduction', 'Deduction'), ('tax', 'Tax'), ('contribution', 'Contribution'), ('others', 'Others')], default='allowance', max_length=20),
        ),
        migrations.AddField(
            model_name='salarycomponent',
            name='computation_mode',
            field=models.CharField(choices=[('fixed', 'Fixed Amount'), ('percentage', 'Percentage of Component'), ('formula', 'Formula Builder'), ('advanced_script', 'Advanced Script'), ('payroll_run', 'Payroll Run Calculation')], default='fixed', max_length=20),
        ),
        migrations.AddField(
            model_name='salarycomponent',
            name='computed_component',
            field=models.BooleanField(default=False),
        ),
        migrations.AddField(
            model_name='salarycomponent',
            name='condition_expression',
            field=models.TextField(blank=True),
        ),
        migrations.AddField(
            model_name='salarycomponent',
            name='contracts',
            field=models.ManyToManyField(blank=True, related_name='salary_components', to='gsshop_hr.employmentcontract'),
        ),
        migrations.AddField(
            model_name='salarycomponent',
            name='contribution_category',
            field=models.CharField(choices=[('none', 'None'), ('pension', 'Pension'), ('health', 'Health'), ('employment', 'Employment'), ('other', 'Other'), ('tax', 'Tax')], default='none', max_length=20),
        ),
        migrations.AddField(
            model_name='salarycomponent',
            name='departments',
            field=models.ManyToManyField(blank=True, related_name='salary_components', to='gsshop_hr.department'),
        ),
        migrations.AddField(
            model_name='salarycomponent',
            name='description',
            field=models.TextField(blank=True),
        ),
        migrations.AddField(
            model_name='salarycomponent',
            name='employee_categories',
            field=models.ManyToManyField(blank=True, related_name='salary_components', to='gsshop_hr.employeecategory'),
        ),
        migrations.AddField(
            model_name='salarycomponent',
            name='exclude_from_thp',
            field=models.BooleanField(default=False),
        ),
        migrations.AddField(
            model_name='salarycomponent',
            name='formula',
            field=models.TextField(blank=True),
        ),
        migrations.AddField(
            model_name='salarycomponent',
            name='include_in_contribution_base',
            field=models.BooleanField(default=False),
        ),
        migrations.AddField(
            model_name='salarycomponent',
            name='is_employer_borne',
            field=models.BooleanField(default=False),
        ),
        migrations.AddField(
            model_name='salarycomponent',
            name='is_system_managed',
            field=models.BooleanField(default=False, editable=False),
        ),
        migrations.AddField(
            model_name='salarycomponent',
            name='job_positions',
            field=models.ManyToManyField(blank=True, related_name='salary_components', to='gsshop_hr.jobposition'),
        ),
        migrations.AddField(
            model_name='salarycomponent',
            name='localization_code',
            field=models.CharField(blank=True, max_length=8),
        ),
        migrations.AddField(
            model_name='salarycomponent',
            name='localization_country',
            field=models.CharField(blank=True, max_length=100),
        ),
        migrations.AddField(
            model_name='salarycomponent',
            name='payroll_variable',
            field=models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.PROTECT, related_name='salary_components', to='gsshop_hr.payrollvariable'),
        ),
        migrations.AddField(
            model_name='salarycomponent',
            name='payslip_category',
            field=models.CharField(choices=[('income', 'Income'), ('deduction', 'Deduction'), ('take_home_pay', 'Take Home Pay')], default='income', max_length=20),
        ),
        migrations.AddField(
            model_name='salarycomponent',
            name='percentage',
            field=models.DecimalField(decimal_places=4, default=0, max_digits=9),
        ),
        migrations.AddField(
            model_name='salarycomponent',
            name='percentage_base_component',
            field=models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.PROTECT, related_name='percentage_dependants', to='gsshop_hr.salarycomponent'),
        ),
        migrations.AddField(
            model_name='salarycomponent',
            name='sequence',
            field=models.PositiveIntegerField(default=10),
        ),
        migrations.AddField(
            model_name='salarycomponent',
            name='show_on_payslip_printout',
            field=models.BooleanField(default=True),
        ),
        migrations.AddField(
            model_name='salarycomponent',
            name='source_type',
            field=models.CharField(choices=[('CNB', 'Compensation & Benefits'), ('TRANSACTION', 'Transaction'), ('SYSTEM_CALCULATED', 'System Calculated')], default='CNB', max_length=20),
        ),
        migrations.AddField(
            model_name='salarycomponent',
            name='tax_method',
            field=models.CharField(choices=[('gross', 'Gross'), ('gross_up', 'Gross Up'), ('nett', 'Nett')], default='gross', max_length=16),
        ),
        migrations.AlterField(
            model_name='payrollperiod',
            name='status',
            field=models.CharField(choices=[('draft', 'Draft'), ('open', 'Open'), ('processing', 'Processing'), ('closed', 'Closed')], default='draft', max_length=16),
        ),
        migrations.AlterField(
            model_name='payrollreporttemplate',
            name='columns',
            field=models.TextField(blank=True, help_text='Legacy comma-separated columns; component selection takes priority.'),
        ),
        migrations.AlterField(
            model_name='payrollreporttemplate',
            name='file_format',
            field=models.CharField(default='xlsx', editable=False, max_length=12),
        ),
        migrations.AlterField(
            model_name='payrollrun',
            name='status',
            field=models.CharField(choices=[('draft', 'Draft'), ('calculating', 'Calculating'), ('ready', 'Ready'), ('checked', 'Checked'), ('previewing', 'Building Preview'), ('previewed', 'Previewed'), ('generating', 'Generating Payslips'), ('generated', 'Payslips Generated'), ('submitted', 'Waiting for Approval'), ('approved', 'Approved'), ('finalized', 'Finalized'), ('disbursed', 'Disbursed'), ('rejected', 'Rejected'), ('failed', 'Processing Failed'), ('posted', 'Posted'), ('cancelled', 'Cancelled')], default='draft', max_length=16),
        ),
        migrations.AlterField(
            model_name='payrollrunchecklistitem',
            name='severity',
            field=models.CharField(choices=[('blocking', 'Blocking'), ('warning', 'Warning'), ('info', 'Info')], max_length=12),
        ),
        migrations.AlterField(
            model_name='payrollrunchecklistitem',
            name='state',
            field=models.CharField(choices=[('passed', 'Passed'), ('warning', 'Warning'), ('failed', 'Failed'), ('not_applicable', 'Not Applicable')], max_length=16),
        ),
        migrations.AlterField(
            model_name='payrollvariable',
            name='code',
            field=models.CharField(max_length=64),
        ),
        migrations.AlterField(
            model_name='payslip',
            name='status',
            field=models.CharField(choices=[('draft', 'Draft'), ('generated', 'Generated'), ('approved', 'Approved'), ('rejected', 'Rejected'), ('finalized', 'Finalized'), ('disbursed', 'Disbursed'), ('confirmed', 'Confirmed'), ('paid', 'Paid'), ('cancelled', 'Cancelled')], default='draft', max_length=16),
        ),
        migrations.AlterField(
            model_name='salarycomponent',
            name='code',
            field=models.CharField(max_length=64),
        ),
        migrations.AlterField(
            model_name='salarycomponent',
            name='component_type',
            field=models.CharField(choices=[('earning', 'Earning'), ('deduction', 'Deduction'), ('contribution', 'Employer Contribution')], default='earning', max_length=16),
        ),
        migrations.AlterField(
            model_name='salarycomponent',
            name='name',
            field=models.CharField(max_length=120),
        ),
        migrations.AlterField(
            model_name='salarycomponent',
            name='taxable',
            field=models.BooleanField(default=False),
        ),
        migrations.AddConstraint(
            model_name='payrollperiod',
            constraint=models.UniqueConstraint(condition=models.Q(('code', ''), _negated=True), fields=('company', 'code'), name='unique_payroll_period_code_per_company'),
        ),
        migrations.AddConstraint(
            model_name='payrollvariable',
            constraint=models.UniqueConstraint(fields=('company', 'code'), name='unique_payroll_variable_code_per_company'),
        ),
        migrations.AddField(
            model_name='attendancelatedeductionpolicy',
            name='company',
            field=models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, related_name='late_deduction_policies', to='core.company'),
        ),
        migrations.AddField(
            model_name='attendancelatedeductionpolicy',
            name='departments',
            field=models.ManyToManyField(blank=True, related_name='late_deduction_policies', to='gsshop_hr.department'),
        ),
        migrations.AddField(
            model_name='attendancelatedeductionpolicy',
            name='employees',
            field=models.ManyToManyField(blank=True, related_name='late_deduction_policies', to='core.employee'),
        ),
        migrations.AddField(
            model_name='attendancelatedeductionpolicy',
            name='job_positions',
            field=models.ManyToManyField(blank=True, related_name='late_deduction_policies', to='gsshop_hr.jobposition'),
        ),
        migrations.AddField(
            model_name='attendancelatedeductioninterval',
            name='policy',
            field=models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, related_name='intervals', to='gsshop_hr.attendancelatedeductionpolicy'),
        ),
        migrations.AddField(
            model_name='attendancelatedeductionbracket',
            name='policy',
            field=models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, related_name='brackets', to='gsshop_hr.attendancelatedeductionpolicy'),
        ),
        migrations.AddField(
            model_name='bonuspayslip',
            name='company',
            field=models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, related_name='bonus_payslips', to='core.company'),
        ),
        migrations.AddField(
            model_name='bonuspayslip',
            name='computed_by',
            field=models.ForeignKey(blank=True, editable=False, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name='computed_bonus_payslips', to=settings.AUTH_USER_MODEL),
        ),
        migrations.AddField(
            model_name='bonuspayslip',
            name='employees',
            field=models.ManyToManyField(blank=True, related_name='bonus_payslips', to='core.employee'),
        ),
        migrations.AddField(
            model_name='bonuspayslipline',
            name='basis_contract',
            field=models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name='bonus_payslip_basis_lines', to='gsshop_hr.employmentcontract'),
        ),
        migrations.AddField(
            model_name='bonuspayslipline',
            name='bonus_payslip',
            field=models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, related_name='lines', to='gsshop_hr.bonuspayslip'),
        ),
        migrations.AddField(
            model_name='bonuspayslipline',
            name='department',
            field=models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name='bonus_payslip_lines', to='gsshop_hr.department'),
        ),
        migrations.AddField(
            model_name='bonuspayslipline',
            name='employee',
            field=models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, related_name='bonus_payslip_lines', to='core.employee'),
        ),
        migrations.AddField(
            model_name='bonuspayslipline',
            name='job_position',
            field=models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name='bonus_payslip_lines', to='gsshop_hr.jobposition'),
        ),
        migrations.AddField(
            model_name='bonuspayslipline',
            name='payroll_run',
            field=models.ForeignKey(blank=True, editable=False, null=True, on_delete=django.db.models.deletion.PROTECT, related_name='bonus_payslip_lines', to='gsshop_hr.payrollrun'),
        ),
        migrations.AddField(
            model_name='expenseadvancepayrollconfiguration',
            name='cash_advance_component',
            field=models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.PROTECT, related_name='cash_advance_payroll_configurations', to='gsshop_hr.salarycomponent'),
        ),
        migrations.AddField(
            model_name='expenseadvancepayrollconfiguration',
            name='company',
            field=models.OneToOneField(on_delete=django.db.models.deletion.PROTECT, related_name='expense_advance_payroll_configuration', to='core.company'),
        ),
        migrations.AddField(
            model_name='expenseadvancepayrollconfiguration',
            name='expense_reimbursement_component',
            field=models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.PROTECT, related_name='expense_reimbursement_payroll_configurations', to='gsshop_hr.salarycomponent'),
        ),
        migrations.AddField(
            model_name='payrollperiodline',
            name='period',
            field=models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, related_name='lines', to='gsshop_hr.payrollperiod'),
        ),
        migrations.AddField(
            model_name='cashadvance',
            name='payroll_period_line',
            field=models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.PROTECT, related_name='cash_advance_disbursements', to='gsshop_hr.payrollperiodline'),
        ),
        migrations.AddField(
            model_name='employeeloanrequest',
            name='payroll_disbursement_period_line',
            field=models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.PROTECT, related_name='loan_disbursements', to='gsshop_hr.payrollperiodline'),
        ),
        migrations.AddField(
            model_name='payrollrun',
            name='period_line',
            field=models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.PROTECT, related_name='payroll_runs', to='gsshop_hr.payrollperiodline'),
        ),
        migrations.AddField(
            model_name='payrollrunflexibleline',
            name='compensation_line',
            field=models.ForeignKey(blank=True, editable=False, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name='flexible_payroll_lines', to='gsshop_hr.compensationbenefitline'),
        ),
        migrations.AddField(
            model_name='payrollrunflexibleline',
            name='component',
            field=models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, related_name='flexible_payroll_lines', to='gsshop_hr.salarycomponent'),
        ),
        migrations.AddField(
            model_name='payrollrunflexibleline',
            name='payroll_run',
            field=models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, related_name='flexible_lines', to='gsshop_hr.payrollrun'),
        ),
        migrations.AddField(
            model_name='payrollrunpreviewcomponent',
            name='component',
            field=models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name='payroll_preview_lines', to='gsshop_hr.salarycomponent'),
        ),
        migrations.AddField(
            model_name='payrollrunpreviewcomponent',
            name='employee',
            field=models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, related_name='payroll_preview_components', to='core.employee'),
        ),
        migrations.AddField(
            model_name='payrollrunpreviewcomponent',
            name='preview_line',
            field=models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, related_name='component_lines', to='gsshop_hr.payrollrunpreviewline'),
        ),
        migrations.AddField(
            model_name='payrollrunpreviewvariable',
            name='preview_line',
            field=models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, related_name='variable_lines', to='gsshop_hr.payrollrunpreviewline'),
        ),
        migrations.AddField(
            model_name='payrollrunpreviewvariable',
            name='variable',
            field=models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name='payroll_preview_lines', to='gsshop_hr.payrollvariable'),
        ),
        migrations.AddField(
            model_name='payrollworkdatacutoff',
            name='period',
            field=models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, related_name='work_data_cutoffs', to='gsshop_hr.payrollperiod'),
        ),
        migrations.AddField(
            model_name='payslipline',
            name='employee',
            field=models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, related_name='payslip_lines', to='core.employee'),
        ),
        migrations.AddField(
            model_name='payslipline',
            name='payslip',
            field=models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, related_name='lines', to='gsshop_hr.payslip'),
        ),
        migrations.AddField(
            model_name='payslipline',
            name='salary_component',
            field=models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name='payslip_lines', to='gsshop_hr.salarycomponent'),
        ),
        migrations.AddField(
            model_name='bonuspayslipline',
            name='generated_payslip_line',
            field=models.OneToOneField(blank=True, editable=False, null=True, on_delete=django.db.models.deletion.PROTECT, related_name='bonus_source_line', to='gsshop_hr.payslipline'),
        ),
        migrations.AddField(
            model_name='cashadvance',
            name='payroll_payslip_line',
            field=models.ForeignKey(blank=True, editable=False, null=True, on_delete=django.db.models.deletion.PROTECT, related_name='cash_advance_sources', to='gsshop_hr.payslipline'),
        ),
        migrations.AddField(
            model_name='employeeloanrequest',
            name='payroll_disbursement_payslip_line',
            field=models.ForeignKey(blank=True, editable=False, null=True, on_delete=django.db.models.deletion.PROTECT, related_name='loan_disbursement_sources', to='gsshop_hr.payslipline'),
        ),
        migrations.AddField(
            model_name='loaninstallment',
            name='payroll_payslip_line',
            field=models.ForeignKey(blank=True, editable=False, null=True, on_delete=django.db.models.deletion.PROTECT, related_name='loan_installment_sources', to='gsshop_hr.payslipline'),
        ),
        migrations.AddField(
            model_name='paysliplocationsummary',
            name='company',
            field=models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, related_name='payslip_location_summaries', to='core.company'),
        ),
        migrations.AddField(
            model_name='paysliplocationsummary',
            name='employee',
            field=models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, related_name='payslip_location_summaries', to='core.employee'),
        ),
        migrations.AddField(
            model_name='paysliplocationsummary',
            name='payslip',
            field=models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, related_name='location_summaries', to='gsshop_hr.payslip'),
        ),
        migrations.AddField(
            model_name='paysliplocationsummary',
            name='source_attendances',
            field=models.ManyToManyField(blank=True, related_name='payslip_location_summaries', to='core.attendance'),
        ),
        migrations.AddField(
            model_name='paysliplocationsummary',
            name='work_location',
            field=models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name='payslip_summaries', to='gsshop_hr.worklocation'),
        ),
        migrations.AddField(
            model_name='payslipvariableline',
            name='payslip',
            field=models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, related_name='variable_lines', to='gsshop_hr.payslip'),
        ),
        migrations.AddField(
            model_name='payslipvariableline',
            name='variable',
            field=models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name='payslip_lines', to='gsshop_hr.payrollvariable'),
        ),
        migrations.AddField(
            model_name='salarycomponent',
            name='salary_category',
            field=models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.PROTECT, related_name='salary_components', to='gsshop_hr.salarycategory'),
        ),
        migrations.AddField(
            model_name='salarypackageline',
            name='component',
            field=models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, related_name='package_lines', to='gsshop_hr.salarycomponent'),
        ),
        migrations.AddField(
            model_name='salarypackageline',
            name='salary_package',
            field=models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, related_name='lines', to='gsshop_hr.salarypackage'),
        ),
        migrations.AddField(
            model_name='payrollrun',
            name='payslip_type',
            field=models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.PROTECT, related_name='payroll_runs', to='gsshop_hr.salarypaysliptype'),
        ),
        migrations.AddField(
            model_name='payslip',
            name='payslip_type',
            field=models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name='payslips', to='gsshop_hr.salarypaysliptype'),
        ),
        migrations.AddField(
            model_name='salarycomponent',
            name='payslip_types',
            field=models.ManyToManyField(blank=True, related_name='salary_components', to='gsshop_hr.salarypaysliptype'),
        ),
        migrations.AddIndex(
            model_name='attendancelatedeductionpolicy',
            index=models.Index(fields=['company', 'active', 'effective_from', 'effective_to'], name='hr_late_policy_effective_idx'),
        ),
        migrations.AddConstraint(
            model_name='attendancelatedeductionbracket',
            constraint=models.UniqueConstraint(fields=('policy', 'min_minutes'), name='unique_late_bracket_start'),
        ),
        migrations.AddConstraint(
            model_name='bonuspayslip',
            constraint=models.UniqueConstraint(fields=('company', 'reference'), name='unique_bonus_payslip_reference'),
        ),
        migrations.AddConstraint(
            model_name='bonuspayslip',
            constraint=models.CheckConstraint(condition=models.Q(('cycle_end__gte', models.F('cycle_start'))), name='bonus_payslip_cycle_dates_valid'),
        ),
        migrations.AddConstraint(
            model_name='bonuspayslip',
            constraint=models.CheckConstraint(condition=models.Q(('multiplier__gte', 0)), name='bonus_payslip_multiplier_nonnegative'),
        ),
        migrations.AddConstraint(
            model_name='payrollperiodline',
            constraint=models.UniqueConstraint(fields=('period', 'year', 'month'), name='unique_payroll_period_month'),
        ),
        migrations.AddConstraint(
            model_name='payrollrunflexibleline',
            constraint=models.UniqueConstraint(fields=('payroll_run', 'component'), name='unique_flexible_payroll_component'),
        ),
        migrations.AddConstraint(
            model_name='payrollrunflexibleline',
            constraint=models.UniqueConstraint(fields=('payroll_run', 'sequence'), name='unique_flexible_payroll_sequence'),
        ),
        migrations.AddConstraint(
            model_name='payrollrunpreviewcomponent',
            constraint=models.UniqueConstraint(fields=('preview_line', 'component_code', 'source_model', 'source_id'), name='unique_preview_component_source'),
        ),
        migrations.AddConstraint(
            model_name='payrollrunpreviewvariable',
            constraint=models.UniqueConstraint(fields=('preview_line', 'code'), name='unique_preview_variable_code'),
        ),
        migrations.AddConstraint(
            model_name='payrollworkdatacutoff',
            constraint=models.UniqueConstraint(fields=('period', 'component_type'), name='unique_payroll_work_cutoff_type'),
        ),
        migrations.AddIndex(
            model_name='payslipline',
            index=models.Index(fields=['payslip', 'sequence', 'id'], name='hr_payslip_line_order_idx'),
        ),
        migrations.AddIndex(
            model_name='payslipline',
            index=models.Index(fields=['employee', 'component_code'], name='hr_payslip_line_emp_code_idx'),
        ),
        migrations.AddConstraint(
            model_name='payslipline',
            constraint=models.UniqueConstraint(fields=('payslip', 'component_code', 'source_model', 'source_id'), name='unique_payslip_component_source'),
        ),
        migrations.AddConstraint(
            model_name='bonuspayslipline',
            constraint=models.UniqueConstraint(fields=('bonus_payslip', 'employee'), name='unique_bonus_payslip_employee'),
        ),
        migrations.AddConstraint(
            model_name='bonuspayslipline',
            constraint=models.CheckConstraint(condition=models.Q(('bonus_amount__gte', 0)), name='bonus_payslip_amount_nonnegative'),
        ),
        migrations.AddConstraint(
            model_name='paysliplocationsummary',
            constraint=models.UniqueConstraint(fields=('payslip', 'location_code'), name='unique_payslip_location_code'),
        ),
        migrations.AddConstraint(
            model_name='payslipvariableline',
            constraint=models.UniqueConstraint(fields=('payslip', 'code'), name='unique_payslip_variable_code'),
        ),
        migrations.AddConstraint(
            model_name='salarypackageline',
            constraint=models.UniqueConstraint(fields=('salary_package', 'component'), name='unique_salary_package_component'),
        ),
        migrations.AddConstraint(
            model_name='salarypackageline',
            constraint=models.UniqueConstraint(fields=('salary_package', 'sequence'), name='unique_salary_package_sequence'),
        ),
    ]
