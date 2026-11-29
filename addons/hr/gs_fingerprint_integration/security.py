from django.contrib.auth.models import Group, Permission

from modules.hr.access import HR_ADMINISTRATOR, HR_MANAGER, HR_SUPER_USER


def ensure_fingerprint_roles(**_kwargs):
    permissions = Permission.objects.filter(content_type__app_label="gs_fingerprint_integration")
    for group in Group.objects.filter(name__in={HR_SUPER_USER, HR_MANAGER, HR_ADMINISTRATOR}):
        group.permissions.add(*permissions)
