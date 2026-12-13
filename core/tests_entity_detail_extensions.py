from types import SimpleNamespace
from unittest.mock import patch

from django.core.exceptions import ImproperlyConfigured
from django.test import SimpleTestCase

from . import entity_detail_extensions


class EntityDetailExtensionRegistryTests(SimpleTestCase):
    def test_list_context_is_merged_by_sequence_then_owner(self):
        with patch.dict(entity_detail_extensions._ENTITY_DETAIL_EXTENSIONS, {}, clear=True):
            entity_detail_extensions.register_entity_detail_extension(
                "owner_b",
                "employees",
                lambda *_args: {"detail_sections": [{"title": "B", "rows": []}]},
                sequence=20,
            )
            entity_detail_extensions.register_entity_detail_extension(
                "owner_a",
                "employees",
                lambda *_args: {"detail_sections": [{"title": "A", "rows": []}]},
                sequence=10,
            )

            context = entity_detail_extensions.entity_detail_extension_context(
                SimpleNamespace(), "employees", object(), {}
            )

        self.assertEqual(
            [section["title"] for section in context["detail_sections"]],
            ["A", "B"],
        )

    def test_registration_is_idempotent_and_rejects_changed_owner_contract(self):
        provider = lambda *_args: {}
        with patch.dict(entity_detail_extensions._ENTITY_DETAIL_EXTENSIONS, {}, clear=True):
            entity_detail_extensions.register_entity_detail_extension(
                "owner_a", "employees", provider
            )
            entity_detail_extensions.register_entity_detail_extension(
                "owner_a", "employees", provider
            )
            with self.assertRaises(ImproperlyConfigured):
                entity_detail_extensions.register_entity_detail_extension(
                    "owner_a", "employees", lambda *_args: {}
                )

    def test_scalar_context_cannot_overwrite_existing_owner_context(self):
        with patch.dict(entity_detail_extensions._ENTITY_DETAIL_EXTENSIONS, {}, clear=True):
            entity_detail_extensions.register_entity_detail_extension(
                "owner_a", "employees", lambda *_args: {"employee_panel": "A"}
            )
            entity_detail_extensions.register_entity_detail_extension(
                "owner_b", "employees", lambda *_args: {"employee_panel": "B"}
            )
            with self.assertRaises(ImproperlyConfigured):
                entity_detail_extensions.entity_detail_extension_context(
                    SimpleNamespace(), "employees", object(), {}
                )
