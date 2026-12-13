from calendar import monthrange
from datetime import date, timedelta

from django.core.exceptions import ValidationError
from django.db import transaction
from django.utils import timezone

from .models import PayrollPeriod, PayrollPeriodLine


def _monthly_ranges(period):
    current = period.date_start
    while current <= period.date_end:
        natural_end = date(current.year, current.month, monthrange(current.year, current.month)[1])
        end = min(natural_end, period.date_end)
        reference = current if period.period_based_on == PayrollPeriod.BasedOn.START_DATE else end
        yield reference.year, reference.month, current, end
        current = end + timedelta(days=1)


@transaction.atomic
def transition_payroll_period(record, action, actor, request=None):
    del actor, request
    period = PayrollPeriod.objects.select_for_update().get(pk=record.pk)
    now = timezone.now()
    if action == "create-months":
        if period.status != PayrollPeriod.Status.DRAFT:
            raise ValidationError("Monthly periods can only be generated while the period is Draft.")
        expected = list(_monthly_ranges(period))
        existing = {
            (row.year, row.month): row
            for row in PayrollPeriodLine.objects.select_for_update()
            .filter(period=period)
            .order_by("pk")
            .iterator(chunk_size=200)
        }
        conflicts = [
            f"{year:04d}-{month:02d}"
            for year, month, start, end in expected
            if (year, month) in existing
            and (existing[(year, month)].date_start, existing[(year, month)].date_end) != (start, end)
        ]
        if conflicts:
            raise ValidationError(
                "Existing monthly periods have different dates: " + ", ".join(conflicts[:5])
            )
        PayrollPeriodLine.objects.bulk_create([
            PayrollPeriodLine(
                period=period,
                year=year,
                month=month,
                date_start=start,
                date_end=end,
                status=PayrollPeriodLine.Status.DRAFT,
            )
            for year, month, start, end in expected
            if (year, month) not in existing
        ])
        return period
    if action == "confirm":
        if period.status != PayrollPeriod.Status.DRAFT:
            raise ValidationError("Only a Draft period can be confirmed.")
        if not PayrollPeriodLine.objects.filter(period=period).exists():
            raise ValidationError("Create monthly periods before confirming.")
        period.status = PayrollPeriod.Status.OPEN
        period.save(update_fields=["status", "updated_at"])
        return period
    if action == "close":
        if period.status != PayrollPeriod.Status.OPEN:
            raise ValidationError("Only an Open period can be closed.")
        PayrollPeriodLine.objects.filter(
            period=period,
            status__in={PayrollPeriodLine.Status.DRAFT, PayrollPeriodLine.Status.OPEN},
        ).update(status=PayrollPeriodLine.Status.CLOSED, updated_at=now)
        period.status = PayrollPeriod.Status.CLOSED
        period.save(update_fields=["status", "updated_at"])
        return period
    raise ValidationError("Unsupported Payslip Period action.")


@transaction.atomic
def transition_payroll_period_line(record, action, actor, request=None):
    del actor, request
    line = PayrollPeriodLine.objects.select_for_update().select_related("period").get(pk=record.pk)
    if action == "open":
        if line.period.status != PayrollPeriod.Status.OPEN:
            raise ValidationError("The parent Payslip Period must be Open.")
        if line.status not in {PayrollPeriodLine.Status.DRAFT, PayrollPeriodLine.Status.CLOSED}:
            raise ValidationError("Only a Draft or Closed month can be opened.")
        line.status = PayrollPeriodLine.Status.OPEN
    elif action == "close":
        if line.status not in {PayrollPeriodLine.Status.DRAFT, PayrollPeriodLine.Status.OPEN}:
            raise ValidationError("Only a Draft or Open month can be closed.")
        line.status = PayrollPeriodLine.Status.CLOSED
    else:
        raise ValidationError("Unsupported monthly period action.")
    line.save(update_fields=["status", "updated_at"])
    return line
