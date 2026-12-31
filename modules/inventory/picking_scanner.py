"""Bounded barcode choreography for GS Shop outbound Picking execution."""

from collections import defaultdict
from decimal import Decimal, InvalidOperation

from django.core.exceptions import ValidationError
from django.db import transaction
from django.db.models import Q
from django.utils import timezone

from core.models import Product

from .models import (
    InventoryLotSerial,
    InventoryPicking,
    InventoryPickingBatch,
    InventoryPickingLine,
    InventoryPickingScanMove,
    InventoryPickingScanEvent,
    InventoryProductBarcode,
    InventoryScannerProfile,
    picking_scan_undo_write_grant,
)


MAX_PICKING_SCANS = 1000
QTY_QUANTUM = Decimal("0.001")
ZERO = Decimal("0")


def scanner_profile_for_picking(picking):
    """Resolve the warehouse profile first, then the company's fallback profile."""
    company_id = getattr(picking, "company_id", None)
    warehouse_id = getattr(picking, "warehouse_id", None)
    if not company_id:
        return None
    return (
        InventoryScannerProfile.objects.filter(
            company_id=company_id,
            active=True,
        )
        .filter(warehouse_id=warehouse_id)
        .order_by("pk")
        .first()
        or InventoryScannerProfile.objects.filter(
            company_id=company_id,
            warehouse__isnull=True,
            active=True,
        )
        .order_by("pk")
        .first()
    )


def _scan_quantity(value):
    try:
        quantity = Decimal(str(value if value is not None else 1))
    except (InvalidOperation, TypeError, ValueError) as exc:
        raise ValidationError("Scanned quantity is invalid.") from exc
    if quantity <= 0:
        raise ValidationError("Scanned quantity must be greater than zero.")
    if quantity.quantize(QTY_QUANTUM) != quantity:
        raise ValidationError("Scanned quantity cannot have more than three decimal places.")
    return quantity


def _client_request_id(item):
    value = str(item.get("client_request_id") or item.get("request_id") or "").strip()
    if not value:
        raise ValidationError("Client scan request ID is required.")
    if len(value) > 128:
        raise ValidationError("Client scan request ID cannot exceed 128 characters.")
    return value


def _barcode_lookup_values(value):
    """Match HMX's exact barcode lookup plus its UPC-A/EAN-13 fallback."""
    normalized = str(value or "").strip()
    values = [normalized] if normalized else []
    if normalized.isdigit():
        if len(normalized) == 12:
            values.append(f"0{normalized}")
        elif len(normalized) == 13 and normalized.startswith("0"):
            values.append(normalized[1:])
    return values


def _stage_scan_move(*, picking, batch, line, product, lot, quantity, uom, operator):
    """Create or extend the unposted move represented by an accepted scan."""
    is_serial = lot is not None and lot.tracking_type == InventoryLotSerial.TrackingType.SERIAL
    scan_move = None
    if not is_serial:
        scan_move = (
            InventoryPickingScanMove.objects.select_for_update()
            .filter(
                picking=picking,
                batch=batch,
                picking_line=line,
                product=product,
                lot=lot,
                status=InventoryPickingScanMove.Status.OPEN,
            )
            .order_by("pk")
            .first()
        )
    if scan_move is None:
        scan_move = InventoryPickingScanMove.objects.create(
            picking=picking,
            batch=batch,
            picking_line=line,
            product=product,
            lot=lot,
            quantity=quantity,
            uom=uom,
            created_by=operator,
        )
    else:
        scan_move.quantity += quantity
        scan_move.save(update_fields=["quantity", "updated_at"])
    return scan_move


def import_inventory_picking_barcodes(picking, scans, *, scanner_profile=None, actor=None, batch=None):
    """Apply product/lot scans to done quantities in a Ready Picking.

    The scan contract mirrors the HMX operator choreography while keeping the
    GS Shop workflow explicit: scan, resolve a demand line, increment Done, and
    let the existing Validate action consume the reservation and post stock.
    """
    if not isinstance(scans, list) or not scans:
        raise ValidationError("No items scanned. Please scan at least one barcode before importing.")
    if len(scans) > MAX_PICKING_SCANS:
        raise ValidationError(f"A Picking import supports at most {MAX_PICKING_SCANS} scans.")

    locked_batch = None
    if batch is not None:
        locked_batch = InventoryPickingBatch.objects.select_for_update(of=("self",)).get(
            pk=getattr(batch, "pk", batch)
        )
        if locked_batch.status not in {
            InventoryPickingBatch.Status.CONFIRMED,
            InventoryPickingBatch.Status.READY,
        }:
            raise ValidationError("Batch scanning is only available on a Confirmed or Ready Picking Batch.")
    locked = InventoryPicking.objects.select_for_update(of=("self",)).get(
        pk=getattr(picking, "pk", picking)
    )
    if locked_batch is not None:
        if not locked_batch.pickings.filter(pk=locked.pk).exists():
            raise ValidationError("This Picking is not a member of the selected Picking Batch.")
        if locked.company_id != locked_batch.company_id or locked.warehouse_id != locked_batch.warehouse_id:
            raise ValidationError("Picking Batch members must use the same company and warehouse.")
    scanner_profile = scanner_profile or scanner_profile_for_picking(locked)
    if locked.status not in {
        InventoryPicking.Status.PARTIAL,
        InventoryPicking.Status.READY,
    }:
        raise ValidationError("Products can only be scanned on a Partially Available or Ready Picking.")

    normalized = []
    barcode_values = set()
    lot_lookup_values = set()
    explicit_product_ids = set()
    explicit_lot_ids = set()
    for item in scans:
        if not isinstance(item, dict):
            raise ValidationError("Scanned product data is invalid.")
        barcode = str(item.get("barcode") or item.get("code") or "").strip()
        product_id = item.get("product_id")
        lot_id = item.get("lot_id")
        lot_barcode = str(item.get("lot_barcode") or "").strip()
        line_id = item.get("demand_id") or item.get("line_id") or item.get("picking_line_id")
        if scanner_profile and not scanner_profile.allow_lot_scan and (lot_id or lot_barcode):
            raise ValidationError("This Picking Scanner Profile does not allow lot or serial scans.")
        if scanner_profile and not scanner_profile.allow_manual_product and not barcode and not product_id and not lot_barcode:
            raise ValidationError("This Picking Scanner Profile requires a barcode scan.")
        if product_id not in (None, ""):
            try:
                product_id = int(product_id)
            except (TypeError, ValueError) as exc:
                raise ValidationError("Scanned product is invalid.") from exc
            if product_id <= 0:
                raise ValidationError("Scanned product is invalid.")
            explicit_product_ids.add(product_id)
        else:
            product_id = None
        if lot_id not in (None, ""):
            try:
                lot_id = int(lot_id)
            except (TypeError, ValueError) as exc:
                raise ValidationError("Scanned lot is invalid.") from exc
            if lot_id <= 0:
                raise ValidationError("Scanned lot is invalid.")
            explicit_lot_ids.add(lot_id)
        else:
            lot_id = None
        if line_id not in (None, ""):
            try:
                line_id = int(line_id)
            except (TypeError, ValueError) as exc:
                raise ValidationError("Scanned Picking line is invalid.") from exc
            if line_id <= 0:
                raise ValidationError("Scanned Picking line is invalid.")
        else:
            line_id = None
        if not barcode and not product_id and not lot_id and not lot_barcode:
            raise ValidationError("Scanned product is missing.")
        quantity = _scan_quantity(item.get("qty", item.get("quantity", 1)))
        normalized.append(
            (barcode, product_id, lot_id, lot_barcode, quantity, _client_request_id(item), line_id)
        )
        barcode_values.update(_barcode_lookup_values(barcode))
        barcode_values.update(_barcode_lookup_values(lot_barcode))
        lot_lookup_values.update(_barcode_lookup_values(lot_barcode or barcode))

    product_filter = Q(pk__in=explicit_product_ids)
    if barcode_values:
        product_filter |= Q(barcode__in=sorted(barcode_values))
    products = list(
        Product.objects.filter(
            product_filter,
            company_id=locked.company_id,
            product_type=Product.ProductType.STOCKABLE,
            active=True,
        ).order_by("pk")[: MAX_PICKING_SCANS + 1]
    )
    if len(products) > MAX_PICKING_SCANS:
        raise ValidationError(f"A Picking import matched more than {MAX_PICKING_SCANS} products.")
    lots = list(
        InventoryLotSerial.objects.filter(
            Q(pk__in=explicit_lot_ids)
            | Q(barcode__in=sorted(lot_lookup_values))
            | Q(name__in=sorted(lot_lookup_values)),
            company_id=locked.company_id,
            status=InventoryLotSerial.Status.ACTIVE,
        ).select_related("product").order_by("pk")[: MAX_PICKING_SCANS + 1]
    )
    if len(lots) > MAX_PICKING_SCANS:
        raise ValidationError(f"A Picking import matched more than {MAX_PICKING_SCANS} lots.")
    product_barcodes = list(
        InventoryProductBarcode.objects.filter(
            company_id=locked.company_id,
            barcode__in=sorted(barcode_values),
            active=True,
            product__product_type=Product.ProductType.STOCKABLE,
            product__active=True,
        ).select_related("product").order_by("pk")[: MAX_PICKING_SCANS + 1]
    )
    if len(product_barcodes) > MAX_PICKING_SCANS:
        raise ValidationError(f"A Picking import matched more than {MAX_PICKING_SCANS} product barcodes.")

    products_by_key = {product.pk: product for product in products}
    for product in products:
        for barcode_key in _barcode_lookup_values(product.barcode):
            products_by_key[barcode_key] = product
    lots_by_key = {lot.pk: lot for lot in lots}
    for lot in lots:
        for lot_key in {lot.name, *_barcode_lookup_values(lot.barcode)}:
            if lot_key in lots_by_key and lots_by_key[lot_key].pk != lot.pk:
                lots_by_key[lot_key] = False
            else:
                lots_by_key[lot_key] = lot
    product_barcodes_by_key = {}
    for product_barcode in product_barcodes:
        for barcode_key in _barcode_lookup_values(product_barcode.barcode):
            if barcode_key in product_barcodes_by_key:
                existing_barcode = product_barcodes_by_key[barcode_key]
                if existing_barcode is not False and existing_barcode.pk != product_barcode.pk:
                    product_barcodes_by_key[barcode_key] = False
            else:
                product_barcodes_by_key[barcode_key] = product_barcode

    lines = list(
        locked.lines.select_for_update(of=("self",))
        .select_related("product", "lot")
        .order_by("pk")[: MAX_PICKING_SCANS + 1]
    )
    if len(lines) > MAX_PICKING_SCANS:
        raise ValidationError("Picking lines exceed the supported scan limit.")
    lines_by_product = defaultdict(list)
    lines_by_product_lot = {}
    lines_by_id = {}
    for line in lines:
        lines_by_id[line.pk] = line
        lines_by_product[line.product_id].append(line)
        lines_by_product_lot[(line.product_id, line.lot_id)] = line

    changed_lines = {}
    result = []
    if actor is None or not getattr(actor, "is_authenticated", False):
        raise ValidationError("An authenticated operator is required to scan a Picking.")
    operator = actor
    for barcode, product_id, lot_id, lot_barcode, quantity, client_request_id, line_id in normalized:
        existing_query = InventoryPickingScanEvent.objects.filter(
            client_request_id=client_request_id,
            is_undone=False,
        )
        existing_query = existing_query.filter(operator=operator)
        existing = existing_query.select_related("picking_line", "product").first()
        if existing is not None:
            current_line = changed_lines.get(existing.picking_line_id, existing.picking_line)
            result.append({
                "event_id": existing.pk,
                "record_id": existing.pk,
                "idempotent": True,
                "line_id": existing.picking_line_id,
                "product_id": existing.product_id,
                "sku": existing.product.sku,
                "product": {
                    "id": existing.product_id,
                    "name": existing.product.name,
                    "code": existing.product.sku,
                },
                "quantity": str(existing.quantity),
                "uom": existing.uom,
                "lot_id": existing.lot_id,
                "scan_move_id": existing.scan_move_id,
                "done_quantity": str(current_line.done_quantity),
                "reserved_quantity": str(current_line.reserved_quantity),
                "done_qty": str(current_line.done_quantity),
                "demand_qty": str(current_line.requested_quantity),
                "remaining_qty": str(max(current_line.requested_quantity - current_line.done_quantity, ZERO)),
                "line_complete": current_line.done_quantity >= current_line.requested_quantity,
            })
            continue
        product = products_by_key.get(product_id) if product_id else products_by_key.get(barcode)
        lot = lots_by_key.get(lot_id) if lot_id else lots_by_key.get(lot_barcode or barcode)
        if lot is False:
            raise ValidationError("Scanned lot matches more than one active lot.")
        product_barcode = None if lot is not None else product_barcodes_by_key.get(barcode)
        if product_barcode is False:
            raise ValidationError("Scanned barcode matches more than one active product barcode.")
        if product is None and product_barcode is not None:
            product = product_barcode.product
        if product_barcode is not None and product_barcode.product_id != product.pk:
            raise ValidationError("Scanned barcode does not belong to the selected product.")
        if scanner_profile and not scanner_profile.allow_lot_scan and lot is not None:
            raise ValidationError("This Picking Scanner Profile does not allow lot or serial scans.")
        if product is None and lot is not None:
            product = lot.product
        if product is None:
            identity = product_id or barcode or lot_barcode
            raise ValidationError(f"Product {identity} does not exist in the active company.")
        if lot is not None and lot.product_id != product.pk:
            raise ValidationError("Scanned lot does not belong to the scanned product.")
        product_tracking = getattr(product, "tracking_type", Product.TrackingType.NONE)
        if product_tracking in {Product.TrackingType.LOT, Product.TrackingType.SERIAL} and lot is None:
            raise ValidationError(f"Scan the lot or serial barcode for {product.sku}.")
        if lot is not None and product_tracking in {Product.TrackingType.LOT, Product.TrackingType.SERIAL}:
            expected_lot_tracking = (
                InventoryLotSerial.TrackingType.SERIAL
                if product_tracking == Product.TrackingType.SERIAL
                else InventoryLotSerial.TrackingType.LOT
            )
            if lot.tracking_type != expected_lot_tracking:
                raise ValidationError(f"Scanned lot or serial type does not match {product.sku}.")
        candidates = lines_by_product.get(product.pk, [])
        if line_id is not None:
            line = lines_by_id.get(line_id)
        elif lot is not None:
            line = lines_by_product_lot.get((product.pk, lot.pk))
        elif len(candidates) == 1:
            line = candidates[0]
        elif not candidates:
            line = None
        else:
            raise ValidationError(
                f"Product {product.sku} has multiple Picking lines; scan its lot or provide lot_id."
            )
        if line is None:
            raise ValidationError(f"Product {product.sku} is not a demand line on this Picking.")
        if line_id is not None:
            if line is None:
                raise ValidationError("The requested Picking line is outside this Picking.")
            if line.product_id != product.pk or (lot is not None and line.lot_id not in (None, lot.pk)):
                raise ValidationError("The scanned item does not match the requested Picking line.")
        if line.lot_id and lot is None:
            raise ValidationError(f"Scan the lot or serial barcode for {product.sku}.")
        if product_barcode is not None:
            quantity = _scan_quantity(quantity * product_barcode.quantity_factor)
        if lot is not None and lot.tracking_type == InventoryLotSerial.TrackingType.SERIAL:
            if quantity != Decimal("1"):
                raise ValidationError("Serial-number scans must use quantity 1.")
            serial_events = InventoryPickingScanEvent.objects.filter(lot=lot, is_undone=False)
            serial_events = (
                serial_events.filter(batch=locked_batch)
                if locked_batch is not None
                else serial_events.filter(picking=locked)
            )
            if serial_events.exists():
                raise ValidationError("This serial number is already scanned on the Picking.")
        current = changed_lines.get(line.pk, line)
        current.done_quantity += quantity
        if current.done_quantity > current.reserved_quantity:
            raise ValidationError(
                f"Scanned quantity for {product.sku} exceeds its reserved quantity."
            )
        current.updated_at = line.updated_at
        changed_lines[line.pk] = current
        scan_move = _stage_scan_move(
            picking=locked,
            batch=locked_batch,
            line=line,
            product=product,
            lot=lot,
            quantity=quantity,
            uom=product.unit,
            operator=operator,
        )
        event = InventoryPickingScanEvent.objects.create(
            picking=locked,
            batch=locked_batch,
            picking_line=line,
            product=product,
            lot=lot,
            scan_move=scan_move,
            operator=operator,
            quantity=quantity,
            uom=product.unit,
            client_request_id=client_request_id,
        )
        result.append(
            {
                "event_id": event.pk,
                "record_id": event.pk,
                "idempotent": False,
                "line_id": line.pk,
                "product_id": product.pk,
                "sku": product.sku,
                "product": {
                    "id": product.pk,
                    "name": product.name,
                    "code": product.sku,
                },
                "quantity": str(quantity),
                "uom": event.uom,
                "lot_id": event.lot_id,
                "scan_move_id": scan_move.pk,
                "done_quantity": str(current.done_quantity),
                "reserved_quantity": str(current.reserved_quantity),
                "demand_quantity": str(current.requested_quantity),
                "remaining_quantity": str(max(current.requested_quantity - current.done_quantity, ZERO)),
                "done_qty": str(current.done_quantity),
                "demand_qty": str(current.requested_quantity),
                "remaining_qty": str(max(current.requested_quantity - current.done_quantity, ZERO)),
                "line_complete": current.done_quantity >= current.requested_quantity,
            }
        )

    now = timezone.now()
    for line in changed_lines.values():
        line.updated_at = now
    InventoryPickingLine.objects.bulk_update(
        list(changed_lines.values()),
        ["done_quantity", "updated_at"],
        batch_size=250,
    )
    return result


@transaction.atomic
def undo_inventory_picking_scan(event, actor, *, reason="", undo_request_id=""):
    """Reverse one accepted Picking scan without deleting its audit history."""
    if actor is None or not getattr(actor, "is_authenticated", False):
        raise ValidationError("A user is required to undo a Picking scan.")
    event_id = getattr(event, "pk", event)
    locked_event = InventoryPickingScanEvent.objects.select_for_update().select_related(
        "picking", "picking_line", "product", "scan_move"
    ).get(pk=event_id)
    request_id = str(undo_request_id or "").strip()
    if len(request_id) > 128:
        raise ValidationError("Undo request ID cannot exceed 128 characters.")
    if locked_event.is_undone:
        if request_id and locked_event.undo_request_id == request_id:
            return {
                "event_id": locked_event.pk,
                "idempotent": True,
                "line_id": locked_event.picking_line_id,
                "reversed_quantity": str(locked_event.quantity),
            }
        raise ValidationError("This Picking scan has already been undone.")
    from .security import INVENTORY_ADMINISTRATOR, INVENTORY_MANAGER, INVENTORY_SUPERVISOR

    elevated = actor.is_superuser or actor.groups.filter(
        name__in={INVENTORY_ADMINISTRATOR, INVENTORY_MANAGER, INVENTORY_SUPERVISOR}
    ).exists()
    if locked_event.operator_id and locked_event.operator_id != actor.pk and not elevated:
        raise ValidationError("Only the scan operator or an Inventory Manager can undo this scan.")
    locked_picking = InventoryPicking.objects.select_for_update(of=("self",)).get(
        pk=locked_event.picking_id
    )
    if locked_event.batch_id:
        locked_batch = InventoryPickingBatch.objects.select_for_update(of=("self",)).get(
            pk=locked_event.batch_id
        )
        if locked_batch.status not in {
            InventoryPickingBatch.Status.CONFIRMED,
            InventoryPickingBatch.Status.READY,
        } or not locked_batch.pickings.filter(pk=locked_picking.pk).exists():
            raise ValidationError("This Picking Batch can no longer be corrected by Undo.")
    if locked_picking.status not in {
        InventoryPicking.Status.PARTIAL,
        InventoryPicking.Status.READY,
    }:
        raise ValidationError("This Picking can no longer be corrected by Undo.")
    line = InventoryPickingLine.objects.select_for_update(of=("self",)).get(
        pk=locked_event.picking_line_id
    )
    new_done_quantity = line.done_quantity - locked_event.quantity
    if new_done_quantity < 0:
        raise ValidationError("The Picking changed and this scan can no longer be undone safely.")
    line.done_quantity = new_done_quantity
    line.updated_at = timezone.now()
    line.save(update_fields=["done_quantity", "updated_at"])
    if locked_event.scan_move_id:
        scan_move = InventoryPickingScanMove.objects.select_for_update().get(
            pk=locked_event.scan_move_id
        )
        remaining_quantity = scan_move.quantity - locked_event.quantity
        if remaining_quantity > 0:
            scan_move.quantity = remaining_quantity
            scan_move.save(update_fields=["quantity", "updated_at"])
        else:
            scan_move.status = InventoryPickingScanMove.Status.CANCELLED
            scan_move.save(update_fields=["status", "updated_at"])
    locked_event.is_undone = True
    locked_event.undone_at = timezone.now()
    locked_event.undone_by = actor
    locked_event.undo_reason = str(reason or "").strip()[:255]
    locked_event.undo_request_id = request_id
    with picking_scan_undo_write_grant():
        locked_event.save(update_fields=[
            "is_undone", "undone_at", "undone_by", "undo_reason", "undo_request_id", "updated_at",
        ])
    return {
        "event_id": locked_event.pk,
        "idempotent": False,
        "line_id": line.pk,
        "reversed_quantity": str(locked_event.quantity),
        "done_quantity": str(line.done_quantity),
    }
