from django.contrib.auth.models import Group, Permission

from modules.hr.access import (
    HR_ADMINISTRATOR,
    HR_MANAGER,
    HR_SUPER_USER,
    HR_SUPERVISOR,
    HR_USER,
    PAYROLL_ADMIN,
)


HR_INDONESIA_AUTHORITY_GROUPS = (
    HR_SUPER_USER,
    HR_ADMINISTRATOR,
    HR_MANAGER,
    PAYROLL_ADMIN,
)
PTKP_CHANGE_GROUPS = (
    *HR_INDONESIA_AUTHORITY_GROUPS,
    HR_SUPERVISOR,
    HR_USER,
)


def ensure_hr_indonesia_roles(**_kwargs):
    indonesia_permissions = Permission.objects.filter(
        content_type__app_label="gs_hr_id",
    )
    ptkp_permissions = indonesia_permissions.filter(
        content_type__model="ptkpchangestatus",
        codename__in={
            "add_ptkpchangestatus",
            "change_ptkpchangestatus",
            "delete_ptkpchangestatus",
            "view_ptkpchangestatus",
        },
    )
    daily_mutation_codenames = {
        "add_taxptkpdaily",
        "change_taxptkpdaily",
        "delete_taxptkpdaily",
    }
    daily_permission_codenames = {
        *daily_mutation_codenames,
        "view_taxptkpdaily",
    }
    daily_permissions = tuple(
        indonesia_permissions.filter(
            content_type__model="taxptkpdaily",
            codename__in=daily_permission_codenames,
        ).order_by("pk")[: len(daily_permission_codenames)]
    )
    daily_view_permissions = tuple(
        permission
        for permission in daily_permissions
        if permission.codename == "view_taxptkpdaily"
    )
    daily_mutation_permissions = tuple(
        permission
        for permission in daily_permissions
        if permission.codename != "view_taxptkpdaily"
    )
    authority_permissions = tuple(
        indonesia_permissions.exclude(
            content_type__model="taxptkpdaily",
            codename__in=daily_mutation_codenames,
        )
        .order_by("pk")
        .iterator(chunk_size=100)
    )
    Group.objects.bulk_create(
        [Group(name=name) for name in PTKP_CHANGE_GROUPS],
        ignore_conflicts=True,
        batch_size=10,
    )
    groups = Group.objects.in_bulk(PTKP_CHANGE_GROUPS, field_name="name")
    for group_name in HR_INDONESIA_AUTHORITY_GROUPS:
        groups[group_name].permissions.add(*authority_permissions)
        groups[group_name].permissions.remove(*daily_mutation_permissions)
    groups[HR_SUPERVISOR].permissions.add(*ptkp_permissions)
    groups[HR_SUPERVISOR].permissions.remove(*daily_permissions)
    groups[HR_USER].permissions.add(*ptkp_permissions, *daily_view_permissions)
    groups[HR_USER].permissions.remove(*daily_mutation_permissions)
