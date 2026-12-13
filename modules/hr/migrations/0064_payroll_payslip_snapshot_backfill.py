from django.db import migrations
from django.db.models import OuterRef, Subquery


BATCH_SIZE = 1000


def _pk_batches(model):
    cursor = 0
    while True:
        ids = list(
            model.objects.filter(pk__gt=cursor)
            .order_by("pk")
            .values_list("pk", flat=True)[:BATCH_SIZE]
        )
        if not ids:
            return
        yield ids
        cursor = ids[-1]


def backfill_payroll_snapshots(apps, schema_editor):
    Company = apps.get_model("core", "Company")
    Employee = apps.get_model("core", "Employee")
    EmploymentContract = apps.get_model("gsshop_hr", "EmploymentContract")
    PayrollRun = apps.get_model("gsshop_hr", "PayrollRun")
    Payslip = apps.get_model("gsshop_hr", "Payslip")

    employee = Employee.objects.filter(pk=OuterRef("employee_id"))
    payroll_run = PayrollRun.objects.filter(pk=OuterRef("payroll_run_id"))
    contract = EmploymentContract.objects.filter(pk=OuterRef("contract_id"))

    for ids in _pk_batches(Payslip):
        batch = Payslip.objects.filter(pk__in=ids)
        batch.update(
            company_id=Subquery(employee.values("company_id")[:1]),
            department_id=Subquery(employee.values("department_record_id")[:1]),
            job_position_id=Subquery(employee.values("job_position_id")[:1]),
            currency=Subquery(employee.values("company__currency")[:1]),
        )
        batch.filter(payroll_run_id__isnull=False).update(
            period_id=Subquery(payroll_run.values("period_id")[:1]),
            payslip_type_id=Subquery(payroll_run.values("payslip_type_id")[:1]),
            payment_date=Subquery(payroll_run.values("payment_date")[:1]),
        )
        batch.filter(contract_id__isnull=False, salary_package_id__isnull=True).update(
            salary_package_id=Subquery(contract.values("salary_package_id")[:1]),
        )

    company = Company.objects.filter(pk=OuterRef("company_id"))
    for ids in _pk_batches(PayrollRun):
        PayrollRun.objects.filter(pk__in=ids).update(
            currency=Subquery(company.values("currency")[:1]),
        )


class Migration(migrations.Migration):

    atomic = False

    dependencies = [
        ("gsshop_hr", "0063_attendancelatedeductionbracket_and_more"),
    ]

    operations = [
        migrations.RunPython(backfill_payroll_snapshots, migrations.RunPython.noop),
    ]
