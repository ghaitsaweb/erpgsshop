from types import SimpleNamespace
from unittest.mock import patch

from django.core.exceptions import ImproperlyConfigured
from django.test import SimpleTestCase

from . import payroll_hooks, payroll_ui_extensions


class PayrollHookRegistryTests(SimpleTestCase):
    def test_exclusive_hook_is_idempotent_and_rejects_a_second_owner(self):
        callback = lambda: "ok"
        with patch.dict(payroll_hooks._HOOKS, {}, clear=True):
            payroll_hooks.register_payroll_hook("owner_a", "approve", callback)
            payroll_hooks.register_payroll_hook("owner_a", "approve", callback)

            self.assertEqual(payroll_hooks.run_payroll_hook("approve"), "ok")
            with self.assertRaises(ImproperlyConfigured):
                payroll_hooks.register_payroll_hook("owner_b", "approve", callback)

    def test_additive_hooks_run_by_sequence_then_owner(self):
        calls = []

        def callback(owner):
            def apply(_run, _employee_ids, result):
                calls.append(owner)
                return [*result, owner]

            return apply

        registry = payroll_hooks._EXTENSION_HOOKS["calculate_batch"]
        with patch.dict(registry, {}, clear=True):
            payroll_hooks.register_payroll_extension_hook(
                "owner_b", "calculate_batch", callback("owner_b"), sequence=20
            )
            payroll_hooks.register_payroll_extension_hook(
                "owner_a", "calculate_batch", callback("owner_a"), sequence=10
            )

            result = payroll_hooks.run_payroll_extension_hooks(
                "calculate_batch", object(), [1], []
            )

        self.assertEqual(calls, ["owner_a", "owner_b"])
        self.assertEqual(result, ["owner_a", "owner_b"])

    def test_additive_hook_rejects_changed_registration_for_same_owner(self):
        registry = payroll_hooks._EXTENSION_HOOKS["pre_preview"]
        with patch.dict(registry, {}, clear=True):
            payroll_hooks.register_payroll_extension_hook(
                "owner_a", "pre_preview", lambda _run: None
            )
            with self.assertRaises(ImproperlyConfigured):
                payroll_hooks.register_payroll_extension_hook(
                    "owner_a", "pre_preview", lambda _run: None
                )


class PayslipUIExtensionRegistryTests(SimpleTestCase):
    @staticmethod
    def _request(active_tab=""):
        return SimpleNamespace(GET={"tab": active_tab})

    def test_extensions_are_ordered_by_sequence_then_owner(self):
        registry = payroll_ui_extensions._PAYSLIP_UI_EXTENSIONS
        with patch.dict(registry, {}, clear=True):
            payroll_ui_extensions.register_payslip_ui_extension(
                "owner_b",
                sequence=20,
                context_provider=lambda *_args: {"show_b": True},
                tabs=({
                    "key": "tab-b",
                    "label": "B",
                    "template": "owner_b/tab.html",
                    "visibility_key": "show_b",
                },),
            )
            payroll_ui_extensions.register_payslip_ui_extension(
                "owner_a",
                sequence=10,
                context_provider=lambda *_args: {"show_a": True},
                tabs=({
                    "key": "tab-a",
                    "label": "A",
                    "template": "owner_a/tab.html",
                    "visibility_key": "show_a",
                },),
            )

            context = payroll_ui_extensions.payslip_ui_extension_context(
                self._request("tab-b"), object(), {"core_value": True}
            )

        self.assertEqual(
            [tab["key"] for tab in context["payroll_extension_tabs"]],
            ["tab-a", "tab-b"],
        )
        self.assertEqual(context["payroll_extension_active_template"], "owner_b/tab.html")

    def test_extension_cannot_overwrite_core_context(self):
        registry = payroll_ui_extensions._PAYSLIP_UI_EXTENSIONS
        with patch.dict(registry, {}, clear=True):
            payroll_ui_extensions.register_payslip_ui_extension(
                "owner_a",
                context_provider=lambda *_args: {"core_value": False},
                tabs=(),
            )
            with self.assertRaises(ImproperlyConfigured):
                payroll_ui_extensions.payslip_ui_extension_context(
                    self._request(), object(), {"core_value": True}
                )

    def test_two_extensions_cannot_register_the_same_tab_key(self):
        registry = payroll_ui_extensions._PAYSLIP_UI_EXTENSIONS
        with patch.dict(registry, {}, clear=True):
            for owner in ("owner_a", "owner_b"):
                payroll_ui_extensions.register_payslip_ui_extension(
                    owner,
                    context_provider=lambda *_args, owner=owner: {f"show_{owner}": True},
                    tabs=({
                        "key": "duplicate",
                        "label": owner,
                        "template": f"{owner}/tab.html",
                        "visibility_key": f"show_{owner}",
                    },),
                )
            with self.assertRaises(ImproperlyConfigured):
                payroll_ui_extensions.payslip_ui_extension_context(
                    self._request(), object(), {}
                )
