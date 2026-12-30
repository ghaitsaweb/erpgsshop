import csv
import io
import json

from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.exceptions import ValidationError
from django.db import transaction
from django.db.models import Count, Sum
from django.http import JsonResponse
from django.shortcuts import get_object_or_404, render
from django.urls import reverse
from django.views.decorators.http import require_http_methods

from modules.organization.context import scope_queryset

from .barcode import lookup_inventory_barcode
from .models import (
    InventoryLocation,
    InventoryLotSerial,
    InventoryPackage,
    InventoryReplenishmentSnapshot,
    InventoryStockBalance,
    InventoryStockCount,
    InventoryValuationSnapshot,
)
from .stock_count_scanner import import_stock_count_barcodes


MAX_IMPORT_ROWS = 1000
ENTITY_MODELS = {
    "location": InventoryLocation,
    "lot": InventoryLotSerial,
    "package": InventoryPackage,
}


def _company_id(request):
    context = getattr(request, "organization_context", None)
    active = tuple(getattr(context, "active_company_ids", ()) or ())
    return active[0] if active else getattr(getattr(request, "active_company", None), "pk", None)


@login_required
@require_http_methods(["GET", "POST"])
def inventory_scanner(request):
    barcode = (request.POST.get("barcode") if request.method == "POST" else request.GET.get("barcode", "")) or ""
    result = None
    error = ""
    if barcode.strip():
        try:
            result = lookup_inventory_barcode(barcode, company_id=_company_id(request))
        except ValidationError as exc:
            error = "; ".join(exc.messages)
        if request.GET.get("format") == "json" or request.headers.get("Accept") == "application/json":
            return JsonResponse({"barcode": barcode.strip(), "result": result, "error": error})
        if result:
            result["url"] = reverse(
                "entity_edit",
                kwargs={"entity": {"location": "inventory-locations", "lot": "inventory-lots", "package": "inventory-packages"}[result["entity_type"]], "pk": result["id"]},
            )
    return render(
        request,
        "inventory/mobile_scanner.html",
        {"barcode": barcode, "result": result, "error": error},
    )


@login_required
def inventory_overview(request):
    context = getattr(request, "organization_context", None)
    balances = scope_queryset(
        InventoryStockBalance.objects.select_related("product", "warehouse", "owner_vendor"),
        context,
    )
    company_ids = tuple(getattr(context, "active_company_ids", ()) or ())
    valuation = scope_queryset(InventoryValuationSnapshot.objects.all(), context, include_branch=False)
    replenishment = scope_queryset(InventoryReplenishmentSnapshot.objects.all(), context)
    metrics = {
        "on_hand": balances.aggregate(total=Sum("qty_on_hand"))["total"] or 0,
        "reserved": balances.aggregate(total=Sum("qty_reserved"))["total"] or 0,
        "vendor_owned": balances.filter(ownership_type=InventoryStockBalance.OwnershipType.VENDOR).aggregate(total=Sum("qty_on_hand"))["total"] or 0,
        "valuation": valuation.aggregate(total=Sum("total_value"))["total"] or 0,
        "due_replenishment": replenishment.filter(status=InventoryReplenishmentSnapshot.Status.DUE).count(),
    }
    top_products = list(
        balances.values("product__sku", "product__name")
        .annotate(on_hand=Sum("qty_on_hand"), reserved=Sum("qty_reserved"))
        .order_by("-on_hand", "product__sku")[:20]
    )
    return render(
        request,
        "inventory/overview.html",
        {"metrics": metrics, "top_products": top_products, "company_ids": company_ids},
    )


@login_required
@require_http_methods(["GET", "POST"])
def inventory_barcode_import(request):
    imported = 0
    error = ""
    if request.method == "POST":
        company_id = _company_id(request)
        upload = request.FILES.get("file")
        if not company_id:
            error = "Select an active company before importing barcodes."
        elif not upload:
            error = "Choose a CSV file."
        else:
            updates = {key: [] for key in ENTITY_MODELS}
            seen = set()
            try:
                content = upload.read().decode("utf-8-sig")
                reader = csv.DictReader(io.StringIO(content))
                required = {"entity_type", "id", "barcode"}
                if not reader.fieldnames or not required.issubset(set(reader.fieldnames)):
                    raise ValidationError("CSV headers must include entity_type,id,barcode.")
                parsed_rows = []
                with transaction.atomic():
                    for row_number, row in enumerate(reader, 1):
                        if row_number > MAX_IMPORT_ROWS:
                            raise ValidationError(f"Barcode import is limited to {MAX_IMPORT_ROWS} rows.")
                        entity_type = (row.get("entity_type") or "").strip().lower()
                        if entity_type not in ENTITY_MODELS:
                            raise ValidationError(f"Unsupported entity_type on row {row_number}.")
                        try:
                            record_id = int(row.get("id") or 0)
                        except ValueError as exc:
                            raise ValidationError(f"Invalid id on row {row_number}.") from exc
                        barcode = (row.get("barcode") or "").strip()
                        key = (entity_type, record_id)
                        if not record_id or not barcode or key in seen:
                            raise ValidationError(f"Invalid or duplicate record on row {row_number}.")
                        seen.add(key)
                        parsed_rows.append((row_number, entity_type, record_id, barcode))
                    records_by_type = {
                        entity_type: {
                            record.pk: record
                            for record in ENTITY_MODELS[entity_type].objects.filter(
                                pk__in=[record_id for _row, kind, record_id, _barcode in parsed_rows if kind == entity_type],
                                company_id=company_id,
                            )
                        }
                        for entity_type in ENTITY_MODELS
                    }
                    for row_number, entity_type, record_id, barcode in parsed_rows:
                        record = records_by_type[entity_type].get(record_id)
                        if record is None:
                            raise ValidationError(f"{entity_type} {record_id} is outside the active company.")
                        record.barcode = barcode
                        updates[entity_type].append(record)
                    for entity_type, records in updates.items():
                        if records:
                            ENTITY_MODELS[entity_type].objects.bulk_update(records, ["barcode"], batch_size=250)
                            imported += len(records)
            except (UnicodeDecodeError, ValidationError) as exc:
                error = "; ".join(exc.messages) if isinstance(exc, ValidationError) else "CSV must be UTF-8."
            else:
                messages.success(request, f"Imported {imported} inventory barcode(s).")
    return render(request, "inventory/barcode_import.html", {"imported": imported, "error": error})


@login_required
@require_http_methods(["GET", "POST"])
def inventory_stock_count_scanner(request, stock_count_id):
    queryset = InventoryStockCount.objects.select_related("company", "warehouse").prefetch_related("locations")
    company_id = _company_id(request)
    if company_id:
        queryset = queryset.filter(company_id=company_id)
    stock_count = get_object_or_404(queryset, pk=stock_count_id)
    result = []
    error = ""
    wants_json = request.GET.get("format") == "json" or request.headers.get("Accept") == "application/json"

    if request.method == "POST":
        try:
            if request.content_type == "application/json":
                payload = json.loads(request.body.decode("utf-8") or "{}")
                scans = payload if isinstance(payload, list) else payload.get("scans")
            elif request.POST.get("scans"):
                scans = json.loads(request.POST["scans"])
            else:
                scans = [{"barcode": request.POST.get("barcode", ""), "qty": request.POST.get("qty", "1")}]
            result = import_stock_count_barcodes(stock_count, scans)
        except (ValidationError, json.JSONDecodeError, UnicodeDecodeError) as exc:
            error = "; ".join(exc.messages) if isinstance(exc, ValidationError) else "Scan payload must be valid JSON."
        if wants_json:
            return JsonResponse(
                {"stock_count": stock_count.pk, "result": result, "error": error},
                status=400 if error else 200,
            )
        if not error:
            stock_count.refresh_from_db()

    lines = list(
        stock_count.lines.select_related("product", "location")
        .order_by("-updated_at", "pk")[:25]
    )
    return render(
        request,
        "inventory/stock_count_scanner.html",
        {"stock_count": stock_count, "lines": lines, "result": result, "error": error},
    )
