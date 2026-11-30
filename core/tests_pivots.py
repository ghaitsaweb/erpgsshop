from datetime import date

from django.core.exceptions import ImproperlyConfigured
from django.test import SimpleTestCase

from .pivots import (
    build_pivot_context,
    get_pivot_definition,
    register_pivot_definition,
    resolve_pivot_selection,
)


class PivotRegistryTests(SimpleTestCase):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        register_pivot_definition(
            "tests.base_sales",
            {
                "title": "Base Sales",
                "dimensions": [{"key": "branch", "label": "Branch"}],
                "measures": [
                    {"key": "amount", "label": "Amount", "format": "number"}
                ],
                "defaults": {
                    "rows": ("branch",),
                    "column": "month",
                    "measures": ("amount",),
                },
            },
            extends="core.periodic",
        )
        register_pivot_definition(
            "tests.sales_extension",
            {
                "title": "Extended Sales",
                "dimensions": [{"key": "salesperson", "label": "Salesperson"}],
                "measures": [
                    {"key": "amount", "label": "Net Amount"},
                    {"key": "orders", "label": "Orders", "format": "integer"},
                ],
                "defaults": {
                    "rows": ("branch", "salesperson"),
                    "measures": ("amount", "orders"),
                },
            },
            extends="tests.base_sales",
        )

    def test_addon_inherits_and_modifies_core_pivot_by_stable_key(self):
        definition = get_pivot_definition("tests.sales_extension")

        self.assertEqual(definition["extends"], "tests.base_sales")
        self.assertEqual(
            [item["key"] for item in definition["columns"]],
            ["month", "quarter", "year"],
        )
        self.assertEqual(
            [item["key"] for item in definition["dimensions"]],
            ["branch", "salesperson"],
        )
        self.assertEqual(definition["measures"][0]["label"], "Net Amount")
        self.assertEqual(definition["measures"][0]["format"], "number")

    def test_unknown_parent_is_rejected(self):
        with self.assertRaisesMessage(ImproperlyConfigured, "extends unknown"):
            register_pivot_definition(
                "tests.invalid_parent",
                {"title": "Invalid"},
                extends="tests.not_installed",
            )

    def test_generic_matrix_builds_inherited_hierarchy_periods_and_totals(self):
        selection = resolve_pivot_selection(
            "tests.sales_extension",
            {"period": "quarter", "measure": ["amount", "orders"]},
        )
        pivot = build_pivot_context(
            "tests.sales_extension",
            [
                {
                    "dimensions": {
                        "branch": {"key": "jkt", "label": "Jakarta"},
                        "salesperson": {"key": "ayu", "label": "Ayu"},
                    },
                    "period": date(2026, 1, 1),
                    "measures": {"amount": 125.5, "orders": 2},
                },
                {
                    "dimensions": {
                        "branch": {"key": "jkt", "label": "Jakarta"},
                        "salesperson": {"key": "ayu", "label": "Ayu"},
                    },
                    "period": date(2026, 4, 1),
                    "measures": {"amount": 74.5, "orders": 1},
                },
            ],
            selection,
        )

        self.assertEqual([period["label"] for period in pivot["periods"]], ["Q1 2026", "Q2 2026"])
        self.assertEqual([row["label"] for row in pivot["matrix_rows"]], ["Jakarta", "Ayu"])
        self.assertEqual(
            [total["display"] for total in pivot["matrix_rows"][1]["totals"]],
            ["200", "3"],
        )
