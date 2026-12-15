from importlib import import_module
from decimal import Decimal

from django.apps import apps
from django.contrib.auth import get_user_model
from django.contrib.auth.models import Group, Permission
from django.core.exceptions import ValidationError
from django.test import TestCase
from django.urls import reverse

from modules.apphub.access import meets_menu_group_requirement
from modules.apphub.workspaces import app_menu_groups, iter_menu_items

from .models import TaxPTKPDaily
from .security import HR_INDONESIA_AUTHORITY_GROUPS, ensure_hr_indonesia_roles


ENTITY = "indonesia-tax-ptkp-daily"


class PTKPDailyParityTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        migration = import_module(
            "addons.hr.gs_hr_id.migrations.0005_indonesia_payroll_tax_master_data"
        )
        migration.seed_indonesia_payroll_tax_masters(apps, _schema_editor=None)
        ensure_hr_indonesia_roles()

        user_model = get_user_model()
        cls.users = {}
        for index, group_name in enumerate(
            (*HR_INDONESIA_AUTHORITY_GROUPS, "HR Supervisor", "HR User")
        ):
            user = user_model.objects.create_user(
                username=f"ptkp-daily-{index}",
                password="safe-test-password",
            )
            user.groups.add(Group.objects.get(name=group_name))
            cls.users[group_name] = user

    def test_seed_matches_hmx_exactly_and_replays_idempotently(self):
        expected = [
            (
                450000,
                Decimal("0.00"),
                Decimal("450000.00"),
                Decimal("0.00"),
                Decimal("0.00"),
                True,
            ),
            (
                450000,
                Decimal("450001.00"),
                Decimal("2500000.00"),
                Decimal("0.50"),
                Decimal("0.50"),
                True,
            ),
        ]
        fields = (
            "daily_income_ptkp",
            "cumulative_income_start",
            "cumulative_income_end",
            "tax_rate",
            "tax_penalty_rate",
            "active",
        )
        before = list(TaxPTKPDaily.objects.order_by("cumulative_income_start").values_list(*fields))

        self.assertEqual(before, expected)
        migration = import_module(
            "addons.hr.gs_hr_id.migrations.0005_indonesia_payroll_tax_master_data"
        )
        migration.seed_indonesia_payroll_tax_masters(apps, _schema_editor=None)

        self.assertEqual(
            list(TaxPTKPDaily.objects.order_by("cumulative_income_start").values_list(*fields)),
            expected,
        )

    def test_active_ranges_reject_overlap_but_ignore_archived_rows(self):
        archived = TaxPTKPDaily.objects.create(
            daily_income_ptkp=450000,
            cumulative_income_start=Decimal("3000000"),
            cumulative_income_end=Decimal("3500000"),
            tax_rate=Decimal("1"),
            tax_penalty_rate=Decimal("1"),
            active=False,
        )
        active = TaxPTKPDaily.objects.create(
            daily_income_ptkp=450000,
            cumulative_income_start=Decimal("3250000"),
            cumulative_income_end=Decimal("3750000"),
            tax_rate=Decimal("1"),
            tax_penalty_rate=Decimal("1"),
        )
        self.assertIsNotNone(active.pk)

        archived.active = True
        with self.assertRaisesMessage(ValidationError, "overlaps with existing record"):
            archived.save()

        with self.assertRaisesMessage(ValidationError, "overlaps with existing record"):
            TaxPTKPDaily.objects.create(
                daily_income_ptkp=450000,
                cumulative_income_start=Decimal("3750000"),
                cumulative_income_end=Decimal("4000000"),
                tax_rate=Decimal("1"),
                tax_penalty_rate=Decimal("1"),
            )

    def test_hmx_role_permissions_are_read_only_and_self_service_has_no_menu(self):
        actions = ("add", "change", "delete", "view")
        for group_name in HR_INDONESIA_AUTHORITY_GROUPS:
            user = self.users[group_name]
            self.assertTrue(user.has_perm("gs_hr_id.view_taxptkpdaily"))
            for action in actions[:-1]:
                self.assertFalse(
                    user.has_perm(f"gs_hr_id.{action}_taxptkpdaily"),
                    f"{group_name} unexpectedly has {action} access",
                )

        hr_user = self.users["HR User"]
        self.assertTrue(hr_user.has_perm("gs_hr_id.view_taxptkpdaily"))
        self.assertFalse(self.users["HR Supervisor"].has_perm("gs_hr_id.view_taxptkpdaily"))

        item = next(
            item
            for group in app_menu_groups("hr")
            for item in iter_menu_items(group["items"])
            if item.get("entity") == ENTITY
        )
        self.assertTrue(meets_menu_group_requirement(self.users["HR Manager"], item))
        self.assertFalse(meets_menu_group_requirement(hr_user, item))

    def test_read_only_list_and_form_follow_hmx_view_modes(self):
        row = TaxPTKPDaily.objects.order_by("cumulative_income_start").first()
        self.client.force_login(self.users["Payroll Admin"])

        listing = self.client.get(reverse("entity_list", args=[ENTITY]))
        self.assertEqual(listing.status_code, 200)
        self.assertContains(listing, "450,000")
        self.assertEqual(listing.context["view_modes"], ("list", "form"))

        detail = self.client.get(reverse("entity_edit", args=[ENTITY, row.pk]))
        self.assertEqual(detail.status_code, 200)
        self.assertEqual(detail.context["mode"], "View")
        self.assertTrue(all(field.disabled for field in detail.context["form"].fields.values()))

        create = self.client.get(reverse("entity_create", args=[ENTITY]))
        self.assertRedirects(create, reverse("entity_list", args=[ENTITY]))
        delete = self.client.post(reverse("entity_delete", args=[ENTITY, row.pk]))
        self.assertRedirects(delete, reverse("entity_list", args=[ENTITY]))
        self.assertTrue(TaxPTKPDaily.objects.filter(pk=row.pk).exists())

    def test_role_sync_removes_stale_daily_mutation_permissions(self):
        group = Group.objects.get(name="HR Manager")
        stale_permission = Permission.objects.get(
            content_type__app_label="gs_hr_id",
            codename="add_taxptkpdaily",
        )
        group.permissions.add(stale_permission)

        ensure_hr_indonesia_roles()

        self.assertFalse(group.permissions.filter(pk=stale_permission.pk).exists())

    def test_hr_user_can_open_direct_list_but_supervisor_cannot(self):
        self.client.force_login(self.users["HR User"])
        allowed = self.client.get(reverse("entity_list", args=[ENTITY]))
        self.assertEqual(allowed.status_code, 200)

        self.client.force_login(self.users["HR Supervisor"])
        denied = self.client.get(reverse("entity_list", args=[ENTITY]))
        self.assertRedirects(denied, reverse("dashboard"))
