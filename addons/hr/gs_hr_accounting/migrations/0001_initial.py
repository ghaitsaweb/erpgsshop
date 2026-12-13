import django.db.models.deletion
from django.conf import settings
from django.db import migrations, models


class Migration(migrations.Migration):

    initial = True

    dependencies = [
        ('core', '0020_employee_categories'),
        ('gsshop_finance', '0010_expenseclaim_payroll_payslip_line_and_more'),
        ('gsshop_hr', '0063_attendancelatedeductionbracket_and_more'),
        migrations.swappable_dependency(settings.AUTH_USER_MODEL),
    ]

    operations = [
        migrations.CreateModel(
            name='PayrollAccountingConfiguration',
            fields=[
                ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
                ('created_at', models.DateTimeField(auto_now_add=True)),
                ('updated_at', models.DateTimeField(auto_now=True)),
                ('auto_post', models.BooleanField(default=True)),
                ('accrual_journal', models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, related_name='gs_payroll_accrual_configs', to='gsshop_finance.accountjournal')),
                ('company', models.OneToOneField(on_delete=django.db.models.deletion.PROTECT, related_name='gs_payroll_accounting', to='core.company')),
                ('default_disbursement_journal', models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, related_name='gs_payroll_disbursement_configs', to='gsshop_finance.accountjournal')),
                ('employee_salary_payable_account', models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, related_name='gs_payroll_salary_payable_configs', to='gsshop_finance.account')),
                ('employer_contribution_expense_account', models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, related_name='gs_payroll_employer_expense_configs', to='gsshop_finance.account')),
                ('employment_payable_account', models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, related_name='gs_payroll_employment_payable_configs', to='gsshop_finance.account')),
                ('health_payable_account', models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, related_name='gs_payroll_health_payable_configs', to='gsshop_finance.account')),
                ('other_payable_account', models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, related_name='gs_payroll_other_payable_configs', to='gsshop_finance.account')),
                ('pension_payable_account', models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, related_name='gs_payroll_pension_payable_configs', to='gsshop_finance.account')),
                ('salary_expense_account', models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, related_name='gs_payroll_salary_expense_configs', to='gsshop_finance.account')),
                ('tax_payable_account', models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, related_name='gs_payroll_tax_payable_configs', to='gsshop_finance.account')),
            ],
            options={
                'verbose_name_plural': 'Payroll accounting configurations',
            },
        ),
        migrations.CreateModel(
            name='PayrollComponentAccounting',
            fields=[
                ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
                ('created_at', models.DateTimeField(auto_now_add=True)),
                ('updated_at', models.DateTimeField(auto_now=True)),
                ('payable_role', models.CharField(choices=[('employee_salary', 'Employee Salary'), ('tax', 'Tax'), ('pension', 'Pension'), ('health', 'Health'), ('employment', 'Employment'), ('other', 'Other')], default='other', max_length=20)),
                ('override_reason', models.TextField(blank=True)),
                ('active', models.BooleanField(default=True)),
                ('credit_account', models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.PROTECT, related_name='gs_payroll_component_credits', to='gsshop_finance.account')),
                ('debit_account', models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.PROTECT, related_name='gs_payroll_component_debits', to='gsshop_finance.account')),
                ('salary_component', models.OneToOneField(on_delete=django.db.models.deletion.PROTECT, related_name='gs_accounting_mapping', to='gsshop_hr.salarycomponent')),
            ],
            options={
                'ordering': ['salary_component__code'],
            },
        ),
        migrations.CreateModel(
            name='PayrollDisbursementDetail',
            fields=[
                ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
                ('created_at', models.DateTimeField(auto_now_add=True)),
                ('updated_at', models.DateTimeField(auto_now=True)),
                ('payment_method', models.CharField(choices=[('bank', 'Bank'), ('cash', 'Cash')], default='bank', max_length=10)),
                ('proof_url', models.URLField(blank=True)),
                ('proof_name', models.CharField(blank=True, max_length=255)),
                ('proof_content_type', models.CharField(blank=True, editable=False, max_length=120)),
                ('proof_size', models.PositiveIntegerField(default=0, editable=False)),
                ('proof_content', models.BinaryField(blank=True, null=True)),
                ('proof_uploaded_at', models.DateTimeField(blank=True, editable=False, null=True)),
                ('disbursement', models.OneToOneField(on_delete=django.db.models.deletion.PROTECT, related_name='accounting_detail', to='gsshop_hr.payrolldisbursement')),
                ('integration_event', models.OneToOneField(blank=True, null=True, on_delete=django.db.models.deletion.PROTECT, related_name='payroll_disbursement_detail', to='gsshop_finance.accountingintegrationevent')),
                ('journal', models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, related_name='payroll_disbursements', to='gsshop_finance.accountjournal')),
                ('proof_uploaded_by', models.ForeignKey(blank=True, editable=False, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name='uploaded_payroll_payment_proofs', to=settings.AUTH_USER_MODEL)),
            ],
            options={
                'abstract': False,
            },
        ),
        migrations.CreateModel(
            name='PayrollLiability',
            fields=[
                ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
                ('created_at', models.DateTimeField(auto_now_add=True)),
                ('updated_at', models.DateTimeField(auto_now=True)),
                ('payable_role', models.CharField(choices=[('employee_salary', 'Employee Salary'), ('tax', 'Tax'), ('pension', 'Pension'), ('health', 'Health'), ('employment', 'Employment'), ('other', 'Other')], max_length=20)),
                ('original_amount', models.DecimalField(decimal_places=2, max_digits=18)),
                ('paid_amount', models.DecimalField(decimal_places=2, default=0, max_digits=18)),
                ('status', models.CharField(choices=[('outstanding', 'Outstanding'), ('partial', 'Partially Paid'), ('paid', 'Paid')], default='outstanding', max_length=16)),
                ('account', models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, related_name='payroll_liabilities', to='gsshop_finance.account')),
                ('integration_event', models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, related_name='payroll_liabilities', to='gsshop_finance.accountingintegrationevent')),
                ('payroll_event', models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, related_name='liabilities', to='gsshop_hr.payrollaccountingevent')),
                ('payroll_run', models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, related_name='accounting_liabilities', to='gsshop_hr.payrollrun')),
            ],
            options={
                'ordering': ['payroll_run_id', 'account__code'],
            },
        ),
        migrations.CreateModel(
            name='PayrollDisbursementLiabilityLine',
            fields=[
                ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
                ('created_at', models.DateTimeField(auto_now_add=True)),
                ('updated_at', models.DateTimeField(auto_now=True)),
                ('amount', models.DecimalField(decimal_places=2, max_digits=18)),
                ('status', models.CharField(choices=[('prepared', 'Prepared'), ('paid', 'Paid')], default='prepared', max_length=12)),
                ('paid_at', models.DateTimeField(blank=True, editable=False, null=True)),
                ('detail', models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, related_name='liability_lines', to='gs_hr_accounting.payrolldisbursementdetail')),
                ('liability', models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, related_name='disbursement_lines', to='gs_hr_accounting.payrollliability')),
            ],
            options={
                'ordering': ['liability__account__code', 'pk'],
            },
        ),
        migrations.AddConstraint(
            model_name='payrollliability',
            constraint=models.UniqueConstraint(fields=('payroll_event', 'account'), name='unique_payroll_event_liability'),
        ),
        migrations.AddConstraint(
            model_name='payrolldisbursementliabilityline',
            constraint=models.UniqueConstraint(fields=('detail', 'liability'), name='unique_disbursement_liability'),
        ),
    ]
