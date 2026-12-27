from django.contrib.auth.decorators import login_required
from django.core.exceptions import PermissionDenied, ValidationError

from core.models import Company
from core.import_wizard import import_wizard_view
from modules.hr.access import FULL_HR_GROUPS
from modules.organization.context import access_scope, get_current_context

from .imports import IMPORT_CONFIG


def _is_import_operator(user):
    return user.is_superuser or user.groups.filter(name__in=FULL_HR_GROUPS).exists()


def _active_company(request):
    company_ids = access_scope(request.user)[0]
    context = get_current_context()
    requested = getattr(context, "company_id", None)
    if requested not in company_ids:
        requested = company_ids[0] if company_ids else None
    return Company.objects.filter(pk=requested, active=True).first()


def talent_catalog_import(request, kind):
    if kind not in IMPORT_CONFIG:
        raise ValidationError("Unsupported talent import type.")
    return import_wizard_view(request, f"talent-{kind}")
