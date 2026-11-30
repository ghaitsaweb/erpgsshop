from django.contrib.auth import get_user_model
from django.contrib.auth.models import Group, Permission
from django.contrib.contenttypes.models import ContentType
from django.test import SimpleTestCase, TestCase

from core.models import Product

from .models import ERPApp
from .workspaces import (
    APP_MENU_GROUPS,
    APP_WORKSPACES,
    ENTITY_APP_MAP,
    ENTITY_MENU_LABELS,
    app_menu_groups,
    register_workspace_group,
)


class WorkspaceGroupRegistrationTests(SimpleTestCase):
    def test_nested_module_group_registration_is_isolated_and_idempotent(self):
        app_slug = "workspace-registration-test"
        entity = "workspace-registration-entity"
        source_items = [
            {
                "label": "Manage",
                "children": [{"label": "Records", "entity": entity}],
            }
        ]
        try:
            for _attempt in range(2):
                register_workspace_group(
                    app_slug,
                    group_label="Module Records",
                    group_icon="M",
                    items=source_items,
                    replace=True,
                )

            groups = app_menu_groups(app_slug)
            self.assertEqual([group["label"] for group in groups], ["Module Records"])
            self.assertEqual(groups[0]["items"][0]["children"][0]["entity"], entity)
            self.assertEqual(APP_WORKSPACES[app_slug]["entities"], [entity])
            self.assertEqual(ENTITY_APP_MAP[entity], app_slug)

            groups[0]["items"][0]["children"][0]["label"] = "Rendered copy"
            self.assertEqual(source_items[0]["children"][0]["label"], "Records")
        finally:
            APP_MENU_GROUPS.pop(app_slug, None)
            APP_WORKSPACES.pop(app_slug, None)
            ENTITY_APP_MAP.pop(entity, None)
            ENTITY_MENU_LABELS.pop(entity, None)


class ApplicationGroupAccessTests(TestCase):
    def setUp(self):
        self.app, _created = ERPApp.objects.update_or_create(
            slug="product",
            defaults={
                "name": "Catalog Test",
                "category": "Operations",
                "summary": "Test catalog access.",
                "enabled": True,
                "status": ERPApp.Status.STABLE,
            },
        )
        self.user = get_user_model().objects.create_user(username="no-group-user", password="safe-test-password")

    def test_user_without_group_cannot_see_or_open_application(self):
        self.client.force_login(self.user)

        app_manager = self.client.get("/apps/")
        self.assertRedirects(app_manager, "/dashboard/")
        workspace = self.client.get("/apps/product/")
        self.assertRedirects(workspace, "/dashboard/")

    def test_group_permission_exposes_matching_application(self):
        group = Group.objects.create(name="Catalog User")
        group.permissions.add(
            Permission.objects.get(
                content_type=ContentType.objects.get_for_model(Product),
                codename="view_product",
            )
        )
        self.user.groups.add(group)
        self.client.force_login(self.user)

        dashboard = self.client.get("/dashboard/")
        self.assertContains(dashboard, "Catalog Test")
        self.assertNotContains(dashboard, "Manage applications")
        workspace = self.client.get("/apps/product/")
        self.assertEqual(workspace.status_code, 200)

    def test_only_superuser_can_open_application_manager(self):
        admin = get_user_model().objects.create_superuser(
            username="catalog-admin",
            email="catalog-admin@example.com",
            password="safe-test-password",
        )
        self.client.force_login(admin)

        response = self.client.get("/apps/")

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Catalog Test")

    def test_operational_application_workspace_redirects_to_its_dashboard(self):
        ERPApp.objects.update_or_create(
            slug="inventory",
            defaults={
                "name": "Inventory",
                "category": "Operations",
                "summary": "Inventory operations.",
                "enabled": True,
                "status": ERPApp.Status.STABLE,
            },
        )
        admin = get_user_model().objects.create_superuser(
            username="inventory-launch-admin",
            email="inventory-launch@example.com",
            password="safe-test-password",
        )
        self.client.force_login(admin)

        response = self.client.get("/apps/inventory/")

        self.assertRedirects(
            response,
            "/apps/inventory/feature/dashboard/",
            fetch_redirect_response=False,
        )
