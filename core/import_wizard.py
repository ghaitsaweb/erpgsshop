"""Generic preview-first import wizard infrastructure for ERP GS Shop.

Modules register only their import contract: access, company scope, template
rows, validation, preview mapping, and transactional apply behavior. The
wizard lifecycle, cache boundary, upload limits, modal rendering, and
confirmation flow stay in core.
"""

import hashlib
from dataclasses import dataclass
from typing import Callable

from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.cache import cache
from django.core.exceptions import PermissionDenied, ValidationError
from django.shortcuts import redirect, render
from django.urls import reverse
from django.views.decorators.http import require_http_methods

from .pivots import rows_xlsx_response


@dataclass(frozen=True)
class ImportWizardSpec:
    key: str
    label: str
    headers: tuple[str, ...]
    sheet_name: str
    access_check: Callable
    company_resolver: Callable
    template_rows: Callable
    validator: Callable
    preview_rows: Callable
    apply_import: Callable
    template_response: Callable | None = None
    max_compressed_bytes: int = 10 * 1024 * 1024
    cache_timeout: int = 900
    wizard_kicker: str = "ERP GS Shop · Import"
    wizard_description: str = "Download the approved template, validate the complete workbook, then confirm the import."


_IMPORT_WIZARDS = {}


def register_import_wizard(spec):
    if not isinstance(spec, ImportWizardSpec):
        raise TypeError("Import wizard registrations must use ImportWizardSpec.")
    if not spec.key:
        raise ValueError("Import wizard key is required.")
    existing = _IMPORT_WIZARDS.get(spec.key)
    if existing is not None and existing != spec:
        raise ValueError(f"Import wizard key is already registered: {spec.key!r}.")
    _IMPORT_WIZARDS[spec.key] = spec


def get_import_wizard(key):
    try:
        return _IMPORT_WIZARDS[key]
    except KeyError as exc:
        raise ValidationError("Unsupported import wizard.") from exc


def _cache_key(spec, request, company, digest):
    return f"import-wizard:{spec.key}:{request.user.pk}:{company.pk}:{digest}"


@login_required
@require_http_methods(["GET", "POST"])
def import_wizard_view(request, key):
    spec = get_import_wizard(key)
    if not spec.access_check(request.user):
        raise PermissionDenied("You are not allowed to use this import wizard.")
    company = spec.company_resolver(request)
    if company is None:
        raise PermissionDenied("No active company is available for this import.")

    modal = request.GET.get("modal") == "1"
    if request.GET.get("template") == "1":
        include_example = request.GET.get("example") == "1"
        if spec.template_response is not None:
            return spec.template_response(company, include_example=include_example)
        return rows_xlsx_response(
            f"{spec.key}-{'example' if include_example else 'template'}",
            spec.template_rows(company, include_example=include_example),
            sheet_name=spec.sheet_name,
        )

    errors = []
    preview = None
    if request.method == "POST" and request.POST.get("confirm") == "1":
        digest = request.POST.get("digest", "").strip()
        payload = cache.get(_cache_key(spec, request, company, digest))
        if not payload:
            errors = ["The validated workbook expired; upload and validate it again."]
        else:
            try:
                result = spec.apply_import(company, payload)
            except ValidationError as exc:
                errors = exc.messages
            else:
                cache.delete(_cache_key(spec, request, company, digest))
                messages.success(
                    request,
                    f"{spec.label} import completed: {result['created']} created, {result['updated']} updated.",
                )
                target = reverse("core_import_wizard", kwargs={"key": spec.key})
                return redirect(f"{target}?modal=1" if modal else target)
    elif request.method == "POST":
        upload = request.FILES.get("workbook")
        if upload is None or not upload.name.lower().endswith(".xlsx"):
            errors = ["Select an XLSX workbook to validate."]
        else:
            content = upload.read(spec.max_compressed_bytes + 1)
            if len(content) > spec.max_compressed_bytes:
                errors = [f"The workbook exceeds the {spec.max_compressed_bytes // (1024 * 1024)} MB compressed size limit."]
            else:
                try:
                    payload = spec.validator(company, content)
                except ValidationError as exc:
                    errors = exc.messages
                else:
                    digest = hashlib.sha256(content).hexdigest()
                    cache.set(_cache_key(spec, request, company, digest), payload, timeout=spec.cache_timeout)
                    preview = {
                        "digest": digest,
                        "rows": spec.preview_rows(payload)[:100],
                        "count": payload.get("count", len(payload.get("rows") or [])),
                        "create_count": payload.get("create_count", 0),
                        "update_count": payload.get("update_count", 0),
                        "has_more": payload.get("count", len(payload.get("rows") or [])) > 100,
                    }

    context = {
        "label": spec.label,
        "company": company,
        "headers": spec.headers,
        "sheet_name": spec.sheet_name,
        "template_url": f"{request.path}?template=1",
        "example_template_url": f"{request.path}?template=1&example=1",
        "wizard_action_url": f"{request.path}?modal=1" if modal else request.path,
        "wizard_kicker": spec.wizard_kicker,
        "wizard_description": spec.wizard_description,
        "preview": preview,
        "errors": errors,
    }
    template_name = "core/_import_wizard.html" if modal else "core/import_wizard.html"
    return render(request, template_name, context, status=400 if errors else 200)
