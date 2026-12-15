from datetime import timedelta

from django.core.exceptions import ValidationError
from django.db import transaction
from django.utils import timezone

from .disciplinary import add_calendar_months
from .models import PayrollPeriod, PayrollPeriodLine


def monthly_period_bounds(date_start, date_end):
    """Yield anchor-based monthly ranges that cover the configured dates once."""
    index = 0
    while True:
        start = add_calendar_months(date_start, index)
        if start > date_end:
            return
        next_start = add_calendar_months(date_start, index + 1)
        yield start, min(next_start - timedelta(days=1), date_end)
        index += 1


def _monthly_ranges(period):
    for start, end in monthly_period_bounds(period.date_start, period.date_end):
        reference = start if period.period_based_on == PayrollPeriod.BasedOn.START_DATE else end
        yield reference.year, reference.month, start, end


@transaction.atomic
def transition_payroll_period(record, action, actor, request=None):
    del actor, request
    period = PayrollPeriod.objects.select_for_update().get(pk=record.pk)
    now = timezone.now()
    if action == "create-months":
        if period.status != PayrollPeriod.Status.DRAFT:
            raise ValidationError("Monthly periods can only be generated while the period is Draft.")
        expected = list(_monthly_ranges(period))
        # HMX regeneration replaces generated Draft children. The parent lock,
        # Draft-only guard, transaction, and PROTECT relations keep the target
        # exact and make a failed replacement roll back completely.
        PayrollPeriodLine.objects.select_for_update().filter(period=period).delete()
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
