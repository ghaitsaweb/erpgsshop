from django.conf import settings
import django.core.validators
import django.db.models.deletion
from django.db import migrations, models
import django.utils.timezone


class Migration(migrations.Migration):
    dependencies = [
        migrations.swappable_dependency(settings.AUTH_USER_MODEL),
        ("core", "0020_employee_categories"),
        ("gs_hr_id", "0008_employeeindonesiataxprofile_nip_pns_and_more"),
        ("gsshop_hr", "0064_payroll_payslip_snapshot_backfill"),
    ]

    operations = [
        migrations.CreateModel(
            name="PayrollBankTransferSourceAccount",
            fields=[
                ("id", models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name="ID")),
                ("created_at", models.DateTimeField(auto_now_add=True)),
                ("updated_at", models.DateTimeField(auto_now=True)),
                ("bank_key", models.CharField(choices=[("bca", "BCA"), ("bni", "BNI"), ("bri", "BRI"), ("mandiri", "Mandiri"), ("cimb_niaga", "CIMB Niaga")], max_length=16)),
                ("bank_name", models.CharField(max_length=160)),
                ("bic", models.CharField(blank=True, max_length=50)),
                ("account_number", models.CharField(max_length=80)),
                ("account_holder", models.CharField(max_length=255)),
                ("active", models.BooleanField(default=True)),
                ("company", models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, related_name="indonesia_payroll_source_accounts", to="core.company")),
            ],
            options={
                "ordering": ["company__name", "bank_name", "account_number"],
                "constraints": [models.UniqueConstraint(fields=("company", "account_number"), name="gs_hr_id_unique_payroll_source_account")],
            },
        ),
        migrations.CreateModel(
            name="PayrollBankTransferExport",
            fields=[
                ("id", models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name="ID")),
                ("created_at", models.DateTimeField(auto_now_add=True)),
                ("updated_at", models.DateTimeField(auto_now=True)),
                ("reference", models.CharField(editable=False, max_length=64, unique=True)),
                ("bank_key", models.CharField(max_length=16)),
                ("serializer_key", models.CharField(max_length=64)),
                ("output_format", models.CharField(default="xlsx", max_length=8)),
                ("year", models.PositiveSmallIntegerField()),
                ("month", models.PositiveSmallIntegerField(validators=[django.core.validators.MinValueValidator(1), django.core.validators.MaxValueValidator(12)])),
                ("transfer_date", models.DateField(blank=True, null=True)),
                ("source_account_number", models.CharField(blank=True, max_length=128)),
                ("filename", models.CharField(max_length=255)),
                ("content_type", models.CharField(max_length=120)),
                ("file_content", models.BinaryField(editable=False)),
                ("file_hash", models.CharField(editable=False, max_length=64)),
                ("file_size", models.PositiveBigIntegerField(editable=False)),
                ("total_records", models.PositiveIntegerField(default=0)),
                ("total_amount", models.DecimalField(decimal_places=2, default=0, max_digits=20)),
                ("parameters_snapshot", models.JSONField(blank=True, default=dict, editable=False)),
                ("generated_at", models.DateTimeField(default=django.utils.timezone.now, editable=False)),
                ("state", models.CharField(choices=[("done", "Done")], default="done", max_length=16)),
                ("company", models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, related_name="indonesia_payroll_bank_transfer_exports", to="core.company")),
                ("generated_by", models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name="indonesia_payroll_bank_transfer_exports", to=settings.AUTH_USER_MODEL)),
                ("period", models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, related_name="indonesia_bank_transfer_exports", to="gsshop_hr.payrollperiod")),
                ("source_bank_account", models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.PROTECT, related_name="exports", to="gs_hr_id.payrollbanktransfersourceaccount")),
            ],
            options={"ordering": ["-generated_at", "-pk"]},
        ),
        migrations.CreateModel(
            name="PayrollBankTransferExportLine",
            fields=[
                ("id", models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name="ID")),
                ("created_at", models.DateTimeField(auto_now_add=True)),
                ("updated_at", models.DateTimeField(auto_now=True)),
                ("sequence", models.PositiveIntegerField(default=10)),
                ("employee_code", models.CharField(blank=True, max_length=64)),
                ("employee_name", models.CharField(max_length=255)),
                ("account_number", models.CharField(max_length=128)),
                ("account_holder", models.CharField(max_length=255)),
                ("bank_name", models.CharField(max_length=255)),
                ("bank_bic", models.CharField(blank=True, max_length=64)),
                ("amount", models.DecimalField(decimal_places=2, max_digits=20)),
                ("route", models.CharField(max_length=32)),
                ("status", models.CharField(default="valid", max_length=16)),
                ("message", models.TextField(blank=True)),
                ("employee", models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name="indonesia_bank_transfer_export_lines", to="core.employee")),
                ("export", models.ForeignKey(on_delete=django.db.models.deletion.CASCADE, related_name="lines", to="gs_hr_id.payrollbanktransferexport")),
                ("payslip", models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name="indonesia_bank_transfer_export_lines", to="gsshop_hr.payslip")),
            ],
            options={
                "ordering": ["export_id", "sequence", "pk"],
                "constraints": [models.UniqueConstraint(fields=("export", "sequence"), name="gs_hr_id_unique_bank_transfer_export_sequence")],
            },
        ),
    ]
