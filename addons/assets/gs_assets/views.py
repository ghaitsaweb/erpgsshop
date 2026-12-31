"""Asset Register dashboard, barcode reporting, and mobile shell endpoints.

The Asset Register owns the read-only shell and master-data presentation. Asset
Control contributes its own operational APIs from ``gs_asset_control`` so the
dependency direction remains the same as HMX.
"""

import base64
import csv

from django.contrib.auth.decorators import login_required
from django.db.models import Count, Q, Sum
from django.http import HttpResponse, JsonResponse
from django.shortcuts import render
from django.views.decorators.http import require_GET

from core.views import _scope_queryset
from modules.apphub.access import can_access_app, enabled_app_required

from .models import Asset


def _assets_queryset(request):
    return _scope_queryset(
        request.user,
        "assets",
        Asset.objects.select_related("company", "branch", "asset_category", "facility_area", "pic", "held_by"),
    )


def _asset_access(request):
    return can_access_app(request.user, "assets")


def _state_rows(queryset):
    labels = dict(Asset.State.choices)
    return [
        {"label": labels.get(row["state"], row["state"] or "Unassigned"), "value": row["state"], "total": row["total"]}
        for row in queryset.values("state").annotate(total=Count("pk")).order_by("state")
    ]


def _asset_payload(asset):
    return {
        "id": asset.pk,
        "code": asset.code,
        "name": asset.name,
        "state": asset.state,
        "state_label": asset.get_state_display(),
        "status": asset.status,
        "active": asset.active,
        "serial_number": asset.serial_number,
        "rfid": asset.rfid,
        "qr_token": asset.qr_token,
        "facility_area": asset.facility_area.complete_name if asset.facility_area_id else "",
        "facility_area_id": asset.facility_area_id,
        "branch": asset.branch.name if asset.branch_id else "",
        "pic": asset.pic.name if asset.pic_id else "",
        "held_by": asset.held_by.name if asset.held_by_id else "",
        "category": asset.asset_category.complete_name if asset.asset_category_id else "",
        "model": asset.model,
        "description": asset.description,
        "acquisition_value": str(asset.acquisition_value),
    }


@login_required
@enabled_app_required("gs-assets")
def asset_dashboard(request):
    if not _asset_access(request):
        return HttpResponse("Asset access is required.", status=403, content_type="text/plain")
    assets = _assets_queryset(request)
    summary = assets.aggregate(total=Count("pk"), value=Sum("acquisition_value"))
    context = {
        "metrics": [
            ("Total Assets", summary["total"] or 0, "Assets in the active organization scope"),
            ("Operational", assets.filter(state=Asset.State.OPERATIONAL).count(), "Ready for business use"),
            ("Assigned / Held", assets.filter(Q(pic__isnull=False) | Q(held_by__isnull=False)).count(), "Assets with custody"),
            ("Asset Value", summary["value"] or 0, "Acquisition value in scope"),
            ("With QR", assets.exclude(qr_token="").count(), "QR identity coverage"),
            ("With Barcode", assets.exclude(code="").count(), "Printable Code 128 coverage"),
        ],
        "state_rows": _state_rows(assets),
        "facility_rows": list(
            assets.values("facility_area__code", "facility_area__name")
            .annotate(total=Count("pk"))
            .order_by("facility_area__name", "facility_area__code")[:20]
        ),
        "recent_assets": list(assets.order_by("-updated_at", "-pk")[:12]),
        "report_links": {
            "assets": "/app/assets/",
            "barcodes": "/apps/assets/barcodes/",
            "control": "/apps/assets/control/reports/",
            "mobile": "/mobile/assets/",
        },
    }
    return render(request, "gs_assets/asset_dashboard.html", context)


def _barcode_data_uri(value):
    """Render a Code 128 label when the optional ReportLab renderer is usable."""
    try:
        from reportlab.graphics import renderPM
        from reportlab.graphics.barcode import code128
        from reportlab.graphics.shapes import Drawing

        drawing = Drawing(260, 72)
        drawing.add(code128.Code128(str(value)[:40], barHeight=38, barWidth=1.05, humanReadable=True), 8, 8)
        payload = renderPM.drawToString(drawing, fmt="PNG")
    except Exception:
        return ""
    return "data:image/png;base64," + base64.b64encode(payload).decode("ascii")


@login_required
@enabled_app_required("gs-assets")
def asset_barcode_report(request):
    if not _asset_access(request):
        return HttpResponse("Asset access is required.", status=403, content_type="text/plain")
    queryset = _assets_queryset(request).order_by("code", "pk")
    requested_ids = [value for value in request.GET.getlist("ids") + request.GET.getlist("asset") if value.isdigit()]
    if requested_ids:
        queryset = queryset.filter(pk__in=requested_ids)
    assets = list(queryset[:120])
    for asset in assets:
        asset.generated_barcode = _barcode_data_uri(asset.code or str(asset.pk))
    return render(
        request,
        "gs_assets/asset_barcode_report.html",
        {"assets": assets, "selected_count": len(assets), "csv_url": "/apps/assets/barcodes.csv"},
    )


@login_required
@enabled_app_required("gs-assets")
@require_GET
def asset_barcode_report_csv(request):
    if not _asset_access(request):
        return HttpResponse("Forbidden", status=403, content_type="text/plain")
    queryset = _assets_queryset(request).order_by("code", "pk")
    requested_ids = [value for value in request.GET.getlist("ids") + request.GET.getlist("asset") if value.isdigit()]
    if requested_ids:
        queryset = queryset.filter(pk__in=requested_ids)
    response = HttpResponse(content_type="text/csv; charset=utf-8")
    response["Content-Disposition"] = 'attachment; filename="asset-barcode-report.csv"'
    writer = csv.writer(response)
    writer.writerow(["Code", "Asset", "Serial Number", "RFID", "QR Token", "Category", "Facility Area", "State"])
    for asset in queryset[:5000].iterator(chunk_size=500):
        writer.writerow(
            [
                asset.code,
                asset.name,
                asset.serial_number,
                asset.rfid,
                asset.qr_token,
                asset.asset_category.complete_name if asset.asset_category_id else "",
                asset.facility_area.complete_name if asset.facility_area_id else "",
                asset.get_state_display(),
            ]
        )
    return response


@login_required
@enabled_app_required("gs-assets")
@require_GET
def asset_mobile_shell(request):
    if not _asset_access(request):
        return HttpResponse("Asset access is required.", status=403, content_type="text/plain")
    return render(
        request,
        "gs_assets/asset_mobile_shell.html",
        {
            "summary_url": "/mobile/assets/api/summary/",
            "assets_url": "/mobile/assets/api/assets/",
            "lookup_url": "/mobile/assets/api/lookup/",
            "control_summary_url": "/apps/assets/control/mobile/summary/",
            "control_queue_url": "/apps/assets/control/mobile/queue/",
            "dashboard_url": "/apps/assets/dashboard/",
            "barcode_url": "/apps/assets/barcodes/",
        },
    )


@login_required
@enabled_app_required("gs-assets")
@require_GET
def asset_mobile_summary(request):
    if not _asset_access(request):
        return JsonResponse({"detail": "Asset access is required."}, status=403)
    assets = _assets_queryset(request)
    return JsonResponse(
        {
            "total": assets.count(),
            "active": assets.filter(active=True).count(),
            "operational": assets.filter(state=Asset.State.OPERATIONAL).count(),
            "breakdown": assets.filter(state=Asset.State.BREAKDOWN).count(),
            "maintenance": assets.filter(state=Asset.State.MAINTENANCE).count(),
            "unassigned": assets.filter(Q(pic__isnull=True) & Q(held_by__isnull=True)).count(),
            "states": _state_rows(assets),
        }
    )


@login_required
@enabled_app_required("gs-assets")
@require_GET
def asset_mobile_assets(request):
    if not _asset_access(request):
        return JsonResponse({"detail": "Asset access is required."}, status=403)
    queryset = _assets_queryset(request)
    query = request.GET.get("q", "").strip()
    if query:
        queryset = queryset.filter(
            Q(code__icontains=query)
            | Q(name__icontains=query)
            | Q(serial_number__icontains=query)
            | Q(rfid__icontains=query)
            | Q(qr_token__icontains=query)
            | Q(facility_area__name__icontains=query)
        )
    try:
        limit = min(max(int(request.GET.get("limit", 25)), 1), 100)
        offset = max(int(request.GET.get("offset", 0)), 0)
    except (TypeError, ValueError):
        return JsonResponse({"detail": "limit and offset must be integers."}, status=400)
    total = queryset.count()
    assets = list(queryset.order_by("code", "pk")[offset : offset + limit])
    return JsonResponse({"total": total, "offset": offset, "limit": limit, "items": [_asset_payload(asset) for asset in assets]})


@login_required
@enabled_app_required("gs-assets")
@require_GET
def asset_mobile_lookup(request):
    if not _asset_access(request):
        return JsonResponse({"detail": "Asset access is required."}, status=403)
    identifier = request.GET.get("q", "").strip()
    if not identifier:
        return JsonResponse({"detail": "Scan or enter an asset code, serial, RFID, or QR token."}, status=400)
    assets = list(
        _assets_queryset(request)
        .filter(
            Q(code__iexact=identifier)
            | Q(serial_number__iexact=identifier)
            | Q(rfid__iexact=identifier)
            | Q(qr_token__iexact=identifier)
        )[:10]
    )
    return JsonResponse({"identifier": identifier, "count": len(assets), "items": [_asset_payload(asset) for asset in assets]})
