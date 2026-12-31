"""GS Manufacturing application services.

The production workflow snapshots the BOM at confirmation time, consumes the
component stock through the native Inventory/Finance boundary, and receives
the finished product back into the selected warehouse.  This keeps a BOM
change from silently changing an already confirmed production order.

All Manufacturing workflows live in this add-on. The legacy Operations
module re-exports this public service surface for backward compatibility.
"""

from datetime import datetime, time, timedelta
from decimal import Decimal

from django.core.exceptions import ValidationError
from django.db import transaction
from django.db.models import Q, Sum
from django.utils import timezone

from core.models import Product, SaleOrder, SaleOrderLine, StockMove, Warehouse
from modules.inventory.models import (
    InventoryBalanceEvent,
    InventoryLocation,
    InventoryLotSerial,
    InventoryMovementDetail,
    InventoryReservation,
    InventoryReservationAllocation,
    InventoryStockBalance,
)
from modules.inventory.services import (
    consume_inventory_reservations_batch,
    release_inventory_reservations_batch,
    reserve_inventory_batch,
)

from .models import (
    BillOfMaterial,
    BillOfMaterialLine,
    ManufacturingByproduct,
    ManufacturingCostActualization,
    ManufacturingJobOrder,
    ManufacturingJobOrderSplit,
    ManufacturingLabor,
    ManufacturingMasterSchedule,
    ManufacturingMaterialConsumption,
    ManufacturingOperation,
    ManufacturingOrder,
    ManufacturingOrderMaterial,
    ManufacturingOutput,
    ManufacturingPlan,
    ManufacturingPlanLine,
    ManufacturingRecord,
    ManufacturingReworkMaterial,
    ManufacturingReworkOrder,
    ManufacturingScrap,
    ManufacturingUnbuildMove,
    ManufacturingUnbuildOrder,
    ManufacturingWorkCenter,
    ManufacturingWorkCenterSchedule,
)


MAX_MANUFACTURING_STOCK_BATCH = 500
MAX_MRP_PLAN_LINES = 1000
MAX_MRP_GENERATED_ORDERS = 1000


def _post_manufacturing_stock_moves(specs, actor):
    """Post a bounded set of manufacturing moves with one product balance update.

    StockMove.save() is intentionally not used in a growing BOM loop: it rereads
    and locks one Product per move. This helper validates the scoped batch,
    locks all affected products once, creates the immutable ledger rows in one
    write, then applies the aggregate product deltas in one bulk update.
    """
    if actor is None:
        raise ValidationError("A user is required to post manufacturing stock moves.")
    rows = [dict(spec) for spec in specs if Decimal(str(spec.get("quantity") or 0)) > 0]
    if not rows:
        raise ValidationError("A manufacturing stock operation requires at least one positive quantity.")
    if len(rows) > MAX_MANUFACTURING_STOCK_BATCH:
        raise ValidationError(f"A manufacturing stock batch supports at most {MAX_MANUFACTURING_STOCK_BATCH} rows.")
    product_ids = sorted({int(row["product_id"]) for row in rows})
    warehouse_ids = sorted({int(row["warehouse_id"]) for row in rows})
    warehouses = Warehouse.objects.filter(pk__in=warehouse_ids).in_bulk()
    if len(warehouses) != len(warehouse_ids):
        raise ValidationError("A manufacturing stock warehouse no longer exists.")
    products = Product.objects.select_for_update(of=("self",)).filter(pk__in=product_ids).in_bulk()
    if len(products) != len(product_ids):
        raise ValidationError("A manufacturing stock product no longer exists.")
    deltas = {}
    outbound_by_product = {}
    for row in rows:
        product = products[int(row["product_id"])]
        warehouse = warehouses[int(row["warehouse_id"])]
        quantity = Decimal(str(row["quantity"])).quantize(Decimal("0.001"))
        if quantity <= 0:
            raise ValidationError("Manufacturing stock quantity must be positive.")
        if product.company_id != row["company_id"]:
            raise ValidationError("Manufacturing stock product must belong to the document company.")
        if warehouse.company_id != row["company_id"]:
            raise ValidationError("Manufacturing stock warehouse must belong to the document company.")
        direction = row["direction"]
        if direction not in {StockMove.Direction.IN, StockMove.Direction.OUT}:
            raise ValidationError("Manufacturing stock direction is invalid.")
        delta = quantity if direction == StockMove.Direction.IN else -quantity
        deltas[product.pk] = deltas.get(product.pk, Decimal("0")) + delta
        if direction == StockMove.Direction.OUT:
            outbound_by_product[product.pk] = outbound_by_product.get(product.pk, Decimal("0")) + quantity
        row["quantity"] = quantity
    lot_ids = sorted({int(row["lot_id"]) for row in rows if row.get("lot_id")})
    lots = InventoryLotSerial.objects.filter(pk__in=lot_ids).in_bulk() if lot_ids else {}
    if len(lots) != len(lot_ids):
        raise ValidationError("A manufacturing lot/serial no longer exists.")
    for row in rows:
        if row.get("lot_id"):
            lot = lots[int(row["lot_id"])]
            if lot.company_id != row["company_id"] or lot.product_id != row["product_id"]:
                raise ValidationError("Manufacturing lot/serial must match its company and product.")
    for product_id, delta in deltas.items():
        if products[product_id].current_stock < outbound_by_product.get(product_id, Decimal("0")):
            raise ValidationError(
                f"Insufficient stock for {products[product_id]}. Available: {products[product_id].current_stock}."
            )
    locations = list(
        InventoryLocation.objects.filter(
            warehouse_id__in=warehouse_ids,
            usage=InventoryLocation.Usage.INTERNAL,
            active=True,
        ).order_by("warehouse_id", "sequence", "pk")
    )
    location_by_warehouse = {}
    for location in locations:
        location_by_warehouse.setdefault(location.warehouse_id, location)
    if len(location_by_warehouse) != len(warehouse_ids):
        raise ValidationError("Configure an active internal Inventory Location before posting manufacturing stock.")
    moves = StockMove.objects.bulk_create(
        [
            StockMove(
                company_id=row["company_id"],
                product_id=row["product_id"],
                warehouse_id=row["warehouse_id"],
                direction=row["direction"],
                quantity=row["quantity"],
                reference=str(row.get("reference") or "")[:80],
                movement_date=row.get("movement_date") or timezone.localdate(),
                note=str(row.get("note") or "")[:2000],
                created_by=actor,
            )
            for row in rows
        ],
        batch_size=500,
    )
    now = timezone.now()
    changed_products = []
    for product_id, delta in deltas.items():
        product = products[product_id]
        product.current_stock += delta
        product.updated_at = now
        changed_products.append(product)
    Product.objects.bulk_update(changed_products, ["current_stock", "updated_at"], batch_size=500)

    movement_keys = {
        (
            row["company_id"], row["warehouse_id"], row["product_id"],
            location_by_warehouse[row["warehouse_id"]].pk, row.get("lot_id"),
        )
        for row in rows
    }
    balance_filter = Q(pk__in=[])
    for company_id, warehouse_id, product_id, location_id, lot_id in movement_keys:
        balance_filter |= Q(
            company_id=company_id,
            warehouse_id=warehouse_id,
            product_id=product_id,
            location_id=location_id,
            lot_id=lot_id,
            ownership_type=InventoryStockBalance.OwnershipType.COMPANY,
            owner_vendor__isnull=True,
        )
    balances = list(
        InventoryStockBalance.objects.select_for_update(of=("self",)).filter(balance_filter).order_by("pk")
    )
    balances_by_key = {
        (row.company_id, row.warehouse_id, row.product_id, row.location_id, row.lot_id): row
        for row in balances
    }
    balance_deltas = {}
    balance_outbound = {}
    for row in rows:
        key = (
            row["company_id"], row["warehouse_id"], row["product_id"],
            location_by_warehouse[row["warehouse_id"]].pk, row.get("lot_id"),
        )
        delta = row["quantity"] if row["direction"] == StockMove.Direction.IN else -row["quantity"]
        balance_deltas[key] = balance_deltas.get(key, Decimal("0")) + delta
        if row["direction"] == StockMove.Direction.OUT:
            balance_outbound[key] = balance_outbound.get(key, Decimal("0")) + row["quantity"]
    now = timezone.now()
    new_balances = []
    changed_balances = []
    last_move_by_key = {}
    for row, move in zip(rows, moves):
        key = (
            row["company_id"], row["warehouse_id"], row["product_id"],
            location_by_warehouse[row["warehouse_id"]].pk, row.get("lot_id"),
        )
        last_move_by_key[key] = move
    for key, delta in balance_deltas.items():
        balance = balances_by_key.get(key)
        if balance is None:
            if balance_outbound.get(key, Decimal("0")) > 0:
                raise ValidationError("Manufacturing stock position is insufficient for the outbound move.")
            balance = InventoryStockBalance(
                company_id=key[0], warehouse_id=key[1], product_id=key[2], location_id=key[3], lot_id=key[4],
                ownership_type=InventoryStockBalance.OwnershipType.COMPANY,
                qty_on_hand=delta, qty_reserved=Decimal("0"), unit_cost=Decimal("0"),
                last_move=last_move_by_key[key], incoming_date=timezone.localdate(),
            )
            new_balances.append(balance)
            continue
        if balance.qty_on_hand < balance_outbound.get(key, Decimal("0")):
            raise ValidationError("Manufacturing stock position is insufficient for the outbound move.")
        new_quantity = balance.qty_on_hand + delta
        if new_quantity < 0 or new_quantity < balance.qty_reserved:
            raise ValidationError("Manufacturing stock position is insufficient for the outbound move.")
        balance.qty_on_hand = new_quantity
        balance.qty_available = new_quantity - balance.qty_reserved
        balance.last_move = last_move_by_key[key]
        balance.updated_at = now
        changed_balances.append(balance)
    if new_balances:
        InventoryStockBalance.objects.bulk_create(new_balances, batch_size=500)
    if changed_balances:
        InventoryStockBalance.objects.bulk_update(
            changed_balances, ["qty_on_hand", "qty_available", "last_move", "updated_at"], batch_size=500
        )
    InventoryMovementDetail.objects.bulk_create(
        [
            InventoryMovementDetail(
                stock_move=move,
                location=location_by_warehouse[row["warehouse_id"]],
                lot_id=row.get("lot_id"),
            )
            for row, move in zip(rows, moves)
        ],
        batch_size=500,
    )
    all_balances_by_key = {**balances_by_key}
    all_balances_by_key.update(
        {
            (row.company_id, row.warehouse_id, row.product_id, row.location_id, row.lot_id): row
            for row in new_balances
        }
    )
    InventoryBalanceEvent.objects.bulk_create(
        [
            InventoryBalanceEvent(
                stock_move=move,
                balance=all_balances_by_key[
                    (
                        row["company_id"], row["warehouse_id"], row["product_id"],
                        location_by_warehouse[row["warehouse_id"]].pk, row.get("lot_id"),
                    )
                ],
                direction=row["direction"], quantity=row["quantity"],
            )
            for row, move in zip(rows, moves)
        ],
        batch_size=500,
    )
    affected_lot_ids = sorted({int(row["lot_id"]) for row in rows if row.get("lot_id")})
    if affected_lot_ids:
        lot_totals = {
            row["lot_id"]: row["quantity"] or Decimal("0")
            for row in InventoryStockBalance.objects.filter(lot_id__in=affected_lot_ids)
            .order_by().values("lot_id").annotate(quantity=Sum("qty_on_hand"))
        }
        changed_lots = list(InventoryLotSerial.objects.select_for_update(of=("self",)).filter(pk__in=affected_lot_ids))
        for lot in changed_lots:
            lot.quantity = lot_totals.get(lot.pk, Decimal("0"))
            lot.status = InventoryLotSerial.Status.ACTIVE if lot.quantity > 0 else InventoryLotSerial.Status.OUT
            lot.updated_at = now
        InventoryLotSerial.objects.bulk_update(changed_lots, ["quantity", "status", "updated_at"], batch_size=500)
    return moves


def _lock_order(record):
    return (
        ManufacturingOrder.objects.select_for_update(of=("self",))
        .select_related("company", "bom", "bom__product", "warehouse")
        .get(pk=getattr(record, "pk", record))
    )


def _snapshot_materials(order):
    existing = list(
        order.materials.select_for_update(of=("self",))
        .select_related("component", "bom_line", "bom_line__operation", "reservation")
        .order_by("pk")
    )
    if existing:
        return existing
    bom_lines = list(
        BillOfMaterialLine.objects.filter(bom_id=order.bom_id)
        .select_related("component", "warehouse", "operation")
        .order_by("pk")
    )
    if not bom_lines:
        raise ValidationError("The BOM must contain at least one component.")
    output_quantity = Decimal(str(order.bom.output_quantity))
    lines_by_id = {line.pk: line for line in bom_lines}
    alternative_groups = set()

    def effective_quantity(line, seen=None):
        seen = seen or set()
        if line.pk in seen:
            raise ValidationError("Circular BOM component hierarchy detected.")
        if not line.parent_id:
            return line.quantity
        parent = lines_by_id.get(line.parent_id)
        if parent is None:
            raise ValidationError("Every BOM parent line must belong to the same BOM.")
        return line.quantity * effective_quantity(parent, {*seen, line.pk})

    rows = []
    for line in bom_lines:
        if line.alternative_group:
            if line.alternative_group in alternative_groups:
                continue
            alternative_groups.add(line.alternative_group)
        if line.quantity <= 0:
            raise ValidationError(f"BOM component {line.component} must have a positive quantity.")
        if line.component.company_id != order.company_id:
            raise ValidationError("Every BOM component must belong to the manufacturing company.")
        if line.component_id == order.bom.product_id:
            raise ValidationError("A BOM cannot consume its own output product.")
        rows.append(
            ManufacturingOrderMaterial(
                manufacturing_order=order,
                bom_line=line,
                component=line.component,
                required_quantity=(order.quantity * effective_quantity(line) / output_quantity).quantize(Decimal("0.001")),
                unit_cost=Decimal(str(line.component.purchase_price or 0)),
            )
        )
    ManufacturingOrderMaterial.objects.bulk_create(rows, batch_size=250)
    return list(
        order.materials.select_for_update(of=("self",))
        .select_related("component", "bom_line", "bom_line__operation", "reservation")
        .order_by("pk")
    )


def _snapshot_rework_materials(order):
    existing = list(order.materials.select_for_update(of=("self",)).select_related("component", "reservation").order_by("pk"))
    if existing:
        return existing
    source = order.source_manufacturing_order
    lines = list(
        source.bom.components.select_related("component").order_by("parent_id", "pk")
    )
    selected = []
    alternatives = set()
    for line in lines:
        if line.parent_id:
            continue
        if line.alternative_group:
            if line.alternative_group in alternatives:
                continue
            alternatives.add(line.alternative_group)
        selected.append(line)
    quantities = {}
    unit_costs = {}
    for line in selected:
        quantity = (
            order.quantity * line.quantity / source.bom.output_quantity
            / (source.bom.yield_percent / Decimal("100"))
        ).quantize(Decimal("0.001"))
        if quantity <= 0:
            continue
        quantities[line.component_id] = quantities.get(line.component_id, Decimal("0")) + quantity
        unit_costs[line.component_id] = Decimal(str(line.component.purchase_price or 0))
    rows = [
        ManufacturingReworkMaterial(
            rework_order=order,
            component_id=component_id,
            required_quantity=quantity,
            unit_cost=unit_costs.get(component_id, Decimal("0")),
        )
        for component_id, quantity in quantities.items()
    ]
    if rows:
        ManufacturingReworkMaterial.objects.bulk_create(rows, batch_size=250)
    return list(order.materials.select_for_update(of=("self",)).select_related("component", "reservation").order_by("pk"))


def _snapshot_bom(order, materials):
    return {
        "code": order.bom.code,
        "name": order.bom.name or order.bom.code,
        "version": order.bom.version,
        "output_product_id": order.bom.product_id,
        "output_quantity": str(order.bom.output_quantity),
        "yield_percent": str(order.bom.yield_percent),
        "materials": [
            {
                "line_id": material.bom_line_id,
                "product_id": material.component_id,
                "quantity": str(material.required_quantity),
                "operation_id": material.bom_line.operation_id,
            }
            for material in materials
        ],
        "operations": [
            {
                "id": operation.pk,
                "name": operation.name,
                "sequence": operation.sequence,
                "work_center_id": operation.work_center_id,
                "duration_minutes": str(operation.duration_minutes),
                "setup_minutes": str(operation.setup_minutes),
            }
            for operation in order.bom.operations.filter(active=True).order_by("sequence", "pk")
        ],
    }


def _refresh_bom_forecast_cost(bom):
    material_cost = sum(
        (line.quantity * Decimal(str(line.component.purchase_price or 0)) for line in bom.components.select_related("component")),
        Decimal("0"),
    ) / Decimal(str(bom.output_quantity))
    operation_cost = sum(
        ((operation.duration_minutes + operation.setup_minutes) / Decimal("60")) * Decimal(str(operation.work_center.hourly_cost or 0))
        for operation in bom.operations.filter(active=True).select_related("work_center")
        if operation.work_center_id
    )
    bom.forecast_cost = (material_cost + operation_cost).quantize(Decimal("0.01"))
    bom.save(update_fields=["forecast_cost", "updated_at"])
    return bom


def _create_job_orders(order):
    operations = list(
        ManufacturingOperation.objects.filter(bom_id=order.bom_id, active=True)
        .select_related("work_center")
        .order_by("sequence", "pk")
    )
    existing = {row.operation_id for row in order.job_orders.all()}
    rows = [
        ManufacturingJobOrder(
            manufacturing_order=order,
            operation=operation,
            name=f"{order.number}-OP-{operation.sequence}",
            sequence=operation.sequence,
            work_center=operation.work_center,
            planned_quantity=order.quantity,
            duration_minutes=operation.duration_minutes + operation.setup_minutes,
        )
        for operation in operations
        if operation.pk not in existing
    ]
    if rows:
        ManufacturingJobOrder.objects.bulk_create(rows, batch_size=250)
    return list(order.job_orders.order_by("sequence", "pk"))


def _active_reservation(material):
    reservation = material.reservation
    if reservation and reservation.status in {
        InventoryReservation.Status.DRAFT,
        InventoryReservation.Status.RESERVED,
        InventoryReservation.Status.PARTIAL,
    }:
        return reservation
    return None


def _ensure_material_reservations(order, materials):
    reservations = []
    changed = []
    for material in materials:
        reservation = _active_reservation(material)
        if reservation is None:
            remaining = material.required_quantity - material.consumed_quantity
            if remaining <= 0:
                continue
            warehouse_id = material.bom_line.warehouse_id or order.warehouse_id
            reservation = InventoryReservation.objects.create(
                company_id=order.company_id,
                warehouse_id=warehouse_id,
                product_id=material.component_id,
                lot_id=material.lot_id,
                reference=f"{order.number}-MAT-{material.pk}-{timezone.now():%H%M%S%f}"[:80],
                requested_quantity=remaining,
                allow_partial=False,
                notes=f"Manufacturing material for {order.number}.",
            )
            material.reservation = reservation
            material.reservation_status = reservation.status
            material.updated_at = timezone.now()
            changed.append(material)
        reservations.append(reservation)
    if changed:
        ManufacturingOrderMaterial.objects.bulk_update(
            changed, ["reservation", "reservation_status", "updated_at"], batch_size=250
        )
    return reservations


@transaction.atomic
def confirm_manufacturing_order(record, actor=None):
    order = _lock_order(record)
    if order.status != ManufacturingOrder.Status.DRAFT:
        raise ValidationError("Only Draft Manufacturing Orders can be confirmed.")
    if not order.bom.active or order.bom.state in {order.bom.State.CANCELLED, order.bom.State.REJECTED}:
        raise ValidationError("The selected BOM is inactive.")
    materials = _snapshot_materials(order)
    _create_job_orders(order)
    now = timezone.now()
    order.status = ManufacturingOrder.Status.CONFIRMED
    order.confirmed_at = now
    order.bom_version = order.bom.version
    order.yield_percent = order.bom.yield_percent
    order.bom_snapshot = _snapshot_bom(order, materials)
    order.save(
        update_fields=[
            "status", "confirmed_at", "bom_version", "yield_percent", "bom_snapshot", "updated_at",
        ]
    )
    order._workflow_audit_details = {
        "material_count": len(materials),
        "quantity": str(order.quantity),
        "bom": order.bom.code,
        "operation_count": order.job_orders.count(),
    }
    return order


@transaction.atomic
def assign_manufacturing_order(record, actor=None):
    if actor is None:
        raise ValidationError("A user is required to reserve manufacturing materials.")
    order = _lock_order(record)
    if order.status not in {
        ManufacturingOrder.Status.CONFIRMED,
        ManufacturingOrder.Status.APPROVED,
        ManufacturingOrder.Status.IN_PROGRESS,
        ManufacturingOrder.Status.PARTIAL,
    }:
        raise ValidationError("Only open confirmed Manufacturing Orders can reserve materials.")
    materials = list(
        order.materials.select_for_update(of=("self",))
        .select_related("component", "bom_line", "reservation")
        .order_by("pk")
    ) or _snapshot_materials(order)
    reservations = _ensure_material_reservations(order, materials)
    drafts = [row for row in reservations if row.status == InventoryReservation.Status.DRAFT]
    if drafts:
        reserve_inventory_batch(drafts, actor)
    reservation_by_id = InventoryReservation.objects.filter(
        pk__in=[row.pk for row in reservations]
    ).in_bulk()
    now = timezone.now()
    for material in materials:
        if material.reservation_id:
            reservation = reservation_by_id.get(material.reservation_id)
            if reservation is None:
                raise ValidationError("Manufacturing material reservation no longer exists.")
            material.reservation = reservation
            material.reserved_quantity = reservation.reserved_quantity
            material.reservation_status = reservation.status
            material.updated_at = now
    ManufacturingOrderMaterial.objects.bulk_update(
        materials, ["reserved_quantity", "reservation_status", "updated_at"], batch_size=250
    )
    order.scheduling_status = (
        "reserved"
        if all(row.reservation_status == InventoryReservation.Status.RESERVED for row in materials)
        else "partially_reserved"
    )
    order.save(update_fields=["scheduling_status", "updated_at"])
    return order


@transaction.atomic
def start_manufacturing_order(record, actor=None):
    order = _lock_order(record)
    if order.status not in {ManufacturingOrder.Status.CONFIRMED, ManufacturingOrder.Status.APPROVED}:
        raise ValidationError("Only Confirmed Manufacturing Orders can start production.")
    _snapshot_materials(order)
    _create_job_orders(order)
    if order.job_orders.filter(status=ManufacturingJobOrder.Status.BLOCKED).exists():
        raise ValidationError("Manufacturing cannot start while a Job Order is blocked.")
    order.status = ManufacturingOrder.Status.IN_PROGRESS
    order.started_at = timezone.now()
    order.save(update_fields=["status", "started_at", "updated_at"])
    return order


@transaction.atomic
def produce_manufacturing_order(record, quantity, actor=None):
    if actor is None:
        raise ValidationError("A user is required to record production.")
    order = _lock_order(record)
    if order.status not in {ManufacturingOrder.Status.IN_PROGRESS, ManufacturingOrder.Status.PARTIAL}:
        raise ValidationError("Only In Progress Manufacturing Orders can record production.")
    quantity = Decimal(str(quantity or 0)).quantize(Decimal("0.001"))
    if quantity <= 0:
        raise ValidationError("Production quantity must be greater than zero.")
    remaining = order.quantity - order.produced_quantity - order.rejected_quantity
    if quantity > remaining:
        raise ValidationError("Production quantity exceeds the remaining Manufacturing Order quantity.")
    materials = list(
        order.materials.select_for_update(of=("self",))
        .select_related("component", "bom_line", "reservation")
        .order_by("pk")
    ) or _snapshot_materials(order)

    ratio = quantity / order.quantity
    reservations = []
    batch_lines = []
    for material in materials:
        if material.component.product_type == Product.ProductType.SERVICE:
            raise ValidationError(f"Service product {material.component} cannot be consumed as a material.")
        required = (material.required_quantity * ratio).quantize(Decimal("0.001"))
        batch_quantity = required
        if batch_quantity <= 0:
            continue
        current = _active_reservation(material)
        if current and current.status in {InventoryReservation.Status.RESERVED, InventoryReservation.Status.PARTIAL}:
            release_inventory_reservations_batch([current], actor)
        warehouse_id = material.bom_line.warehouse_id or order.warehouse_id
        reservation = InventoryReservation.objects.create(
            company_id=order.company_id,
            warehouse_id=warehouse_id,
            product_id=material.component_id,
            lot_id=material.lot_id,
            reference=f"{order.number}-RUN-{material.pk}-{int(order.produced_quantity * 1000)}"[:80],
            requested_quantity=batch_quantity,
            allow_partial=False,
            notes=f"Manufacturing consumption for {order.number}.",
        )
        reserve_inventory_batch([reservation], actor)
        reservations.append(reservation)
        batch_lines.append((material, reservation, batch_quantity))

    if reservations:
        consume_inventory_reservations_batch(reservations, actor)

    material_cost = Decimal("0")
    material_move_ids = []
    consumption_history = []
    consumed_at = timezone.now()
    for material, reservation, batch_quantity in batch_lines:
        allocations = list(
            InventoryReservationAllocation.objects.filter(reservation_id=reservation.pk)
            .select_related("stock_move", "balance")
            .order_by("pk")
        )
        consumed_quantity = sum((allocation.quantity for allocation in allocations), Decimal("0"))
        if consumed_quantity != batch_quantity:
            raise ValidationError("Consumed manufacturing reservation quantity no longer matches the requested batch.")
        if not allocations or any(not allocation.stock_move_id for allocation in allocations):
            raise ValidationError("Consumed manufacturing reservation has no stock move.")
        fallback_unit_cost = Decimal(str(material.component.purchase_price or 0))
        allocation_cost = Decimal("0")
        for allocation in allocations:
            unit_cost = Decimal(str(allocation.balance.unit_cost or fallback_unit_cost))
            consumption_history.append(
                ManufacturingMaterialConsumption(
                    material=material,
                    reservation=reservation,
                    stock_move=allocation.stock_move,
                    quantity=allocation.quantity,
                    unit_cost=unit_cost,
                    consumed_at=consumed_at,
                )
            )
            allocation_cost += allocation.quantity * unit_cost
        allocation = allocations[0]
        material.consumed_quantity += consumed_quantity
        material.reserved_quantity = Decimal("0")
        material.reservation = reservation
        material.reservation_status = InventoryReservation.Status.CONSUMED
        material.unit_cost = (allocation_cost / consumed_quantity).quantize(Decimal("0.01"))
        material.stock_move = material.stock_move or allocation.stock_move
        material.updated_at = timezone.now()
        material_cost += allocation_cost
        material_move_ids.append(allocation.stock_move_id)
    if batch_lines:
        ManufacturingOrderMaterial.objects.bulk_update(
            [row[0] for row in batch_lines],
            [
                "consumed_quantity", "reserved_quantity", "reservation", "reservation_status",
                "unit_cost", "stock_move", "updated_at",
            ],
            batch_size=250,
        )
    if consumption_history:
        ManufacturingMaterialConsumption.objects.bulk_create(consumption_history, batch_size=250)

    output_product = order.bom.product
    byproducts = list(order.bom.byproducts.select_related("product", "warehouse").order_by("pk"))
    output_specs = [
        {
            "company_id": order.company_id,
            "product_id": output_product.pk,
            "warehouse_id": order.warehouse_id,
            "direction": StockMove.Direction.IN,
            "quantity": quantity,
            "reference": order.number,
            "note": f"Manufacturing output for {order.number}.",
            "lot_id": order.output_lot_id,
        }
    ]
    byproduct_quantities = []
    for byproduct in byproducts:
        byproduct_quantity = (byproduct.quantity * quantity / order.bom.output_quantity).quantize(Decimal("0.001"))
        if byproduct_quantity <= 0:
            continue
        byproduct_quantities.append((byproduct, byproduct_quantity))
        output_specs.append(
            {
                "company_id": order.company_id,
                "product_id": byproduct.product_id,
                "warehouse_id": byproduct.warehouse_id or order.warehouse_id,
                "direction": StockMove.Direction.IN,
                "quantity": byproduct_quantity,
                "reference": order.number,
                "note": f"Manufacturing byproduct for {order.number}.",
            }
        )
    output_moves = _post_manufacturing_stock_moves(output_specs, actor)
    output_move = output_moves[0]
    output_history = [
        ManufacturingOutput(
            manufacturing_order=order,
            product=output_product,
            warehouse_id=order.warehouse_id,
            lot_id=order.output_lot_id,
            kind=ManufacturingOutput.Kind.PRIMARY,
            quantity=quantity,
            stock_move=output_move,
            created_by=actor,
        )
    ]
    byproduct_moves = []
    byproduct_move_ids = []
    for index, (byproduct, byproduct_quantity) in enumerate(byproduct_quantities, start=1):
        byproduct_move = output_moves[index]
        byproduct.produced_quantity += byproduct_quantity
        byproduct.stock_move = byproduct_move
        byproduct.updated_at = timezone.now()
        byproduct_moves.append(byproduct)
        byproduct_move_ids.append(byproduct_move.pk)
        output_history.append(
            ManufacturingOutput(
                manufacturing_order=order,
                byproduct=byproduct,
                product=byproduct.product,
                warehouse_id=byproduct.warehouse_id or order.warehouse_id,
                kind=ManufacturingOutput.Kind.BYPRODUCT,
                quantity=byproduct_quantity,
                stock_move=byproduct_move,
                created_by=actor,
            )
        )
    if byproduct_moves:
        ManufacturingByproduct.objects.bulk_update(
            byproduct_moves, ["produced_quantity", "stock_move", "updated_at"], batch_size=250
        )
    ManufacturingOutput.objects.bulk_create(output_history, batch_size=250)
    now = timezone.now()
    order.produced_quantity += quantity
    order.actual_quantity = order.produced_quantity
    order.material_cost += material_cost
    order.output_stock_move = output_move
    order.status = (
        ManufacturingOrder.Status.DONE
        if order.produced_quantity + order.rejected_quantity >= order.quantity
        else ManufacturingOrder.Status.PARTIAL
    )
    if order.status == ManufacturingOrder.Status.DONE:
        order.completed_at = now
    order.save(
        update_fields=[
            "produced_quantity", "actual_quantity", "material_cost", "output_stock_move",
            "status", "completed_at", "updated_at",
        ]
    )
    order._workflow_audit_details = {
        "material_cost": str(material_cost),
        "actual_quantity": str(quantity),
        "stock_move_ids": [*material_move_ids, output_move.pk, *byproduct_move_ids],
    }
    return order


@transaction.atomic
def complete_manufacturing_order(record, actor=None):
    order = _lock_order(record)
    return produce_manufacturing_order(
        order,
        order.quantity - order.produced_quantity - order.rejected_quantity,
        actor,
    )


@transaction.atomic
def cancel_manufacturing_order(record, actor=None):
    order = _lock_order(record)
    if order.status not in {
        ManufacturingOrder.Status.DRAFT,
        ManufacturingOrder.Status.CONFIRMED,
        ManufacturingOrder.Status.APPROVED,
        ManufacturingOrder.Status.IN_PROGRESS,
        ManufacturingOrder.Status.PARTIAL,
    }:
        raise ValidationError("Only open Manufacturing Orders can be cancelled.")
    if order.materials.filter(stock_move__isnull=False).exists() or order.output_stock_move_id:
        raise ValidationError("A Manufacturing Order with stock movements cannot be cancelled.")
    reservation_ids = list(
        order.materials.filter(
            reservation__status__in=[InventoryReservation.Status.RESERVED, InventoryReservation.Status.PARTIAL]
        ).values_list("reservation_id", flat=True)
    )
    if reservation_ids:
        if actor is None:
            raise ValidationError("A user is required to release Manufacturing reservations.")
        release_inventory_reservations_batch(reservation_ids, actor)
    order.status = ManufacturingOrder.Status.CANCELLED
    order.cancelled_at = timezone.now()
    order.save(update_fields=["status", "cancelled_at", "updated_at"])
    return order


@transaction.atomic
def close_manufacturing_order(record, actor=None):
    order = _lock_order(record)
    if order.status != ManufacturingOrder.Status.DONE:
        raise ValidationError("Only Done Manufacturing Orders can be closed.")
    order.status = ManufacturingOrder.Status.CLOSED
    order.closed_at = timezone.now()
    order.save(update_fields=["status", "closed_at", "updated_at"])
    return order


def confirm_manufacturing_order_action(instance, actor):
    return confirm_manufacturing_order(instance, actor)


def assign_manufacturing_order_action(instance, actor):
    return assign_manufacturing_order(instance, actor)


def start_manufacturing_order_action(instance, actor):
    return start_manufacturing_order(instance, actor)


def complete_manufacturing_order_action(instance, actor):
    return complete_manufacturing_order(instance, actor)


def cancel_manufacturing_order_action(instance, actor):
    return cancel_manufacturing_order(instance, actor)


def close_manufacturing_order_action(instance, actor):
    return close_manufacturing_order(instance, actor)


@transaction.atomic
def start_manufacturing_job_order(record, actor=None):
    if actor is None:
        raise ValidationError("A user is required to start a Job Order.")
    job = ManufacturingJobOrder.objects.select_for_update(of=("self",)).select_related(
        "manufacturing_order", "manufacturing_order__bom", "operation", "work_center"
    ).get(
        pk=getattr(record, "pk", record)
    )
    if job.status not in {ManufacturingJobOrder.Status.PLANNED, ManufacturingJobOrder.Status.READY, ManufacturingJobOrder.Status.PAUSED}:
        raise ValidationError("Only Planned, Ready, or Paused Job Orders can start.")
    if job.manufacturing_order.status not in {ManufacturingOrder.Status.IN_PROGRESS, ManufacturingOrder.Status.PARTIAL}:
        raise ValidationError("The Manufacturing Order must be In Progress before starting a Job Order.")
    if job.work_center_id and (
        not job.work_center.active or job.work_center.status == ManufacturingWorkCenter.Status.BLOCKED
    ):
        raise ValidationError("The selected Work Center is inactive or blocked.")
    if job.manufacturing_order.bom.operation_execution_mode == job.manufacturing_order.bom.OperationExecutionMode.SEQUENTIAL:
        if ManufacturingJobOrder.objects.filter(
            manufacturing_order_id=job.manufacturing_order_id,
            sequence__lt=job.sequence,
        ).exclude(status=ManufacturingJobOrder.Status.DONE).exists():
            raise ValidationError("Sequential Manufacturing Operations must run in order.")
    job.status = ManufacturingJobOrder.Status.IN_PROGRESS
    job.operator = actor
    job.started_at = job.started_at or timezone.now()
    job.save(update_fields=["status", "operator", "started_at", "updated_at"])
    return job


@transaction.atomic
def pause_manufacturing_job_order(record, actor=None):
    job = ManufacturingJobOrder.objects.select_for_update(of=("self",)).get(pk=getattr(record, "pk", record))
    if job.status != ManufacturingJobOrder.Status.IN_PROGRESS:
        raise ValidationError("Only In Progress Job Orders can be paused.")
    job.status = ManufacturingJobOrder.Status.PAUSED
    job.save(update_fields=["status", "updated_at"])
    return job


@transaction.atomic
def complete_manufacturing_job_order(record, actor=None):
    job = ManufacturingJobOrder.objects.select_for_update(of=("self",)).get(pk=getattr(record, "pk", record))
    if job.status not in {ManufacturingJobOrder.Status.IN_PROGRESS, ManufacturingJobOrder.Status.PARTIAL}:
        raise ValidationError("Only active Job Orders can be completed.")
    job.status = ManufacturingJobOrder.Status.DONE
    job.completed_at = timezone.now()
    job.produced_quantity = job.planned_quantity
    job.save(update_fields=["status", "completed_at", "produced_quantity", "updated_at"])
    return job


@transaction.atomic
def run_manufacturing_plan(record, actor=None):
    plan = ManufacturingPlan.objects.select_for_update(of=("self",)).get(pk=getattr(record, "pk", record))
    if plan.status != ManufacturingPlan.Status.DRAFT:
        raise ValidationError("Only Draft Manufacturing Plans can be run.")
    existing_lines = list(
        plan.lines.select_for_update(of=("self",)).select_related("product", "bom").order_by("due_date", "pk")
    )
    plan.status = ManufacturingPlan.Status.RUNNING
    plan.save(update_fields=["status", "updated_at"])
    confirmed_sales = list(
        SaleOrderLine.objects.filter(
            order__company_id=plan.company_id,
            order__status__in=[SaleOrder.Status.SALE, SaleOrder.Status.CLOSED],
            product__isnull=False,
            order__order_date__lte=plan.horizon_end,
        )
        .select_related("order", "product")
        .order_by("order__delivery_date", "order__order_date", "pk")[: MAX_MRP_PLAN_LINES + 1]
    )
    if len(confirmed_sales) > MAX_MRP_PLAN_LINES:
        raise ValidationError(f"MRP supports at most {MAX_MRP_PLAN_LINES} Sales demand rows per run.")
    existing_sales_keys = {
        (line.product_id, line.due_date, line.source_reference)
        for line in existing_lines
        if line.demand_source == "sales"
    }
    sales_lines = []
    for sale_line in confirmed_sales:
        due_date = sale_line.delivery_date or sale_line.order.delivery_date or sale_line.order.order_date
        if due_date < plan.horizon_start or due_date > plan.horizon_end:
            continue
        source_reference = sale_line.order.number or f"SO-{sale_line.order_id}"
        key = (sale_line.product_id, due_date, source_reference)
        if key in existing_sales_keys:
            continue
        sales_lines.append(
            ManufacturingPlanLine(
                plan=plan,
                product=sale_line.product,
                due_date=due_date,
                demand_quantity=sale_line.quantity,
                demand_source="sales",
                source_reference=source_reference[:80],
                status=ManufacturingPlanLine.Status.PLANNED,
            )
        )
        existing_sales_keys.add(key)
    if sales_lines:
        ManufacturingPlanLine.objects.bulk_create(sales_lines, batch_size=250)
    lines = list(
        plan.lines.select_for_update(of=("self",)).select_related("product", "bom").order_by("due_date", "pk")
    )
    if len(lines) > MAX_MRP_PLAN_LINES:
        raise ValidationError(f"MRP supports at most {MAX_MRP_PLAN_LINES} plan lines per run.")
    product_ids = {line.product_id for line in lines}
    active_boms = []
    bom_by_product = {}
    lines_by_bom = {}
    pending_products = set(product_ids)
    resolved_products = set()
    for _depth in range(20):
        pending_products -= resolved_products
        if not pending_products:
            break
        candidates = list(
            BillOfMaterial.objects.filter(
                company_id=plan.company_id,
                active=True,
                product_id__in=sorted(pending_products),
            )
            .filter(Q(is_active_version=True) | Q(state=BillOfMaterial.State.ACTIVE))
            .select_related("product")
            .order_by("product_id", "-is_active_version", "-effective_from", "-pk")
        )
        chosen = []
        for bom in candidates:
            if bom.product_id not in bom_by_product:
                bom_by_product[bom.product_id] = bom
                chosen.append(bom)
        resolved_products.update(pending_products)
        if not chosen:
            continue
        active_boms.extend(chosen)
        bom_lines = list(
            BillOfMaterialLine.objects.filter(bom_id__in=[bom.pk for bom in chosen])
            .select_related("component", "warehouse")
            .order_by("bom_id", "parent_id", "pk")
        )
        next_products = set()
        for bom_line in bom_lines:
            lines_by_bom.setdefault(bom_line.bom_id, []).append(bom_line)
            product_ids.add(bom_line.component_id)
            next_products.add(bom_line.component_id)
        pending_products = next_products
    product_rows = {
        row.pk: row
        for row in Product.objects.filter(company_id=plan.company_id, pk__in=sorted(product_ids)).only(
            "pk", "current_stock", "purchase_price", "company_id", "product_type"
        )
    }
    on_hand_rows = InventoryStockBalance.objects.filter(
        company_id=plan.company_id,
        warehouse_id=plan.warehouse_id,
        product_id__in=sorted(product_ids),
    ).values("product_id").annotate(total=Sum("qty_on_hand"))
    on_hand_by_product = {
        row["product_id"]: row["total"]
        for row in on_hand_rows
    }
    for product_id, product in product_rows.items():
        on_hand_by_product.setdefault(product_id, product.current_stock)
    open_statuses = {
        ManufacturingOrder.Status.DRAFT,
        ManufacturingOrder.Status.WAITING_APPROVAL,
        ManufacturingOrder.Status.CONFIRMED,
        ManufacturingOrder.Status.APPROVED,
        ManufacturingOrder.Status.IN_PROGRESS,
        ManufacturingOrder.Status.PARTIAL,
    }
    scheduled_rows = ManufacturingOrder.objects.filter(
        company_id=plan.company_id,
        warehouse_id=plan.warehouse_id,
        bom__product_id__in=sorted(product_ids),
        status__in=open_statuses,
    ).values("bom__product_id").annotate(
        planned=Sum("quantity"), produced=Sum("produced_quantity"), rejected=Sum("rejected_quantity")
    )
    scheduled_by_product = {
        row["bom__product_id"]: max(
            (row["planned"] or Decimal("0"))
            - (row["produced"] or Decimal("0"))
            - (row["rejected"] or Decimal("0")),
            Decimal("0"),
        )
        for row in scheduled_rows
    }
    projected_by_product = {
        product_id: on_hand_by_product.get(product_id, Decimal("0")) + scheduled_by_product.get(product_id, Decimal("0"))
        for product_id in product_ids
    }
    generated_mos = []
    plan_line_mo = {}
    mo_counter = 0

    def selected_component_lines(bom):
        selected = []
        alternatives = set()
        for bom_line in lines_by_bom.get(bom.pk, []):
            if bom_line.parent_id:
                continue
            if bom_line.alternative_group:
                if bom_line.alternative_group in alternatives:
                    continue
                alternatives.add(bom_line.alternative_group)
            selected.append(bom_line)
        return selected

    def create_planned_mo(product_id, quantity, due_date, path=()):
        nonlocal mo_counter
        bom = bom_by_product.get(product_id)
        if bom is None or quantity <= 0:
            return None
        if product_id in path:
            raise ValidationError("Circular multi-level BOM hierarchy detected while running MRP.")
        if len(generated_mos) >= MAX_MRP_GENERATED_ORDERS:
            raise ValidationError(f"MRP generated more than {MAX_MRP_GENERATED_ORDERS} Manufacturing Orders.")
        mo_counter += 1
        start = timezone.make_aware(datetime.combine(due_date, time.min))
        mo = ManufacturingOrder(
            company_id=plan.company_id,
            number=f"{plan.number}-MO-{mo_counter}"[:40],
            bom=bom,
            quantity=quantity.quantize(Decimal("0.001")),
            warehouse_id=plan.warehouse_id,
            planned_start=start,
            planned_end=start + timedelta(days=1),
            status=ManufacturingOrder.Status.DRAFT,
            scheduling_status="planned",
            bom_version=bom.version,
            yield_percent=bom.yield_percent,
            responsible=actor if getattr(actor, "pk", None) else None,
        )
        generated_mos.append(mo)
        for component_line in selected_component_lines(bom):
            component_quantity = (
                quantity * component_line.quantity / bom.output_quantity
                / (bom.yield_percent / Decimal("100"))
            ).quantize(Decimal("0.001"))
            if component_quantity <= 0:
                continue
            before = projected_by_product.get(component_line.component_id, Decimal("0"))
            after = before - component_quantity
            projected_by_product[component_line.component_id] = after
            if after < 0:
                child = create_planned_mo(
                    component_line.component_id,
                    -after,
                    due_date,
                    (*path, product_id),
                )
                if child is not None:
                    projected_by_product[component_line.component_id] = Decimal("0")
        return mo

    now = timezone.now()
    for line in lines:
        product_id = line.product_id
        if line.bom_id is None and bom_by_product.get(product_id) is not None:
            line.bom = bom_by_product[product_id]
        on_hand = on_hand_by_product.get(product_id, Decimal("0"))
        scheduled = scheduled_by_product.get(product_id, Decimal("0"))
        demand = Decimal(str(line.demand_quantity or 0))
        before = projected_by_product.get(product_id, on_hand + scheduled)
        after = before - demand
        shortage = max(-after, Decimal("0"))
        projected_by_product[product_id] = max(after, Decimal("0"))
        line.on_hand_quantity = on_hand
        line.scheduled_quantity = scheduled
        line.shortage_quantity = shortage
        line.suggested_quantity = shortage
        line.status = ManufacturingPlanLine.Status.COVERED
        if shortage > 0:
            mo = create_planned_mo(product_id, shortage, line.due_date)
            if mo is not None:
                plan_line_mo[id(line)] = mo
                line.status = ManufacturingPlanLine.Status.PLANNED
            else:
                line.status = ManufacturingPlanLine.Status.SHORTAGE
        line.updated_at = now
    if generated_mos:
        ManufacturingOrder.objects.bulk_create(generated_mos, batch_size=250)
        for line in lines:
            mo = plan_line_mo.get(id(line))
            if mo is not None:
                line.manufacturing_order_id = mo.pk
    if lines:
        ManufacturingPlanLine.objects.bulk_update(
            lines,
            [
                "on_hand_quantity", "scheduled_quantity", "shortage_quantity", "suggested_quantity",
                "bom", "status", "manufacturing_order", "updated_at",
            ],
            batch_size=250,
        )
    plan.status = ManufacturingPlan.Status.DONE
    plan.generated_at = timezone.now()
    plan.save(update_fields=["status", "generated_at", "updated_at"])
    from modules.apphub.workflow_hooks import run_after_workflow_hooks

    run_after_workflow_hooks(plan, "run", actor)
    return plan


@transaction.atomic
def cancel_manufacturing_plan(record, actor=None):
    plan = ManufacturingPlan.objects.select_for_update(of=("self",)).get(pk=getattr(record, "pk", record))
    if plan.status not in {ManufacturingPlan.Status.DRAFT, ManufacturingPlan.Status.DONE}:
        raise ValidationError("Only Draft or Done Manufacturing Plans can be cancelled.")
    plan.status = ManufacturingPlan.Status.CANCELLED
    plan.save(update_fields=["status", "updated_at"])
    return plan


@transaction.atomic
def approve_manufacturing_master_schedule(record, actor=None):
    schedule = ManufacturingMasterSchedule.objects.select_for_update(of=("self",)).select_related(
        "product", "warehouse"
    ).get(pk=getattr(record, "pk", record))
    if schedule.status != ManufacturingMasterSchedule.Status.DRAFT:
        raise ValidationError("Only Draft Master Schedules can be approved.")
    open_statuses = {
        ManufacturingOrder.Status.DRAFT,
        ManufacturingOrder.Status.WAITING_APPROVAL,
        ManufacturingOrder.Status.CONFIRMED,
        ManufacturingOrder.Status.APPROVED,
        ManufacturingOrder.Status.IN_PROGRESS,
        ManufacturingOrder.Status.PARTIAL,
    }
    scheduled = ManufacturingOrder.objects.filter(
        company_id=schedule.company_id,
        warehouse_id=schedule.warehouse_id,
        bom__product_id=schedule.product_id,
        status__in=open_statuses,
    ).aggregate(
        planned=Sum("quantity"), produced=Sum("produced_quantity"), rejected=Sum("rejected_quantity")
    )
    remaining = max(
        schedule.planned_quantity
        - (scheduled["planned"] or Decimal("0"))
        + (scheduled["produced"] or Decimal("0"))
        + (scheduled["rejected"] or Decimal("0")),
        Decimal("0"),
    )
    generated_order = schedule.manufacturing_order
    if remaining > 0 and generated_order is None:
        bom = (
            BillOfMaterial.objects.filter(
                company_id=schedule.company_id,
                product_id=schedule.product_id,
                active=True,
            )
            .filter(Q(is_active_version=True) | Q(state=BillOfMaterial.State.ACTIVE))
            .order_by("-is_active_version", "-effective_from", "-pk")
            .first()
        )
        if bom is None:
            raise ValidationError("An active BOM is required before approving an MPS line that needs supply.")
        start = timezone.make_aware(datetime.combine(schedule.schedule_date, time.min))
        generated_order = ManufacturingOrder.objects.create(
            company_id=schedule.company_id,
            number=f"MPS-{schedule.pk}"[:40],
            bom=bom,
            quantity=remaining,
            warehouse_id=schedule.warehouse_id,
            planned_start=start,
            planned_end=start + timedelta(days=1),
            status=ManufacturingOrder.Status.DRAFT,
            scheduling_status="planned",
            bom_version=bom.version,
            yield_percent=bom.yield_percent,
            responsible=actor if getattr(actor, "pk", None) else None,
        )
        schedule.manufacturing_order = generated_order
    schedule.status = ManufacturingMasterSchedule.Status.APPROVED
    schedule.save(update_fields=["manufacturing_order", "status", "updated_at"])
    return schedule


@transaction.atomic
def close_manufacturing_master_schedule(record, actor=None):
    schedule = ManufacturingMasterSchedule.objects.select_for_update(of=("self",)).get(pk=getattr(record, "pk", record))
    if schedule.status != ManufacturingMasterSchedule.Status.APPROVED:
        raise ValidationError("Only Approved Master Schedules can be closed.")
    produced = ManufacturingOrder.objects.filter(
        company_id=schedule.company_id,
        warehouse_id=schedule.warehouse_id,
        bom__product_id=schedule.product_id,
        planned_start__date=schedule.schedule_date,
    ).aggregate(total=Sum("produced_quantity"))["total"] or Decimal("0")
    schedule.produced_quantity = produced
    schedule.status = ManufacturingMasterSchedule.Status.CLOSED
    schedule.save(update_fields=["produced_quantity", "status", "updated_at"])
    return schedule


@transaction.atomic
def cancel_manufacturing_master_schedule(record, actor=None):
    schedule = ManufacturingMasterSchedule.objects.select_for_update(of=("self",)).get(pk=getattr(record, "pk", record))
    if schedule.status not in {ManufacturingMasterSchedule.Status.DRAFT, ManufacturingMasterSchedule.Status.APPROVED}:
        raise ValidationError("Only Draft or Approved Master Schedules can be cancelled.")
    schedule.status = ManufacturingMasterSchedule.Status.CANCELLED
    schedule.save(update_fields=["status", "updated_at"])
    return schedule


@transaction.atomic
def start_manufacturing_work_center_schedule(record, actor=None):
    schedule = ManufacturingWorkCenterSchedule.objects.select_for_update(of=("self",)).select_related("work_center").get(
        pk=getattr(record, "pk", record)
    )
    if schedule.status not in {ManufacturingWorkCenterSchedule.Status.PLANNED, ManufacturingWorkCenterSchedule.Status.CONFIRMED}:
        raise ValidationError("Only Planned or Confirmed schedules can start.")
    if not schedule.work_center.active or schedule.work_center.status == ManufacturingWorkCenter.Status.BLOCKED:
        raise ValidationError("The scheduled Work Center is inactive or blocked.")
    if schedule.planned_end <= schedule.planned_start:
        raise ValidationError("A Work Center schedule must have a positive time window.")
    capacity = max(int(Decimal(str(schedule.work_center.capacity or 1))), 1)
    overlapping = ManufacturingWorkCenterSchedule.objects.filter(
        company_id=schedule.company_id,
        work_center_id=schedule.work_center_id,
        status__in=[
            ManufacturingWorkCenterSchedule.Status.CONFIRMED,
            ManufacturingWorkCenterSchedule.Status.IN_PROGRESS,
        ],
        planned_start__lt=schedule.planned_end,
        planned_end__gt=schedule.planned_start,
    ).exclude(pk=schedule.pk).count()
    if overlapping >= capacity:
        raise ValidationError(
            f"Work Center capacity/conflict: {schedule.work_center} already has {overlapping} overlapping schedule(s)."
        )
    schedule.status = ManufacturingWorkCenterSchedule.Status.IN_PROGRESS
    schedule.actual_start = schedule.actual_start or timezone.now()
    schedule.save(update_fields=["status", "actual_start", "updated_at"])
    return schedule


@transaction.atomic
def complete_manufacturing_work_center_schedule(record, actor=None):
    schedule = ManufacturingWorkCenterSchedule.objects.select_for_update(of=("self",)).get(pk=getattr(record, "pk", record))
    if schedule.status != ManufacturingWorkCenterSchedule.Status.IN_PROGRESS:
        raise ValidationError("Only In Progress schedules can be completed.")
    schedule.status = ManufacturingWorkCenterSchedule.Status.DONE
    schedule.actual_end = timezone.now()
    schedule.save(update_fields=["status", "actual_end", "updated_at"])
    return schedule


@transaction.atomic
def cancel_manufacturing_work_center_schedule(record, actor=None):
    schedule = ManufacturingWorkCenterSchedule.objects.select_for_update(of=("self",)).get(pk=getattr(record, "pk", record))
    if schedule.status not in {ManufacturingWorkCenterSchedule.Status.PLANNED, ManufacturingWorkCenterSchedule.Status.CONFIRMED}:
        raise ValidationError("Only Planned or Confirmed schedules can be cancelled.")
    schedule.status = ManufacturingWorkCenterSchedule.Status.CANCELLED
    schedule.save(update_fields=["status", "updated_at"])
    return schedule


@transaction.atomic
def post_manufacturing_cost_actualization(record, actor=None):
    if actor is None:
        raise ValidationError("A user is required to post Cost Actualization.")
    actualization = ManufacturingCostActualization.objects.select_for_update(of=("self",)).select_related(
        "manufacturing_order", "manufacturing_order__warehouse"
    ).get(pk=getattr(record, "pk", record))
    if actualization.status != ManufacturingCostActualization.Status.DRAFT:
        raise ValidationError("Only Draft Cost Actualizations can be posted.")
    if actualization.manufacturing_order.status not in {ManufacturingOrder.Status.DONE, ManufacturingOrder.Status.CLOSED}:
        raise ValidationError("The Manufacturing Order must be Done before cost actualization.")
    jobs = actualization.manufacturing_order.job_orders.select_related("work_center")
    operator_ids = {job.operator_id for job in jobs if job.operator_id}
    labor_rates = {
        row.employee.user_id: Decimal(str(row.hourly_cost or 0))
        for row in ManufacturingLabor.objects.filter(
            company_id=actualization.company_id,
            employee__user_id__in=sorted(operator_ids) or [-1],
            active=True,
        ).select_related("employee")
        if row.employee.user_id
    }
    labor_cost = sum(
        ((job.actual_duration_minutes or job.duration_minutes) / Decimal("60"))
        * labor_rates.get(
            job.operator_id,
            Decimal(str(job.work_center.hourly_cost or 0)) if job.work_center_id else Decimal("0"),
        )
        for job in jobs
    )
    actualization.material_cost = actualization.manufacturing_order.material_cost
    actualization.labor_cost = labor_cost.quantize(Decimal("0.01"))
    actualization.total_cost = (
        actualization.material_cost + actualization.labor_cost + actualization.overhead_cost
    ).quantize(Decimal("0.01"))
    if actualization.total_cost <= 0:
        raise ValidationError("Cost Actualization must have a positive total before Finance posting.")
    from modules.finance.models import InventoryAccountingSettings, JournalEntry, JournalLine
    from modules.finance.services import post_journal_entry

    accounting = InventoryAccountingSettings.objects.filter(company_id=actualization.company_id).select_related(
        "journal", "inventory_account", "variance_account"
    ).first()
    if accounting is None:
        raise ValidationError("Configure Inventory Accounting Settings before posting Manufacturing cost.")
    if not accounting.journal.active:
        raise ValidationError("The configured Manufacturing accounting journal is inactive.")
    journal_entry = JournalEntry.objects.create(
        company_id=actualization.company_id,
        branch_id=actualization.manufacturing_order.warehouse.branch_id,
        journal=accounting.journal,
        number=f"MFG-{actualization.number}"[:40],
        entry_date=timezone.localdate(),
        reference=actualization.number,
        description=f"Manufacturing cost actualization for {actualization.manufacturing_order.number}",
        source_type="manufacturing_cost_actualization",
        source_reference=actualization.number,
        auto_post=True,
    )
    JournalLine.objects.bulk_create(
        [
            JournalLine(
                entry=journal_entry,
                account=accounting.inventory_account,
                description=f"WIP/finished goods cost for {actualization.manufacturing_order.number}",
                debit=actualization.total_cost,
            ),
            JournalLine(
                entry=journal_entry,
                account=accounting.variance_account,
                description=f"Manufacturing cost actualization offset for {actualization.manufacturing_order.number}",
                credit=actualization.total_cost,
            ),
        ],
        batch_size=2,
    )
    journal_entry = post_journal_entry(journal_entry, actor)
    actualization.journal_entry = journal_entry
    actualization.status = ManufacturingCostActualization.Status.POSTED
    actualization.posted_by = actor
    actualization.posted_at = timezone.now()
    actualization.save(
        update_fields=[
            "material_cost", "labor_cost", "total_cost", "journal_entry", "status", "posted_by", "posted_at", "updated_at",
        ]
    )
    return actualization


@transaction.atomic
def split_manufacturing_job_order(record, actor=None):
    if actor is None:
        raise ValidationError("A user is required to split a Job Order.")
    split = ManufacturingJobOrderSplit.objects.select_for_update(of=("self",)).get(pk=getattr(record, "pk", record))
    if split.status != ManufacturingJobOrderSplit.Status.DRAFT:
        raise ValidationError("Only Draft Job Order Splits can be posted.")
    source = ManufacturingJobOrder.objects.select_for_update(of=("self",)).select_related(
        "manufacturing_order", "operation", "work_center"
    ).get(pk=split.source_job_order_id)
    if source.status not in {ManufacturingJobOrder.Status.PLANNED, ManufacturingJobOrder.Status.READY}:
        raise ValidationError("Only Planned or Ready Job Orders can be split.")
    if split.quantity <= 0 or split.quantity >= source.planned_quantity:
        raise ValidationError("Split quantity must be smaller than the source Job Order quantity.")
    next_sequence = (ManufacturingJobOrder.objects.filter(
        manufacturing_order_id=source.manufacturing_order_id
    ).order_by("-sequence").values_list("sequence", flat=True).first() or source.sequence) + 1
    resulting = ManufacturingJobOrder.objects.create(
        manufacturing_order=source.manufacturing_order,
        operation=source.operation,
        name=f"{source.name}-SPLIT-{split.pk}",
        sequence=next_sequence,
        work_center=source.work_center,
        planned_quantity=split.quantity,
        duration_minutes=(source.duration_minutes * split.quantity / source.planned_quantity).quantize(Decimal("0.001")),
        notes=f"Split from {source.name}.",
    )
    source.planned_quantity -= split.quantity
    source.save(update_fields=["planned_quantity", "updated_at"])
    split.resulting_job_order = resulting
    split.status = ManufacturingJobOrderSplit.Status.POSTED
    split.save(update_fields=["resulting_job_order", "status", "updated_at"])
    return split


@transaction.atomic
def confirm_manufacturing_record(record, actor=None):
    if actor is None:
        raise ValidationError("A user is required to confirm a Manufacturing Record.")
    locked = ManufacturingRecord.objects.select_for_update(of=("self",)).get(pk=getattr(record, "pk", record))
    if locked.status not in {ManufacturingRecord.Status.DRAFT, ManufacturingRecord.Status.WAITING_APPROVAL}:
        raise ValidationError("Only Draft or Waiting for Approval Records can be confirmed.")
    if locked.processed_quantity <= 0 and locked.rejected_quantity <= 0:
        raise ValidationError("A Manufacturing Record must report processed or rejected quantity.")
    job = ManufacturingJobOrder.objects.select_for_update(of=("self",)).select_related(
        "manufacturing_order"
    ).get(pk=locked.job_order_id)
    if job.status not in {ManufacturingJobOrder.Status.IN_PROGRESS, ManufacturingJobOrder.Status.PARTIAL}:
        raise ValidationError("The Job Order must be active before recording production progress.")
    if job.produced_quantity + job.rejected_quantity + locked.processed_quantity + locked.rejected_quantity > job.planned_quantity:
        raise ValidationError("Manufacturing Record quantity exceeds the Job Order quantity.")
    job.produced_quantity += locked.processed_quantity
    job.rejected_quantity += locked.rejected_quantity
    if job.produced_quantity + job.rejected_quantity >= job.planned_quantity:
        job.status = ManufacturingJobOrder.Status.DONE
        job.completed_at = timezone.now()
    else:
        job.status = ManufacturingJobOrder.Status.PARTIAL
    job.save(update_fields=["produced_quantity", "rejected_quantity", "status", "completed_at", "updated_at"])
    locked.status = ManufacturingRecord.Status.CONFIRMED
    locked.operator = actor
    locked.confirmed_at = timezone.now()
    locked.save(update_fields=["status", "operator", "confirmed_at", "updated_at"])
    return locked


def start_manufacturing_job_order_action(instance, actor):
    return start_manufacturing_job_order(instance, actor)


def pause_manufacturing_job_order_action(instance, actor):
    return pause_manufacturing_job_order(instance, actor)


def complete_manufacturing_job_order_action(instance, actor):
    return complete_manufacturing_job_order(instance, actor)


def run_manufacturing_plan_action(instance, actor):
    return run_manufacturing_plan(instance, actor)


def cancel_manufacturing_plan_action(instance, actor):
    return cancel_manufacturing_plan(instance, actor)


def approve_manufacturing_master_schedule_action(instance, actor):
    return approve_manufacturing_master_schedule(instance, actor)


def close_manufacturing_master_schedule_action(instance, actor):
    return close_manufacturing_master_schedule(instance, actor)


def cancel_manufacturing_master_schedule_action(instance, actor):
    return cancel_manufacturing_master_schedule(instance, actor)


def start_manufacturing_work_center_schedule_action(instance, actor):
    return start_manufacturing_work_center_schedule(instance, actor)


def complete_manufacturing_work_center_schedule_action(instance, actor):
    return complete_manufacturing_work_center_schedule(instance, actor)


def cancel_manufacturing_work_center_schedule_action(instance, actor):
    return cancel_manufacturing_work_center_schedule(instance, actor)


def post_manufacturing_cost_actualization_action(instance, actor):
    return post_manufacturing_cost_actualization(instance, actor)


def split_manufacturing_job_order_action(instance, actor):
    return split_manufacturing_job_order(instance, actor)


def confirm_manufacturing_record_action(instance, actor):
    return confirm_manufacturing_record(instance, actor)


@transaction.atomic
def post_manufacturing_scrap(record, actor=None):
    if actor is None:
        raise ValidationError("A user is required to post scrap.")
    scrap = ManufacturingScrap.objects.select_for_update(of=("self",)).select_related("product", "warehouse").get(
        pk=getattr(record, "pk", record)
    )
    if scrap.status != ManufacturingScrap.Status.DRAFT:
        raise ValidationError("Only Draft Scrap records can be posted.")
    move = _post_manufacturing_stock_moves(
        [
            {
                "company_id": scrap.company_id,
                "product_id": scrap.product_id,
                "warehouse_id": scrap.warehouse_id,
                "direction": StockMove.Direction.OUT,
                "quantity": scrap.quantity,
                "reference": f"SCRAP-{scrap.manufacturing_order.number}",
                "note": f"Manufacturing scrap: {scrap.reason}.",
                "lot_id": scrap.lot_id,
            }
        ],
        actor,
    )[0]
    scrap.stock_move = move
    scrap.status = ManufacturingScrap.Status.POSTED
    scrap.posted_by = actor
    scrap.posted_at = timezone.now()
    scrap.save(update_fields=["stock_move", "status", "posted_by", "posted_at", "updated_at"])
    return scrap


@transaction.atomic
def cancel_manufacturing_scrap(record, actor=None):
    scrap = ManufacturingScrap.objects.select_for_update(of=("self",)).get(pk=getattr(record, "pk", record))
    if scrap.status != ManufacturingScrap.Status.DRAFT:
        raise ValidationError("Only Draft Scrap records can be cancelled.")
    scrap.status = ManufacturingScrap.Status.CANCELLED
    scrap.save(update_fields=["status", "updated_at"])
    return scrap


@transaction.atomic
def reverse_manufacturing_scrap(record, actor=None):
    if actor is None:
        raise ValidationError("A user is required to reverse scrap.")
    scrap = ManufacturingScrap.objects.select_for_update(of=("self",)).select_related("manufacturing_order").get(
        pk=getattr(record, "pk", record)
    )
    if scrap.status != ManufacturingScrap.Status.POSTED:
        raise ValidationError("Only Posted Scrap records can be reversed.")
    if scrap.reversal_stock_move_id:
        raise ValidationError("This Scrap record has already been reversed.")
    reversal = _post_manufacturing_stock_moves(
        [
            {
                "company_id": scrap.company_id,
                "product_id": scrap.product_id,
                "warehouse_id": scrap.warehouse_id,
                "direction": StockMove.Direction.IN,
                "quantity": scrap.quantity,
                "reference": f"REV-SCRAP-{scrap.manufacturing_order.number}",
                "note": f"Reversal of Manufacturing scrap: {scrap.reason}.",
                "lot_id": scrap.lot_id,
            }
        ],
        actor,
    )[0]
    scrap.reversal_stock_move = reversal
    scrap.status = ManufacturingScrap.Status.CANCELLED
    scrap.save(update_fields=["reversal_stock_move", "status", "updated_at"])
    return scrap


@transaction.atomic
def confirm_manufacturing_unbuild_order(record, actor=None):
    order = ManufacturingUnbuildOrder.objects.select_for_update(of=("self",)).get(pk=getattr(record, "pk", record))
    if order.status != ManufacturingUnbuildOrder.Status.DRAFT:
        raise ValidationError("Only Draft Unbuild Orders can be confirmed.")
    order.status = ManufacturingUnbuildOrder.Status.CONFIRMED
    order.save(update_fields=["status", "updated_at"])
    return order


@transaction.atomic
def start_manufacturing_unbuild_order(record, actor=None):
    order = ManufacturingUnbuildOrder.objects.select_for_update(of=("self",)).get(pk=getattr(record, "pk", record))
    if order.status != ManufacturingUnbuildOrder.Status.CONFIRMED:
        raise ValidationError("Only Confirmed Unbuild Orders can start.")
    order.status = ManufacturingUnbuildOrder.Status.IN_PROGRESS
    order.save(update_fields=["status", "updated_at"])
    return order


@transaction.atomic
def complete_manufacturing_unbuild_order(record, actor=None):
    if actor is None:
        raise ValidationError("A user is required to complete an Unbuild Order.")
    order = ManufacturingUnbuildOrder.objects.select_for_update(of=("self",)).select_related(
        "bom", "product", "quality_inspection"
    ).get(
        pk=getattr(record, "pk", record)
    )
    if order.status != ManufacturingUnbuildOrder.Status.IN_PROGRESS:
        raise ValidationError("Only In Progress Unbuild Orders can be completed.")
    if order.quality_inspection_id and (
        order.quality_inspection.company_id != order.company_id
        or order.quality_inspection.product_id != order.product_id
    ):
        raise ValidationError("Quality inspection must match the Unbuild company and product.")
    lines = list(order.bom.components.select_related("component", "warehouse").order_by("pk"))
    selected_lines = []
    selected_alternatives = set()
    for line in lines:
        if line.alternative_group:
            if line.alternative_group in selected_alternatives:
                continue
            selected_alternatives.add(line.alternative_group)
        selected_lines.append(line)
    stock_specs = [
        {
            "company_id": order.company_id,
            "product_id": order.product_id,
            "warehouse_id": order.warehouse_id,
            "direction": StockMove.Direction.OUT,
            "quantity": order.quantity,
            "reference": order.number,
            "note": f"Unbuild finished product for {order.number}.",
            "lot_id": order.lot_id,
        }
    ]
    recovery_quantities = []
    for line in selected_lines:
        recovered_quantity = (line.quantity * order.quantity / order.bom.output_quantity).quantize(Decimal("0.001"))
        if recovered_quantity <= 0:
            continue
        recovery_quantities.append((line, recovered_quantity))
        stock_specs.append(
            {
                "company_id": order.company_id,
                "product_id": line.component_id,
                "warehouse_id": line.warehouse_id or order.warehouse_id,
                "direction": StockMove.Direction.IN,
                "quantity": recovered_quantity,
                "reference": order.number,
                "note": f"Recovered component from {order.number}.",
            }
        )
    moves = _post_manufacturing_stock_moves(stock_specs, actor)
    evidence = [
        ManufacturingUnbuildMove(
            unbuild_order=order,
            kind=ManufacturingUnbuildMove.Kind.FINISHED_REVERSAL,
            product_id=order.product_id,
            lot_id=order.lot_id,
            quantity=order.quantity,
            stock_move=moves[0],
        )
    ]
    for index, (line, recovered_quantity) in enumerate(recovery_quantities, start=1):
        evidence.append(
            ManufacturingUnbuildMove(
                unbuild_order=order,
                kind=ManufacturingUnbuildMove.Kind.COMPONENT_RECOVERY,
                product_id=line.component_id,
                quantity=recovered_quantity,
                stock_move=moves[index],
            )
        )
    ManufacturingUnbuildMove.objects.bulk_create(evidence, batch_size=250)
    order.actual_quantity = order.quantity
    order.status = ManufacturingUnbuildOrder.Status.DONE
    order.completed_at = timezone.now()
    order.save(update_fields=["actual_quantity", "status", "completed_at", "updated_at"])
    return order


@transaction.atomic
def reverse_manufacturing_unbuild_order(record, actor=None):
    if actor is None:
        raise ValidationError("A user is required to reverse an Unbuild Order.")
    order = ManufacturingUnbuildOrder.objects.select_for_update(of=("self",)).get(pk=getattr(record, "pk", record))
    if order.status != ManufacturingUnbuildOrder.Status.DONE:
        raise ValidationError("Only Done Unbuild Orders can be reversed.")
    if order.stock_evidence.filter(reversal_of__isnull=False).exists():
        raise ValidationError("This Unbuild Order has already been reversed.")
    evidence = list(order.stock_evidence.select_related("product", "stock_move").order_by("pk"))
    if not evidence:
        raise ValidationError("The Unbuild Order has no stock evidence to reverse.")
    specs = [
        {
            "company_id": order.company_id,
            "product_id": row.product_id,
            "warehouse_id": row.stock_move.warehouse_id,
            "direction": StockMove.Direction.IN if row.stock_move.direction == StockMove.Direction.OUT else StockMove.Direction.OUT,
            "quantity": row.quantity,
            "reference": f"REV-{order.number}",
            "note": f"Reversal of Unbuild Order {order.number}.",
            "lot_id": row.lot_id,
        }
        for row in evidence
    ]
    moves = _post_manufacturing_stock_moves(specs, actor)
    reversals = [
        ManufacturingUnbuildMove(
            unbuild_order=order,
            kind=row.kind,
            product_id=row.product_id,
            lot_id=row.lot_id,
            quantity=row.quantity,
            stock_move=move,
            reversal_of=row,
        )
        for row, move in zip(evidence, moves)
    ]
    ManufacturingUnbuildMove.objects.bulk_create(reversals, batch_size=250)
    order.status = ManufacturingUnbuildOrder.Status.REVERSED
    order.reversed_at = timezone.now()
    order.save(update_fields=["status", "reversed_at", "updated_at"])
    return order


@transaction.atomic
def cancel_manufacturing_unbuild_order(record, actor=None):
    order = ManufacturingUnbuildOrder.objects.select_for_update(of=("self",)).get(pk=getattr(record, "pk", record))
    if order.status not in {ManufacturingUnbuildOrder.Status.DRAFT, ManufacturingUnbuildOrder.Status.CONFIRMED}:
        raise ValidationError("Only Draft or Confirmed Unbuild Orders can be cancelled.")
    order.status = ManufacturingUnbuildOrder.Status.CANCELLED
    order.save(update_fields=["status", "updated_at"])
    return order


@transaction.atomic
def start_manufacturing_rework_order(record, actor=None):
    order = ManufacturingReworkOrder.objects.select_for_update(of=("self",)).select_related(
        "source_manufacturing_order", "source_manufacturing_order__bom", "product", "warehouse"
    ).get(pk=getattr(record, "pk", record))
    if order.status != ManufacturingReworkOrder.Status.DRAFT:
        raise ValidationError("Only Draft Rework Orders can start.")
    if order.company_id != order.source_manufacturing_order.company_id:
        raise ValidationError("Rework and source Manufacturing Order must belong to the same company.")
    if order.product_id != order.source_manufacturing_order.bom.product_id:
        raise ValidationError("Rework product must match the source Manufacturing Order output product.")
    if order.warehouse.company_id != order.company_id:
        raise ValidationError("Rework warehouse must belong to the rework company.")
    _snapshot_rework_materials(order)
    order.status = ManufacturingReworkOrder.Status.IN_PROGRESS
    order.save(update_fields=["status", "updated_at"])
    return order


@transaction.atomic
def complete_manufacturing_rework_order(record, actor=None):
    if actor is None:
        raise ValidationError("A user is required to complete a Rework Order.")
    order = ManufacturingReworkOrder.objects.select_for_update(of=("self",)).select_related(
        "source_manufacturing_order", "source_manufacturing_order__bom", "product", "warehouse"
    ).get(pk=getattr(record, "pk", record))
    if order.status != ManufacturingReworkOrder.Status.IN_PROGRESS:
        raise ValidationError("Only In Progress Rework Orders can be completed.")
    if order.input_stock_move_id or order.output_stock_move_id:
        raise ValidationError("This Rework Order already has posted stock movements.")
    materials = _snapshot_rework_materials(order)
    reservations = []
    material_pairs = []
    for material in materials:
        remaining = material.required_quantity - material.consumed_quantity
        if remaining <= 0:
            continue
        if material.component.product_type == Product.ProductType.SERVICE:
            raise ValidationError(f"Service product {material.component} cannot be consumed as rework material.")
        reservation = material.reservation
        if reservation is None or reservation.status not in {
            InventoryReservation.Status.RESERVED,
            InventoryReservation.Status.PARTIAL,
        }:
            reservation = InventoryReservation.objects.create(
                company_id=order.company_id,
                warehouse_id=order.warehouse_id,
                product_id=material.component_id,
                reference=f"{order.number}-MAT-{material.pk}-{timezone.now():%H%M%S%f}"[:80],
                requested_quantity=remaining,
                allow_partial=False,
                notes=f"Rework material consumption for {order.number}.",
            )
            reserve_inventory_batch([reservation], actor)
        reservations.append(reservation)
        material_pairs.append((material, reservation, remaining))
    if reservations:
        consume_inventory_reservations_batch(reservations, actor)
    allocation_rows = list(
        InventoryReservationAllocation.objects.filter(reservation_id__in=[row.pk for row in reservations])
        .select_related("stock_move", "balance")
        .order_by("reservation_id", "pk")
    )
    allocations_by_reservation = {}
    for allocation in allocation_rows:
        allocations_by_reservation.setdefault(allocation.reservation_id, []).append(allocation)
    changed_materials = []
    for material, reservation, required in material_pairs:
        allocations = allocations_by_reservation.get(reservation.pk, [])
        consumed = sum((allocation.quantity for allocation in allocations), Decimal("0"))
        if consumed != required or not allocations or any(not allocation.stock_move_id for allocation in allocations):
            raise ValidationError("Consumed Rework reservation quantity no longer matches the requested batch.")
        cost = sum(
            allocation.quantity * Decimal(str(allocation.balance.unit_cost or material.component.purchase_price or 0))
            for allocation in allocations
        )
        material.consumed_quantity += consumed
        material.unit_cost = (cost / consumed).quantize(Decimal("0.01"))
        material.reservation = reservation
        material.stock_move = allocations[0].stock_move
        material.updated_at = timezone.now()
        changed_materials.append(material)
    if changed_materials:
        ManufacturingReworkMaterial.objects.bulk_update(
            changed_materials,
            ["consumed_quantity", "unit_cost", "reservation", "stock_move", "updated_at"],
            batch_size=250,
        )
    quantity = Decimal(str(order.quantity)).quantize(Decimal("0.001"))
    source_lot_id = order.source_manufacturing_order.output_lot_id
    moves = _post_manufacturing_stock_moves(
        [
            {
                "company_id": order.company_id,
                "product_id": order.product_id,
                "warehouse_id": order.warehouse_id,
                "direction": StockMove.Direction.OUT,
                "quantity": quantity,
                "reference": order.number,
                "note": f"Rework input for {order.number}.",
                "lot_id": source_lot_id,
            },
            {
                "company_id": order.company_id,
                "product_id": order.product_id,
                "warehouse_id": order.warehouse_id,
                "direction": StockMove.Direction.IN,
                "quantity": quantity,
                "reference": order.number,
                "note": f"Rework finished output for {order.number}.",
                "lot_id": source_lot_id,
            },
        ],
        actor,
    )
    order.actual_quantity = quantity
    order.input_stock_move = moves[0]
    order.output_stock_move = moves[1]
    order.status = ManufacturingReworkOrder.Status.DONE
    order.completed_at = timezone.now()
    order.save(
        update_fields=["actual_quantity", "input_stock_move", "output_stock_move", "status", "completed_at", "updated_at"]
    )
    return order


@transaction.atomic
def cancel_manufacturing_rework_order(record, actor=None):
    order = ManufacturingReworkOrder.objects.select_for_update(of=("self",)).get(pk=getattr(record, "pk", record))
    if order.status != ManufacturingReworkOrder.Status.DRAFT:
        raise ValidationError("Only Draft Rework Orders can be cancelled.")
    order.status = ManufacturingReworkOrder.Status.CANCELLED
    order.save(update_fields=["status", "updated_at"])
    return order


def post_manufacturing_scrap_action(instance, actor):
    return post_manufacturing_scrap(instance, actor)


def cancel_manufacturing_scrap_action(instance, actor):
    return cancel_manufacturing_scrap(instance, actor)


def reverse_manufacturing_scrap_action(instance, actor):
    return reverse_manufacturing_scrap(instance, actor)


def confirm_manufacturing_unbuild_order_action(instance, actor):
    return confirm_manufacturing_unbuild_order(instance, actor)


def start_manufacturing_unbuild_order_action(instance, actor):
    return start_manufacturing_unbuild_order(instance, actor)


def complete_manufacturing_unbuild_order_action(instance, actor):
    return complete_manufacturing_unbuild_order(instance, actor)


def reverse_manufacturing_unbuild_order_action(instance, actor):
    return reverse_manufacturing_unbuild_order(instance, actor)


def cancel_manufacturing_unbuild_order_action(instance, actor):
    return cancel_manufacturing_unbuild_order(instance, actor)


def start_manufacturing_rework_order_action(instance, actor):
    return start_manufacturing_rework_order(instance, actor)


def complete_manufacturing_rework_order_action(instance, actor):
    return complete_manufacturing_rework_order(instance, actor)


def cancel_manufacturing_rework_order_action(instance, actor):
    return cancel_manufacturing_rework_order(instance, actor)


@transaction.atomic
def submit_bom_for_approval(record, actor=None):
    from .models import BillOfMaterial

    bom = BillOfMaterial.objects.select_for_update(of=("self",)).get(pk=getattr(record, "pk", record))
    if bom.state not in {BillOfMaterial.State.DRAFT, BillOfMaterial.State.DEVELOPMENT}:
        raise ValidationError("Only Draft or Development BOMs can be submitted for approval.")
    if not bom.components.exists():
        raise ValidationError("A BOM must contain at least one component before approval.")
    _refresh_bom_forecast_cost(bom)
    bom.state = BillOfMaterial.State.WAITING_APPROVAL
    bom.save(update_fields=["state", "updated_at"])
    return bom


@transaction.atomic
def approve_bom(record, actor=None):
    from .models import BillOfMaterial

    bom = BillOfMaterial.objects.select_for_update(of=("self",)).get(pk=getattr(record, "pk", record))
    if bom.state != BillOfMaterial.State.WAITING_APPROVAL:
        raise ValidationError("Only BOMs waiting for approval can be approved.")
    _refresh_bom_forecast_cost(bom)
    BillOfMaterial.objects.filter(
        company_id=bom.company_id,
        product_id=bom.product_id,
        is_active_version=True,
    ).exclude(pk=bom.pk).update(is_active_version=False, updated_at=timezone.now())
    bom.state = BillOfMaterial.State.ACTIVE
    bom.active = True
    bom.is_active_version = True
    bom.save(update_fields=["state", "active", "is_active_version", "updated_at"])
    return bom


@transaction.atomic
def reject_bom(record, actor=None):
    from .models import BillOfMaterial

    bom = BillOfMaterial.objects.select_for_update(of=("self",)).get(pk=getattr(record, "pk", record))
    if bom.state != BillOfMaterial.State.WAITING_APPROVAL:
        raise ValidationError("Only BOMs waiting for approval can be rejected.")
    bom.state = BillOfMaterial.State.REJECTED
    bom.active = False
    bom.save(update_fields=["state", "active", "updated_at"])
    return bom


@transaction.atomic
def submit_manufacturing_order_for_approval(record, actor=None):
    order = _lock_order(record)
    if order.status != ManufacturingOrder.Status.DRAFT:
        raise ValidationError("Only Draft Manufacturing Orders can be submitted for approval.")
    materials = _snapshot_materials(order)
    _create_job_orders(order)
    order.bom_version = order.bom.version
    order.yield_percent = order.bom.yield_percent
    order.bom_snapshot = _snapshot_bom(order, materials)
    order.status = ManufacturingOrder.Status.WAITING_APPROVAL
    order.save(update_fields=["status", "bom_version", "yield_percent", "bom_snapshot", "updated_at"])
    return order


@transaction.atomic
def approve_manufacturing_order(record, actor=None):
    order = _lock_order(record)
    if order.status != ManufacturingOrder.Status.WAITING_APPROVAL:
        raise ValidationError("Only Manufacturing Orders waiting for approval can be approved.")
    order.status = ManufacturingOrder.Status.APPROVED
    order.save(update_fields=["status", "updated_at"])
    return order


@transaction.atomic
def reject_manufacturing_order(record, actor=None):
    order = _lock_order(record)
    if order.status != ManufacturingOrder.Status.WAITING_APPROVAL:
        raise ValidationError("Only Manufacturing Orders waiting for approval can be rejected.")
    order.status = ManufacturingOrder.Status.REJECTED
    order.save(update_fields=["status", "updated_at"])
    return order


def submit_bom_for_approval_action(instance, actor):
    return submit_bom_for_approval(instance, actor)


def approve_bom_action(instance, actor):
    return approve_bom(instance, actor)


def reject_bom_action(instance, actor):
    return reject_bom(instance, actor)


def submit_manufacturing_order_for_approval_action(instance, actor):
    return submit_manufacturing_order_for_approval(instance, actor)


def approve_manufacturing_order_action(instance, actor):
    return approve_manufacturing_order(instance, actor)


def reject_manufacturing_order_action(instance, actor):
    return reject_manufacturing_order(instance, actor)

