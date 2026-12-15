from datetime import date, timedelta

from django.core.exceptions import ValidationError
from django.db import connection
from django.db.models.deletion import ProtectedError
from django.test import SimpleTestCase, TestCase
from django.test.utils import CaptureQueriesContext

from core.models import Company

from .disciplinary import add_calendar_months
from .models import PayrollPeriod, PayrollPeriodLine, PayrollRun
from .payroll_periods import (
    monthly_period_bounds,
    transition_payroll_period,
    transition_payroll_period_line,
)


class MonthlyPeriodBoundsTests(SimpleTestCase):
    def test_hmx_documented_range_uses_twelve_anchor_based_periods(self):
        bounds = list(monthly_period_bounds(date(2026, 12, 29), date(2027, 12, 28)))

        self.assertEqual(len(bounds), 12)
        self.assertEqual(bounds[0], (date(2026, 12, 29), date(2027, 1, 28)))
        self.assertEqual(bounds[1], (date(2027, 1, 29), date(2027, 2, 27)))
        self.assertEqual(bounds[2], (date(2027, 2, 28), date(2027, 3, 28)))
        self.assertEqual(bounds[3], (date(2027, 3, 29), date(2027, 4, 28)))
        self.assertEqual(bounds[-1], (date(2027, 11, 29), date(2027, 12, 28)))

    def test_ranges_cover_every_day_without_gap_or_overlap(self):
        date_start = date(2027, 12, 29)
        date_end = date(2028, 12, 28)
        bounds = list(monthly_period_bounds(date_start, date_end))

        self.assertEqual(bounds[0][0], date_start)
        self.assertEqual(bounds[-1][1], date_end)
        for previous, following in zip(bounds, bounds[1:]):
            self.assertEqual(following[0], previous[1] + timedelta(days=1))
        covered_days = sum((end - start).days + 1 for start, end in bounds)
        self.assertEqual(covered_days, (date_end - date_start).days + 1)
        self.assertEqual(bounds[2][0], date(2028, 2, 29))
        self.assertEqual(bounds[3][0], date(2028, 3, 29))

    def test_inverted_range_is_empty(self):
        self.assertEqual(
            list(monthly_period_bounds(date(2027, 12, 28), date(2026, 12, 29))),
            [],
        )

    def test_spec_range_has_no_duplicate_december_tail(self):
        bounds = list(monthly_period_bounds(date(2026, 12, 29), date(2027, 12, 28)))

        self.assertEqual(len(bounds), 12)
        self.assertEqual(len([row for row in bounds if row[1].month == 12]), 1)

    def test_leap_day_anchor_recovers_in_the_next_leap_year(self):
        self.assertEqual(add_calendar_months(date(2028, 2, 29), 12), date(2029, 2, 28))
        self.assertEqual(add_calendar_months(date(2028, 2, 29), 48), date(2032, 2, 29))

        bounds = list(monthly_period_bounds(date(2028, 2, 29), date(2029, 2, 28)))
        self.assertEqual(bounds[1][0], date(2028, 3, 29))

    def test_month_end_anchor_recovers_after_short_month(self):
        bounds = list(monthly_period_bounds(date(2026, 1, 31), date(2027, 1, 30)))

        self.assertEqual(bounds[1][0], date(2026, 2, 28))
        self.assertEqual(bounds[2][0], date(2026, 3, 31))

    def test_calendar_year_yields_twelve_months(self):
        bounds = list(monthly_period_bounds(date(2026, 1, 1), date(2026, 12, 31)))

        self.assertEqual(len(bounds), 12)
        self.assertEqual(bounds[-1], (date(2026, 12, 1), date(2026, 12, 31)))

    def test_single_day_and_short_trailing_fragment_are_not_duplicated(self):
        self.assertEqual(
            list(monthly_period_bounds(date(2026, 5, 15), date(2026, 5, 15))),
            [(date(2026, 5, 15), date(2026, 5, 15))],
        )
        self.assertEqual(
            list(monthly_period_bounds(date(2026, 1, 1), date(2026, 2, 1))),
            [
                (date(2026, 1, 1), date(2026, 1, 31)),
                (date(2026, 2, 1), date(2026, 2, 1)),
            ],
        )


class PayrollPeriodGenerationTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.company = Company.objects.create(code="PERIOD", name="Payroll Period Tests")

    def _period(self, code, date_start, date_end, *, based_on=PayrollPeriod.BasedOn.END_DATE):
        return PayrollPeriod.objects.create(
            company=self.company,
            name=f"Period {code}",
            code=code,
            date_start=date_start,
            date_end=date_end,
            cutoff_date=date_end,
            period_based_on=based_on,
        )

    def test_generator_matches_hmx_labels_and_replaces_existing_draft_rows(self):
        period = self._period("ANCHOR", date(2026, 12, 29), date(2027, 12, 28))

        transition_payroll_period(period, "create-months", actor=None)
        first_ids = list(period.lines.order_by("date_start").values_list("pk", flat=True))
        transition_payroll_period(period, "create-months", actor=None)
        rows = list(
            period.lines.order_by("date_start").values_list(
                "year", "month", "date_start", "date_end"
            )
        )

        self.assertEqual(len(rows), 12)
        self.assertEqual(rows[0], (2027, 1, date(2026, 12, 29), date(2027, 1, 28)))
        self.assertEqual(rows[-1], (2027, 12, date(2027, 11, 29), date(2027, 12, 28)))
        self.assertFalse(set(first_ids).intersection(period.lines.values_list("pk", flat=True)))

    def test_period_based_on_changes_labels_not_boundaries(self):
        by_start = self._period(
            "BY-START",
            date(2026, 12, 29),
            date(2027, 12, 28),
            based_on=PayrollPeriod.BasedOn.START_DATE,
        )
        by_end = self._period("BY-END", date(2026, 12, 29), date(2027, 12, 28))

        transition_payroll_period(by_start, "create-months", actor=None)
        transition_payroll_period(by_end, "create-months", actor=None)

        start_rows = list(by_start.lines.order_by("date_start").values_list("date_start", "date_end"))
        end_rows = list(by_end.lines.order_by("date_start").values_list("date_start", "date_end"))
        self.assertEqual(start_rows, end_rows)
        self.assertEqual((by_start.lines.first().year, by_start.lines.first().month), (2026, 12))
        self.assertEqual((by_end.lines.first().year, by_end.lines.first().month), (2027, 1))

    def test_generation_query_count_does_not_grow_with_number_of_months(self):
        short = self._period("SHORT", date(2027, 1, 1), date(2027, 2, 28))
        long = self._period("LONG", date(2027, 1, 1), date(2027, 12, 31))

        with CaptureQueriesContext(connection) as short_queries:
            transition_payroll_period(short, "create-months", actor=None)
        with CaptureQueriesContext(connection) as long_queries:
            transition_payroll_period(long, "create-months", actor=None)

        self.assertEqual(len(short_queries), len(long_queries))

    def test_confirm_requires_months_and_generation_is_draft_only(self):
        period = self._period("STATE", date(2027, 1, 1), date(2027, 2, 28))

        with self.assertRaisesMessage(ValidationError, "Create monthly periods before confirming"):
            transition_payroll_period(period, "confirm", actor=None)
        period.refresh_from_db()
        self.assertEqual(period.status, PayrollPeriod.Status.DRAFT)

        transition_payroll_period(period, "create-months", actor=None)
        transition_payroll_period(period, "confirm", actor=None)
        original_ids = list(period.lines.order_by("pk").values_list("pk", flat=True))

        with self.assertRaisesMessage(ValidationError, "only be generated while the period is Draft"):
            transition_payroll_period(period, "create-months", actor=None)
        self.assertEqual(
            list(period.lines.order_by("pk").values_list("pk", flat=True)),
            original_ids,
        )

    def test_month_transitions_and_parent_close_match_hmx(self):
        period = self._period("LINES", date(2027, 1, 1), date(2027, 2, 28))
        transition_payroll_period(period, "create-months", actor=None)
        first = period.lines.order_by("date_start").first()

        with self.assertRaisesMessage(ValidationError, "parent Payslip Period must be Open"):
            transition_payroll_period_line(first, "open", actor=None)

        transition_payroll_period(period, "confirm", actor=None)
        transition_payroll_period_line(first, "open", actor=None)
        transition_payroll_period_line(first, "close", actor=None)
        transition_payroll_period_line(first, "open", actor=None)
        transition_payroll_period(period, "close", actor=None)

        period.refresh_from_db()
        self.assertEqual(period.status, PayrollPeriod.Status.CLOSED)
        self.assertEqual(
            set(period.lines.values_list("status", flat=True)),
            {PayrollPeriodLine.Status.CLOSED},
        )
        with self.assertRaisesMessage(ValidationError, "parent Payslip Period must be Open"):
            transition_payroll_period_line(first, "open", actor=None)

    def test_regeneration_rolls_back_when_a_month_is_protected(self):
        period = self._period("PROTECTED", date(2027, 1, 1), date(2027, 2, 28))
        transition_payroll_period(period, "create-months", actor=None)
        first = period.lines.order_by("date_start").first()
        PayrollRun.objects.create(
            company=self.company,
            period=period,
            period_line=first,
            number="RUN-PERIOD-PROTECTED",
        )
        original_rows = list(
            period.lines.order_by("date_start").values_list(
                "pk", "year", "month", "date_start", "date_end", "status"
            )
        )

        with self.assertRaises(ProtectedError):
            transition_payroll_period(period, "create-months", actor=None)

        self.assertEqual(
            list(
                period.lines.order_by("date_start").values_list(
                    "pk", "year", "month", "date_start", "date_end", "status"
                )
            ),
            original_rows,
        )
