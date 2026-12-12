from decimal import Decimal

from django.contrib.auth import get_user_model
from django.contrib.auth.models import Group
from django.core.exceptions import ValidationError
from django.db import connection
from django.test import TestCase
from django.test.utils import CaptureQueriesContext

from core.models import Company, Employee
from modules.organization.context import switch_context

from .access import HR_MANAGER, HR_SUPERVISOR, HR_USER
from .models import (
    OvertimeBreakTier,
    OvertimeDayType,
    OvertimeFixedLine,
    OvertimeFlatLine,
    OvertimeMealTier,
    OvertimeRoundingTier,
    OvertimeRule,
    OvertimeRuleTier,
    WorkingCalendar,
    WorkPattern,
)
from .overtime_rules import (
    build_overtime_rule_policy_snapshot,
    coefficient_total_for_hours,
    compensation_amount,
    meal_allowance_for_hours,
    payable_policy_hours,
    validate_rule_configuration,
    with_overtime_rule_details,
)
from .security import ensure_hr_roles


User = get_user_model()


class OvertimeRulePolicyTests(TestCase):
    def setUp(self):
        self.company = Company.objects.create(code="OT-A", name="Overtime Company")

    def _rule(self, **changes):
        values = {
            "company": self.company,
            "name": "Standard Overtime",
            "minimum_time": 30,
        }
        values.update(changes)
        return OvertimeRule.objects.create(**values)

    def test_rule_validates_name_limits_and_fixed_interval(self):
        rule = OvertimeRule(company=self.company, name="   ")
        with self.assertRaisesMessage(ValidationError, "Rule Name is required"):
            rule.full_clean()

        rule = OvertimeRule(company=self.company, name="Limited", use_ot_limitation=True)
        with self.assertRaisesMessage(ValidationError, "At least one overtime limit"):
            rule.full_clean()

        rule = OvertimeRule(
            company=self.company,
            name="Fixed",
            compensation_method=OvertimeRule.CompensationMethod.FIXED_COMPENSATION,
            compensation_interval=0,
        )
        with self.assertRaisesMessage(ValidationError, "Compensation Interval"):
            rule.full_clean()

        rule = OvertimeRule(company=self.company, name="Blank Limit", ot_max_daily=None)
        with self.assertRaisesMessage(ValidationError, "Max OT per Day"):
            rule.full_clean()

        break_tier = OvertimeBreakTier(overtime_rule=self._rule(), min_hours=None, break_duration=15)
        with self.assertRaisesMessage(ValidationError, "Minimum OT Hours"):
            break_tier.full_clean()

    def test_complete_configuration_rejects_missing_or_conflicting_optional_tiers(self):
        values = {
            "use_overtime_rounding": True,
            "use_overtime_break": True,
            "use_overtime_meal": True,
        }
        with self.assertRaisesMessage(ValidationError, "Overtime Rounding requires"):
            validate_rule_configuration(values, {})

        rows = {
            "rounding_tiers": [{"minute_from": 0, "minute_to": 29, "rounded_to": Decimal("0")}],
            "break_tiers": [
                {"min_hours": Decimal("1"), "break_duration": 15},
                {"min_hours": Decimal("1"), "break_duration": 30},
            ],
            "meal_tiers": [
                {"min_hours": Decimal("1"), "allowance_amount": Decimal("100")},
                {"min_hours": Decimal("2"), "allowance_amount": Decimal("50")},
            ],
        }
        with self.assertRaisesMessage(ValidationError, "same threshold"):
            validate_rule_configuration(values, rows)

        rows["break_tiers"][1]["break_duration"] = 15
        with self.assertRaisesMessage(ValidationError, "must not decrease"):
            validate_rule_configuration(values, rows)

    def test_snapshot_and_calculation_match_hmx_ordering_and_compensation_modes(self):
        rule = self._rule(
            use_overtime_break=True,
            deduct_break_from_ot=True,
            use_overtime_rounding=True,
            use_overtime_meal=True,
            use_ot_limitation=True,
            ot_max_daily=4,
            ot_max_weekly=18,
        )
        OvertimeRuleTier.objects.bulk_create(
            [
                OvertimeRuleTier(
                    overtime_rule=rule,
                    sequence=10,
                    name="First hour",
                    day_type=OvertimeDayType.WORKDAY,
                    hour_from=0,
                    hour_to=1,
                    multiplier=Decimal("1.5"),
                ),
                OvertimeRuleTier(
                    overtime_rule=rule,
                    sequence=20,
                    name="Next hours",
                    day_type=OvertimeDayType.WORKDAY,
                    hour_from=1,
                    hour_to=4,
                    multiplier=Decimal("2"),
                ),
            ]
        )
        OvertimeBreakTier.objects.create(overtime_rule=rule, min_hours=2, break_duration=30)
        OvertimeRoundingTier.objects.create(
            overtime_rule=rule,
            sequence=10,
            minute_from=30,
            minute_to=59,
            rounded_to=1,
        )
        OvertimeMealTier.objects.bulk_create(
            [
                OvertimeMealTier(overtime_rule=rule, min_hours=1, allowance_amount=50),
                OvertimeMealTier(overtime_rule=rule, min_hours=2, allowance_amount=100),
            ]
        )
        rule = with_overtime_rule_details(OvertimeRule.objects.all()).get(pk=rule.pk)
        snapshot = build_overtime_rule_policy_snapshot(rule)

        payable = payable_policy_hours(Decimal("2.25"), 0, snapshot)
        meal_hours = payable_policy_hours(
            Decimal("2.25"),
            0,
            snapshot,
            apply_minimum=False,
            apply_rounding=False,
        )
        self.assertEqual(payable, Decimal("2"))
        self.assertEqual(meal_hours, Decimal("1.75"))
        self.assertEqual(meal_allowance_for_hours(meal_hours, snapshot), Decimal("50.0"))
        self.assertEqual(
            coefficient_total_for_hours(payable, OvertimeDayType.WORKDAY, snapshot),
            Decimal("3.50"),
        )
        self.assertEqual(
            compensation_amount(payable, OvertimeDayType.WORKDAY, snapshot, hourly_rate=100),
            Decimal("350.00"),
        )
        self.assertNotIn("compensation_method", snapshot)
        self.assertEqual(snapshot["ot_max_weekly"], 18.0)

        fixed = self._rule(
            name="Fixed Rule",
            compensation_method=OvertimeRule.CompensationMethod.FIXED_COMPENSATION,
            compensation_interval=10,
        )
        OvertimeFixedLine.objects.create(
            overtime_rule=fixed,
            day_type=OvertimeDayType.WORKDAY,
            amount=25,
        )
        fixed = with_overtime_rule_details(OvertimeRule.objects.all()).get(pk=fixed.pk)
        fixed_snapshot = build_overtime_rule_policy_snapshot(fixed)
        self.assertEqual(
            compensation_amount(Decimal("0.5"), OvertimeDayType.WORKDAY, fixed_snapshot),
            Decimal("75.0"),
        )

        flat = self._rule(name="Flat Rule", compensation_method=OvertimeRule.CompensationMethod.FLAT_RATE)
        OvertimeFlatLine.objects.create(
            overtime_rule=flat,
            day_type=OvertimeDayType.PUBLIC_HOLIDAY,
            amount=200,
        )
        flat = with_overtime_rule_details(OvertimeRule.objects.all()).get(pk=flat.pk)
        self.assertEqual(
            compensation_amount(
                Decimal("10"),
                OvertimeDayType.PUBLIC_HOLIDAY,
                build_overtime_rule_policy_snapshot(flat),
            ),
            Decimal("200.0"),
        )

    def test_work_pattern_enforces_company_and_protects_used_rule(self):
        rule = self._rule()
        calendar = WorkingCalendar.objects.create(
            company=self.company,
            code="CAL",
            name="Calendar",
        )
        pattern = WorkPattern(
            company=self.company,
            calendar=calendar,
            overtime_rule=rule,
            code="PAT",
            name="Pattern",
            pattern="D,D,D,D,D,R,R",
        )
        pattern.full_clean()
        pattern.save()
        with self.assertRaisesMessage(ValidationError, "linked to a Work Pattern"):
            rule.delete()

        other = Company.objects.create(code="OT-B", name="Other Company")
        other_rule = OvertimeRule.objects.create(company=other, name="Other Rule")
        pattern.overtime_rule = other_rule
        with self.assertRaisesMessage(ValidationError, "must belong"):
            pattern.full_clean()


class OvertimeRuleWorkspaceTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.company = Company.objects.create(code="OT-W", name="Workspace Company")
        cls.other_company = Company.objects.create(code="OT-X", name="Hidden Company")
        cls.superuser = User.objects.create_superuser(
            username="overtime-admin",
            password="test-password-123",
            email="overtime-admin@example.test",
        )
        ensure_hr_roles()

    def setUp(self):
        self.client.force_login(self.superuser)
        session = self.client.session
        switch_context(
            self.superuser,
            session,
            self.company.pk,
            self.company.branches.get(is_main=True).pk,
        )
        session.save()

    @staticmethod
    def _management(prefix, total=0, initial=0):
        return {
            f"{prefix}-TOTAL_FORMS": str(total),
            f"{prefix}-INITIAL_FORMS": str(initial),
            f"{prefix}-MIN_NUM_FORMS": "0",
            f"{prefix}-MAX_NUM_FORMS": "100",
        }

    def _post_data(self, *, name="Workspace Rule", rate_total=1):
        data = {
            "name": name,
            "code": "OT-WS",
            "company": str(self.company.pk),
            "organization_branch": str(self.company.branches.get(is_main=True).pk),
            "minimum_time": "30",
            "compensation_method": OvertimeRule.CompensationMethod.RATE_BASED,
            "compensation_interval": "10",
            "active": "on",
            "deduct_break_from_ot": "on",
            "ot_max_daily": "0",
            "ot_max_weekly": "0",
            "ot_max_monthly": "0",
            **self._management("rate", rate_total),
            **self._management("fixed"),
            **self._management("flat"),
            **self._management("rounding"),
            **self._management("break"),
            **self._management("meal"),
        }
        if rate_total:
            data.update(
                {
                    "rate-0-sequence": "10",
                    "rate-0-name": "First hour",
                    "rate-0-day_type": OvertimeDayType.WORKDAY,
                    "rate-0-hour_to": "1",
                    "rate-0-multiplier": "1.5",
                }
            )
        return data

    def test_create_and_edit_workspace_persist_complete_configuration_atomically(self):
        response = self.client.get("/app/overtime-rules/new/")
        self.assertEqual(response.status_code, 200)
        self.assertTemplateUsed(response, "hr/overtime_rule_form.html")
        self.assertContains(response, "Rate Tiers")
        self.assertContains(response, "Fixed Compensation")
        self.assertContains(response, "Overtime Meal")

        response = self.client.post("/app/overtime-rules/new/", self._post_data())
        self.assertEqual(response.status_code, 302)
        rule = OvertimeRule.objects.get(name="Workspace Rule")
        self.assertEqual(rule.rate_tiers.count(), 1)

        data = self._post_data(rate_total=1)
        tier = rule.rate_tiers.get()
        data.update(
            {
                "rate-INITIAL_FORMS": "1",
                "rate-0-id": str(tier.pk),
                "use_overtime_rounding": "on",
                "rounding-TOTAL_FORMS": "1",
                "rounding-0-sequence": "10",
                "rounding-0-minute_from": "30",
                "rounding-0-minute_to": "59",
                "rounding-0-rounded_to": "1",
                "use_overtime_break": "on",
                "break-TOTAL_FORMS": "1",
                "break-0-min_hours": "2",
                "break-0-break_duration": "30",
                "use_overtime_meal": "on",
                "meal-TOTAL_FORMS": "2",
                "meal-0-min_hours": "2",
                "meal-0-allowance_amount": "50",
                "meal-1-min_hours": "4",
                "meal-1-allowance_amount": "100",
                "use_ot_limitation": "on",
                "ot_max_daily": "4",
                "ot_max_weekly": "18",
                "ot_max_monthly": "0",
            }
        )
        response = self.client.post(f"/app/overtime-rules/{rule.pk}/edit/", data)
        self.assertEqual(response.status_code, 302)
        rule.refresh_from_db()
        self.assertTrue(rule.use_overtime_meal)
        self.assertEqual(rule.rounding_tiers.count(), 1)
        self.assertEqual(rule.break_tiers.count(), 1)
        self.assertEqual(rule.meal_tiers.count(), 2)

    def test_invalid_optional_configuration_rolls_back_parent_and_details(self):
        data = self._post_data(name="Invalid Rule")
        data["use_overtime_meal"] = "on"
        response = self.client.post("/app/overtime-rules/new/", data)
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "positive allowance")
        self.assertFalse(OvertimeRule.objects.filter(name="Invalid Rule").exists())

    def test_forged_detail_id_cannot_be_moved_between_rules(self):
        first = OvertimeRule.objects.create(company=self.company, name="First")
        second = OvertimeRule.objects.create(company=self.company, name="Second")
        foreign_tier = OvertimeRuleTier.objects.create(
            overtime_rule=first,
            name="Foreign",
            day_type=OvertimeDayType.WORKDAY,
            hour_to=1,
            multiplier=1,
        )
        data = self._post_data(name="Second")
        data.update({"rate-INITIAL_FORMS": "1", "rate-0-id": str(foreign_tier.pk)})
        response = self.client.post(f"/app/overtime-rules/{second.pk}/edit/", data)
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "belongs to another record")
        foreign_tier.refresh_from_db()
        self.assertEqual(foreign_tier.overtime_rule_id, first.pk)

    def test_supervisor_and_user_have_read_only_company_scoped_access(self):
        visible = OvertimeRule.objects.create(company=self.company, name="Visible Rule")
        hidden = OvertimeRule.objects.create(company=self.other_company, name="Hidden Rule")
        for index, group_name in enumerate((HR_SUPERVISOR, HR_USER), start=1):
            user = User.objects.create_user(username=f"ot-read-{index}", password="test")
            group = Group.objects.get(name=group_name)
            user.groups.add(group)
            Employee.objects.create(
                company=self.company,
                employee_id=f"OT-READ-{index}",
                name=f"Reader {index}",
                user=user,
            )
            self.client.force_login(user)
            session = self.client.session
            switch_context(
                user,
                session,
                self.company.pk,
                self.company.branches.get(is_main=True).pk,
            )
            session.save()
            response = self.client.get("/app/overtime-rules/")
            self.assertEqual(response.status_code, 200)
            self.assertContains(response, visible.name)
            self.assertNotContains(response, hidden.name)
            response = self.client.get(f"/app/overtime-rules/{visible.pk}/edit/")
            self.assertEqual(response.status_code, 200)
            self.assertContains(response, "View Overtime Rule")
            self.assertNotContains(response, "Add row")
            self.assertNotContains(response, "rate-0-name")
            original_name = visible.name
            response = self.client.post(
                f"/app/overtime-rules/{visible.pk}/edit/",
                self._post_data(name="Forged Change"),
            )
            self.assertEqual(response.status_code, 200)
            visible.refresh_from_db()
            self.assertEqual(visible.name, original_name)
            response = self.client.get("/app/overtime-rules/new/")
            self.assertEqual(response.status_code, 302)

    def test_authorized_user_can_archive_and_restore_rule(self):
        rule = OvertimeRule.objects.create(company=self.company, name="Archive Me")
        response = self.client.post(
            f"/app/overtime-rules/{rule.pk}/edit/",
            {"command": "archive"},
        )
        self.assertRedirects(response, "/app/overtime-rules/?state=archived")
        rule.refresh_from_db()
        self.assertFalse(rule.active)
        active_list = self.client.get("/app/overtime-rules/")
        self.assertEqual(active_list.context["page"].paginator.per_page, 80)
        self.assertNotContains(active_list, rule.name)
        self.assertContains(self.client.get("/app/overtime-rules/?state=archived"), rule.name)

        response = self.client.post(
            f"/app/overtime-rules/{rule.pk}/edit/",
            {"command": "restore"},
        )
        self.assertRedirects(response, "/app/overtime-rules/?state=active")
        rule.refresh_from_db()
        self.assertTrue(rule.active)

    def test_edit_query_count_is_constant_for_two_and_twelve_rate_tiers(self):
        def make_rule(name, count):
            rule = OvertimeRule.objects.create(company=self.company, name=name)
            OvertimeRuleTier.objects.bulk_create(
                [
                    OvertimeRuleTier(
                        overtime_rule=rule,
                        sequence=index * 10,
                        name=f"Tier {index}",
                        day_type=OvertimeDayType.WORKDAY,
                        hour_from=index - 1,
                        hour_to=index,
                        multiplier=1,
                    )
                    for index in range(1, count + 1)
                ]
            )
            return rule

        small = make_rule("Small", 2)
        large = make_rule("Large", 12)
        with CaptureQueriesContext(connection) as small_queries:
            small_response = self.client.get(f"/app/overtime-rules/{small.pk}/edit/")
        with CaptureQueriesContext(connection) as large_queries:
            large_response = self.client.get(f"/app/overtime-rules/{large.pk}/edit/")
        self.assertEqual(small_response.status_code, 200)
        self.assertEqual(large_response.status_code, 200)
        self.assertEqual(len(small_queries), 31)
        self.assertEqual(len(small_queries), len(large_queries))

    def test_manager_can_create_rule_while_invalid_company_is_rejected(self):
        manager = User.objects.create_user(username="ot-manager", password="test")
        manager.groups.add(Group.objects.get(name=HR_MANAGER))
        Employee.objects.create(
            company=self.company,
            employee_id="OT-MANAGER",
            name="Overtime Manager",
            user=manager,
        )
        self.client.force_login(manager)
        session = self.client.session
        switch_context(
            manager,
            session,
            self.company.pk,
            self.company.branches.get(is_main=True).pk,
        )
        session.save()
        data = self._post_data(name="Manager Rule")
        data["company"] = str(self.other_company.pk)
        response = self.client.post("/app/overtime-rules/new/", data)
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "bukan salah satu dari pilihan yang tersedia")
        self.assertFalse(OvertimeRule.objects.filter(name="Manager Rule").exists())

        data["company"] = str(self.company.pk)
        response = self.client.post("/app/overtime-rules/new/", data)
        self.assertEqual(response.status_code, 302)
        self.assertTrue(OvertimeRule.objects.filter(name="Manager Rule", company=self.company).exists())
