from django.conf import settings
from django.db import migrations, models
from django.utils import timezone
import django.core.validators


def backfill_employee_finance_states(apps, schema_editor):
    TravelRequest = apps.get_model("gsshop_hr", "TravelRequest")
    CashAdvance = apps.get_model("gsshop_hr", "CashAdvance")
    LoanRequest = apps.get_model("gsshop_hr", "EmployeeLoanRequest")
    travel_map = {
        "draft": "draft",
        "submitted": "waiting_approval",
        "approved": "confirmed",
        "rejected": "rejected",
        "cancelled": "cancelled",
    }
    for request in TravelRequest.objects.all().iterator(chunk_size=200):
        state = travel_map.get(request.status, "draft")
        if request.workflow_state != state:
            request.workflow_state = state
            request.save(update_fields=["workflow_state", "updated_at"])
    cash_map = {
        "draft": "draft",
        "submitted": "waiting_approval",
        "approved": "confirmed",
        "rejected": "rejected",
        "cancelled": "rejected",
    }
    for advance in CashAdvance.objects.all().iterator(chunk_size=200):
        state = cash_map.get(advance.status, "draft")
        if advance.workflow_state != state:
            advance.workflow_state = state
            advance.save(update_fields=["workflow_state", "updated_at"])
    for request in LoanRequest.objects.all().iterator(chunk_size=200):
        if not request.disbursement_amount and request.status in {"confirmed", "disbursed", "active", "settled"}:
            request.disbursement_amount = request.amount
            request.save(update_fields=["disbursement_amount", "updated_at"])


class Migration(migrations.Migration):
    dependencies = [
        ("gsshop_hr", "0093_jobposition_recruitment_pipeline"),
        ("gsshop_finance", "0014_journalentry_branch"),
    ]

    operations = [
        migrations.AddField(
            model_name="travelrequest",
            name="workflow_state",
            field=models.CharField(
                choices=[
                    ("draft", "Draft"),
                    ("waiting_approval", "Waiting for Approval"),
                    ("confirmed", "Confirmed"),
                    ("on_travel", "On Travel"),
                    ("returned", "Returned"),
                    ("expense_created", "Expense Created"),
                    ("rejected", "Rejected"),
                    ("cancelled", "Cancelled"),
                ],
                db_index=True,
                default="draft",
                editable=False,
                max_length=20,
            ),
        ),
        migrations.AddField(model_name="travelrequest", name="expected_use_date", field=models.DateField(blank=True, null=True)),
        migrations.AddField(model_name="travelrequest", name="expected_settlement_date", field=models.DateField(blank=True, null=True)),
        migrations.AddField(
            model_name="travelrequest",
            name="travel_package",
            field=models.ForeignKey(blank=True, null=True, on_delete=models.deletion.SET_NULL, related_name="travel_requests", to="gsshop_hr.travelpackage"),
        ),
        migrations.AddField(model_name="travelrequest", name="need_cash_advance", field=models.BooleanField(default=True)),
        migrations.AddField(model_name="travelrequest", name="need_expense", field=models.BooleanField(default=True)),
        migrations.AddField(
            model_name="travelrequest",
            name="cash_advance",
            field=models.ForeignKey(blank=True, null=True, on_delete=models.deletion.SET_NULL, related_name="travel_request_links", to="gsshop_hr.cashadvance"),
        ),
        migrations.AddField(
            model_name="travelrequest",
            name="expense_claim",
            field=models.ForeignKey(blank=True, null=True, on_delete=models.deletion.SET_NULL, related_name="travel_request_links", to="gsshop_finance.expenseclaim"),
        ),
        migrations.AddField(model_name="travelrequest", name="approved_at", field=models.DateTimeField(blank=True, null=True, editable=False)),
        migrations.AddField(model_name="travelrequest", name="returned_at", field=models.DateTimeField(blank=True, null=True, editable=False)),
        migrations.AddField(model_name="travelrequest", name="return_date", field=models.DateField(blank=True, null=True)),
        migrations.AddField(model_name="travelrequest", name="cancel_reason", field=models.TextField(blank=True)),
        migrations.AddField(model_name="travelrequest", name="cancelled_at", field=models.DateTimeField(blank=True, null=True, editable=False)),
        migrations.AddField(
            model_name="cashadvance",
            name="expected_use_date",
            field=models.DateField(blank=True, null=True),
        ),
        migrations.AddField(
            model_name="cashadvance",
            name="workflow_state",
            field=models.CharField(
                choices=[
                    ("draft", "Draft"),
                    ("waiting_approval", "Waiting for Approval"),
                    ("confirmed", "Confirmed"),
                    ("partially_disbursed", "Partially Disbursed"),
                    ("disbursed", "Disbursed"),
                    ("settlement", "Settlement"),
                    ("returned", "Returned"),
                    ("settled", "Settled"),
                    ("rejected", "Rejected"),
                ],
                db_index=True,
                default="draft",
                editable=False,
                max_length=20,
            ),
        ),
        migrations.AddField(model_name="cashadvance", name="disbursed_amount", field=models.DecimalField(decimal_places=2, default=0, editable=False, max_digits=18)),
        migrations.AddField(model_name="cashadvance", name="disbursement_reference", field=models.CharField(blank=True, editable=False, max_length=100)),
        migrations.AddField(model_name="cashadvance", name="disbursement_date", field=models.DateTimeField(blank=True, null=True, editable=False)),
        migrations.AddField(model_name="cashadvance", name="returned_amount", field=models.DecimalField(decimal_places=2, default=0, editable=False, max_digits=18)),
        migrations.AddField(model_name="cashadvance", name="return_date", field=models.DateField(blank=True, null=True, editable=False)),
        migrations.AddField(model_name="cashadvance", name="closed_at", field=models.DateTimeField(blank=True, null=True, editable=False)),
        migrations.AddField(model_name="cashadvance", name="closed_reason", field=models.CharField(blank=True, editable=False, max_length=24)),
        migrations.AddField(model_name="employeeloanrequest", name="disbursement_amount", field=models.DecimalField(decimal_places=2, default=0, editable=False, max_digits=18)),
        migrations.AddField(model_name="employeeloanrequest", name="disbursed_amount", field=models.DecimalField(decimal_places=2, default=0, editable=False, max_digits=18)),
        migrations.AddField(model_name="employeeloanrequest", name="disbursement_reference", field=models.CharField(blank=True, editable=False, max_length=100)),
        migrations.AddField(model_name="employeeloanrequest", name="disbursement_date", field=models.DateTimeField(blank=True, null=True, editable=False)),
        migrations.AddField(model_name="employeeloanrequest", name="approved_at", field=models.DateTimeField(blank=True, null=True, editable=False)),
        migrations.AddField(model_name="employeeloanrequest", name="settled_at", field=models.DateTimeField(blank=True, null=True, editable=False)),
        migrations.CreateModel(
            name="HRCountryPolicyProfile",
            fields=[
                ("id", models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name="ID")),
                ("created_at", models.DateTimeField(auto_now_add=True)),
                ("updated_at", models.DateTimeField(auto_now=True)),
                ("country_code", models.CharField(choices=[("ID", "Indonesia"), ("SG", "Singapore"), ("MY", "Malaysia"), ("PH", "Philippines"), ("TH", "Thailand"), ("AU", "Australia"), ("GEN", "Generic")], default="ID", max_length=3)),
                ("effective_date", models.DateField()),
                ("active", models.BooleanField(default=True)),
                ("policy_settings", models.JSONField(blank=True, default=dict)),
                ("company", models.OneToOneField(on_delete=models.deletion.PROTECT, related_name="hr_country_policy", to="core.company")),
            ],
            options={"ordering": ["company__name"]},
        ),
        migrations.CreateModel(
            name="CashAdvanceDisbursement",
            fields=[
                ("id", models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name="ID")),
                ("created_at", models.DateTimeField(auto_now_add=True)),
                ("updated_at", models.DateTimeField(auto_now=True)),
                ("amount", models.DecimalField(decimal_places=2, max_digits=18, validators=[django.core.validators.MinValueValidator(0.01)])),
                ("method", models.CharField(choices=[("bank", "Bank Transfer"), ("cash", "Cash"), ("payroll", "Payroll"), ("cheque", "Cheque")], default="bank", max_length=12)),
                ("disbursement_date", models.DateTimeField(default=timezone.now)),
                ("reference", models.CharField(max_length=100)),
                ("status", models.CharField(choices=[("draft", "Draft"), ("posted", "Posted"), ("cancelled", "Cancelled")], default="draft", max_length=12)),
                ("notes", models.TextField(blank=True)),
                ("actor", models.ForeignKey(blank=True, null=True, on_delete=models.deletion.SET_NULL, related_name="cash_advance_disbursements", to=settings.AUTH_USER_MODEL)),
                ("advance", models.ForeignKey(on_delete=models.deletion.PROTECT, related_name="disbursements", to="gsshop_hr.cashadvance")),
            ],
            options={"ordering": ["-disbursement_date", "-pk"]},
        ),
        migrations.AddConstraint(
            model_name="cashadvancedisbursement",
            constraint=models.UniqueConstraint(fields=("advance", "reference"), name="unique_cash_advance_disbursement_reference"),
        ),
        migrations.CreateModel(
            name="CashAdvanceReturn",
            fields=[
                ("id", models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name="ID")),
                ("created_at", models.DateTimeField(auto_now_add=True)),
                ("updated_at", models.DateTimeField(auto_now=True)),
                ("amount", models.DecimalField(decimal_places=2, max_digits=18, validators=[django.core.validators.MinValueValidator(0.01)])),
                ("return_date", models.DateField()),
                ("reference", models.CharField(max_length=100)),
                ("status", models.CharField(choices=[("draft", "Draft"), ("posted", "Posted"), ("cancelled", "Cancelled")], default="draft", max_length=12)),
                ("notes", models.TextField(blank=True)),
                ("actor", models.ForeignKey(blank=True, null=True, on_delete=models.deletion.SET_NULL, related_name="cash_advance_returns", to=settings.AUTH_USER_MODEL)),
                ("advance", models.ForeignKey(on_delete=models.deletion.PROTECT, related_name="returns", to="gsshop_hr.cashadvance")),
            ],
            options={"ordering": ["-return_date", "-pk"]},
        ),
        migrations.AddConstraint(
            model_name="cashadvancereturn",
            constraint=models.UniqueConstraint(fields=("advance", "reference"), name="unique_cash_advance_return_reference"),
        ),
        migrations.CreateModel(
            name="TravelRequestLine",
            fields=[
                ("id", models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name="ID")),
                ("created_at", models.DateTimeField(auto_now_add=True)),
                ("updated_at", models.DateTimeField(auto_now=True)),
                ("category", models.CharField(max_length=40)),
                ("description", models.CharField(max_length=240)),
                ("quantity", models.DecimalField(decimal_places=2, default=1, max_digits=12, validators=[django.core.validators.MinValueValidator(0.01)])),
                ("unit_amount", models.DecimalField(decimal_places=2, max_digits=18, validators=[django.core.validators.MinValueValidator(0.01)])),
                ("subtotal", models.DecimalField(decimal_places=2, default=0, editable=False, max_digits=18)),
                ("receipt_required", models.BooleanField(default=False)),
                ("request", models.ForeignKey(on_delete=models.deletion.CASCADE, related_name="lines", to="gsshop_hr.travelrequest")),
            ],
            options={"ordering": ["category", "pk"]},
        ),
        migrations.CreateModel(
            name="HRExpenseClaimAttachment",
            fields=[
                ("id", models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name="ID")),
                ("created_at", models.DateTimeField(auto_now_add=True)),
                ("updated_at", models.DateTimeField(auto_now=True)),
                ("name", models.CharField(max_length=180)),
                ("content_type", models.CharField(blank=True, max_length=120)),
                ("file_content", models.BinaryField()),
                ("file_hash", models.CharField(editable=False, max_length=64)),
                ("file_size", models.PositiveBigIntegerField(default=0, editable=False)),
                ("uploaded_at", models.DateTimeField(default=timezone.now, editable=False)),
                ("uploaded_by", models.ForeignKey(blank=True, null=True, on_delete=models.deletion.SET_NULL, related_name="hr_expense_attachments", to=settings.AUTH_USER_MODEL)),
                ("expense", models.ForeignKey(on_delete=models.deletion.CASCADE, related_name="hr_attachments", to="gsshop_finance.expenseclaim")),
                ("line", models.ForeignKey(blank=True, null=True, on_delete=models.deletion.CASCADE, related_name="hr_attachments", to="gsshop_finance.expenseclaimline")),
            ],
            options={"ordering": ["-uploaded_at", "-pk"]},
        ),
        migrations.CreateModel(
            name="HRExpenseClaimTaxLine",
            fields=[
                ("id", models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name="ID")),
                ("created_at", models.DateTimeField(auto_now_add=True)),
                ("updated_at", models.DateTimeField(auto_now=True)),
                ("code", models.CharField(max_length=40)),
                ("rate", models.DecimalField(decimal_places=4, default=0, max_digits=7, validators=[django.core.validators.MinValueValidator(0)])),
                ("base_amount", models.DecimalField(decimal_places=2, default=0, max_digits=18, validators=[django.core.validators.MinValueValidator(0)])),
                ("tax_amount", models.DecimalField(decimal_places=2, default=0, editable=False, max_digits=18)),
                ("jurisdiction", models.CharField(default="ID", max_length=3)),
                ("expense", models.ForeignKey(on_delete=models.deletion.CASCADE, related_name="hr_tax_lines", to="gsshop_finance.expenseclaim")),
            ],
            options={"ordering": ["code", "pk"]},
        ),
        migrations.AddConstraint(
            model_name="hrexpenseclaimtaxline",
            constraint=models.UniqueConstraint(fields=("expense", "code"), name="unique_hr_expense_tax_code"),
        ),
        migrations.CreateModel(
            name="HRExpenseReimbursement",
            fields=[
                ("id", models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name="ID")),
                ("created_at", models.DateTimeField(auto_now_add=True)),
                ("updated_at", models.DateTimeField(auto_now=True)),
                ("amount", models.DecimalField(decimal_places=2, max_digits=18, validators=[django.core.validators.MinValueValidator(0.01)])),
                ("method", models.CharField(choices=[("bank", "Bank / Cash"), ("payroll", "Payroll")], default="bank", max_length=12)),
                ("status", models.CharField(choices=[("draft", "Draft"), ("reserved", "Reserved"), ("posted", "Posted"), ("cancelled", "Cancelled")], default="draft", max_length=12)),
                ("reference", models.CharField(max_length=100)),
                ("payment_date", models.DateTimeField(blank=True, null=True)),
                ("notes", models.TextField(blank=True)),
                ("actor", models.ForeignKey(blank=True, null=True, on_delete=models.deletion.SET_NULL, related_name="hr_expense_reimbursements", to=settings.AUTH_USER_MODEL)),
                ("expense", models.ForeignKey(on_delete=models.deletion.PROTECT, related_name="hr_reimbursements", to="gsshop_finance.expenseclaim")),
            ],
            options={"ordering": ["-created_at", "-pk"]},
        ),
        migrations.AddConstraint(
            model_name="hrexpensereimbursement",
            constraint=models.UniqueConstraint(fields=("expense", "reference"), name="unique_hr_expense_reimbursement_reference"),
        ),
        migrations.CreateModel(
            name="EmployeeLoanRequestHistory",
            fields=[
                ("id", models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name="ID")),
                ("created_at", models.DateTimeField(auto_now_add=True)),
                ("updated_at", models.DateTimeField(auto_now=True)),
                ("from_status", models.CharField(blank=True, max_length=16)),
                ("to_status", models.CharField(max_length=16)),
                ("action", models.CharField(max_length=40)),
                ("reason", models.TextField(blank=True)),
                ("snapshot", models.JSONField(blank=True, default=dict)),
                ("occurred_at", models.DateTimeField(default=timezone.now)),
                ("actor", models.ForeignKey(blank=True, null=True, on_delete=models.deletion.SET_NULL, related_name="employee_loan_request_history", to=settings.AUTH_USER_MODEL)),
                ("request", models.ForeignKey(on_delete=models.deletion.PROTECT, related_name="history", to="gsshop_hr.employeeloanrequest")),
            ],
            options={"ordering": ["-occurred_at", "-pk"]},
        ),
        migrations.CreateModel(
            name="EmployeeLoanScheduleSnapshot",
            fields=[
                ("id", models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name="ID")),
                ("created_at", models.DateTimeField(auto_now_add=True)),
                ("updated_at", models.DateTimeField(auto_now=True)),
                ("version", models.PositiveIntegerField(default=1)),
                ("calculation_method", models.CharField(max_length=16)),
                ("principal", models.DecimalField(decimal_places=2, max_digits=18)),
                ("total_interest", models.DecimalField(decimal_places=2, default=0, max_digits=18)),
                ("total_repayment", models.DecimalField(decimal_places=2, default=0, max_digits=18)),
                ("generated_at", models.DateTimeField(default=timezone.now)),
                ("schedule", models.JSONField(blank=True, default=list)),
                ("generated_by", models.ForeignKey(blank=True, null=True, on_delete=models.deletion.SET_NULL, related_name="employee_loan_schedule_snapshots", to=settings.AUTH_USER_MODEL)),
                ("request", models.ForeignKey(on_delete=models.deletion.PROTECT, related_name="schedule_snapshots", to="gsshop_hr.employeeloanrequest")),
            ],
            options={"ordering": ["-version", "-generated_at"]},
        ),
        migrations.AddConstraint(
            model_name="employeeloanschedulesnapshot",
            constraint=models.UniqueConstraint(fields=("request", "version"), name="unique_employee_loan_schedule_version"),
        ),
        migrations.RunPython(backfill_employee_finance_states, migrations.RunPython.noop),
    ]
