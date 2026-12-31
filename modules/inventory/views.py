import csv
import io
import json

from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.exceptions import PermissionDenied, ValidationError
from django.db import transaction
from django.db.models import Count, Q, Sum
from django.http import JsonResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.views.decorators.http import require_http_methods

from modules.organization.context import scope_queryset

from .barcode import lookup_inventory_barcode
from .models import (
    InventoryLocation,
    InventoryLotSerial,
    InventoryPackage,
    InventoryPicking,
    InventoryPickingBatch,
    InventoryPickingScanEvent,
    InventoryPickingValidationJob,
    InventoryReplenishmentSnapshot,
    InventoryStockBalance,
    InventoryStockCount,
    InventoryShipmentChain,
    InventoryScannerDevice,
    InventoryValuationSnapshot,
)
from .stock_count_scanner import import_stock_count_barcodes
from .picking_scanner import (
    import_inventory_picking_barcodes,
    scanner_profile_for_picking,
    undo_inventory_picking_scan,
)
from .batch_picking_scanner import import_inventory_picking_batch_barcodes
from .batch_picking_scanner import (
    check_inventory_picking_batch_availability,
    cancel_inventory_picking_batch,
    complete_inventory_picking_batch,
    confirm_inventory_picking_batch,
    ready_inventory_picking_batch,
    queue_inventory_picking_batch_validation,
    undo_inventory_picking_batch_scan,
)
from .device_auth import inventory_api_actor, inventory_api_auth_required
from .shipment_chain import (
    cancel_inventory_shipment_chain,
    create_inventory_shipment_chain,
    refresh_inventory_shipment_chain,
    start_inventory_shipment_chain,
)
from .services import inventory_approval_result, submit_inventory_approval
from .security import INVENTORY_ADMINISTRATOR, INVENTORY_MANAGER, INVENTORY_SUPERVISOR


MAX_IMPORT_ROWS = 1000
ENTITY_MODELS = {
    "location": InventoryLocation,
    "lot": InventoryLotSerial,
    "package": InventoryPackage,
}


def _company_id(request):
    context = getattr(request, "organization_context", None)
    active = tuple(getattr(context, "active_company_ids", ()) or ())
    return (
        active[0]
        if active
        else getattr(getattr(request, "active_company", None), "pk", None)
        or getattr(getattr(request, "inventory_device", None), "company_id", None)
    )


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

    scan_steps = (
        ("Confirm", stock_count.status != InventoryStockCount.Status.DRAFT),
        ("Scan", stock_count.status in {
            InventoryStockCount.Status.IN_PROGRESS,
            InventoryStockCount.Status.COMPLETED,
            InventoryStockCount.Status.VALIDATED,
        }),
        ("Review", stock_count.status in {
            InventoryStockCount.Status.COMPLETED,
            InventoryStockCount.Status.VALIDATED,
        }),
        ("Validate", stock_count.status == InventoryStockCount.Status.VALIDATED),
    )
    return render(
        request,
        "inventory/stock_count_scanner.html",
        {
            "stock_count": stock_count,
            "lines": lines,
            "result": result,
            "error": error,
            "scan_steps": scan_steps,
        },
    )


@login_required
@require_http_methods(["GET", "POST"])
def inventory_picking_scan_queue(request):
    company_id = _company_id(request)
    if not company_id:
        raise PermissionDenied("Select an active company and branch before opening the Picking scanner.")
    queryset = scope_queryset(
        InventoryPicking.objects.select_related("company", "warehouse", "branch"),
        getattr(request, "organization_context", None),
    ).filter(
        company_id=company_id,
        status__in={InventoryPicking.Status.PARTIAL, InventoryPicking.Status.READY},
    )
    error = ""
    search = (request.POST.get("reference") if request.method == "POST" else request.GET.get("q", "")) or ""
    search = search.strip()
    if request.method == "POST" and search:
        exact = queryset.filter(reference=search).first()
        if exact:
            return redirect("inventory_picking_scanner", picking_id=exact.pk)
        error = "No scannable Picking matches that reference."
    if search:
        queryset = queryset.filter(
            Q(reference__icontains=search)
            | Q(destination_name__icontains=search)
            | Q(warehouse__name__icontains=search)
        )
    pickings = list(queryset.order_by("scheduled_date", "reference", "pk")[:100])
    return render(
        request,
        "inventory/picking_scan_queue.html",
        {"pickings": pickings, "search": search, "error": error},
    )


@login_required
@require_http_methods(["GET", "POST"])
def inventory_picking_scanner(request, picking_id):
    queryset = scope_queryset(
        InventoryPicking.objects.select_related("company", "warehouse", "branch"),
        getattr(request, "organization_context", None),
    )
    company_id = _company_id(request)
    if not company_id:
        raise PermissionDenied("Select an active company and branch before scanning inventory.")
    queryset = queryset.filter(company_id=company_id)
    picking = get_object_or_404(queryset, pk=picking_id)
    scanner_profile = scanner_profile_for_picking(picking)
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
                scans = [{
                    "barcode": request.POST.get("barcode", ""),
                    "qty": request.POST.get(
                        "qty",
                        str(scanner_profile.default_quantity if scanner_profile else "1"),
                    ),
                    "lot_barcode": request.POST.get("lot_barcode", ""),
                }]
            result = import_inventory_picking_barcodes(
                picking,
                scans,
                scanner_profile=scanner_profile,
                actor=request.user,
            )
        except (ValidationError, json.JSONDecodeError, UnicodeDecodeError) as exc:
            error = "; ".join(exc.messages) if isinstance(exc, ValidationError) else "Scan payload must be valid JSON."
        if wants_json:
            return JsonResponse(
                {"picking": picking.pk, "result": result, "error": error},
                status=400 if error else 200,
            )
        if not error:
            picking.refresh_from_db()

    lines = list(
        picking.lines.select_related("product", "location", "lot")
        .order_by("-updated_at", "pk")[:25]
    )
    scan_totals = dict(
        InventoryPickingScanEvent.objects.filter(picking=picking, is_undone=False)
        .values("picking_line_id")
        .annotate(total=Sum("quantity"))
        .values_list("picking_line_id", "total")
    )
    for line in lines:
        line.scan_accepted_quantity = scan_totals.get(line.pk, 0)
        line.scan_has_mismatch = line.scan_accepted_quantity != line.done_quantity
    scan_events = list(
        InventoryPickingScanEvent.objects.filter(picking=picking)
        .select_related("product", "operator", "undone_by", "picking_line")
        .order_by("-scanned_at", "-pk")[:50]
    )
    elevated_undo = request.user.is_superuser or request.user.groups.filter(
        name__in={INVENTORY_ADMINISTRATOR, INVENTORY_MANAGER, INVENTORY_SUPERVISOR}
    ).exists()
    for event in scan_events:
        event.can_undo = (
            not event.is_undone
            and picking.status in {InventoryPicking.Status.PARTIAL, InventoryPicking.Status.READY}
            and (elevated_undo or event.operator_id == request.user.pk)
        )
    scan_steps = (
        ("Confirm", picking.status != InventoryPicking.Status.DRAFT),
        ("Availability", picking.status in {
            InventoryPicking.Status.PARTIAL,
            InventoryPicking.Status.READY,
            InventoryPicking.Status.DONE,
        }),
        ("Scan & Review", picking.status in {
            InventoryPicking.Status.PARTIAL,
            InventoryPicking.Status.READY,
        }),
        ("Validate", picking.status == InventoryPicking.Status.DONE),
    )
    return render(
        request,
        "inventory/picking_scanner.html",
        {
            "picking": picking,
            "lines": lines,
            "result": result,
            "error": error,
            "scan_steps": scan_steps,
            "scanner_profile": scanner_profile,
            "scan_events": scan_events,
        },
    )


@login_required
@require_http_methods(["GET", "POST"])
def inventory_picking_batch_scanner(request, batch_id):
    company_id = _company_id(request)
    if not company_id:
        raise PermissionDenied("Select an active company and branch before scanning a Picking Batch.")
    batch = get_object_or_404(
        scope_queryset(
            InventoryPickingBatch.objects.select_related("company", "warehouse", "branch", "responsible"),
            getattr(request, "organization_context", None),
        ).filter(company_id=company_id),
        pk=batch_id,
    )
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
                scans = [{
                    "barcode": request.POST.get("barcode", ""),
                    "qty": request.POST.get("qty", "1"),
                    "client_request_id": request.POST.get("client_request_id", ""),
                    "lot_barcode": request.POST.get("lot_barcode", ""),
                }]
            result = import_inventory_picking_batch_barcodes(batch, scans, actor=request.user)
        except (ValidationError, json.JSONDecodeError, UnicodeDecodeError) as exc:
            error = "; ".join(exc.messages) if isinstance(exc, ValidationError) else "Scan payload must be valid JSON."
        if wants_json:
            return JsonResponse(
                {"batch": batch.pk, "result": result, "error": error},
                status=400 if error else 200,
            )
        if not error:
            batch.refresh_from_db()

    pickings = list(
        batch.pickings.select_related("warehouse").prefetch_related(
            "lines__product", "lines__location", "lines__lot"
        ).order_by("reference", "pk")[:100]
    )
    lines = [line for picking in pickings for line in picking.lines.all()]
    scan_totals = dict(
        InventoryPickingScanEvent.objects.filter(batch=batch, is_undone=False)
        .values("picking_line_id")
        .annotate(total=Sum("quantity"))
        .values_list("picking_line_id", "total")
    )
    for line in lines:
        line.scan_accepted_quantity = scan_totals.get(line.pk, 0)
        line.scan_has_mismatch = line.scan_accepted_quantity != line.done_quantity
    scan_events = list(
        InventoryPickingScanEvent.objects.filter(batch=batch)
        .select_related("product", "operator", "undone_by", "picking", "picking_line")
        .order_by("-scanned_at", "-pk")[:100]
    )
    elevated_undo = request.user.is_superuser or request.user.groups.filter(
        name__in={INVENTORY_ADMINISTRATOR, INVENTORY_MANAGER, INVENTORY_SUPERVISOR}
    ).exists()
    for event in scan_events:
        event.can_undo = (
            not event.is_undone
            and batch.status in {InventoryPickingBatch.Status.CONFIRMED, InventoryPickingBatch.Status.READY}
            and (elevated_undo or event.operator_id == request.user.pk)
        )
    return render(
        request,
        "inventory/picking_batch_scanner.html",
        {
            "batch": batch,
            "pickings": pickings,
            "lines": lines,
            "result": result,
            "error": error,
            "scan_events": scan_events,
        },
    )


@login_required
@require_http_methods(["POST"])
def inventory_picking_scanner_undo(request, picking_id, event_id):
    company_id = _company_id(request)
    if not company_id:
        raise PermissionDenied("Select an active company and branch before undoing a scan.")
    picking = get_object_or_404(
        scope_queryset(
            InventoryPicking.objects.all(),
            getattr(request, "organization_context", None),
        ).filter(company_id=company_id),
        pk=picking_id,
    )
    event = get_object_or_404(
        InventoryPickingScanEvent.objects.select_related("picking"),
        pk=event_id,
        picking=picking,
    )
    reason = request.POST.get("reason", "")
    undo_request_id = request.POST.get("undo_request_id", "")
    try:
        result = undo_inventory_picking_scan(
            event,
            request.user,
            reason=reason,
            undo_request_id=undo_request_id,
        )
    except ValidationError as exc:
        if request.headers.get("Accept") == "application/json":
            return JsonResponse({"error": "; ".join(exc.messages)}, status=400)
        messages.error(request, "; ".join(exc.messages))
    else:
        if request.headers.get("Accept") == "application/json":
            return JsonResponse(result)
        messages.success(request, "Picking scan was undone.")
    return redirect("inventory_picking_scanner", picking_id=picking_id)


@login_required
@require_http_methods(["POST"])
def inventory_picking_batch_scanner_undo(request, batch_id, event_id):
    company_id = _company_id(request)
    if not company_id:
        raise PermissionDenied("Select an active company and branch before undoing a batch scan.")
    batch = get_object_or_404(
        scope_queryset(
            InventoryPickingBatch.objects.all(),
            getattr(request, "organization_context", None),
        ).filter(company_id=company_id),
        pk=batch_id,
    )
    event = get_object_or_404(
        InventoryPickingScanEvent.objects.select_related("picking"),
        pk=event_id,
        batch=batch,
    )
    try:
        result = undo_inventory_picking_scan(
            event,
            request.user,
            reason=request.POST.get("reason", ""),
            undo_request_id=request.POST.get("undo_request_id", ""),
        )
    except ValidationError as exc:
        if request.headers.get("Accept") == "application/json":
            return JsonResponse({"error": "; ".join(exc.messages)}, status=400)
        messages.error(request, "; ".join(exc.messages))
    else:
        if request.headers.get("Accept") == "application/json":
            return JsonResponse(result)
        messages.success(request, "Batch Picking scan was undone.")
    return redirect("inventory_picking_batch_scanner", batch_id=batch_id)


def _inventory_batch_api_payload(request):
    if not request.content_type or not request.content_type.lower().startswith("application/json"):
        raise ValidationError("Inventory mobile requests must use application/json.")
    try:
        payload = json.loads(request.body.decode("utf-8") or "{}")
    except (json.JSONDecodeError, UnicodeDecodeError) as exc:
        raise ValidationError("Request body must be valid JSON.") from exc
    if not isinstance(payload, dict):
        raise ValidationError("Inventory mobile request must be a JSON object.")
    return payload


def _inventory_batch_api_error(exc):
    message = "; ".join(exc.messages)
    lowered = message.lower()
    error_type = "failed"
    if "request id" in lowered or "barcode" in lowered or "quantity" in lowered or "invalid" in lowered:
        error_type = "invalid"
    elif "already scanned" in lowered or "duplicate" in lowered:
        error_type = "duplicate_serial"
    elif "exceed" in lowered or "reserved quantity" in lowered:
        error_type = "qty_exceeded"
    elif "lot" in lowered and ("match" in lowered or "scan the lot" in lowered):
        error_type = "lot_mismatch" if "match" in lowered else "needs_lot"
    elif "not a demand line" in lowered or "not a member" in lowered or "not expected" in lowered:
        error_type = "item_not_expected"
    elif "only" in lowered and ("batch" in lowered or "picking" in lowered):
        error_type = "blocked"
    return {
        "ok": False,
        "error_type": error_type,
        "message": message,
    }


def _inventory_batch_api_scope(request, batch_id):
    company_id = _company_id(request)
    if not company_id:
        raise PermissionDenied("Select an active company before using the Picking Batch scanner.")
    queryset = scope_queryset(
        InventoryPickingBatch.objects.select_related("company", "warehouse", "branch"),
        getattr(request, "organization_context", None),
    ).filter(company_id=company_id)
    device = getattr(request, "inventory_device", None)
    if device and device.warehouse_id:
        queryset = queryset.filter(warehouse_id=device.warehouse_id)
    return get_object_or_404(queryset, pk=batch_id)


def _inventory_picking_api_scope(request, picking_id):
    company_id = _company_id(request)
    if not company_id:
        raise PermissionDenied("Select an active company before using the Picking scanner.")
    queryset = scope_queryset(
        InventoryPicking.objects.select_related("company", "warehouse", "branch"),
        getattr(request, "organization_context", None),
    ).filter(company_id=company_id)
    device = getattr(request, "inventory_device", None)
    if device and device.warehouse_id:
        queryset = queryset.filter(warehouse_id=device.warehouse_id)
    return get_object_or_404(queryset, pk=picking_id)


def _inventory_shipment_chain_scope(request, chain_id):
    company_id = _company_id(request)
    if not company_id:
        raise PermissionDenied("Select an active company before using shipment chains.")
    queryset = scope_queryset(
        InventoryShipmentChain.objects.select_related(
            "company", "branch", "warehouse", "source_picking", "packing_picking", "delivery_picking",
        ),
        getattr(request, "organization_context", None),
    ).filter(company_id=company_id)
    device = getattr(request, "inventory_device", None)
    if device and device.warehouse_id:
        queryset = queryset.filter(warehouse_id=device.warehouse_id)
    return get_object_or_404(queryset, pk=chain_id)


def _inventory_shipment_chain_data(chain):
    lines = chain.lines.select_related(
        "product", "source_picking", "source_line", "target_picking", "target_line", "source_location",
    ).order_by("sequence", "pk")
    stages = [
        {"role": "pick", "id": chain.source_picking_id, "reference": chain.source_picking.reference, "state": chain.source_picking.status},
        {"role": "pack", "id": chain.packing_picking_id, "reference": chain.packing_picking.reference, "state": chain.packing_picking.status},
    ]
    if chain.delivery_picking_id:
        stages.append(
            {"role": "delivery", "id": chain.delivery_picking_id, "reference": chain.delivery_picking.reference, "state": chain.delivery_picking.status}
        )
    return {
        "id": chain.pk,
        "reference": chain.reference,
        "chain_version": chain.chain_version,
        "state": chain.status,
        "warehouse_id": chain.warehouse_id,
        "stages": stages,
        "lines": [
            {
                "id": line.pk,
                "sequence": line.sequence,
                "product_id": line.product_id,
                "sku": line.product.sku,
                "product_name": line.product.name,
                "quantity": str(line.quantity),
                "source_picking_id": line.source_picking_id,
                "source_line_id": line.source_line_id,
                "target_picking_id": line.target_picking_id,
                "target_line_id": line.target_line_id,
                "source_location_id": line.source_location_id,
            }
            for line in lines
        ],
        "allowed_actions": {
            "can_start": chain.status == InventoryShipmentChain.Status.READY,
            "can_refresh": chain.status in {
                InventoryShipmentChain.Status.READY,
                InventoryShipmentChain.Status.IN_PROGRESS,
            },
            "can_cancel": chain.status in {
                InventoryShipmentChain.Status.DRAFT,
                InventoryShipmentChain.Status.READY,
                InventoryShipmentChain.Status.IN_PROGRESS,
            },
        },
    }


def _inventory_validation_job_data(job):
    return {
        "id": job.pk,
        "batch_id": job.batch_id,
        "status": job.status,
        "client_request_id": job.client_request_id,
        "celery_task_id": job.celery_task_id,
        "wizard_options": job.wizard_options,
        "result": job.result,
        "error_message": job.error_message,
        "attempt_count": job.attempt_count,
        "requested_at": job.requested_at.isoformat() if job.requested_at else None,
        "started_at": job.started_at.isoformat() if job.started_at else None,
        "finished_at": job.finished_at.isoformat() if job.finished_at else None,
    }


@inventory_api_auth_required
@require_http_methods(["POST"])
def inventory_shipment_chain_api_create(request):
    actor = inventory_api_actor(request)
    try:
        payload = _inventory_batch_api_payload(request)
        company_id = _company_id(request)
        if not company_id:
            raise ValidationError("Select an active company before creating a shipment chain.")
        source_id = payload.get("source_picking_id") or payload.get("pick_id")
        packing_id = payload.get("packing_picking_id") or payload.get("pack_id")
        delivery_id = payload.get("delivery_picking_id") or payload.get("delivery_id")
        if source_id in (None, "") or packing_id in (None, ""):
            raise ValidationError("source_picking_id and packing_picking_id are required.")
        source = _inventory_picking_api_scope(request, source_id)
        packing = _inventory_picking_api_scope(request, packing_id)
        delivery = _inventory_picking_api_scope(request, delivery_id) if delivery_id not in (None, "") else None
        chain = create_inventory_shipment_chain(
            source_picking=source,
            packing_picking=packing,
            delivery_picking=delivery,
            actor=actor,
            chain_version=str(payload.get("chain_version") or InventoryShipmentChain.ChainVersion.V2),
            reference=str(payload.get("reference") or "").strip(),
        )
        data = {"ok": True, **_inventory_shipment_chain_data(chain)}
    except ValidationError as exc:
        data = _inventory_batch_api_error(exc)
    return JsonResponse({"status": "success", "message": "Shipment chain created", "data": data})


@inventory_api_auth_required
@require_http_methods(["GET"])
def inventory_shipment_chain_api_detail(request, chain_id):
    return JsonResponse(
        {
            "status": "success",
            "message": "Shipment chain loaded",
            "data": _inventory_shipment_chain_data(_inventory_shipment_chain_scope(request, chain_id)),
        }
    )


@inventory_api_auth_required
@require_http_methods(["POST"])
def inventory_shipment_chain_action_api(request, chain_id, action):
    chain = _inventory_shipment_chain_scope(request, chain_id)
    actor = inventory_api_actor(request)
    actions = {
        "start": start_inventory_shipment_chain,
        "refresh": refresh_inventory_shipment_chain,
        "cancel": cancel_inventory_shipment_chain,
    }
    try:
        handler = actions.get(action)
        if handler is None:
            raise ValidationError(f"Unknown shipment-chain action: {action}.")
        updated = handler(chain, actor)
        data = {"ok": True, **_inventory_shipment_chain_data(updated)}
    except ValidationError as exc:
        data = _inventory_batch_api_error(exc)
    return JsonResponse({"status": "success", "message": f"Shipment chain {action} processed", "data": data})


@login_required
@require_http_methods(["POST"])
def inventory_scanner_device_rotate_token(request, device_id):
    """Issue a scanner credential once; only Inventory approvers can rotate it."""
    company_id = _company_id(request)
    elevated = request.user.is_superuser or request.user.groups.filter(
        name__in={INVENTORY_ADMINISTRATOR, INVENTORY_MANAGER}
    ).exists()
    if not company_id or not elevated:
        raise PermissionDenied("Only Inventory administrators can rotate scanner credentials.")
    device = get_object_or_404(
        scope_queryset(
            InventoryScannerDevice.objects.select_related("company", "warehouse", "operator"),
            getattr(request, "organization_context", None),
        ).filter(company_id=company_id),
        pk=device_id,
    )
    raw_token = device.issue_token()
    return JsonResponse(
        {
            "status": "success",
            "message": "Scanner token issued. Store it securely; it will not be shown again.",
            "data": {
                "id": device.pk,
                "code": device.code,
                "device_uuid": device.device_uuid,
                "token": raw_token,
            },
        }
    )


@inventory_api_auth_required
@require_http_methods(["GET"])
def inventory_picking_api_detail(request, picking_id):
    """Single Picking scan context for the HMX-style mobile client."""
    picking = _inventory_picking_api_scope(request, picking_id)
    lines = list(picking.lines.select_related("product", "lot").order_by("pk")[:MAX_IMPORT_ROWS])
    return JsonResponse(
        {
            "status": "success",
            "message": "Picking scan context loaded",
            "data": {
                "id": picking.pk,
                "reference": picking.reference,
                "state": picking.status,
                "warehouse_id": picking.warehouse_id,
                "lines": [
                    {
                        "id": line.pk,
                        "product_id": line.product_id,
                        "sku": line.product.sku,
                        "product_name": line.product.name,
                        "lot_id": line.lot_id,
                        "lot_name": line.lot.name if line.lot_id else None,
                        "demand_qty": str(line.requested_quantity),
                        "reserved_qty": str(line.reserved_quantity),
                        "done_qty": str(line.done_quantity),
                        "remaining_qty": str(max(line.requested_quantity - line.done_quantity, 0)),
                    }
                    for line in lines
                ],
                "allowed_actions": {
                    "can_scan": picking.status in {
                        InventoryPicking.Status.PARTIAL,
                        InventoryPicking.Status.READY,
                    },
                    "can_undo": picking.status in {
                        InventoryPicking.Status.PARTIAL,
                        InventoryPicking.Status.READY,
                    },
                },
            },
        }
    )


@inventory_api_auth_required
@require_http_methods(["POST"])
def inventory_picking_scan_api(request, picking_id):
    """Single-item mobile Picking scan with HMX's HTTP-200 domain rejection contract."""
    picking = _inventory_picking_api_scope(request, picking_id)
    actor = inventory_api_actor(request)
    try:
        payload = _inventory_batch_api_payload(request)
        result = import_inventory_picking_barcodes(
            picking,
            [payload],
            scanner_profile=scanner_profile_for_picking(picking),
            actor=actor,
        )[0]
        data = {"ok": True, **result}
    except ValidationError as exc:
        data = _inventory_batch_api_error(exc)
    return JsonResponse(
        {"status": "success", "message": "Picking scan processed", "data": data}
    )


@inventory_api_auth_required
@require_http_methods(["POST"])
def inventory_picking_scan_undo_api(request, picking_id):
    """Single-item mobile Picking Undo, selected by event/record ID."""
    picking = _inventory_picking_api_scope(request, picking_id)
    actor = inventory_api_actor(request)
    try:
        payload = _inventory_batch_api_payload(request)
        event_id = payload.get("event_id") or payload.get("record_id")
        try:
            event_id = int(event_id)
        except (TypeError, ValueError) as exc:
            raise ValidationError("Scan event ID is invalid.") from exc
        event = InventoryPickingScanEvent.objects.get(pk=event_id, picking=picking)
        data = {
            "ok": True,
            **undo_inventory_picking_scan(
                event,
                actor,
                reason=str(payload.get("reason") or "").strip(),
                undo_request_id=str(payload.get("undo_request_id") or "").strip(),
            ),
        }
    except (ValidationError, InventoryPickingScanEvent.DoesNotExist) as exc:
        if isinstance(exc, InventoryPickingScanEvent.DoesNotExist):
            data = {"ok": False, "error_type": "select_event", "message": "Scan event was not found."}
        else:
            data = _inventory_batch_api_error(exc)
    return JsonResponse(
        {"status": "success", "message": "Picking scan undone", "data": data}
    )


@inventory_api_auth_required
@require_http_methods(["GET"])
def inventory_picking_batch_api_detail(request, batch_id):
    """HMX-compatible Batch Operation detail payload for mobile scan clients."""
    batch = _inventory_batch_api_scope(request, batch_id)
    pickings = list(
        batch.pickings.prefetch_related("lines__product", "lines__lot")
        .order_by("reference", "pk")[:100]
    )

    line_rows = []
    for picking in pickings:
        for line in picking.lines.all():
            line_rows.append(
                {
                    "id": line.pk,
                    "picking_id": picking.pk,
                    "picking_reference": picking.reference,
                    "product_id": line.product_id,
                    "sku": line.product.sku,
                    "product_name": line.product.name,
                    "lot_id": line.lot_id,
                    "lot_name": line.lot.name if line.lot_id else None,
                    "demand_qty": str(line.requested_quantity),
                    "reserved_qty": str(line.reserved_quantity),
                    "done_qty": str(line.done_quantity),
                    "remaining_qty": str(max(line.requested_quantity - line.done_quantity, 0)),
                }
            )
    validation_job = batch.validation_jobs.order_by("-pk").first()
    return JsonResponse(
        {
            "status": "success",
            "message": "Batch operation loaded",
            "data": {
                "id": batch.pk,
                "reference": batch.reference,
                "batch_type": batch.batch_type,
                "state": batch.status,
                "approval_status": batch.approval_status,
                "validation_job": _inventory_validation_job_data(validation_job) if validation_job else None,
                "warehouse_id": batch.warehouse_id,
                "pickings": [
                    {"id": picking.pk, "reference": picking.reference, "state": picking.status}
                    for picking in pickings
                ],
                "lines": line_rows,
                "allowed_actions": {
                    "can_scan": batch.status in {
                        InventoryPickingBatch.Status.CONFIRMED,
                        InventoryPickingBatch.Status.READY,
                    },
                    "can_confirm": batch.status == InventoryPickingBatch.Status.DRAFT,
                    "can_submit": (
                        batch.status == InventoryPickingBatch.Status.DRAFT
                        and batch.approval_status == InventoryPickingBatch.ApprovalStatus.APPROVED
                    ),
                    "can_approve": (
                        batch.status == InventoryPickingBatch.Status.DRAFT
                        and batch.approval_status == InventoryPickingBatch.ApprovalStatus.PENDING
                    ),
                    "can_ready": batch.status == InventoryPickingBatch.Status.CONFIRMED,
                    "can_validate": batch.status == InventoryPickingBatch.Status.READY,
                    "can_poll_validation": batch.status == InventoryPickingBatch.Status.VALIDATING,
                    "can_retry_validate": batch.status == InventoryPickingBatch.Status.FAILED,
                    "can_cancel": batch.status in {
                        InventoryPickingBatch.Status.DRAFT,
                        InventoryPickingBatch.Status.CONFIRMED,
                        InventoryPickingBatch.Status.READY,
                        InventoryPickingBatch.Status.FAILED,
                    },
                },
            },
        }
    )


@inventory_api_auth_required
@require_http_methods(["GET"])
def inventory_picking_batch_validation_api_detail(request, batch_id, job_id):
    batch = _inventory_batch_api_scope(request, batch_id)
    job = get_object_or_404(
        InventoryPickingValidationJob.objects.select_related("batch", "requested_by"),
        pk=job_id,
        batch=batch,
    )
    return JsonResponse(
        {
            "status": "success",
            "message": "Batch validation job loaded",
            "data": _inventory_validation_job_data(job),
        }
    )


@inventory_api_auth_required
@require_http_methods(["POST"])
def inventory_picking_batch_scan_api(request, batch_id):
    """HMX-compatible single-item mobile Batch Picking scan endpoint."""
    batch = _inventory_batch_api_scope(request, batch_id)
    actor = inventory_api_actor(request)
    try:
        payload = _inventory_batch_api_payload(request)
        results = import_inventory_picking_batch_barcodes(
            batch,
            [payload],
            actor=actor,
        )
        data = {"ok": True, **results[0]}
    except ValidationError as exc:
        data = _inventory_batch_api_error(exc)
    return JsonResponse(
        {"status": "success", "message": "Batch scan processed", "data": data}
    )


@inventory_api_auth_required
@require_http_methods(["POST"])
def inventory_picking_batch_scan_undo_api(request, batch_id):
    """HMX-compatible mobile Undo endpoint; record_id is optional for latest-scan Undo."""
    batch = _inventory_batch_api_scope(request, batch_id)
    actor = inventory_api_actor(request)
    try:
        payload = _inventory_batch_api_payload(request)
        data = {"ok": True, **undo_inventory_picking_batch_scan(batch, payload, actor=actor)}
    except ValidationError as exc:
        data = _inventory_batch_api_error(exc)
    return JsonResponse(
        {"status": "success", "message": "Batch scan undone", "data": data}
    )


@inventory_api_auth_required
@require_http_methods(["POST"])
def inventory_picking_batch_action_api(request, batch_id, action):
    """Expose the mobile Batch Operation lifecycle with local Picking semantics."""
    batch = _inventory_batch_api_scope(request, batch_id)
    actor = inventory_api_actor(request)
    try:
        payload = _inventory_batch_api_payload(request)
        if action in {"validate", "retry_validate"}:
            job = queue_inventory_picking_batch_validation(
                batch,
                actor,
                wizard_options=payload,
                client_request_id=(
                    payload.get("client_request_id")
                    or payload.get("request_id")
                    or ""
                ),
            )
            batch.refresh_from_db()
            data = {
                "ok": True,
                "id": batch.pk,
                "reference": batch.reference,
                "state": batch.status,
                "approval_status": batch.approval_status,
                "validation_job": _inventory_validation_job_data(job),
                "wizard_options": job.wizard_options,
            }
            return JsonResponse(
                {
                    "status": "success",
                    "message": "Batch validation queued",
                    "data": data,
                },
                status=202,
            )
        actions = {
            "confirm": confirm_inventory_picking_batch,
            "check_availability": check_inventory_picking_batch_availability,
            "ready": ready_inventory_picking_batch,
            "complete": complete_inventory_picking_batch,
            "cancel": cancel_inventory_picking_batch,
        }
        if action == "submit":
            updated = submit_inventory_approval(batch, actor)
            data = {
                "ok": True,
                "id": updated.pk,
                "reference": updated.reference,
                "state": updated.status,
                "approval_status": updated.approval_status,
            }
            return JsonResponse(
                {
                    "status": "success",
                    "message": "Batch operation submitted for approval",
                    "data": data,
                }
            )
        if action in {"approve", "reject"}:
            elevated = actor.is_superuser or actor.groups.filter(
                name__in={INVENTORY_ADMINISTRATOR, INVENTORY_MANAGER, INVENTORY_SUPERVISOR}
            ).exists()
            if not elevated:
                raise PermissionDenied("Only an Inventory approver can decide this Batch Operation.")
            updated = inventory_approval_result(
                batch,
                action,
                actor,
                reason=str(payload.get("reason") or payload.get("comments") or "").strip(),
            )
            data = {
                "ok": True,
                "id": updated.pk,
                "reference": updated.reference,
                "state": updated.status,
                "approval_status": updated.approval_status,
            }
            return JsonResponse(
                {
                    "status": "success",
                    "message": f"Batch operation {action}d",
                    "data": data,
                }
            )
        handler = actions.get(action)
        if handler is None:
            raise ValidationError(f"Unknown Batch Operation action: {action}.")
        updated = handler(batch, actor)
        data = {
            "ok": True,
            "id": updated.pk,
            "reference": updated.reference,
            "state": updated.status,
            "approval_status": updated.approval_status,
            "payload": payload,
        }
    except ValidationError as exc:
        data = _inventory_batch_api_error(exc)
    return JsonResponse(
        {
            "status": "success",
            "message": f"Batch operation {action} processed",
            "data": data,
        }
    )
