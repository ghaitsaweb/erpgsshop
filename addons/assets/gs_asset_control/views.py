"""Asset Control operational reports and the mobile extension API."""

import csv

from django.contrib.auth.decorators import login_required
from django.db.models import Count
from django.http import HttpResponse, JsonResponse
from django.shortcuts import render
from django.views.decorators.http import require_GET

from core.views import _scope_queryset
from modules.apphub.access import can_access_app, enabled_app_required

from .models import (
    AssetMovement,
    AssetPhysicalVerification,
    AssetUsage,
    EmployeeAssetRequest,
    EmployeeAssetReturn,
)


def _control_access(request):
    return can_access_app(request.user, "assets")


def _scoped(request, entity, model, *select_related):
    queryset = model.objects.all()
    if select_related:
        queryset = queryset.select_related(*select_related)
    return _scope_queryset(request.user, entity, queryset)


def _status_rows(queryset):
    labels = dict(queryset.model.Status.choices)
    return [
        {"value": row["status"], "label": labels.get(row["status"], row["status"]), "total": row["total"]}
        for row in queryset.values("status").annotate(total=Count("pk")).order_by("status")
    ]


def _csv_response(filename, headers, rows):
    response = HttpResponse(content_type="text/csv; charset=utf-8")
    response["Content-Disposition"] = f'attachment; filename="{filename}"'
    writer = csv.writer(response)
    writer.writerow(headers)
    for row in rows:
        writer.writerow(row)
    return response


@login_required
@enabled_app_required("gs-assets-control")
@require_GET
def asset_control_reports(request):
    if not _control_access(request):
        return HttpResponse("Asset access is required.", status=403, content_type="text/plain")
    movements = _scoped(request, "asset-movements", AssetMovement, "company", "branch", "source_facility_area", "destination_facility_area")
    usages = _scoped(request, "asset-usages", AssetUsage, "company", "branch", "asset", "operator")
    verifications = _scoped(request, "asset-physical-verifications", AssetPhysicalVerification, "company", "branch", "facility_area")
    requests = _scoped(request, "employee-asset-requests", EmployeeAssetRequest, "company", "branch", "requester")
    returns = _scoped(request, "employee-asset-returns", EmployeeAssetReturn, "company", "branch", "employee", "request")
    context = {
        "metrics": [
            ("Movements", movements.count(), "All asset transfers in scope"),
            ("Usage Records", usages.count(), "Meter and operator records"),
            ("Physical Checks", verifications.count(), "Verification plans and results"),
            ("Open Requests", requests.exclude(status__in=[EmployeeAssetRequest.Status.RETURNED, EmployeeAssetRequest.Status.REJECTED, EmployeeAssetRequest.Status.CANCELLED]).count(), "Employee custody requests"),
            ("Pending Returns", returns.filter(status=EmployeeAssetReturn.Status.WAITING_APPROVAL).count(), "Returns awaiting confirmation"),
        ],
        "movement_status": _status_rows(movements),
        "usage_status": _status_rows(usages),
        "verification_status": _status_rows(verifications),
        "request_status": _status_rows(requests),
        "return_status": _status_rows(returns),
        "recent_movements": list(movements.order_by("-updated_at", "-pk")[:8]),
        "recent_requests": list(requests.order_by("-updated_at", "-pk")[:8]),
        "recent_returns": list(returns.order_by("-updated_at", "-pk")[:8]),
        "report_links": {
            "movement_csv": "/apps/assets/control/reports/movements.csv",
            "usage_csv": "/apps/assets/control/reports/usages.csv",
            "verification_csv": "/apps/assets/control/reports/physical-verifications.csv",
            "custody_csv": "/apps/assets/control/reports/custody.csv",
        },
    }
    return render(request, "gs_asset_control/asset_control_reports.html", context)


@login_required
@enabled_app_required("gs-assets-control")
@require_GET
def asset_movement_report_csv(request):
    if not _control_access(request):
        return HttpResponse("Asset access is required.", status=403, content_type="text/plain")
    movements = _scoped(request, "asset-movements", AssetMovement, "source_facility_area", "destination_facility_area", "requestor")
    rows = (
        [movement.code, movement.name, movement.source_facility_area.complete_name, movement.destination_facility_area.complete_name, movement.requestor.username, movement.target_transfer_date, movement.get_status_display()]
        for movement in movements.order_by("-target_transfer_date", "-pk").iterator(chunk_size=500)
    )
    return _csv_response("asset-movements.csv", ["Code", "Name", "From", "To", "Requestor", "Transfer Date", "Status"], rows)


@login_required
@enabled_app_required("gs-assets-control")
@require_GET
def asset_usage_report_csv(request):
    if not _control_access(request):
        return HttpResponse("Asset access is required.", status=403, content_type="text/plain")
    usages = _scoped(request, "asset-usages", AssetUsage, "asset", "operator")
    rows = (
        [usage.code, usage.asset.code, usage.asset.name, usage.operator.name, usage.start_date, usage.end_date or "", usage.hour_meter, usage.odometer_distance, usage.get_status_display()]
        for usage in usages.order_by("-start_date", "-pk").iterator(chunk_size=500)
    )
    return _csv_response("asset-usages.csv", ["Code", "Asset Code", "Asset", "Operator", "Start", "End", "Hours", "Distance", "Status"], rows)


@login_required
@enabled_app_required("gs-assets-control")
@require_GET
def asset_physical_verification_report_csv(request):
    if not _control_access(request):
        return HttpResponse("Asset access is required.", status=403, content_type="text/plain")
    verifications = _scoped(request, "asset-physical-verifications", AssetPhysicalVerification, "facility_area")
    rows = (
        [verification.code, verification.name, verification.facility_area.complete_name if verification.facility_area_id else "", verification.start_date, verification.end_date or "", verification.get_status_display()]
        for verification in verifications.order_by("-start_date", "-pk").iterator(chunk_size=500)
    )
    return _csv_response("asset-physical-verifications.csv", ["Code", "Name", "Facility Area", "Start", "End", "Status"], rows)


@login_required
@enabled_app_required("gs-assets-control")
@require_GET
def employee_asset_custody_report_csv(request):
    if not _control_access(request):
        return HttpResponse("Asset access is required.", status=403, content_type="text/plain")
    requests = _scoped(request, "employee-asset-requests", EmployeeAssetRequest, "requester")
    returns = _scoped(request, "employee-asset-returns", EmployeeAssetReturn, "employee", "request")
    rows = []
    for document in requests.order_by("-required_date", "-pk").iterator(chunk_size=500):
        rows.append(["request", document.code, document.requester.name, document.required_date, document.expected_return_date or "", document.get_status_display()])
    for document in returns.order_by("-requested_date", "-pk").iterator(chunk_size=500):
        rows.append(["return", document.code, document.employee.name, document.requested_date, document.actual_return_date or "", document.get_status_display()])
    return _csv_response("asset-custody-documents.csv", ["Type", "Code", "Employee", "Requested Date", "Actual/Expected Date", "Status"], rows)


def _queue_row(kind, label, document, date_value, name=""):
    entities = {
        "movement": "asset-movements",
        "usage": "asset-usages",
        "verification": "asset-physical-verifications",
        "request": "employee-asset-requests",
        "return": "employee-asset-returns",
    }
    return {
        "type": kind,
        "type_label": label,
        "code": document.code,
        "name": name or getattr(document, "name", ""),
        "status": document.status,
        "status_label": document.get_status_display(),
        "date": date_value.isoformat() if date_value else "",
        "url": f"/app/{entities[kind]}/{document.pk}/",
        "sort_date": date_value.isoformat() if date_value else "",
    }


@login_required
@enabled_app_required("gs-assets-control")
@require_GET
def asset_control_mobile_summary(request):
    if not _control_access(request):
        return JsonResponse({"detail": "Asset access is required."}, status=403)
    movements = _scoped(request, "asset-movements", AssetMovement)
    usages = _scoped(request, "asset-usages", AssetUsage)
    verifications = _scoped(request, "asset-physical-verifications", AssetPhysicalVerification)
    requests = _scoped(request, "employee-asset-requests", EmployeeAssetRequest)
    returns = _scoped(request, "employee-asset-returns", EmployeeAssetReturn)
    open_movement = movements.exclude(status__in=[AssetMovement.Status.DONE, AssetMovement.Status.CANCELLED]).count()
    open_usage = usages.exclude(status__in=[AssetUsage.Status.DONE, AssetUsage.Status.CANCELLED]).count()
    open_verification = verifications.exclude(status__in=[AssetPhysicalVerification.Status.VALIDATED, AssetPhysicalVerification.Status.CANCELLED]).count()
    open_request = requests.exclude(status__in=[EmployeeAssetRequest.Status.RETURNED, EmployeeAssetRequest.Status.REJECTED, EmployeeAssetRequest.Status.CANCELLED]).count()
    open_return = returns.exclude(status__in=[EmployeeAssetReturn.Status.CONFIRMED, EmployeeAssetReturn.Status.CANCELLED]).count()
    return JsonResponse({"open_total": open_movement + open_usage + open_verification + open_request + open_return, "movements": open_movement, "usages": open_usage, "verifications": open_verification, "requests": open_request, "returns": open_return})


@login_required
@enabled_app_required("gs-assets-control")
@require_GET
def asset_control_mobile_queue(request):
    if not _control_access(request):
        return JsonResponse({"detail": "Asset access is required."}, status=403)
    rows = []
    for item in _scoped(request, "asset-movements", AssetMovement).exclude(status__in=[AssetMovement.Status.DONE, AssetMovement.Status.CANCELLED])[:100]:
        rows.append(_queue_row("movement", "Movement", item, item.target_transfer_date))
    for item in _scoped(request, "asset-usages", AssetUsage).exclude(status__in=[AssetUsage.Status.DONE, AssetUsage.Status.CANCELLED])[:100]:
        rows.append(_queue_row("usage", "Usage", item, item.start_date, item.name))
    for item in _scoped(request, "asset-physical-verifications", AssetPhysicalVerification).exclude(status__in=[AssetPhysicalVerification.Status.VALIDATED, AssetPhysicalVerification.Status.CANCELLED])[:100]:
        rows.append(_queue_row("verification", "Physical Verification", item, item.start_date))
    for item in _scoped(request, "employee-asset-requests", EmployeeAssetRequest).exclude(status__in=[EmployeeAssetRequest.Status.RETURNED, EmployeeAssetRequest.Status.REJECTED, EmployeeAssetRequest.Status.CANCELLED])[:100]:
        rows.append(_queue_row("request", "Employee Request", item, item.required_date, item.purpose))
    for item in _scoped(request, "employee-asset-returns", EmployeeAssetReturn).exclude(status__in=[EmployeeAssetReturn.Status.CONFIRMED, EmployeeAssetReturn.Status.CANCELLED])[:100]:
        rows.append(_queue_row("return", "Employee Return", item, item.requested_date, item.notes))
    rows.sort(key=lambda row: row["sort_date"] or "", reverse=True)
    for row in rows:
        row.pop("sort_date", None)
    try:
        limit = min(max(int(request.GET.get("limit", 30)), 1), 100)
    except (TypeError, ValueError):
        return JsonResponse({"detail": "limit must be an integer."}, status=400)
    return JsonResponse({"total": len(rows), "items": rows[:limit]})
