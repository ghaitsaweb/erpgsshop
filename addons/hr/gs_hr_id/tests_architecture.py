import ast
import json
import re
from tempfile import TemporaryDirectory
from pathlib import Path

from django.apps import apps
from django.conf import settings
from django.test import SimpleTestCase


class IndonesiaPayrollModuleBoundaryTests(SimpleTestCase):
    LOCALIZATION_TOKEN = re.compile(
        r"indonesia|gs_hr_id|pph\s*21|pph21|ptkp|ter_rate|previous_employer",
        re.IGNORECASE,
    )

    @staticmethod
    def _core_payroll_files(project_root):
        files = list((project_root / "modules/hr").glob("payroll*.py"))
        files.extend((project_root / "templates/hr").glob("payroll*.html"))
        files.extend((project_root / "static/css").glob("payroll*.css"))
        files.extend((project_root / "static/js").glob("payroll*.js"))
        files.append(project_root / "modules/hr/access.py")
        files.append(project_root / "core/entity_detail_extensions.py")
        return sorted(set(files))

    def test_core_payroll_integration_surface_is_country_neutral(self):
        project_root = Path(settings.BASE_DIR)
        leaked = {}
        for path in self._core_payroll_files(project_root):
            text = path.read_text(encoding="utf-8")
            matches = sorted(set(match.group(0) for match in self.LOCALIZATION_TOKEN.finditer(text)))
            if matches:
                leaked[str(path.relative_to(project_root))] = matches
        self.assertEqual(leaked, {})

    def test_hr_core_does_not_import_optional_addons(self):
        project_root = Path(settings.BASE_DIR)
        leaked = {}
        for path in sorted((project_root / "modules/hr").rglob("*.py")):
            relative_path = path.relative_to(project_root)
            if "migrations" in relative_path.parts or path.name.startswith("tests"):
                continue
            tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(relative_path))
            imports = []
            for node in ast.walk(tree):
                if isinstance(node, ast.Import):
                    imports.extend(alias.name for alias in node.names if alias.name.startswith("addons."))
                elif isinstance(node, ast.ImportFrom) and (node.module or "").startswith("addons."):
                    imports.append(node.module)
            if imports:
                leaked[str(relative_path)] = sorted(set(imports))
        self.assertEqual(leaked, {})

    def test_localization_models_are_owned_by_gs_hr_id(self):
        config = apps.get_app_config("gs_hr_id")
        self.assertGreater(len(list(config.get_models())), 0)
        self.assertTrue(all(model._meta.app_label == "gs_hr_id" for model in config.get_models()))

    def test_access_registration_comes_from_the_addon_entity_catalog(self):
        from modules.hr.access import HR_ACCESS_EXTENSIONS

        from .entity_config import ENTITY_CONFIG

        definition = HR_ACCESS_EXTENSIONS["gs_hr_id"]
        self.assertEqual(
            definition["payroll_entities"],
            frozenset(set(ENTITY_CONFIG) - {"indonesia-ptkp-change-statuses"}),
        )
        self.assertEqual(definition["scoped_entities"], frozenset(ENTITY_CONFIG))
        self.assertEqual(
            definition["self_service_entities"],
            frozenset(
                {
                    "indonesia-ptkp-change-statuses",
                    "indonesia-tax-ptkp-daily",
                }
            ),
        )
        self.assertEqual(
            definition["self_deletable_entities"],
            frozenset({"indonesia-ptkp-change-statuses"}),
        )
        self.assertTrue(
            {"taxfacility", "taxdocument", "taxobjectcode", "taxptkpdaily"}.issubset(
                definition["global_models"]
            )
        )

    def test_disabled_manifest_is_not_installed_or_routed_but_remains_catalogued(self):
        from modules.apphub.discovery import (
            discover_app_catalog,
            discover_django_apps,
            discover_urlconfs,
        )

        with TemporaryDirectory() as temporary_root:
            addon = Path(temporary_root) / "gs-hr-id-disabled"
            addon.mkdir()
            manifest = {
                "slug": "gs-hr-id-disabled",
                "name": "GS HR Indonesia Disabled Fixture",
                "category": "People Add-ons",
                "summary": "Disabled add-on discovery fixture.",
                "enabled": False,
                "django_app": "fixtures.gs_hr_id_disabled.apps.Config",
                "urlconf": "fixtures.gs_hr_id_disabled.urls",
            }
            (addon / "manifest.json").write_text(json.dumps(manifest), encoding="utf-8")

            self.assertEqual(discover_django_apps(paths=[Path(temporary_root)]), [])
            self.assertEqual(discover_urlconfs(paths=[Path(temporary_root)]), [])
            definition = next(
                row
                for row in discover_app_catalog(paths=[Path(temporary_root)])
                if row["slug"] == manifest["slug"]
            )
            self.assertFalse(definition["enabled"])

            manifest["enabled"] = True
            (addon / "manifest.json").write_text(json.dumps(manifest), encoding="utf-8")
            self.assertEqual(
                discover_django_apps(paths=[Path(temporary_root)]),
                [manifest["django_app"]],
            )
            self.assertEqual(
                discover_urlconfs(paths=[Path(temporary_root)]),
                [manifest["urlconf"]],
            )
