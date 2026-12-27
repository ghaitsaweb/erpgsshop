"""List-toolbar actions owned by the GS HR talent add-on."""

from django.urls import reverse

from modules.hr.access import FULL_HR_GROUPS


def _can_import_talent_catalog(user):
    return user.is_superuser or user.groups.filter(name__in=FULL_HR_GROUPS).exists()


def _talent_catalog_list_context(request, kind, _label):
    if not _can_import_talent_catalog(request.user):
        return {}
    return {
        "list_tools": [
            {
                "label": "Import",
                "href": f"{reverse('core_import_wizard', kwargs={'key': f'talent-{kind}'})}?modal=1",
                "modal": True,
            },
            {"label": "Export", "disabled": True, "note": "Coming soon"},
        ]
    }


def talent_kpi_list_context(request, _queryset):
    return _talent_catalog_list_context(request, "kpi-library", "Import")


def talent_kpi_template_list_context(request, _queryset):
    if not _can_import_talent_catalog(request.user):
        return {}
    return {
        "list_tools": [
            {
                "label": "Import",
                "href": f"{reverse('core_import_wizard', kwargs={'key': 'talent-kpi-template'})}?modal=1",
                "modal": True,
            },
            {"label": "Export", "disabled": True, "note": "Coming soon"},
        ]
    }


def talent_job_position_template_assignment_list_context(request, _queryset):
    if not _can_import_talent_catalog(request.user):
        return {}
    return {
        "list_tools": [
            {
                "label": "Import Assignments",
                "href": f"{reverse('core_import_wizard', kwargs={'key': 'talent-job-position-template-assignments'})}?modal=1",
                "modal": True,
            },
            {"label": "Export", "disabled": True, "note": "Coming soon"},
        ]
    }


def talent_competency_list_context(request, _queryset):
    return _talent_catalog_list_context(request, "competency", "Import")


def talent_competency_template_list_context(request, _queryset):
    if not _can_import_talent_catalog(request.user):
        return {}
    return {
        "list_tools": [
            {
                "label": "Import",
                "href": f"{reverse('core_import_wizard', kwargs={'key': 'talent-competency-template'})}?modal=1",
                "modal": True,
            },
            {"label": "Export", "disabled": True, "note": "Coming soon"},
        ]
    }


def talent_questionnaire_list_context(request, _queryset):
    if not _can_import_talent_catalog(request.user):
        return {}
    return {
        "list_tools": [
            {
                "label": "Import",
                "href": f"{reverse('core_import_wizard', kwargs={'key': 'talent-questionnaire'})}?modal=1",
                "modal": True,
            },
            {"label": "Export", "disabled": True, "note": "Coming soon"},
        ]
    }


def talent_questionnaire_template_list_context(request, _queryset):
    if not _can_import_talent_catalog(request.user):
        return {}
    return {
        "list_tools": [
            {
                "label": "Import",
                "href": f"{reverse('core_import_wizard', kwargs={'key': 'talent-questionnaire-template'})}?modal=1",
                "modal": True,
            },
            {"label": "Export", "disabled": True, "note": "Coming soon"},
        ]
    }


def talent_performance_cycle_list_context(request, _queryset):
    if not _can_import_talent_catalog(request.user):
        return {}
    return {
        "list_tools": [
            {
                "label": "Import",
                "href": f"{reverse('core_import_wizard', kwargs={'key': 'talent-performance-cycle'})}?modal=1",
                "modal": True,
            },
            {"label": "Export", "disabled": True, "note": "Coming soon"},
        ]
    }


def talent_performance_goal_list_context(request, _queryset):
    if not _can_import_talent_catalog(request.user):
        return {}
    return {
        "list_tools": [
            {
                "label": "Import",
                "href": f"{reverse('core_import_wizard', kwargs={'key': 'talent-performance-goal'})}?modal=1",
                "modal": True,
            },
            {"label": "Export", "disabled": True, "note": "Coming soon"},
        ]
    }


def talent_performance_review_list_context(request, _queryset):
    if not _can_import_talent_catalog(request.user):
        return {}
    return {
        "list_tools": [
            {
                "label": "Import",
                "href": f"{reverse('core_import_wizard', kwargs={'key': 'talent-performance-review'})}?modal=1",
                "modal": True,
            },
            {"label": "Export", "disabled": True, "note": "Coming soon"},
        ]
    }


def talent_feedback_request_list_context(request, _queryset):
    if not _can_import_talent_catalog(request.user):
        return {}
    return {
        "list_tools": [
            {
                "label": "Import",
                "href": f"{reverse('core_import_wizard', kwargs={'key': 'talent-feedback-request'})}?modal=1",
                "modal": True,
            },
            {"label": "Export", "disabled": True, "note": "Coming soon"},
        ]
    }
