from collections import OrderedDict
import csv

from django.contrib import messages
from django.contrib.auth import get_user_model
from django.contrib.auth.decorators import login_required
from django.core.exceptions import ValidationError
from django.core.management import CommandError, call_command
from django.db import DatabaseError, transaction
from django.db.models import Count, Q
from django.http import Http404, HttpResponse, HttpResponseNotAllowed, JsonResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.utils import timezone
from django.utils.http import url_has_allowed_host_and_scheme
from django.views.decorators.http import require_POST

from core.pivots import maybe_export_pivot

from .discovery import AddonManifestError
from .access import can_access_app, meets_menu_group_requirement
from .developer_mode import (
    DEVELOPER_ACTOR_SESSION_KEY,
    DEVELOPER_IMPERSONATED_SESSION_KEY,
    DEVELOPER_MODE_SESSION_KEY,
    begin_profile_switch,
    clear_developer_session,
    developer_mode_is_active,
    restore_actor_organization_context,
)
from .models import ERPApp
from .navigation import application_launch_url
from .upgrade import django_labels_for, execute_upgrade, pending_migration_plan, upgrade_target_apps
from .workspaces import (
    APP_WORKSPACES,
    app_menu_groups,
    filter_menu_items,
    find_menu_feature,
    hr_feature_definition,
)
from modules.construction.dashboard import build_construction_analytics
from modules.construction.access import scope_construction_queryset
from modules.construction.models import ConstructionTimesheetLine
from modules.construction.timesheet_export import XLSX_MIMETYPE, build_construction_timesheet_xlsx
from modules.organization.context import scope_queryset as scope_organization_queryset
from modules.apphub.domain_dashboards import build_inventory_dashboard, build_manufacturing_dashboard
from modules.finance.dashboard import build_accounting_analytics
from modules.finance.report_exports import render_analytics_excel, render_analytics_pdf
from modules.hr.dashboard import build_hr_analytics, dispatch_hr_analytics_action
from modules.hr.organization_chart import organization_chart_context, reassign_chart_supervisor
from modules.pos.dashboard import build_fnb_analytics, build_pos_analytics
from modules.purchase.dashboard import build_purchase_analytics


def _workspace_url(app, user):
    return application_launch_url(user, app.slug)


def _return_url(request, fallback="app_manager"):
    candidate = request.POST.get("next", "")
    if candidate and url_has_allowed_host_and_scheme(candidate, allowed_hosts={request.get_host()}, require_https=request.is_secure()):
        return candidate
    return reverse(fallback)


def _app_access_denied(request):
    messages.error(request, "You do not have access to this application. Ask an administrator to assign the appropriate Group.")
    return redirect("dashboard")


@require_POST
@login_required
def set_developer_mode(request):
    actor = getattr(request, "developer_actor", request.user)
    if not actor.is_superuser:
        messages.error(request, "Developer Mode can only be activated by a Super Admin.")
        return redirect(_return_url(request))
    enabled = request.POST.get("enabled") == "1"
    if enabled:
        request.session[DEVELOPER_MODE_SESSION_KEY] = True
        request.session[DEVELOPER_ACTOR_SESSION_KEY] = actor.pk
        request.session.pop(DEVELOPER_IMPERSONATED_SESSION_KEY, None)
    else:
        restore_actor_organization_context(request.session)
        clear_developer_session(request.session)
    request.session.modified = True
    if enabled:
        messages.success(request, "Developer Mode enabled. Use Inspect UI when you want to inspect a field or object.")
    else:
        messages.success(request, "Developer Mode disabled.")
    return redirect(_return_url(request))


@require_POST
@login_required
def switch_developer_profile(request):
    actor = getattr(request, "developer_actor", request.user)
    if not actor.is_superuser or not developer_mode_is_active(request, actor):
        messages.error(request, "Switch Profile is available only to the Super Admin while Developer Mode is active.")
        return redirect(_return_url(request))

    profile_id = request.POST.get("user_id", "").strip()
    if not profile_id:
        restore_actor_organization_context(request.session)
        request.session.pop(DEVELOPER_IMPERSONATED_SESSION_KEY, None)
        request.session.modified = True
        messages.success(request, "Back to your Super Admin profile.")
        return redirect(_return_url(request))

    try:
        profile_id = int(profile_id)
    except (TypeError, ValueError):
        messages.error(request, "The selected profile is invalid.")
        return redirect(_return_url(request))

    profile = get_user_model().objects.filter(pk=profile_id, is_active=True).first()
    if profile is None:
        messages.error(request, "The selected user is no longer active.")
    elif profile.pk == actor.pk:
        restore_actor_organization_context(request.session)
        request.session.pop(DEVELOPER_IMPERSONATED_SESSION_KEY, None)
        request.session.modified = True
        messages.success(request, "Back to your Super Admin profile.")
    else:
        begin_profile_switch(request.session)
        request.session[DEVELOPER_IMPERSONATED_SESSION_KEY] = profile.pk
        request.session.modified = True
        messages.success(request, f"You are now viewing the full access of {profile.get_username()}.")
    return redirect(_return_url(request))


@login_required
def app_manager(request):
    if not request.user.is_superuser:
        messages.error(request, "Only a Super Admin can manage applications.")
        return redirect("dashboard")
    query = request.GET.get("q", "").strip()
    queryset = ERPApp.objects.all()
    if query:
        queryset = queryset.filter(
            Q(name__icontains=query)
            | Q(category__icontains=query)
            | Q(summary__icontains=query)
            | Q(slug__icontains=query)
        )
    apps = [
        app
        for app in queryset.iterator(chunk_size=100)
        if can_access_app(request.user, app.slug)
    ]
    groups = OrderedDict()
    for app in apps:
        app.launch_url = _workspace_url(app, request.user)
        groups.setdefault(app.category, []).append(app)
    summary = {
        "total": len(apps),
        "stable": sum(app.status == ERPApp.Status.STABLE for app in apps),
        "beta": sum(app.status == ERPApp.Status.BETA for app in apps),
        "planned": sum(app.status == ERPApp.Status.PLANNED for app in apps),
        "enabled": sum(app.enabled for app in apps),
    }
    return render(
        request,
        "apphub/manager.html",
        {"app_groups": groups.items(), "summary": summary, "query": query, "result_count": len(apps)},
    )


@require_POST
@login_required
def refresh_app_catalog(request):
    if not request.user.is_superuser:
        messages.error(request, "Only an administrator can refresh the application catalog.")
        return redirect("app_manager")
    try:
        call_command("sync_apps", verbosity=0)
    except (AddonManifestError, ValueError) as exc:
        messages.error(request, f"Application catalog could not be refreshed: {exc}")
    else:
        messages.success(request, "Application catalog refreshed. New manifest-based modules are ready to install.")
    return redirect("app_manager")


@require_POST
@login_required
def upgrade_application(request, slug):
    destination = _return_url(request)
    if not request.user.is_superuser:
        messages.error(request, "Only an administrator can upgrade applications.")
        return redirect(destination)

    app = get_object_or_404(ERPApp, slug=slug)
    if not app.enabled:
        messages.error(request, f"Install {app.name} before upgrading it.")
        return redirect(destination)
    if app.status == ERPApp.Status.PLANNED:
        messages.error(request, f"{app.name} is still planned and cannot be upgraded.")
        return redirect(destination)

    mode = request.POST.get("mode", "upgrade")
    if mode not in {"upgrade", "upgrade-no-deps"}:
        messages.error(request, "Unknown application upgrade mode.")
        return redirect(destination)
    include_dependants = mode == "upgrade"
    mode_label = "Upgrade" if include_dependants else "Upgrade No-Deps"
    confirmation_phrase = f"{mode_label.upper()} {app.slug}"

    try:
        # scale-guard: allow SG002 — manifest-backed application catalogue is deployment-bounded
        installed_apps = list(ERPApp.objects.filter(enabled=True))
        targets = upgrade_target_apps(app, installed_apps, include_dependants=include_dependants)
        django_labels = django_labels_for(targets)
        migration_plan = pending_migration_plan(django_labels)
    except (DatabaseError, ValueError) as exc:
        messages.error(request, f"Upgrade plan could not be prepared: {exc}")
        return redirect(destination)

    if request.POST.get("confirmation", "").strip() != confirmation_phrase:
        if request.POST.get("confirmation"):
            messages.error(request, f"Confirmation did not match {confirmation_phrase}.")
        return render(
            request,
            "apphub/upgrade_confirm.html",
            {
                "app": app,
                "mode": mode,
                "mode_label": mode_label,
                "mode_description": (
                    "Upgrade this application and every installed downstream application that depends on it."
                    if include_dependants
                    else "Upgrade only this logical application; installed downstream applications are not included."
                ),
                "targets": targets,
                "django_labels": django_labels,
                "migration_plan": migration_plan,
                "confirmation_phrase": confirmation_phrase,
                "destination": destination,
            },
        )

    try:
        execute_upgrade(django_labels)
    except (AddonManifestError, CommandError, DatabaseError, RuntimeError, ValueError) as exc:
        messages.error(request, f"{mode_label} failed: {exc}")
    else:
        target_names = ", ".join(target.name for target in targets)
        messages.success(
            request,
            f"{mode_label} completed for {target_names}. Deployed-code migrations and the app catalog are current.",
        )
    return redirect(destination)


@login_required
def app_workspace(request, slug):
    app = get_object_or_404(ERPApp, slug=slug)
    if not can_access_app(request.user, app.slug):
        return _app_access_denied(request)
    request.session["active_erp_app"] = slug
    recent_apps = [item for item in request.session.get("recent_erp_apps", []) if item != slug]
    request.session["recent_erp_apps"] = [slug, *recent_apps][:6]
    # Accounting keeps its catalog workspace as the stable landing page so
    # accountants can reach the complete HMX-style menu before opening a
    # dashboard leaf. Operational apps retain their dashboard-first launch.
    if app.enabled and slug != "accounting":
        launch_url = application_launch_url(request.user, slug)
        workspace_url = reverse("app_workspace", args=[slug])
        if launch_url != workspace_url:
            return redirect(launch_url)
    workspace = APP_WORKSPACES.get(slug, {"tagline": app.summary, "entities": [], "workflow": []})
    entity_cards = []
    recent_items = []
    workspace_menu_groups = app_menu_groups(slug)

    if app.enabled:
        from core.views import ENTITY_CONFIG, _can, _scope_queryset
        user_group_names = set(request.user.groups.values_list("name", flat=True))

        def can_open_menu_item(item):
            if not meets_menu_group_requirement(
                request.user, item, group_names=user_group_names
            ):
                return False
            permission_entity = item.get("permission_entity") or item.get("entity")
            return not permission_entity or (
                permission_entity in ENTITY_CONFIG
                and _can(
                    request.user,
                    "view",
                    ENTITY_CONFIG[permission_entity]["model"],
                    permission_entity,
                )
            )

        workspace_menu_groups = [
            {**group, "items": permitted_items}
            for group in workspace_menu_groups
            if (permitted_items := filter_menu_items(group["items"], can_open_menu_item))
        ]

        # scale-guard: allow SG001 — entities are fixed application metadata, not database-sized records.
        for entity in workspace.get("entities", []):
            config = ENTITY_CONFIG.get(entity)
            if not config:
                continue
            model = config["model"]
            if not request.user.has_perm(f"{model._meta.app_label}.view_{model._meta.model_name}"):
                continue
            entity_cards.append(
                {
                    "slug": entity,
                    "title": config["title"],
                    "singular": config["singular"],
                    "count": _scope_queryset(request.user, entity, model.objects.all()).count(),
                    "list_url": reverse("entity_list", args=[entity]),
                    "create_url": reverse("entity_create", args=[entity]),
                    "can_add": config.get("creatable", True)
                    and request.user.has_perm(f"{model._meta.app_label}.add_{model._meta.model_name}"),
                }
            )
        if entity_cards:
            primary_config = ENTITY_CONFIG[entity_cards[0]["slug"]]
            primary_slug = entity_cards[0]["slug"]
            recent_items = list(
                _scope_queryset(
                    request.user,
                    primary_slug,
                    primary_config["model"].objects.all(),
                )[:5]
            )

    related_apps = [
        related_app
        for related_app in (
            ERPApp.objects.filter(category=app.category)
            .exclude(pk=app.pk)
            .iterator(chunk_size=100)
        )
        if can_access_app(request.user, related_app.slug)
    ][:5]
    dependencies = ERPApp.objects.filter(slug__in=app.dependencies).order_by("name")
    return render(
        request,
        "apphub/workspace.html",
        {
            "app": app,
            "workspace": workspace,
            "entity_cards": entity_cards,
            "recent_items": recent_items,
            "related_apps": related_apps,
            "dependencies": dependencies,
            "custom_launch_url": app.route if app.route.startswith("/") else "",
            "workspace_menu_groups": workspace_menu_groups,
        },
    )


@login_required
def hr_feature(request, feature):
    definition = hr_feature_definition(feature)
    if definition is None:
        raise Http404("Human Resources feature not found.")
    if request.method not in definition["allowed_methods"]:
        return HttpResponseNotAllowed(definition["allowed_methods"])
    if not meets_menu_group_requirement(request.user, definition):
        return _app_access_denied(request)

    app = get_object_or_404(ERPApp, slug="hr")
    if not can_access_app(request.user, app.slug):
        return _app_access_denied(request)
    request.session["active_erp_app"] = "hr"
    recent_apps = [item for item in request.session.get("recent_erp_apps", []) if item != "hr"]
    request.session["recent_erp_apps"] = ["hr", *recent_apps][:6]
    if not app.enabled:
        messages.info(request, "Install Human Resources to open this feature.")
        return redirect("app_workspace", slug="hr")

    if request.method == "POST":
        action_response = dispatch_hr_analytics_action(feature, request)
        if action_response is not None:
            return action_response

    if feature == "organization-chart":
        if request.method == "POST":
            wants_json = request.headers.get("X-Requested-With") == "XMLHttpRequest"
            try:
                employee, _previous_manager, manager, changed = reassign_chart_supervisor(
                    request.user,
                    request.POST.get("employee_id"),
                    request.POST.get("supervisor_id"),
                )
            except PermissionError as exc:
                if wants_json:
                    return JsonResponse({"ok": False, "message": str(exc)}, status=403)
                messages.error(request, str(exc))
            except ValidationError as exc:
                if wants_json:
                    return JsonResponse({"ok": False, "message": "; ".join(exc.messages)}, status=400)
                messages.error(request, "; ".join(exc.messages))
            else:
                destination = manager.name if manager else "Top level"
                if wants_json:
                    return JsonResponse(
                        {
                            "ok": True,
                            "changed": changed,
                            "employee": employee.name,
                            "destination": destination,
                        }
                    )
                if changed:
                    messages.success(request, f"{employee.name} now reports to {destination}.")
                else:
                    messages.info(request, "That reporting line is already set.")
            chart_url = reverse("hr_feature", kwargs={"feature": "organization-chart"})
            if request.GET.get("edit") == "1":
                chart_url = f"{chart_url}?edit=1"
            return redirect(chart_url)
        chart_context = organization_chart_context(request.user, after=request.GET.get("after"))
        return render(
            request,
            "hr/organization_chart.html",
            {
                "app": app,
                "feature": definition,
                **chart_context,
                "chart_edit_mode": chart_context["can_manage_chart"] and request.GET.get("edit") == "1",
            },
        )

    analytics = build_hr_analytics(feature, request.user, request.GET)
    export_response = maybe_export_pivot(request, analytics)
    if export_response is not None:
        return export_response
    template = analytics.get("template_name", "apphub/hr_analytics.html") if analytics is not None else "apphub/hr_feature.html"
    return render(request, template, {"app": app, "feature": definition, "analytics": analytics})


def _domain_dashboard(request, *, app_slug, feature, builder, permission_entity, permission_model):
    if feature != "dashboard":
        raise Http404(f"{app_slug.replace('-', ' ').title()} feature not found.")
    app = get_object_or_404(ERPApp, slug=app_slug)
    if not can_access_app(request.user, app.slug):
        return _app_access_denied(request)
    from core.views import _can
    if not _can(request.user, "view", permission_model, permission_entity):
        return _app_access_denied(request)
    request.session["active_erp_app"] = app_slug
    if not app.enabled:
        messages.info(request, f"Install {app.name} to open this feature.")
        return redirect("app_workspace", slug=app_slug)
    group, item = find_menu_feature(app_slug, feature)
    definition = {
        "slug": feature,
        "title": item["label"] if item else f"{app.name} Dashboard",
        "group": group["label"] if group else "Dashboard",
        "description": f"Review {app.name.lower()} performance across your organization scope.",
    }
    analytics = builder(request.user, request.GET)
    return render(request, analytics["template_name"], {"app": app, "feature": definition, "analytics": analytics})


@login_required
def inventory_feature(request, feature):
    from core.models import StockMove
    return _domain_dashboard(
        request, app_slug="inventory", feature=feature, builder=build_inventory_dashboard,
        permission_entity="stock-moves", permission_model=StockMove,
    )


@login_required
def manufacturing_feature(request, feature):
    from addons.manufacturing.gs_manuf.models import ManufacturingOrder
    return _domain_dashboard(
        request, app_slug="manufacturing", feature=feature, builder=build_manufacturing_dashboard,
        permission_entity="manufacturing-orders", permission_model=ManufacturingOrder,
    )


@login_required
def accounting_feature(request, feature):
    group, item = find_menu_feature("accounting", feature)
    definition = None if item is None else {
        "slug": feature,
        "title": item["label"],
        "group": group["label"],
        "description": f"Review {item['label'].lower()} across the accounting records in your company scope.",
    }
    if definition is None:
        raise Http404("Accounting feature not found.")
    app = get_object_or_404(ERPApp, slug="accounting")
    if not can_access_app(request.user, app.slug):
        return _app_access_denied(request)
    request.session["active_erp_app"] = "accounting"
    if not app.enabled:
        messages.info(request, "Install Accounting to open this feature.")
        return redirect("app_workspace", slug="accounting")
    analytics = build_accounting_analytics(feature, request.user, request.GET)
    if analytics is None:
        raise Http404("Accounting analytics not found.")
    query_string = request.GET.urlencode()

    def export_url(route_name):
        url = reverse(route_name, args=[feature])
        return f"{url}?{query_string}" if query_string else url

    template_name = analytics.get("template_name", "apphub/hr_analytics.html")
    return render(request, template_name, {
        "app": app,
        "feature": definition,
        "analytics": analytics,
        "export_url": export_url("accounting_feature_export"),
        "export_pdf_url": export_url("accounting_feature_export_pdf"),
        "export_excel_url": export_url("accounting_feature_export_excel"),
    })


@login_required
def accounting_feature_export(request, feature):
    group, item = find_menu_feature("accounting", feature)
    if item is None:
        raise Http404("Accounting feature not found.")
    app = get_object_or_404(ERPApp, slug="accounting", enabled=True)
    if not can_access_app(request.user, app.slug):
        return _app_access_denied(request)
    analytics = build_accounting_analytics(feature, request.user, request.GET)
    if analytics is None:
        raise Http404("Accounting analytics not found.")
    response = HttpResponse(content_type="text/csv; charset=utf-8")
    response["Content-Disposition"] = f'attachment; filename="accounting-{feature}.csv"'
    response.write("\ufeff")
    writer = csv.writer(response)
    writer.writerow([app.name, item["label"]])
    writer.writerow([])
    writer.writerow(["Metric", "Value", "Description"])
    for metric in analytics["metrics"]:
        writer.writerow([metric["label"], metric["value"], metric["detail"]])
    writer.writerow([])
    if analytics.get("view_type") == "profit_loss":
        headers = ["Description", "Current Period"]
        if analytics["has_comparison"]:
            headers.extend(["Comparison", "Variance", "Variance %"])
        writer.writerow(headers)
        for row in analytics["statement_rows"]:
            values = [row["label"], row.get("current", "")]
            if analytics["has_comparison"]:
                values.extend([
                    row.get("comparison", ""), row.get("variance", ""),
                    row.get("variance_percent", ""),
                ])
            writer.writerow(values)
    else:
        writer.writerow([analytics["breakdown_title"], "Total"])
        for row in analytics["breakdown"]:
            writer.writerow([row["label"], row["total"]])
    return response


def _accounting_export_data(request, feature):
    _group, item = find_menu_feature("accounting", feature)
    if item is None:
        raise Http404("Accounting feature not found.")
    app = get_object_or_404(ERPApp, slug="accounting", enabled=True)
    if not can_access_app(request.user, app.slug):
        return None, None
    analytics = build_accounting_analytics(feature, request.user, request.GET)
    if analytics is None:
        raise Http404("Accounting analytics not found.")
    return item["label"], analytics


@login_required
def accounting_feature_export_pdf(request, feature):
    title, analytics = _accounting_export_data(request, feature)
    if title is None:
        return _app_access_denied(request)
    response = HttpResponse(render_analytics_pdf(title, analytics), content_type="application/pdf")
    response["Content-Disposition"] = f'attachment; filename="accounting-{feature}.pdf"'
    response["X-Content-Type-Options"] = "nosniff"
    return response


@login_required
def accounting_feature_export_excel(request, feature):
    title, analytics = _accounting_export_data(request, feature)
    if title is None:
        return _app_access_denied(request)
    response = HttpResponse(
        render_analytics_excel(title, analytics),
        content_type="application/vnd.ms-excel; charset=utf-8",
    )
    response["Content-Disposition"] = f'attachment; filename="accounting-{feature}.xls"'
    response["X-Content-Type-Options"] = "nosniff"
    return response


@login_required
def purchase_feature(request, feature):
    definition = None
    for group in app_menu_groups("purchase"):
        for item in group["items"]:
            if item.get("feature") == feature:
                definition = {
                    "slug": feature,
                    "title": item["label"],
                    "group": group["label"],
                    "description": f"Review {item['label'].lower()} within the Purchase workspace.",
                }
                break
        if definition:
            break
    if definition is None:
        raise Http404("Purchase feature not found.")

    app = get_object_or_404(ERPApp, slug="purchase")
    if not can_access_app(request.user, app.slug):
        return _app_access_denied(request)
    request.session["active_erp_app"] = "purchase"
    if not app.enabled:
        messages.info(request, "Install Purchase to open this feature.")
        return redirect("app_workspace", slug="purchase")
    analytics = build_purchase_analytics(feature, request.user, request.GET)
    if analytics is None:
        raise Http404("Purchase analytics not found.")
    template_name = analytics.get("template_name", "apphub/hr_analytics.html")
    return render(request, template_name, {"app": app, "feature": definition, "analytics": analytics})


@login_required
def construction_feature(request, feature):
    group, item = find_menu_feature("construction", feature)
    definition = None if item is None else {
        "slug": feature,
        "title": item["label"],
        "group": group["label"],
        "description": f"Review {item['label'].lower()} within the Construction workspace.",
    }
    if definition is None:
        raise Http404("Construction feature not found.")

    app = get_object_or_404(ERPApp, slug="construction")
    if not can_access_app(request.user, app.slug):
        return _app_access_denied(request)
    request.session["active_erp_app"] = "construction"
    if not app.enabled:
        messages.info(request, "Install Construction to open this feature.")
        return redirect("app_workspace", slug="construction")
    analytics = build_construction_analytics(feature, request.user, request.GET)
    if analytics is None:
        raise Http404("Construction analytics not found.")
    export_url = ""
    if feature in {"timesheet-analysis", "my-timesheets"}:
        export_url = reverse("construction_timesheet_export", args=[feature])
        query_string = request.GET.urlencode()
        if query_string:
            export_url = f"{export_url}?{query_string}"
    return render(
        request,
        "apphub/construction_analytics.html",
        {"app": app, "feature": definition, "analytics": analytics, "export_url": export_url},
    )


@login_required
def construction_timesheet_export(request, feature):
    """Stream a scoped HMX-style Construction Timesheet workbook."""
    if feature not in {"timesheet-analysis", "my-timesheets"}:
        raise Http404("Construction Timesheet export not found.")
    app = get_object_or_404(ERPApp, slug="construction", enabled=True)
    if not can_access_app(request.user, app.slug):
        return _app_access_denied(request)
    lines = scope_construction_queryset(
        request.user,
        "construction-timesheet-lines",
        ConstructionTimesheetLine.objects.all(),
    )
    lines = scope_organization_queryset(lines)
    if feature == "my-timesheets" and not request.user.is_superuser:
        lines = lines.filter(employee__user=request.user)
    project_id = request.GET.get("project", "").strip()
    if project_id.isdecimal():
        lines = lines.filter(timesheet__project_id=int(project_id))
    try:
        workbook, filename = build_construction_timesheet_xlsx(
            lines,
            request.GET,
            user=request.user,
            company_name="Construction",
        )
    except ValidationError as exc:
        return JsonResponse({"detail": "; ".join(exc.messages)}, status=400)
    response = HttpResponse(workbook, content_type=XLSX_MIMETYPE)
    response["Content-Disposition"] = f'attachment; filename="{filename}"'
    response["X-Content-Type-Options"] = "nosniff"
    return response


def _pos_feature(request, feature, app_slug, analytics_builder):
    group, item = find_menu_feature(app_slug, feature)
    definition = None if item is None else {
        "slug": feature,
        "title": item["label"],
        "group": group["label"],
        "description": f"Review {item['label'].lower()} within the {app_slug.upper()} workspace.",
    }
    if definition is None:
        raise Http404("Retail/F&B feature not found.")

    app = get_object_or_404(ERPApp, slug=app_slug)
    if not can_access_app(request.user, app.slug):
        return _app_access_denied(request)
    request.session["active_erp_app"] = app_slug
    if not app.enabled:
        messages.info(request, f"Install {app.name} to open this feature.")
        return redirect("app_workspace", slug=app_slug)
    analytics = analytics_builder(feature, request.user)
    if analytics is None:
        raise Http404("Retail/F&B analytics not found.")
    return render(request, "apphub/hr_analytics.html", {"app": app, "feature": definition, "analytics": analytics})


@login_required
def pos_feature(request, feature):
    return _pos_feature(request, feature, "pos", build_pos_analytics)


@login_required
def pos_fnb_feature(request, feature):
    return _pos_feature(request, feature, "pos-fnb", build_fnb_analytics)


def _required_installations(target, apps_by_slug):
    required = set()
    visiting = set()

    def visit(app):
        if app.slug in required:
            return
        if app.slug in visiting:
            raise ValueError(f"Dependency cycle detected at {app.name}.")
        if app.status == ERPApp.Status.PLANNED:
            raise ValueError(f"{app.name} is still planned and cannot be installed.")
        visiting.add(app.slug)
        for dependency_slug in app.dependencies:
            dependency = apps_by_slug.get(dependency_slug)
            if dependency is None:
                raise ValueError(f"Required application '{dependency_slug}' is not available.")
            visit(dependency)
        visiting.remove(app.slug)
        required.add(app.slug)

    visit(target)
    return required


@require_POST
@login_required
@transaction.atomic
def change_installation(request, slug):
    destination = _return_url(request)
    if not request.user.is_superuser:
        messages.error(request, "Only an administrator can install or uninstall applications.")
        return redirect(destination)

    # scale-guard: allow SG002 — manifest-backed application catalogue is deployment-bounded
    apps = list(ERPApp.objects.select_for_update().all())
    apps_by_slug = {item.slug: item for item in apps}
    app = get_object_or_404(ERPApp, slug=slug)
    action = request.POST.get("action", "install")

    if action == "install":
        try:
            required = _required_installations(app, apps_by_slug)
        except ValueError as exc:
            messages.error(request, str(exc))
            return redirect(destination)
        installable = [apps_by_slug[item] for item in required if not apps_by_slug[item].enabled]
        if installable:
            now = timezone.now()
            for item in installable:
                item.enabled = True
                item.enabled_at = now
                item.enabled_by = request.user
            ERPApp.objects.bulk_update(installable, ["enabled", "enabled_at", "enabled_by"])
            names = ", ".join(sorted(item.name for item in installable))
            messages.success(request, f"Installed: {names}.")
        else:
            messages.info(request, f"{app.name} is already installed.")
        return redirect(destination)

    if action != "uninstall":
        messages.error(request, "Unknown application action.")
        return redirect(destination)
    if app.is_core:
        messages.error(request, f"{app.name} is required by the ERP foundation and cannot be uninstalled.")
        return redirect(destination)

    dependants = [item for item in apps if item.enabled and app.slug in item.dependencies]
    if dependants:
        names = ", ".join(sorted(item.name for item in dependants))
        messages.error(request, f"Uninstall {names} first because they depend on {app.name}.")
        return redirect(destination)

    app.enabled = False
    app.enabled_at = None
    app.enabled_by = None
    app.save(update_fields=["enabled", "enabled_at", "enabled_by"])
    messages.success(request, f"{app.name} uninstalled. Existing business data was preserved.")
    return redirect(destination)
