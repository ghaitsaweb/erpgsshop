from collections import defaultdict
from datetime import date, timedelta
from decimal import Decimal
from uuid import uuid4

from django.core.exceptions import ValidationError
from django.db import IntegrityError, transaction
from django.db.models import Case, DecimalField, ExpressionWrapper, F, Q, Sum, When
from django.utils import timezone

from core.models import Product, StockMove, Warehouse

from .models import (
    InventoryBalanceEvent,
    InventoryCostLayer,
    InventoryLocation,
    InventoryLandedCost,
    InventoryLandedCostAllocation,
    InventoryLandedCostLine,
    InventoryLotSerial,
    InventoryMovementDetail,
    InventoryPackage,
    InventoryPackageAllocation,
    InventoryPackageMovementHistory,
    InventoryPicking,
    InventoryPickingLine,
    InventoryPickingScanMove,
    InventoryReorderRule,
    InventoryReservation,
    InventoryReservationAllocation,
    InventoryReplenishmentSnapshot,
    InventoryRouteExecution,
    InventoryRouteRule,
    InventoryRouteStep,
    InventoryStockCount,
    InventoryStockCountLine,
    InventoryStockFreeze,
    InventoryStockBalance,
    InventoryPutawayRule,
    InventoryTransfer,
    InventoryTransferLine,
    InventoryValuationSnapshot,
    InventoryValuationReconciliation,
    InventoryVendorReceipt,
)


ZERO = Decimal("0")
MAX_STOCK_MOVE_SYNC_BATCH = 1000
MAX_REPLENISHMENT_RULE_BATCH = 250
MAX_STOCK_COUNT_LINES = 1000
MAX_STOCK_COUNT_LOCATIONS = 100
MAX_STOCK_COUNT_PRODUCTS = 1000
MAX_RESERVATION_CANDIDATES = 1000
MAX_RESERVATION_BATCH = 250
MAX_BATCH_RESERVATION_CANDIDATES = 5000
MAX_PICKING_LINES = 250
MAX_PACKAGE_ALLOCATIONS = 500
MAX_INVENTORY_TRANSFER_LINES = 250
MAX_PUTAWAY_RULES = 2000
MAX_VALUATION_ROWS = 5000
MAX_COST_LAYER_BATCH = 1000
MAX_RECONCILIATION_ROWS = 5000
MAX_OPERATIONAL_LOCATION_BATCH = 100
DEFAULT_LOCATION_ROOT = "Stock"
DEFAULT_LOCATION_NAME = "Main Stock"


def _emit_inventory_accounting_events(stock_moves, **kwargs):
    """Cross the Inventory → Finance boundary through the shared adapter."""
    from modules.finance.services import post_inventory_stock_moves

    return post_inventory_stock_moves(stock_moves, **kwargs)


def _package_history_row(
    package,
    actor,
    movement,
    *,
    picking=None,
    picking_line=None,
    quantity_in=ZERO,
    quantity_out=ZERO,
    source_status="",
    destination_status="",
    source_holder_type="",
    destination_holder_type="",
    source_warehouse_id=None,
    destination_warehouse_id=None,
    source_location_id=None,
    destination_location_id=None,
    notes="",
):
    return InventoryPackageMovementHistory(
        package=package,
        history_type=(
            InventoryPackageMovementHistory.HistoryType.CONTENT
            if picking_line
            else InventoryPackageMovementHistory.HistoryType.PACKAGE
        ),
        movement=movement,
        source_status=source_status,
        destination_status=destination_status,
        source_holder_type=source_holder_type,
        destination_holder_type=destination_holder_type,
        source_warehouse_id=source_warehouse_id,
        destination_warehouse_id=destination_warehouse_id,
        source_location_id=source_location_id,
        destination_location_id=destination_location_id,
        picking=picking,
        picking_line=picking_line,
        product_id=picking_line.product_id if picking_line else None,
        lot_id=picking_line.lot_id if picking_line else None,
        quantity_in=quantity_in,
        quantity_out=quantity_out,
        actor=actor,
        notes=notes,
    )


def _locked_packages(package_ids):
    package_ids = sorted(set(package_ids))
    if len(package_ids) > MAX_PACKAGE_ALLOCATIONS:
        raise ValidationError(
            f"A packing transaction supports at most {MAX_PACKAGE_ALLOCATIONS} Packages."
        )
    return list(
        InventoryPackage.objects.select_for_update(of=("self",))
        .filter(pk__in=package_ids)
        .select_related("owner_warehouse", "current_warehouse", "current_location")
        .order_by("pk")
    )


def _apply_package_updates(packages, history_rows):
    if packages:
        InventoryPackage.objects.bulk_update(
            packages,
            [
                "status",
                "active",
                "archive_source",
                "archive_reason",
                "current_holder_type",
                "current_warehouse",
                "current_location",
                "current_picking",
                "updated_at",
            ],
            batch_size=MAX_PACKAGE_ALLOCATIONS,
        )
    if history_rows:
        InventoryPackageMovementHistory.objects.bulk_create(
            history_rows,
            batch_size=MAX_PACKAGE_ALLOCATIONS,
        )


@transaction.atomic
def save_inventory_package_allocations(picking, formset, actor):
    """Persist a Ready Picking's package splits and reconcile lifecycle atomically."""
    if actor is None:
        raise ValidationError("A user is required to save Packing allocations.")
    locked = InventoryPicking.objects.select_for_update(of=("self",)).get(pk=picking.pk)
    if locked.status != InventoryPicking.Status.READY:
        raise ValidationError("Packing is only available when the Picking is Ready.")

    old_rows = list(
        InventoryPackageAllocation.objects.select_for_update(of=("self",))
        .filter(picking_id=locked.pk)
        .values("pk", "picking_line_id", "package_id", "quantity")
        .order_by("pk")[: MAX_PACKAGE_ALLOCATIONS + 1]
    )
    if len(old_rows) > MAX_PACKAGE_ALLOCATIONS:
        raise ValidationError(
            f"A Picking supports at most {MAX_PACKAGE_ALLOCATIONS} Package allocations."
        )
    old_by_pk = {row["pk"]: row for row in old_rows}
    changed_instances = formset.save(commit=False)
    deleted_ids = sorted(obj.pk for obj in formset.deleted_objects if obj.pk)
    now = timezone.now()
    new_instances = []
    update_instances = []
    for allocation in changed_instances:
        allocation.picking_id = locked.pk
        allocation.updated_at = now
        if allocation.pk:
            update_instances.append(allocation)
        else:
            allocation.created_at = now
            new_instances.append(allocation)
    if deleted_ids:
        InventoryPackageAllocation.objects.filter(
            picking_id=locked.pk,
            pk__in=deleted_ids,
        ).delete()
    if update_instances:
        InventoryPackageAllocation.objects.bulk_update(
            update_instances,
            ["picking_line", "package", "quantity", "updated_at"],
            batch_size=MAX_PACKAGE_ALLOCATIONS,
        )
    if new_instances:
        InventoryPackageAllocation.objects.bulk_create(
            new_instances,
            batch_size=MAX_PACKAGE_ALLOCATIONS,
        )

    new_rows = list(
        InventoryPackageAllocation.objects.filter(picking_id=locked.pk)
        .select_related("picking_line")
        .order_by("pk")[: MAX_PACKAGE_ALLOCATIONS + 1]
    )
    if len(new_rows) > MAX_PACKAGE_ALLOCATIONS:
        raise ValidationError(
            f"A Picking supports at most {MAX_PACKAGE_ALLOCATIONS} Package allocations."
        )
    totals = defaultdict(Decimal)
    for allocation in new_rows:
        totals[allocation.picking_line_id] += allocation.quantity
    affected_line_ids = set(totals) | {row["picking_line_id"] for row in old_rows}
    line_map = {
        line.pk: line
        for line in InventoryPickingLine.objects.filter(
            picking_id=locked.pk,
            pk__in=sorted(affected_line_ids),
        ).select_related("product", "lot")
    }
    if not set(totals).issubset(line_map) or any(
        totals[line_id] > line_map[line_id].reserved_quantity
        for line_id in totals
    ):
        raise ValidationError(
            "Total packed quantity cannot exceed its Picking Line reserved quantity."
        )

    new_by_pk = {row.pk: row for row in new_rows}
    package_ids = {
        row["package_id"] for row in old_rows
    } | {row.package_id for row in new_rows}
    packages = _locked_packages(package_ids)
    package_map = {package.pk: package for package in packages}
    if set(package_map) != package_ids:
        raise ValidationError("One or more selected Packages no longer exist.")
    active_package_ids = {row.package_id for row in new_rows}
    history_rows = []

    for row in old_rows:
        replacement = new_by_pk.get(row["pk"])
        if replacement and (
            replacement.package_id != row["package_id"]
            or replacement.picking_line_id != row["picking_line_id"]
        ):
            old_line = line_map.get(row["picking_line_id"])
            if old_line:
                history_rows.append(
                    _package_history_row(
                        package_map[row["package_id"]],
                        actor,
                        "unpacked",
                        picking=locked,
                        picking_line=old_line,
                        quantity_out=row["quantity"],
                    )
                )
        elif not replacement:
            old_line = line_map.get(row["picking_line_id"])
            if old_line:
                history_rows.append(
                    _package_history_row(
                        package_map[row["package_id"]],
                        actor,
                        "unpacked",
                        picking=locked,
                        picking_line=old_line,
                        quantity_out=row["quantity"],
                    )
                )
    for row in new_rows:
        previous = old_by_pk.get(row.pk)
        old_quantity = previous["quantity"] if previous else ZERO
        changed_identity = previous and (
            previous["package_id"] != row.package_id
            or previous["picking_line_id"] != row.picking_line_id
        )
        if not previous or changed_identity or row.quantity != old_quantity:
            history_rows.append(
                _package_history_row(
                    package_map[row.package_id],
                    actor,
                    "packed",
                    picking=locked,
                    picking_line=row.picking_line,
                    quantity_in=row.quantity if not previous or changed_identity else max(row.quantity - old_quantity, ZERO),
                    quantity_out=(max(old_quantity - row.quantity, ZERO) if previous and not changed_identity else ZERO),
                )
            )

    for package in packages:
        source_status = package.status
        source_holder = package.current_holder_type
        source_warehouse_id = package.current_warehouse_id
        source_location_id = package.current_location_id
        if package.pk in active_package_ids:
            if package.company_id != locked.company_id:
                raise ValidationError("Package company must match the Picking company.")
            if package.owner_warehouse_id != locked.warehouse_id:
                raise ValidationError("Package must belong to the Picking warehouse.")
            if package.status not in {
                InventoryPackage.Status.AVAILABLE,
                InventoryPackage.Status.IN_USE,
            } or (
                package.status == InventoryPackage.Status.IN_USE
                and package.current_picking_id != locked.pk
            ):
                raise ValidationError(f"Package {package.code} is no longer available.")
            package.status = InventoryPackage.Status.IN_USE
            package.active = True
            package.current_holder_type = InventoryPackage.HolderType.WAREHOUSE
            package.current_warehouse_id = locked.warehouse_id
            package.current_picking_id = locked.pk
            movement = "assigned"
        elif package.current_picking_id == locked.pk:
            package.status = InventoryPackage.Status.AVAILABLE
            package.active = True
            package.current_holder_type = InventoryPackage.HolderType.WAREHOUSE
            package.current_warehouse_id = package.owner_warehouse_id
            package.current_location_id = None
            package.current_picking_id = None
            movement = "released"
        else:
            continue
        package.archive_source = ""
        package.archive_reason = ""
        package.updated_at = now
        if source_status != package.status or source_holder != package.current_holder_type:
            history_rows.append(
                _package_history_row(
                    package,
                    actor,
                    movement,
                    picking=locked,
                    source_status=source_status,
                    destination_status=package.status,
                    source_holder_type=source_holder,
                    destination_holder_type=package.current_holder_type,
                    source_warehouse_id=source_warehouse_id,
                    destination_warehouse_id=package.current_warehouse_id,
                    source_location_id=source_location_id,
                    destination_location_id=package.current_location_id,
                )
            )
    _apply_package_updates(packages, history_rows)
    return locked


def _release_inventory_packing(picking, actor):
    rows = list(
        InventoryPackageAllocation.objects.select_for_update(of=("self",))
        .filter(picking_id=picking.pk)
        .select_related("picking_line", "picking_line__product", "picking_line__lot")
        .order_by("pk")[: MAX_PACKAGE_ALLOCATIONS + 1]
    )
    if len(rows) > MAX_PACKAGE_ALLOCATIONS:
        raise ValidationError(
            f"A Picking supports at most {MAX_PACKAGE_ALLOCATIONS} Package allocations."
        )
    if not rows:
        return
    packages = _locked_packages(row.package_id for row in rows)
    package_map = {package.pk: package for package in packages}
    history_rows = [
        _package_history_row(
            package_map[row.package_id],
            actor,
            "unpacked",
            picking=picking,
            picking_line=row.picking_line,
            quantity_out=row.quantity,
            notes="Picking packing was released.",
        )
        for row in rows
    ]
    now = timezone.now()
    for package in packages:
        source_status = package.status
        source_holder = package.current_holder_type
        source_warehouse_id = package.current_warehouse_id
        source_location_id = package.current_location_id
        package.status = InventoryPackage.Status.AVAILABLE
        package.active = True
        package.current_holder_type = InventoryPackage.HolderType.WAREHOUSE
        package.current_warehouse_id = package.owner_warehouse_id
        package.current_location_id = None
        package.current_picking_id = None
        package.updated_at = now
        history_rows.append(
            _package_history_row(
                package,
                actor,
                "released",
                picking=picking,
                source_status=source_status,
                destination_status=package.status,
                source_holder_type=source_holder,
                destination_holder_type=package.current_holder_type,
                source_warehouse_id=source_warehouse_id,
                destination_warehouse_id=package.current_warehouse_id,
                source_location_id=source_location_id,
            )
        )
    InventoryPackageAllocation.objects.filter(pk__in=[row.pk for row in rows]).delete()
    _apply_package_updates(packages, history_rows)


def _dispatch_inventory_packages(picking, actor):
    package_ids = list(
        InventoryPackageAllocation.objects.filter(picking_id=picking.pk)
        .order_by()
        .values_list("package_id", flat=True)
        .distinct()[: MAX_PACKAGE_ALLOCATIONS + 1]
    )
    if len(package_ids) > MAX_PACKAGE_ALLOCATIONS:
        raise ValidationError(
            f"A Picking supports at most {MAX_PACKAGE_ALLOCATIONS} Packages."
        )
    packages = _locked_packages(package_ids)
    now = timezone.now()
    history_rows = []
    for package in packages:
        if package.status != InventoryPackage.Status.IN_USE or package.current_picking_id != picking.pk:
            raise ValidationError(f"Package {package.code} is not assigned to this Picking.")
        source_status = package.status
        source_holder = package.current_holder_type
        source_warehouse_id = package.current_warehouse_id
        source_location_id = package.current_location_id
        package.status = (
            InventoryPackage.Status.AWAITING_RETURN
            if package.reusable and package.return_expected
            else InventoryPackage.Status.IN_TRANSIT
        )
        package.current_holder_type = InventoryPackage.HolderType.CUSTOMER
        package.current_warehouse_id = None
        package.current_location_id = None
        package.updated_at = now
        history_rows.append(
            _package_history_row(
                package,
                actor,
                "dispatched",
                picking=picking,
                source_status=source_status,
                destination_status=package.status,
                source_holder_type=source_holder,
                destination_holder_type=package.current_holder_type,
                source_warehouse_id=source_warehouse_id,
                source_location_id=source_location_id,
            )
        )
    _apply_package_updates(packages, history_rows)


def _assert_inventory_picking_packed(picking):
    """Require every validated done quantity to have a package allocation."""
    packed_by_line = {
        row["picking_line_id"]: row["quantity"]
        for row in InventoryPackageAllocation.objects.filter(picking_id=picking.pk)
        .values("picking_line_id")
        .annotate(quantity=Sum("quantity"))
    }
    for line in picking.lines.all():
        if line.done_quantity > ZERO and packed_by_line.get(line.pk, ZERO) < line.done_quantity:
            raise ValidationError(
                f"Picking line {line.pk} must be packed before Validate when package policy is require_packed."
            )


def _assert_warehouses_not_frozen(warehouse_ids):
    frozen = list(
        InventoryStockFreeze.objects.filter(warehouse_id__in=sorted(set(warehouse_ids)))
        .select_related("stock_count", "warehouse")
        .order_by("warehouse_id")[:1]
    )
    if frozen:
        lock = frozen[0]
        raise ValidationError(
            f"Warehouse {lock.warehouse} is locked by Stock Count {lock.stock_count}."
        )


def _require_bounded_moves(stock_moves):
    move_ids = sorted({move.pk for move in stock_moves if move.pk})
    if len(move_ids) > MAX_STOCK_MOVE_SYNC_BATCH:
        raise ValidationError(
            f"Inventory balance synchronization supports at most "
            f"{MAX_STOCK_MOVE_SYNC_BATCH} stock moves per transaction."
        )
    if not move_ids and stock_moves:
        raise ValidationError("Every stock move must be saved before balance synchronization.")
    return move_ids


def ensure_default_internal_locations(warehouse_ids):
    """Return one deterministic internal location per warehouse using fixed queries."""
    warehouse_ids = sorted({int(value) for value in warehouse_ids if value})
    if not warehouse_ids:
        return {}
    warehouses = Warehouse.objects.filter(pk__in=warehouse_ids).select_related(
        "company", "branch"
    ).in_bulk()
    if set(warehouses) != set(warehouse_ids):
        raise ValidationError("Every stock move warehouse must still exist.")

    roots = {
        row.warehouse_id: row
        for row in InventoryLocation.objects.filter(
            warehouse_id__in=warehouse_ids,
            parent__isnull=True,
            name=DEFAULT_LOCATION_ROOT,
        )
    }
    missing_roots = []
    for warehouse_id in warehouse_ids:
        if warehouse_id in roots:
            continue
        warehouse = warehouses[warehouse_id]
        missing_roots.append(
            InventoryLocation(
                company_id=warehouse.company_id,
                branch_id=warehouse.branch_id,
                warehouse_id=warehouse_id,
                name=DEFAULT_LOCATION_ROOT,
                complete_name=DEFAULT_LOCATION_ROOT,
                ancestor_ids=[],
                usage=InventoryLocation.Usage.VIEW,
                sequence=0,
            )
        )
    if missing_roots:
        InventoryLocation.objects.bulk_create(
            missing_roots,
            ignore_conflicts=True,
            batch_size=500,
        )
        roots = {
            row.warehouse_id: row
            for row in InventoryLocation.objects.filter(
                warehouse_id__in=warehouse_ids,
                parent__isnull=True,
                name=DEFAULT_LOCATION_ROOT,
            )
        }

    root_ids = [row.pk for row in roots.values()]
    internal_by_warehouse = {
        row.warehouse_id: row
        for row in InventoryLocation.objects.filter(
            warehouse_id__in=warehouse_ids,
            parent_id__in=root_ids,
            name=DEFAULT_LOCATION_NAME,
        )
    }
    missing_internal = []
    for warehouse_id in warehouse_ids:
        if warehouse_id in internal_by_warehouse:
            continue
        warehouse = warehouses[warehouse_id]
        root = roots[warehouse_id]
        missing_internal.append(
            InventoryLocation(
                company_id=warehouse.company_id,
                branch_id=warehouse.branch_id,
                warehouse_id=warehouse_id,
                parent_id=root.pk,
                name=DEFAULT_LOCATION_NAME,
                complete_name=f"{root.complete_name} / {DEFAULT_LOCATION_NAME}",
                ancestor_ids=[root.pk],
                usage=InventoryLocation.Usage.INTERNAL,
                sequence=10,
            )
        )
    if missing_internal:
        InventoryLocation.objects.bulk_create(
            missing_internal,
            ignore_conflicts=True,
            batch_size=500,
        )
        internal_by_warehouse = {
            row.warehouse_id: row
            for row in InventoryLocation.objects.filter(
                warehouse_id__in=warehouse_ids,
                parent_id__in=root_ids,
                name=DEFAULT_LOCATION_NAME,
            )
        }
    if set(internal_by_warehouse) != set(warehouse_ids):
        raise ValidationError("A default internal location could not be resolved for every warehouse.")
    return internal_by_warehouse


def resolve_inventory_putaway_location(product_id, warehouse_id, fallback_location):
    """Resolve the highest-priority active put-away rule in one bounded query."""
    rules = list(
        InventoryPutawayRule.objects.filter(
            company_id=fallback_location.company_id,
            warehouse_id=warehouse_id,
            active=True,
        )
        .filter(Q(product_id=product_id) | Q(product__isnull=True))
        .select_related("destination_location")
        .order_by("priority", "-product_id", "pk")[:2]
    )
    return rules[0].destination_location if rules else fallback_location


@transaction.atomic
def materialize_inventory_valuation(company_id, *, warehouse_ids=None, as_of=None):
    """Materialize company-owned on-hand value by warehouse and product."""
    valuation_date = as_of or timezone.localdate()
    query = InventoryStockBalance.objects.filter(
        company_id=company_id,
        ownership_type=InventoryStockBalance.OwnershipType.COMPANY,
        owner_vendor__isnull=True,
    )
    if warehouse_ids:
        query = query.filter(warehouse_id__in=sorted(set(warehouse_ids)))
    cost_expr = Case(
        When(unit_cost__gt=ZERO, then=F("unit_cost")),
        default=F("product__purchase_price"),
        output_field=DecimalField(max_digits=18, decimal_places=6),
    )
    value_expr = ExpressionWrapper(
        F("qty_on_hand") * cost_expr,
        output_field=DecimalField(max_digits=30, decimal_places=6),
    )
    rows = list(
        query.order_by()
        .values("warehouse_id", "product_id")
        .annotate(
            quantity=Sum("qty_on_hand"),
            total_value=Sum(value_expr),
        )[: MAX_VALUATION_ROWS + 1]
    )
    if len(rows) > MAX_VALUATION_ROWS:
        raise ValidationError(f"Inventory valuation exceeds the limit of {MAX_VALUATION_ROWS} rows.")
    layer_query = InventoryCostLayer.objects.filter(
        company_id=company_id,
        status=InventoryCostLayer.Status.ACTIVE,
        remaining_quantity__gt=ZERO,
    )
    if warehouse_ids:
        layer_query = layer_query.filter(warehouse_id__in=sorted(set(warehouse_ids)))
    layer_value_expr = ExpressionWrapper(
        F("remaining_quantity") * F("unit_cost"),
        output_field=DecimalField(max_digits=30, decimal_places=6),
    )
    layer_rows = list(
        layer_query.order_by()
        .values("warehouse_id", "product_id")
        .annotate(
            quantity=Sum("remaining_quantity"),
            total_value=Sum(layer_value_expr),
        )[: MAX_VALUATION_ROWS + 1]
    )
    if len(layer_rows) > MAX_VALUATION_ROWS:
        raise ValidationError(f"Inventory valuation exceeds the limit of {MAX_VALUATION_ROWS} rows.")
    # Prefer the remaining receipt-layer value whenever a layer exists. The
    # balance cost remains the compatibility fallback for legacy positions that
    # have not yet been replayed into InventoryCostLayer.
    combined_rows = {
        (row["warehouse_id"], row["product_id"]): row for row in rows
    }
    for layer_row in layer_rows:
        combined_rows[(layer_row["warehouse_id"], layer_row["product_id"])] = layer_row
    rows = list(combined_rows.values())
    rows.sort(key=lambda row: (row["warehouse_id"], row["product_id"]))
    if len(rows) > MAX_VALUATION_ROWS:
        raise ValidationError(f"Inventory valuation exceeds the limit of {MAX_VALUATION_ROWS} rows.")
    existing = {
        (row.warehouse_id, row.product_id): row
        for row in InventoryValuationSnapshot.objects.select_for_update(of=("self",)).filter(
            company_id=company_id,
            valuation_date=valuation_date,
            warehouse_id__in=sorted({row["warehouse_id"] for row in rows}) or [-1],
        )
    }
    new_rows = []
    changed_rows = []
    for row in rows:
        quantity = row["quantity"] or ZERO
        total_value = row["total_value"] or ZERO
        unit_cost = (total_value / quantity) if quantity else ZERO
        snapshot = existing.get((row["warehouse_id"], row["product_id"]))
        if snapshot is None:
            new_rows.append(
                InventoryValuationSnapshot(
                    company_id=company_id,
                    warehouse_id=row["warehouse_id"],
                    product_id=row["product_id"],
                    valuation_date=valuation_date,
                    quantity=quantity,
                    unit_cost=unit_cost,
                    total_value=total_value,
                )
            )
        else:
            snapshot.quantity = quantity
            snapshot.unit_cost = unit_cost
            snapshot.total_value = total_value
            snapshot.updated_at = timezone.now()
            changed_rows.append(snapshot)
    if new_rows:
        InventoryValuationSnapshot.objects.bulk_create(new_rows, batch_size=500)
    if changed_rows:
        InventoryValuationSnapshot.objects.bulk_update(
            changed_rows,
            ["quantity", "unit_cost", "total_value", "updated_at"],
            batch_size=500,
        )
    return len(rows)


def inventory_valuation_report(company_id, *, warehouse_ids=None, as_of=None):
    """Refresh and return a bounded, read-only valuation report."""
    valuation_date = as_of or timezone.localdate()
    materialize_inventory_valuation(
        company_id,
        warehouse_ids=warehouse_ids,
        as_of=valuation_date,
    )
    query = (
        InventoryValuationSnapshot.objects.filter(
            company_id=company_id,
            valuation_date=valuation_date,
        )
        .select_related("company", "warehouse", "product")
        .order_by("warehouse__code", "product__sku", "pk")
    )
    if warehouse_ids:
        query = query.filter(warehouse_id__in=sorted(set(warehouse_ids)))
    rows = list(query[: MAX_VALUATION_ROWS + 1])
    if len(rows) > MAX_VALUATION_ROWS:
        raise ValidationError(
            f"Inventory valuation report exceeds the limit of {MAX_VALUATION_ROWS} rows."
        )
    return rows


@transaction.atomic
def ensure_inventory_cost_layers(stock_moves, *, unit_cost_overrides=None):
    """Materialize one FIFO/AVCO source layer for bounded inbound moves."""
    moves = [move for move in stock_moves if move.direction == StockMove.Direction.IN]
    if len(moves) > MAX_COST_LAYER_BATCH:
        raise ValidationError(
            f"Cost-layer materialization supports at most {MAX_COST_LAYER_BATCH} inbound moves."
        )
    move_ids = sorted({move.pk for move in moves if move.pk})
    if not move_ids:
        return 0
    existing = set(
        InventoryCostLayer.objects.filter(stock_move_id__in=move_ids).values_list(
            "stock_move_id", flat=True
        )
    )
    product_ids = sorted({move.product_id for move in moves})
    products = Product.objects.filter(pk__in=product_ids).only("pk", "purchase_price")
    purchase_prices = {product.pk: Decimal(str(product.purchase_price or ZERO)) for product in products}
    unit_cost_overrides = {
        int(move_id): Decimal(str(unit_cost))
        for move_id, unit_cost in (unit_cost_overrides or {}).items()
        if unit_cost is not None
    }
    layers = []
    for move in moves:
        if move.pk in existing:
            continue
        unit_cost = unit_cost_overrides.get(
            move.pk,
            purchase_prices.get(move.product_id, ZERO),
        )
        layers.append(
            InventoryCostLayer(
                company_id=move.company_id,
                warehouse_id=move.warehouse_id,
                product_id=move.product_id,
                stock_move_id=move.pk,
                layer_date=move.movement_date,
                source_type="stock_move",
                reference=move.reference or f"MOVE-{move.pk}",
                quantity=move.quantity,
                remaining_quantity=move.quantity,
                unit_cost=unit_cost,
                total_cost=move.quantity * unit_cost,
            )
        )
    if layers:
        InventoryCostLayer.objects.bulk_create(layers, batch_size=500, ignore_conflicts=True)
    return len(layers)


@transaction.atomic
def post_inventory_landed_cost(landed_cost, actor):
    """Post landed cost to receipt layers, balances, and Finance integration."""
    if actor is None:
        raise ValidationError("A user is required to post landed cost.")
    locked = (
        InventoryLandedCost.objects.select_for_update(of=("self",))
        .select_related("warehouse")
        .get(pk=getattr(landed_cost, "pk", landed_cost))
    )
    if locked.status != InventoryLandedCost.Status.DRAFT:
        raise ValidationError("Only Draft landed costs can be posted.")
    if locked.approval_status != InventoryLandedCost.ApprovalStatus.APPROVED:
        raise ValidationError("Landed cost must be approved before posting.")
    lines = list(locked.lines.order_by("sequence", "pk")[: MAX_INVENTORY_TRANSFER_LINES + 1])
    allocations = list(
        locked.allocations.select_for_update(of=("self",))
        .select_related("stock_move", "cost_layer")
        .order_by("pk")[: MAX_INVENTORY_TRANSFER_LINES + 1]
    )
    if len(lines) > MAX_INVENTORY_TRANSFER_LINES or len(allocations) > MAX_INVENTORY_TRANSFER_LINES:
        raise ValidationError("Landed cost supports at most 250 lines and allocations.")
    line_total = sum((line.amount for line in lines), ZERO)
    total = locked.total_amount or line_total
    if total <= ZERO:
        raise ValidationError("Landed cost must have a positive total amount.")
    if line_total and line_total != total:
        raise ValidationError("Landed cost total must equal the sum of its cost lines.")
    if not allocations:
        raise ValidationError("Select at least one inbound Stock Move allocation.")
    moves = [allocation.stock_move for allocation in allocations]
    if any(
        move.company_id != locked.company_id
        or move.warehouse_id != locked.warehouse_id
        or move.direction != StockMove.Direction.IN
        for move in moves
    ):
        raise ValidationError("Every landed-cost allocation must be an inbound move in the selected warehouse.")
    ensure_inventory_cost_layers(moves)
    layers = {
        layer.stock_move_id: layer
        for layer in InventoryCostLayer.objects.select_for_update(of=("self",))
        .filter(stock_move_id__in=[move.pk for move in moves])
        .order_by("stock_move_id")
    }
    if len(layers) != len({move.pk for move in moves}):
        raise ValidationError("One or more landed-cost receipt layers are missing.")
    weights = []
    for allocation in allocations:
        layer = layers[allocation.stock_move_id]
        weights.append(
            allocation.quantity
            if locked.allocation_method == InventoryLandedCost.AllocationMethod.QUANTITY
            else layer.total_cost
            if locked.allocation_method == InventoryLandedCost.AllocationMethod.VALUE
            else Decimal("1")
        )
    weight_total = sum(weights, ZERO)
    if weight_total <= ZERO:
        raise ValidationError("Landed cost allocation weights must be positive.")
    allocated_total = ZERO
    now = timezone.now()
    for index, allocation in enumerate(allocations):
        amount = allocation.allocated_amount or (total * weights[index] / weight_total)
        if index == len(allocations) - 1:
            amount = total - allocated_total
        if amount < ZERO:
            raise ValidationError("Landed cost allocation cannot be negative.")
        allocation.allocated_amount = amount
        allocation.cost_layer = layers[allocation.stock_move_id]
        allocated_total += amount
        layer = layers[allocation.stock_move_id]
        layer.adjusted_amount += amount
        layer.total_cost += amount
        layer.unit_cost = layer.total_cost / layer.quantity
        layer.updated_at = now
    if allocated_total != total:
        raise ValidationError("Landed cost allocation total does not reconcile to the document total.")
    InventoryLandedCostAllocation.objects.bulk_update(
        allocations, ["allocated_amount", "cost_layer", "updated_at"], batch_size=250
    )
    InventoryCostLayer.objects.bulk_update(
        list(layers.values()), ["adjusted_amount", "total_cost", "unit_cost", "updated_at"], batch_size=250
    )
    detail_rows = {
        row.stock_move_id: row
        for row in InventoryMovementDetail.objects.filter(stock_move_id__in=[move.pk for move in moves])
    }
    balance_key_filter = Q(pk__in=[])
    for allocation in allocations:
        detail = detail_rows.get(allocation.stock_move_id)
        if detail:
            balance_key_filter |= Q(
                company_id=allocation.stock_move.company_id,
                warehouse_id=allocation.stock_move.warehouse_id,
                product_id=allocation.stock_move.product_id,
                location_id=detail.location_id,
                lot_id=detail.lot_id,
                ownership_type=detail.ownership_type,
                owner_vendor_id=detail.owner_vendor_id,
            )
    balance_rows = list(
        InventoryStockBalance.objects.select_for_update(of=("self",))
        .filter(balance_key_filter)
        .order_by("pk")[: MAX_INVENTORY_TRANSFER_LINES + 1]
    )
    if len(balance_rows) > MAX_INVENTORY_TRANSFER_LINES:
        raise ValidationError("Landed cost balance scope exceeds 250 positions.")
    balances_by_key = {
        (
            balance.company_id,
            balance.warehouse_id,
            balance.product_id,
            balance.location_id,
            balance.lot_id,
            balance.ownership_type,
            balance.owner_vendor_id,
        ): balance
        for balance in balance_rows
    }
    balances = []
    for allocation in allocations:
        detail = detail_rows.get(allocation.stock_move_id)
        if detail is None:
            continue
        balance = balances_by_key.get(
            (
                allocation.stock_move.company_id,
                allocation.stock_move.warehouse_id,
                allocation.stock_move.product_id,
                detail.location_id,
                detail.lot_id,
                detail.ownership_type,
                detail.owner_vendor_id,
            )
        )
        if balance and balance.qty_on_hand > ZERO:
            base_value = balance.qty_on_hand * balance.unit_cost
            balance.unit_cost = (base_value + allocation.allocated_amount) / balance.qty_on_hand
            balance.updated_at = now
            balances.append(balance)
    if balances:
        InventoryStockBalance.objects.bulk_update(balances, ["unit_cost", "updated_at"], batch_size=250)
    accounting_event = None
    try:
        from modules.finance.models import (
            AccountingIntegrationEvent,
            InventoryAccountingSettings,
            InventoryWarehouseAccountingRule,
        )
        from modules.finance.services import post_integration_event
        from .models import InventoryStockFinanceLedger

        settings_row = InventoryAccountingSettings.objects.filter(company_id=locked.company_id).first()
        if settings_row:
            warehouse_rule = InventoryWarehouseAccountingRule.objects.filter(
                company_id=locked.company_id,
                warehouse_id=locked.warehouse_id,
                active=True,
            ).first()
            inventory_account_id = (
                warehouse_rule.inventory_account_id
                if warehouse_rule
                else settings_row.inventory_account_id
            )
            clearing = settings_row.landed_cost_clearing_account_id or settings_row.variance_account_id
            accounting_event, _created = AccountingIntegrationEvent.objects.get_or_create(
                company_id=locked.company_id,
                source_model=locked._meta.label_lower,
                source_id=locked.pk,
                event_type="inventory_landed_cost",
                defaults={
                    "source_module": "inventory",
                    "reference": locked.reference,
                    "event_date": locked.cost_date,
                    "amount": total,
                    "payload": {
                        "journal_id": settings_row.journal_id,
                        "lines": [
                            {"account_id": inventory_account_id, "debit": str(total), "credit": "0", "description": locked.reference},
                            {"account_id": clearing, "debit": "0", "credit": str(total), "description": locked.reference},
                        ],
                    },
                },
            )
            if settings_row.auto_post and accounting_event.status != AccountingIntegrationEvent.Status.POSTED:
                accounting_event = post_integration_event(accounting_event, actor)
            ledger_keys = {
                f"landed_cost:{locked.pk}:allocation:{allocation.pk}"
                for allocation in allocations
            }
            existing_ledger_keys = set(
                InventoryStockFinanceLedger.objects.filter(
                    source_key__in=ledger_keys
                ).values_list("source_key", flat=True)
            )
            ledger_rows = []
            for allocation in allocations:
                source_key = f"landed_cost:{locked.pk}:allocation:{allocation.pk}"
                if source_key in existing_ledger_keys:
                    continue
                quantity = allocation.quantity
                value = allocation.allocated_amount
                ledger_rows.append(
                    InventoryStockFinanceLedger(
                        company_id=locked.company_id,
                        warehouse_id=locked.warehouse_id,
                        product_id=allocation.stock_move.product_id,
                        stock_move=allocation.stock_move,
                        accounting_event=accounting_event,
                        account_id=inventory_account_id,
                        source_key=source_key,
                        kind=InventoryStockFinanceLedger.Kind.LANDED_COST,
                        reference=locked.reference,
                        entry_date=locked.cost_date,
                        quantity=quantity,
                        unit_cost=(value / quantity if quantity else ZERO),
                        value=value,
                        payload={
                            "landed_cost_id": locked.pk,
                            "allocation_id": allocation.pk,
                        },
                    )
                )
            if ledger_rows:
                InventoryStockFinanceLedger.objects.bulk_create(
                    ledger_rows,
                    batch_size=250,
                    ignore_conflicts=True,
                )
    except ImportError:
        accounting_event = None
    locked.status = InventoryLandedCost.Status.POSTED
    locked.posted_by = actor
    locked.posted_at = now
    locked.accounting_event = accounting_event
    locked.save(update_fields=["status", "posted_by", "posted_at", "accounting_event", "updated_at"])
    return locked


@transaction.atomic
def reverse_inventory_landed_cost(landed_cost, actor):
    """Reverse cost-layer and accounting effects without deleting history."""
    locked = InventoryLandedCost.objects.select_for_update(of=("self",)).select_related("accounting_event").get(
        pk=getattr(landed_cost, "pk", landed_cost)
    )
    if locked.status != InventoryLandedCost.Status.POSTED:
        raise ValidationError("Only posted landed costs can be reversed.")
    allocations = list(locked.allocations.select_for_update(of=("self",)).select_related("cost_layer").order_by("pk")[: MAX_INVENTORY_TRANSFER_LINES + 1])
    now = timezone.now()
    detail_by_move = {
        row.stock_move_id: row
        for row in InventoryMovementDetail.objects.filter(
            stock_move_id__in=[allocation.stock_move_id for allocation in allocations]
        )
    }
    layers = []
    affected_positions = set()
    for allocation in allocations:
        layer = allocation.cost_layer
        if layer is None:
            continue
        layer.adjusted_amount -= allocation.allocated_amount
        layer.total_cost -= allocation.allocated_amount
        layer.unit_cost = layer.total_cost / layer.quantity if layer.quantity else ZERO
        layer.updated_at = now
        layers.append(layer)
        detail = detail_by_move.get(allocation.stock_move_id)
        if detail:
            affected_positions.add((
                allocation.stock_move.company_id,
                allocation.stock_move.warehouse_id,
                allocation.stock_move.product_id,
                detail.location_id,
                detail.lot_id,
                detail.ownership_type,
                detail.owner_vendor_id,
            ))
    if layers:
        InventoryCostLayer.objects.bulk_update(layers, ["adjusted_amount", "total_cost", "unit_cost", "updated_at"], batch_size=250)
    if affected_positions:
        balances = list(
            InventoryStockBalance.objects.select_for_update(of=("self",)).filter(
                company_id__in=sorted({position[0] for position in affected_positions}),
                warehouse_id__in=sorted({position[1] for position in affected_positions}),
                product_id__in=sorted({position[2] for position in affected_positions}),
                location_id__in=sorted({position[3] for position in affected_positions}),
            )
        )
        layer_rows = list(InventoryCostLayer.objects.filter(
            stock_move__company_id=locked.company_id,
            stock_move__warehouse_id__in=sorted({position[1] for position in affected_positions}),
            stock_move__product_id__in=sorted({position[2] for position in affected_positions}),
            status=InventoryCostLayer.Status.ACTIVE,
            remaining_quantity__gt=ZERO,
        ).values("stock_move_id", "total_cost", "remaining_quantity")[: MAX_COST_LAYER_BATCH + 1])
        if len(layer_rows) > MAX_COST_LAYER_BATCH:
            raise ValidationError(
                f"Cost-layer rollback supports at most {MAX_COST_LAYER_BATCH} layers."
            )
        layer_totals = {}
        for layer in layer_rows:
            layer_totals[layer["stock_move_id"]] = (
                layer["total_cost"], layer["remaining_quantity"]
            )
        move_details = {
            row.stock_move_id: row
            for row in InventoryMovementDetail.objects.filter(
                stock_move_id__in=sorted(layer_totals)
            )
        }
        changed_balances = []
        for balance in balances:
            total_value = ZERO
            total_qty = ZERO
            for move_id, (total_cost, remaining_qty) in layer_totals.items():
                detail = move_details.get(move_id)
                if detail and (
                    detail.location_id == balance.location_id
                    and detail.lot_id == balance.lot_id
                    and detail.ownership_type == balance.ownership_type
                    and detail.owner_vendor_id == balance.owner_vendor_id
                ):
                    total_value += total_cost
                    total_qty += remaining_qty
            if total_qty > ZERO and balance.qty_on_hand > ZERO:
                balance.unit_cost = total_value / total_qty
                balance.updated_at = now
                changed_balances.append(balance)
        if changed_balances:
            InventoryStockBalance.objects.bulk_update(
                changed_balances, ["unit_cost", "updated_at"], batch_size=250
            )
    if locked.accounting_event_id:
        from modules.finance.services import reverse_integration_event
        reverse_integration_event(locked.accounting_event, actor)
    locked.status = InventoryLandedCost.Status.REVERSED
    locked.reversed_by = actor
    locked.reversed_at = now
    locked.save(update_fields=["status", "reversed_by", "reversed_at", "updated_at"])
    return locked


@transaction.atomic
def reconcile_inventory_valuation(company_id, *, as_of=None, warehouse_ids=None):
    """Compare warehouse valuation with posted, warehouse-dimensioned accounting."""
    reconciliation_date = as_of or timezone.localdate()
    materialize_inventory_valuation(company_id, warehouse_ids=warehouse_ids, as_of=reconciliation_date)
    snapshots = list(
        InventoryValuationSnapshot.objects.filter(company_id=company_id, valuation_date=reconciliation_date)
        .values("warehouse_id")
        .annotate(inventory_value=Sum("total_value"))
        [: MAX_RECONCILIATION_ROWS + 1]
    )
    if len(snapshots) > MAX_RECONCILIATION_ROWS:
        raise ValidationError(
            f"Inventory reconciliation exceeds the limit of {MAX_RECONCILIATION_ROWS} warehouses."
        )
    warehouse_scope = sorted({row["warehouse_id"] for row in snapshots})
    max_ledger_groups = MAX_RECONCILIATION_ROWS * 8
    try:
        from modules.finance.models import AccountingIntegrationEvent
        from .models import InventoryStockFinanceLedger

        ledger_totals = list(
            InventoryStockFinanceLedger.objects.filter(
                company_id=company_id,
                warehouse_id__in=warehouse_scope or [-1],
                entry_date__lte=reconciliation_date,
                accounting_event__status=AccountingIntegrationEvent.Status.POSTED,
            )
            .values("warehouse_id", "kind")
            .annotate(total=Sum("value"))
            [: max_ledger_groups + 1]
        )
        if len(ledger_totals) > max_ledger_groups:
            raise ValidationError("Inventory ledger reconciliation exceeds the supported grouped-row limit.")
        accounting_by_warehouse = defaultdict(Decimal)
        for row in ledger_totals:
            total = row["total"] or ZERO
            if row["kind"] in {
                InventoryStockFinanceLedger.Kind.IN,
                InventoryStockFinanceLedger.Kind.COUNT_REVAL,
            }:
                accounting_by_warehouse[row["warehouse_id"]] += total
            elif row["kind"] in {
                InventoryStockFinanceLedger.Kind.OUT,
                InventoryStockFinanceLedger.Kind.COGS_REVAL,
            }:
                accounting_by_warehouse[row["warehouse_id"]] -= total
            elif row["kind"] == InventoryStockFinanceLedger.Kind.LANDED_COST:
                accounting_by_warehouse[row["warehouse_id"]] += total

        landed_cost_ids_with_ledger_rows = list(
            InventoryStockFinanceLedger.objects.filter(
                company_id=company_id,
                warehouse_id__in=warehouse_scope or [-1],
                kind=InventoryStockFinanceLedger.Kind.LANDED_COST,
            ).values_list("payload__landed_cost_id", flat=True)[: MAX_RECONCILIATION_ROWS + 1]
        )
        if len(landed_cost_ids_with_ledger_rows) > MAX_RECONCILIATION_ROWS:
            raise ValidationError("Inventory landed-cost ledger reconciliation exceeds the supported row limit.")
        landed_cost_ids_with_ledger = set(landed_cost_ids_with_ledger_rows)
        landed_costs = list(InventoryLandedCost.objects.filter(
            company_id=company_id,
            warehouse_id__in=warehouse_scope or [-1],
            status=InventoryLandedCost.Status.POSTED,
            cost_date__lte=reconciliation_date,
            accounting_event__status=AccountingIntegrationEvent.Status.POSTED,
        ).exclude(pk__in=landed_cost_ids_with_ledger or [-1]).values("warehouse_id").annotate(total=Sum("total_amount"))[
            : MAX_RECONCILIATION_ROWS + 1
        ])
        if len(landed_costs) > MAX_RECONCILIATION_ROWS:
            raise ValidationError("Inventory landed-cost reconciliation exceeds the supported row limit.")
        for row in landed_costs:
            accounting_by_warehouse[row["warehouse_id"]] += row["total"] or ZERO
    except ImportError:
        accounting_by_warehouse = defaultdict(Decimal)
    rows = []
    for row in snapshots:
        inventory_value = row["inventory_value"] or ZERO
        accounting_value = accounting_by_warehouse.get(row["warehouse_id"], ZERO)
        variance = inventory_value - accounting_value
        rows.append(
            InventoryValuationReconciliation(
                company_id=company_id,
                warehouse_id=row["warehouse_id"],
                reconciliation_date=reconciliation_date,
                inventory_value=inventory_value,
                accounting_value=accounting_value,
                variance=variance,
                status=(InventoryValuationReconciliation.Status.MATCHED if variance == ZERO else InventoryValuationReconciliation.Status.VARIANCE),
                notes="Warehouse accounting is derived from the immutable stock-finance ledger and posted landed-cost events.",
            )
        )
    if rows:
        InventoryValuationReconciliation.objects.bulk_create(
            rows,
            update_conflicts=True,
            update_fields=["inventory_value", "accounting_value", "variance", "status", "notes", "updated_at"],
            unique_fields=["company", "warehouse", "reconciliation_date"],
            batch_size=MAX_RECONCILIATION_ROWS,
        )
    return rows


def refresh_inventory_location_capacity(location_ids):
    """Refresh bounded occupied/available volume snapshots after stock writes.

    Lot dimensions are optional, so only balances attached to a dimensional lot
    contribute occupied volume. Locations without configured dimensions remain
    Not Configured/Incomplete while still retaining the deterministic snapshot.
    """
    location_ids = sorted({int(value) for value in location_ids if value})
    if not location_ids:
        return 0
    locations = list(
        InventoryLocation.objects.filter(pk__in=location_ids).order_by("pk")
    )
    occupied_by_location = {
        row["location_id"]: row["occupied"] or ZERO
        for row in InventoryStockBalance.objects.filter(
            location_id__in=location_ids,
            lot__unit_volume__isnull=False,
        )
        .order_by()
        .values("location_id")
        .annotate(
            occupied=Sum(
                ExpressionWrapper(
                    F("qty_on_hand") * F("lot__unit_volume"),
                    output_field=DecimalField(max_digits=30, decimal_places=12),
                )
            )
        )
    }
    changed = []
    now = timezone.now()
    for location in locations:
        location.occupied_volume = occupied_by_location.get(location.pk, ZERO)
        location._refresh_capacity_fields()
        location.updated_at = now
        changed.append(location)
    if changed:
        InventoryLocation.objects.bulk_update(
            changed,
            [
                "occupied_volume",
                "available_volume",
                "fulfilment_percent",
                "capacity_status",
                "updated_at",
            ],
            batch_size=500,
        )
    return len(changed)


@transaction.atomic
def apply_stock_moves_to_balances(stock_moves, *, allow_negative=False):
    """Apply immutable core stock moves once to HMX-style warehouse balances."""
    supplied = list(stock_moves)
    move_ids = _require_bounded_moves(supplied)
    if not move_ids:
        return 0
    locked_moves = list(
        StockMove.objects.select_for_update(of=("self",))
        .filter(pk__in=move_ids)
        .select_related("product", "warehouse")
        .order_by("pk")
    )
    if len(locked_moves) != len(move_ids):
        raise ValidationError("One or more stock moves no longer exist.")
    processed_ids = set(
        InventoryBalanceEvent.objects.filter(stock_move_id__in=move_ids).values_list(
            "stock_move_id", flat=True
        )
    )
    pending = [move for move in locked_moves if move.pk not in processed_ids]
    if not pending:
        return 0

    frozen_warehouse_ids = {move.warehouse_id for move in pending}
    _assert_warehouses_not_frozen(frozen_warehouse_ids)
    locations = ensure_default_internal_locations(move.warehouse_id for move in pending)
    movement_details = {
        row.stock_move_id: row
        for row in InventoryMovementDetail.objects.filter(stock_move_id__in=[move.pk for move in pending])
        .select_related("location", "lot", "owner_vendor")
    }
    putaway_rules = list(
        InventoryPutawayRule.objects.filter(
            warehouse_id__in=sorted(frozen_warehouse_ids),
            active=True,
        )
        .filter(Q(product_id__in=sorted({move.product_id for move in pending})) | Q(product__isnull=True))
        .select_related("destination_location")
        .order_by("warehouse_id", "priority", "-product_id", "pk")[: MAX_PUTAWAY_RULES + 1]
    )
    if len(putaway_rules) > MAX_PUTAWAY_RULES:
        raise ValidationError(f"Put-away rules exceed the limit of {MAX_PUTAWAY_RULES}.")
    putaway_exact = {}
    putaway_default = {}
    for rule in putaway_rules:
        if rule.product_id:
            putaway_exact.setdefault((rule.warehouse_id, rule.product_id), rule.destination_location)
        else:
            putaway_default.setdefault(rule.warehouse_id, rule.destination_location)
    movement_locations = {}
    for move in pending:
        detail = movement_details.get(move.pk)
        if detail:
            movement_locations[move.pk] = detail.location
        elif move.direction == StockMove.Direction.IN:
            movement_locations[move.pk] = putaway_exact.get(
                (move.warehouse_id, move.product_id),
                putaway_default.get(move.warehouse_id, locations[move.warehouse_id]),
            )
        else:
            movement_locations[move.pk] = locations[move.warehouse_id]
    keys = set()
    for move in pending:
        detail = movement_details.get(move.pk)
        keys.add(
            (
                move.product_id,
                movement_locations[move.pk].pk,
                detail.lot_id if detail else None,
                detail.ownership_type if detail else InventoryStockBalance.OwnershipType.COMPANY,
                detail.owner_vendor_id if detail else None,
            )
        )
    product_ids = sorted({key[0] for key in keys})
    location_ids = sorted({key[1] for key in keys})
    lot_ids = sorted({key[2] for key in keys if key[2]})
    vendor_ids = sorted({key[4] for key in keys if key[4]})
    locations_by_id = {row.pk: row for row in locations.values()}
    locations_by_id.update(
        {
            row.pk: row
            for row in InventoryLocation.objects.filter(pk__in=location_ids).order_by("pk")
        }
    )
    lot_filter = Q(lot__isnull=True)
    if lot_ids:
        lot_filter |= Q(lot_id__in=lot_ids)

    ownership_filter = Q(
        ownership_type=InventoryStockBalance.OwnershipType.COMPANY,
        owner_vendor__isnull=True,
    )
    if vendor_ids:
        ownership_filter |= Q(
            ownership_type=InventoryStockBalance.OwnershipType.VENDOR,
            owner_vendor_id__in=vendor_ids,
        )
    balances = {
        (row.product_id, row.location_id, row.lot_id, row.ownership_type, row.owner_vendor_id): row
        for row in InventoryStockBalance.objects.select_for_update(of=("self",)).filter(
            product_id__in=product_ids,
            location_id__in=location_ids,
        ).filter(
            lot_filter,
            ownership_filter,
        )
    }
    missing_balances = []
    for product_id, location_id, lot_id, ownership_type, owner_vendor_id in sorted(keys):
        key = (product_id, location_id, lot_id, ownership_type, owner_vendor_id)
        if key in balances:
            continue
        location = locations_by_id[location_id]
        missing_balances.append(
            InventoryStockBalance(
                company_id=location.company_id,
                product_id=product_id,
                warehouse_id=location.warehouse_id,
                location_id=location_id,
                lot_id=lot_id,
                ownership_type=ownership_type,
                owner_vendor_id=owner_vendor_id,
                qty_on_hand=ZERO,
                qty_reserved=ZERO,
                qty_available=ZERO,
            )
        )
    if missing_balances:
        InventoryStockBalance.objects.bulk_create(
            missing_balances,
            ignore_conflicts=True,
            batch_size=500,
        )
        balances = {
            (row.product_id, row.location_id, row.lot_id, row.ownership_type, row.owner_vendor_id): row
            for row in InventoryStockBalance.objects.select_for_update(of=("self",)).filter(
                product_id__in=product_ids,
                location_id__in=location_ids,
            ).filter(
                lot_filter,
                ownership_filter,
            )
        }

    # Recheck after balance locks. A Stock Count can freeze the warehouse while
    # this transaction waits for a balance row held by another writer.
    _assert_warehouses_not_frozen(frozen_warehouse_ids)

    deltas = defaultdict(Decimal)
    latest_move = {}
    earliest_incoming = {}
    moves_by_key = {}
    for move in pending:
        detail = movement_details.get(move.pk)
        location = movement_locations[move.pk]
        lot_id = detail.lot_id if detail else None
        ownership_type = detail.ownership_type if detail else InventoryStockBalance.OwnershipType.COMPANY
        owner_vendor_id = detail.owner_vendor_id if detail else None
        key = (move.product_id, location.pk, lot_id, ownership_type, owner_vendor_id)
        if (
            move.company_id != location.company_id
            or move.product.company_id != location.company_id
            or location.warehouse_id != move.warehouse_id
        ):
            raise ValidationError("Stock move product, warehouse, and company must use one company scope.")
        if detail and detail.lot_id and detail.lot.product_id != move.product_id:
            raise ValidationError("Movement lot must belong to the Stock Move product.")
        if ownership_type == InventoryStockBalance.OwnershipType.VENDOR:
            if not owner_vendor_id or detail.owner_vendor.company_id != move.company_id:
                raise ValidationError("Vendor-owned movement requires a vendor in the Stock Move company.")
        elif owner_vendor_id:
            raise ValidationError("Company-owned movement cannot carry an owner vendor.")
        delta = move.quantity if move.direction == StockMove.Direction.IN else -move.quantity
        deltas[key] += delta
        latest_move[key] = move
        moves_by_key[move.pk] = key
        if move.direction == StockMove.Direction.IN:
            current = earliest_incoming.get(key)
            earliest_incoming[key] = min(current, move.movement_date) if current else move.movement_date

    now = timezone.now()
    changed = []
    for key, delta in deltas.items():
        balance = balances[key]
        resulting = balance.qty_on_hand + delta
        if not allow_negative and resulting < max(balance.qty_reserved, ZERO):
            raise ValidationError(
                f"Insufficient stock for {balance.product} in {balance.warehouse}. "
                f"Available: {balance.qty_available}."
            )
        balance.qty_on_hand = resulting
        balance.qty_available = resulting - balance.qty_reserved
        balance.last_move_id = latest_move[key].pk
        if not balance.incoming_date and key in earliest_incoming:
            balance.incoming_date = earliest_incoming[key]
        balance.updated_at = now
        changed.append(balance)
    InventoryStockBalance.objects.bulk_update(
        changed,
        ["qty_on_hand", "qty_available", "last_move", "incoming_date", "updated_at"],
        batch_size=500,
    )
    refresh_inventory_location_capacity(location_ids)
    InventoryBalanceEvent.objects.bulk_create(
        [
            InventoryBalanceEvent(
                stock_move_id=move.pk,
                balance=balances[moves_by_key[move.pk]],
                direction=move.direction,
                quantity=move.quantity,
            )
            for move in pending
        ],
        batch_size=500,
    )
    ensure_inventory_cost_layers(pending)
    _emit_inventory_accounting_events(pending)
    return len(pending)


def _bounded_stock_count_locations(stock_count):
    locations = list(
        stock_count.locations.select_related("warehouse")
        .order_by("pk")[: MAX_STOCK_COUNT_LOCATIONS + 1]
    )
    if len(locations) > MAX_STOCK_COUNT_LOCATIONS:
        raise ValidationError(
            f"A Stock Count supports at most {MAX_STOCK_COUNT_LOCATIONS} selected locations."
        )
    invalid = [
        location
        for location in locations
        if location.warehouse_id != stock_count.warehouse_id
        or location.company_id != stock_count.company_id
    ]
    if invalid:
        raise ValidationError("Every selected location must belong to the Stock Count warehouse.")
    return locations


def _bounded_stock_count_products(stock_count):
    product_ids = list(
        stock_count.products.order_by("pk").values_list("pk", flat=True)[
            : MAX_STOCK_COUNT_PRODUCTS + 1
        ]
    )
    if len(product_ids) > MAX_STOCK_COUNT_PRODUCTS:
        raise ValidationError(
            f"A Stock Count supports at most {MAX_STOCK_COUNT_PRODUCTS} selected products."
        )
    if stock_count.inventoried_product == InventoryStockCount.ProductScope.SELECTED:
        if not product_ids:
            raise ValidationError("Select at least one product for a Specific Products Stock Count.")
        company_product_count = Product.objects.filter(
            pk__in=product_ids,
            company_id=stock_count.company_id,
            product_type=Product.ProductType.STOCKABLE,
        ).count()
        if company_product_count != len(product_ids):
            raise ValidationError(
                "Every selected product must be a stockable product in the Stock Count company."
            )
    return product_ids


def _location_scope_filter(locations):
    if not locations:
        return Q()
    scope = Q(pk__in=[])
    for location in locations:
        scope |= Q(location_id=location.pk) | Q(
            location__ancestor_ids__contains=[location.pk]
        )
    return scope


def _zero_stock_anchor(stock_count, locations):
    if len(locations) == 1 and locations[0].usage == InventoryLocation.Usage.INTERNAL:
        return locations[0]
    if locations:
        scope = Q(pk__in=[])
        for location in locations:
            scope |= Q(pk=location.pk) | Q(ancestor_ids__contains=[location.pk])
        anchor = (
            InventoryLocation.objects.filter(
                scope,
                warehouse_id=stock_count.warehouse_id,
                usage=InventoryLocation.Usage.INTERNAL,
                active=True,
            )
            .order_by("sequence", "pk")
            .first()
        )
        if anchor:
            return anchor
    return ensure_default_internal_locations([stock_count.warehouse_id])[
        stock_count.warehouse_id
    ]


def _can_approve_inventory_valuation(actor):
    if actor is None:
        return False
    if actor.is_superuser:
        return True
    allowed_groups = {
        "Inventory Administrator",
        "Inventory Manager",
        "Accounting Super User",
        "Accounting Manager",
    }
    return actor.groups.filter(name__in=allowed_groups).exists()


@transaction.atomic
def confirm_stock_count(stock_count, actor):
    """Freeze one warehouse and create a bounded physical-count snapshot."""
    if actor is None:
        raise ValidationError("A user is required to confirm a Stock Count.")
    stock_count_id = getattr(stock_count, "pk", stock_count)
    locked = (
        InventoryStockCount.objects.select_for_update(of=("self",))
        .select_related("company", "branch", "warehouse")
        .get(pk=stock_count_id)
    )
    if locked.status != InventoryStockCount.Status.DRAFT:
        raise ValidationError("Only Draft Stock Counts can be confirmed.")
    Warehouse.objects.select_for_update(of=("self",)).get(pk=locked.warehouse_id)
    if InventoryStockFreeze.objects.filter(warehouse_id=locked.warehouse_id).exists():
        raise ValidationError("This warehouse is already locked by another Stock Count.")

    locations = _bounded_stock_count_locations(locked)
    product_ids = _bounded_stock_count_products(locked)
    InventoryStockFreeze.objects.create(
        company_id=locked.company_id,
        warehouse_id=locked.warehouse_id,
        stock_count=locked,
        location_ids=[location.pk for location in locations],
        product_ids=(
            product_ids
            if locked.inventoried_product == InventoryStockCount.ProductScope.SELECTED
            else []
        ),
    )

    balances = InventoryStockBalance.objects.select_for_update(of=("self",)).filter(
        company_id=locked.company_id,
        warehouse_id=locked.warehouse_id,
        location__usage=InventoryLocation.Usage.INTERNAL,
        ownership_type=InventoryStockBalance.OwnershipType.COMPANY,
        owner_vendor__isnull=True,
    ).exclude(qty_on_hand=ZERO)
    if locations:
        balances = balances.filter(_location_scope_filter(locations))
    if locked.inventoried_product == InventoryStockCount.ProductScope.SELECTED:
        balances = balances.filter(product_id__in=product_ids)
    snapshot_balances = list(
        balances.select_related("product", "location", "lot")
        .order_by("product_id", "location_id", "lot_id", "pk")[: MAX_STOCK_COUNT_LINES + 1]
    )
    if len(snapshot_balances) > MAX_STOCK_COUNT_LINES:
        raise ValidationError(
            f"This Stock Count would create more than {MAX_STOCK_COUNT_LINES} lines. "
            "Narrow the location or product scope."
        )

    lines = []
    for balance in snapshot_balances:
        counted = (
            ZERO
            if locked.counted_qty_default == InventoryStockCount.CountedDefault.ZERO
            else balance.qty_on_hand
        )
        lines.append(
            InventoryStockCountLine(
                stock_count=locked,
                product_id=balance.product_id,
                location_id=balance.location_id,
                lot_id=balance.lot_id,
                system_qty=balance.qty_on_hand,
                counted_qty=counted,
                unit_cost=(
                    balance.unit_cost
                    if balance.unit_cost > ZERO
                    else (balance.product.purchase_price or ZERO)
                ),
                final_unit_cost=(
                    balance.unit_cost
                    if balance.unit_cost > ZERO
                    else (balance.product.purchase_price or ZERO)
                ),
                difference_qty=counted - balance.qty_on_hand,
                line_source=InventoryStockCountLine.LineSource.BALANCE,
            )
        )

    if locked.include_zero_stock_product:
        remaining_capacity = MAX_STOCK_COUNT_LINES - len(lines)
        present_product_ids = {balance.product_id for balance in snapshot_balances}
        zero_products = Product.objects.filter(
            company_id=locked.company_id,
            product_type=Product.ProductType.STOCKABLE,
            active=True,
        ).exclude(pk__in=present_product_ids)
        if locked.inventoried_product == InventoryStockCount.ProductScope.SELECTED:
            zero_products = zero_products.filter(pk__in=product_ids)
        zero_product_ids = list(
            zero_products.order_by("pk").values_list("pk", flat=True)[
                : remaining_capacity + 1
            ]
        )
        if len(zero_product_ids) > remaining_capacity:
            raise ValidationError(
                f"This Stock Count would create more than {MAX_STOCK_COUNT_LINES} lines. "
                "Narrow the product scope."
            )
        anchor = _zero_stock_anchor(locked, locations)
        zero_product_costs = {
            row["pk"]: row["purchase_price"] or ZERO
            for row in Product.objects.filter(pk__in=zero_product_ids).values(
                "pk", "purchase_price"
            )
        }
        lines.extend(
            InventoryStockCountLine(
                stock_count=locked,
                product_id=product_id,
                location_id=anchor.pk,
                system_qty=ZERO,
                counted_qty=ZERO,
                unit_cost=zero_product_costs.get(product_id, ZERO),
                final_unit_cost=zero_product_costs.get(product_id, ZERO),
                difference_qty=ZERO,
                line_source=InventoryStockCountLine.LineSource.NO_STOCK,
            )
            for product_id in zero_product_ids
        )

    if not lines:
        raise ValidationError("The selected Stock Count scope contains no countable products.")
    InventoryStockCountLine.objects.bulk_create(lines, batch_size=500)
    now = timezone.now()
    locked.status = InventoryStockCount.Status.IN_PROGRESS
    locked.confirmed_by = actor
    locked.confirmed_at = now
    locked.save(
        update_fields=["status", "confirmed_by", "confirmed_at", "updated_at"]
    )
    return locked


@transaction.atomic
def complete_stock_count(stock_count, actor):
    if actor is None:
        raise ValidationError("A user is required to complete a Stock Count.")
    stock_count_id = getattr(stock_count, "pk", stock_count)
    locked = InventoryStockCount.objects.select_for_update(of=("self",)).get(
        pk=stock_count_id
    )
    if locked.status != InventoryStockCount.Status.IN_PROGRESS:
        raise ValidationError("Only In Progress Stock Counts can be completed.")
    if not InventoryStockFreeze.objects.filter(stock_count=locked).exists():
        raise ValidationError("The Stock Count warehouse freeze is missing.")
    lines = list(
        locked.lines.select_related("lot")
        .order_by("pk")[: MAX_STOCK_COUNT_LINES + 1]
    )
    if not lines:
        raise ValidationError("Add counting lines before completing the Stock Count.")
    if len(lines) > MAX_STOCK_COUNT_LINES:
        raise ValidationError("The Stock Count exceeds the supported line limit.")
    for line in lines:
        if line.counted_qty < ZERO:
            raise ValidationError("Counted quantity cannot be negative.")
        if (
            line.lot_id
            and line.lot.tracking_type == InventoryLotSerial.TrackingType.SERIAL
            and line.counted_qty > 1
        ):
            raise ValidationError("A serial-number count cannot exceed one unit.")
    now = timezone.now()
    requires_accounting_approval = any(
        line.final_unit_cost is not None and line.final_unit_cost != line.unit_cost
        for line in lines
    )
    locked.status = InventoryStockCount.Status.COMPLETED
    locked.accounting_status = (
        InventoryStockCount.AccountingStatus.PENDING_APPROVAL
        if requires_accounting_approval
        else InventoryStockCount.AccountingStatus.NOT_REQUIRED
    )
    locked.completed_by = actor
    locked.completed_at = now
    locked.save(
        update_fields=[
            "status", "accounting_status", "completed_by", "completed_at", "updated_at"
        ]
    )
    return locked


@transaction.atomic
def approve_stock_count_accounting(stock_count, actor):
    """Approve a Stock Count's final-cost revaluation block."""
    if not _can_approve_inventory_valuation(actor):
        raise ValidationError(
            "Only an Inventory or Accounting Manager can approve Stock Count cost revaluation."
        )
    locked = InventoryStockCount.objects.select_for_update(of=("self",)).get(
        pk=getattr(stock_count, "pk", stock_count)
    )
    if locked.status != InventoryStockCount.Status.COMPLETED:
        raise ValidationError("Only Completed Stock Counts can receive accounting approval.")
    if locked.accounting_status != InventoryStockCount.AccountingStatus.PENDING_APPROVAL:
        raise ValidationError("This Stock Count has no pending cost revaluation approval.")
    now = timezone.now()
    locked.accounting_status = InventoryStockCount.AccountingStatus.APPROVED
    locked.accounting_approved_by = actor
    locked.accounting_approved_at = now
    locked.save(
        update_fields=[
            "accounting_status", "accounting_approved_by", "accounting_approved_at", "updated_at"
        ]
    )
    return locked


def _stock_count_position_filter(lines):
    position_filter = Q(pk__in=[])
    for line in lines:
        lot_filter = Q(lot_id=line.lot_id) if line.lot_id else Q(lot__isnull=True)
        position_filter |= Q(
            product_id=line.product_id,
            location_id=line.location_id,
        ) & lot_filter
    return position_filter


@transaction.atomic
def validate_stock_count(stock_count, actor):
    """Post exact location/lot variances once and release the warehouse freeze."""
    if actor is None:
        raise ValidationError("A user is required to validate a Stock Count.")
    stock_count_id = getattr(stock_count, "pk", stock_count)
    locked = (
        InventoryStockCount.objects.select_for_update(of=("self",))
        .select_related("warehouse")
        .get(pk=stock_count_id)
    )
    if locked.status != InventoryStockCount.Status.COMPLETED:
        raise ValidationError("Only Completed Stock Counts can be validated.")
    if locked.accounting_status == InventoryStockCount.AccountingStatus.PENDING_APPROVAL:
        raise ValidationError("Stock Count cost revaluation requires accounting approval before validation.")
    Warehouse.objects.select_for_update(of=("self",)).get(pk=locked.warehouse_id)
    freeze = InventoryStockFreeze.objects.select_for_update(of=("self",)).filter(
        stock_count=locked,
        warehouse_id=locked.warehouse_id,
    ).first()
    if freeze is None:
        raise ValidationError("The Stock Count warehouse freeze is missing.")
    lines = list(
        locked.lines.select_for_update(of=("self",))
        .select_related("product", "location", "lot")
        .order_by("pk")[: MAX_STOCK_COUNT_LINES + 1]
    )
    if not lines:
        raise ValidationError("The Stock Count has no counting lines.")
    if len(lines) > MAX_STOCK_COUNT_LINES:
        raise ValidationError("The Stock Count exceeds the supported line limit.")
    if any(line.adjustment_stock_move_id for line in lines):
        raise ValidationError("This Stock Count already contains posted adjustments.")

    position_filter = _stock_count_position_filter(lines)
    balance_queryset = InventoryStockBalance.objects.select_for_update(of=("self",)).filter(
        position_filter,
        company_id=locked.company_id,
        warehouse_id=locked.warehouse_id,
        ownership_type=InventoryStockBalance.OwnershipType.COMPANY,
        owner_vendor__isnull=True,
    )
    balances = {
        (row.product_id, row.location_id, row.lot_id): row
        # scale-guard: allow SG002 — exact positions are bounded by 1,000 Stock Count lines
        for row in balance_queryset.order_by("pk")
    }
    missing = []
    for line in lines:
        key = (line.product_id, line.location_id, line.lot_id)
        if key in balances:
            continue
        if line.system_qty != ZERO:
            raise ValidationError(
                f"Stock changed after the snapshot for {line.product} at {line.location}."
            )
        missing.append(
            InventoryStockBalance(
                company_id=locked.company_id,
                product_id=line.product_id,
                warehouse_id=locked.warehouse_id,
                location_id=line.location_id,
                lot_id=line.lot_id,
                qty_on_hand=ZERO,
                qty_reserved=ZERO,
                qty_available=ZERO,
            )
        )
    if missing:
        InventoryStockBalance.objects.bulk_create(
            missing,
            ignore_conflicts=True,
            batch_size=500,
        )
        balances = {
            (row.product_id, row.location_id, row.lot_id): row
            # scale-guard: allow SG002 — exact positions are bounded by 1,000 Stock Count lines
            for row in InventoryStockBalance.objects.select_for_update(of=("self",))
            .filter(
                position_filter,
                company_id=locked.company_id,
                warehouse_id=locked.warehouse_id,
                ownership_type=InventoryStockBalance.OwnershipType.COMPANY,
                owner_vendor__isnull=True,
            )
            .order_by("pk")
        }

    adjustment_lines = []
    for line in lines:
        balance = balances[(line.product_id, line.location_id, line.lot_id)]
        if balance.qty_on_hand != line.system_qty:
            raise ValidationError(
                f"Stock changed after the snapshot for {line.product} at {line.location}."
            )
        if line.counted_qty < balance.qty_reserved:
            raise ValidationError(
                f"Counted quantity for {line.product} cannot be lower than its reserved quantity."
            )
        line.difference_qty = line.counted_qty - line.system_qty
        if line.difference_qty != ZERO:
            adjustment_lines.append(line)

    product_ids = sorted({line.product_id for line in adjustment_lines})
    products = Product.objects.select_for_update(of=("self",)).filter(
        pk__in=product_ids
    ).in_bulk()
    product_deltas = defaultdict(Decimal)
    for line in adjustment_lines:
        product_deltas[line.product_id] += line.difference_qty
    for product_id, delta in product_deltas.items():
        resulting = products[product_id].current_stock + delta
        if resulting < ZERO:
            raise ValidationError(
                f"Stock Count would make global stock negative for {products[product_id]}."
            )
        products[product_id].current_stock = resulting

    stock_moves = [
        StockMove(
            company_id=locked.company_id,
            product_id=line.product_id,
            warehouse_id=locked.warehouse_id,
            direction=(
                StockMove.Direction.IN
                if line.difference_qty > ZERO
                else StockMove.Direction.OUT
            ),
            quantity=abs(line.difference_qty),
            reference=locked.name,
            movement_date=timezone.localdate(),
            note=f"Physical Stock Count adjustment for {line.location}.",
            created_by=actor,
        )
        for line in adjustment_lines
    ]
    if stock_moves:
        StockMove.objects.bulk_create(stock_moves, batch_size=500)
        InventoryMovementDetail.objects.bulk_create(
            [
                InventoryMovementDetail(
                    stock_move=move,
                    location_id=line.location_id,
                    lot_id=line.lot_id,
                )
                for line, move in zip(adjustment_lines, stock_moves)
            ],
            batch_size=500,
        )

    stock_count_account_overrides = {}
    if stock_moves:
        # Stock Count adjustments are bulk-created by design, so materialize
        # their inbound receipt layer explicitly before crossing into Finance.
        ensure_inventory_cost_layers(
            stock_moves,
            unit_cost_overrides={
                move.pk: line.unit_cost
                for line, move in zip(adjustment_lines, stock_moves)
                if move.direction == StockMove.Direction.IN
            },
        )
        from modules.finance.models import (
            InventoryAccountingSettings,
            InventoryWarehouseAccountingRule,
        )

        accounting_config = InventoryAccountingSettings.objects.filter(
            company_id=locked.company_id
        ).first()
        if accounting_config:
            warehouse_rule = InventoryWarehouseAccountingRule.objects.filter(
                company_id=locked.company_id,
                warehouse_id=locked.warehouse_id,
                active=True,
            ).first()
            inventory_account_id = (
                warehouse_rule.inventory_account_id
                if warehouse_rule
                else accounting_config.inventory_account_id
            )
            gain_account_id = (
                locked.inv_gain_account_id
                or accounting_config.stock_count_gain_account_id
                or accounting_config.variance_account_id
            )
            loss_account_id = (
                locked.inv_loss_account_id
                or accounting_config.stock_count_loss_account_id
                or accounting_config.variance_account_id
            )
            for line, move in zip(adjustment_lines, stock_moves):
                if line.difference_qty > ZERO:
                    stock_count_account_overrides[move.pk] = {
                        "debit_account_id": inventory_account_id,
                        "credit_account_id": gain_account_id,
                    }
                elif line.difference_qty < ZERO:
                    stock_count_account_overrides[move.pk] = {
                        "debit_account_id": loss_account_id,
                        "credit_account_id": inventory_account_id,
                    }

    now = timezone.now()
    for product in products.values():
        product.updated_at = now
    changed_balances = []
    balance_by_move_id = {}
    for line, move in zip(adjustment_lines, stock_moves):
        balance = balances[(line.product_id, line.location_id, line.lot_id)]
        balance.qty_on_hand = line.counted_qty
        balance.qty_available = line.counted_qty - balance.qty_reserved
        balance.last_move_id = move.pk
        balance.updated_at = now
        line.adjustment_stock_move_id = move.pk
        line.updated_at = now
        changed_balances.append(balance)
        balance_by_move_id[move.pk] = balance
    if changed_balances:
        InventoryStockBalance.objects.bulk_update(
            changed_balances,
            ["qty_on_hand", "qty_available", "last_move", "updated_at"],
            batch_size=500,
        )
        Product.objects.bulk_update(
            list(products.values()),
            ["current_stock", "updated_at"],
            batch_size=500,
        )
        InventoryBalanceEvent.objects.bulk_create(
            [
                InventoryBalanceEvent(
                    stock_move=move,
                    balance=balance_by_move_id[move.pk],
                    direction=move.direction,
                    quantity=move.quantity,
                )
                for move in stock_moves
            ],
            batch_size=500,
        )
        _emit_inventory_accounting_events(
            stock_moves,
            account_overrides=stock_count_account_overrides,
        )
        refresh_inventory_location_capacity(
            [balance.location_id for balance in changed_balances]
        )
    InventoryStockCountLine.objects.bulk_update(
        lines,
        ["difference_qty", "adjustment_stock_move", "updated_at"],
        batch_size=500,
    )

    from modules.finance.services import post_inventory_stock_count_revaluations

    revaluation_events = post_inventory_stock_count_revaluations(locked, lines, actor)

    affected_lot_ids = sorted({line.lot_id for line in adjustment_lines if line.lot_id})
    if affected_lot_ids:
        lot_totals = {
            row["lot_id"]: row["quantity"] or ZERO
            for row in InventoryStockBalance.objects.filter(lot_id__in=affected_lot_ids)
            .order_by()
            .values("lot_id")
            .annotate(quantity=Sum("qty_on_hand"))
        }
        lots = list(
            InventoryLotSerial.objects.select_for_update(of=("self",))
            .filter(pk__in=affected_lot_ids)
            .order_by("pk")
        )
        for lot in lots:
            lot.quantity = lot_totals.get(lot.pk, ZERO)
            lot.updated_at = now
        InventoryLotSerial.objects.bulk_update(
            lots,
            ["quantity", "updated_at"],
            batch_size=500,
        )

    freeze.delete()
    locked.status = InventoryStockCount.Status.VALIDATED
    locked.accounting_status = (
        InventoryStockCount.AccountingStatus.POSTED
        if revaluation_events
        else InventoryStockCount.AccountingStatus.NOT_REQUIRED
    )
    locked.validated_by = actor
    locked.validated_at = now
    locked.save(
        update_fields=[
            "status", "accounting_status", "validated_by", "validated_at", "updated_at"
        ]
    )
    return locked


@transaction.atomic
def reverse_stock_count_accounting(stock_count, actor):
    """Reverse only the Stock Count cost-revaluation journal block.

    The physical count adjustment remains an immutable warehouse movement. The
    accounting action reverses its separate final-cost journal entries and
    leaves a traceable Stock Count history instead of deleting or rewriting it.
    """
    if not _can_approve_inventory_valuation(actor):
        raise ValidationError(
            "Only an Inventory or Accounting Manager can reverse Stock Count cost revaluation."
        )
    locked = InventoryStockCount.objects.select_for_update(of=("self",)).get(
        pk=getattr(stock_count, "pk", stock_count)
    )
    if locked.status != InventoryStockCount.Status.VALIDATED:
        raise ValidationError("Only Validated Stock Counts can reverse cost revaluation.")
    if locked.accounting_status == InventoryStockCount.AccountingStatus.REVERSED:
        return locked
    if locked.accounting_status != InventoryStockCount.AccountingStatus.POSTED:
        raise ValidationError("This Stock Count has no posted cost revaluation to reverse.")

    from modules.finance.models import AccountingIntegrationEvent
    from modules.finance.services import reverse_integration_event

    line_ids = list(
        locked.lines.filter(final_unit_cost__isnull=False)
        .exclude(final_unit_cost=F("unit_cost"))
        .values_list("pk", flat=True)
    )
    events = list(
        AccountingIntegrationEvent.objects.select_for_update(of=("self",))
        .filter(
            company_id=locked.company_id,
            source_model=InventoryStockCountLine._meta.label_lower,
            source_id__in=line_ids,
            event_type="stock_count_revaluation",
        )
        .order_by("pk")
    )
    if not events:
        raise ValidationError("The Stock Count cost-revaluation events are missing.")
    for event in events:
        if event.status == AccountingIntegrationEvent.Status.POSTED:
            reverse_integration_event(event, actor)
        elif event.status in {
            AccountingIntegrationEvent.Status.PENDING,
            AccountingIntegrationEvent.Status.FAILED,
        }:
            event.status = AccountingIntegrationEvent.Status.REVERSED
            event.error_message = "Reversed before journal posting."
            event.save(update_fields=["status", "error_message", "updated_at"])
        elif event.status != AccountingIntegrationEvent.Status.REVERSED:
            raise ValidationError("A Stock Count revaluation event is in an unsupported state.")
    now = timezone.now()
    locked.accounting_status = InventoryStockCount.AccountingStatus.REVERSED
    locked.accounting_reversed_by = actor
    locked.accounting_reversed_at = now
    locked.save(
        update_fields=[
            "accounting_status", "accounting_reversed_by", "accounting_reversed_at", "updated_at"
        ]
    )
    return locked


@transaction.atomic
def cancel_stock_count(stock_count, actor):
    if actor is None:
        raise ValidationError("A user is required to cancel a Stock Count.")
    stock_count_id = getattr(stock_count, "pk", stock_count)
    locked = InventoryStockCount.objects.select_for_update(of=("self",)).get(
        pk=stock_count_id
    )
    if locked.status not in {
        InventoryStockCount.Status.IN_PROGRESS,
        InventoryStockCount.Status.COMPLETED,
    }:
        raise ValidationError("Only In Progress or Completed Stock Counts can be cancelled.")
    InventoryStockFreeze.objects.filter(stock_count=locked).delete()
    now = timezone.now()
    locked.status = InventoryStockCount.Status.CANCELLED
    locked.cancelled_by = actor
    locked.cancelled_at = now
    locked.save(
        update_fields=["status", "cancelled_by", "cancelled_at", "updated_at"]
    )
    return locked


def confirm_stock_count_action(instance, actor):
    return confirm_stock_count(instance.pk, actor)


def complete_stock_count_action(instance, actor):
    return complete_stock_count(instance.pk, actor)


def validate_stock_count_action(instance, actor):
    return validate_stock_count(instance.pk, actor)


def approve_stock_count_accounting_action(instance, actor):
    return approve_stock_count_accounting(instance.pk, actor)


def reverse_stock_count_accounting_action(instance, actor):
    return reverse_stock_count_accounting(instance.pk, actor)


def cancel_stock_count_action(instance, actor):
    return cancel_stock_count(instance.pk, actor)


def _reservation_candidate_sort_key(balance):
    """Apply location priority first, then its configured removal strategy."""
    location = balance.location
    if location.removal_strategy == InventoryLocation.RemovalStrategy.FEFO:
        removal_date = (
            balance.lot.expiration_date
            if balance.lot_id and balance.lot.expiration_date
            else date.max
        )
    else:
        removal_date = balance.incoming_date or date.max
    return (location.sequence, location.pk, removal_date, balance.pk)


def _locked_reservation_allocations(reservation):
    allocations = list(
        InventoryReservationAllocation.objects.select_for_update(of=("self",))
        .filter(reservation=reservation)
        .order_by("balance_id", "pk")[: MAX_RESERVATION_CANDIDATES + 1]
    )
    if len(allocations) > MAX_RESERVATION_CANDIDATES:
        raise ValidationError(
            f"A Reservation supports at most {MAX_RESERVATION_CANDIDATES} allocations."
        )
    if not allocations:
        raise ValidationError("The Reservation has no stock allocations.")
    balance_ids = [allocation.balance_id for allocation in allocations]
    balances = {
        balance.pk: balance
        for balance in InventoryStockBalance.objects.select_for_update(of=("self",))
        .filter(pk__in=balance_ids)
        .select_related("location", "lot")
        .order_by("pk")
    }
    if len(balances) != len(set(balance_ids)):
        raise ValidationError("One or more reserved stock positions no longer exist.")
    return allocations, balances


@transaction.atomic
def reserve_inventory(reservation, actor):
    """Reserve company-owned stock once with deterministic row locking and FIFO/FEFO."""
    if actor is None:
        raise ValidationError("A user is required to reserve inventory.")
    reservation_id = getattr(reservation, "pk", reservation)
    locked = (
        InventoryReservation.objects.select_for_update(of=("self",))
        .select_related("product", "warehouse", "location", "lot")
        .get(pk=reservation_id)
    )
    if locked.status != InventoryReservation.Status.DRAFT:
        raise ValidationError("Only Draft Reservations can reserve inventory.")
    if locked.product.product_type != Product.ProductType.STOCKABLE:
        raise ValidationError("Only stockable products can be reserved.")

    # Stock Count confirmation also locks this warehouse row before creating its
    # freeze, so no reservation can cross the freeze boundary unnoticed.
    Warehouse.objects.select_for_update(of=("self",)).get(pk=locked.warehouse_id)
    _assert_warehouses_not_frozen([locked.warehouse_id])

    candidate_query = InventoryStockBalance.objects.filter(
        company_id=locked.company_id,
        warehouse_id=locked.warehouse_id,
        product_id=locked.product_id,
        ownership_type=locked.ownership_type,
        owner_vendor_id=locked.owner_vendor_id,
        location__usage=InventoryLocation.Usage.INTERNAL,
        location__active=True,
        location__is_expired_location=False,
        qty_available__gt=ZERO,
    ).filter(
        Q(lot__isnull=True)
        | Q(
            lot__status=InventoryLotSerial.Status.ACTIVE,
            lot__expiration_date__isnull=True,
        )
        | Q(
            lot__status=InventoryLotSerial.Status.ACTIVE,
            lot__expiration_date__gte=timezone.localdate(),
        )
    )
    if locked.location_id:
        candidate_query = candidate_query.filter(location_id=locked.location_id)
    if locked.lot_id:
        candidate_query = candidate_query.filter(lot_id=locked.lot_id)
    candidates = list(
        candidate_query.select_for_update(of=("self",))
        .select_related("location", "lot")
        .order_by("pk")[: MAX_RESERVATION_CANDIDATES + 1]
    )
    if len(candidates) > MAX_RESERVATION_CANDIDATES:
        raise ValidationError(
            f"Reservation allocation supports at most {MAX_RESERVATION_CANDIDATES} "
            "candidate stock positions. Narrow the location or lot scope."
        )
    _assert_warehouses_not_frozen([locked.warehouse_id])

    candidates.sort(key=_reservation_candidate_sort_key)
    remaining = locked.requested_quantity
    allocations = []
    changed_balances = []
    now = timezone.now()
    for balance in candidates:
        available = min(
            balance.qty_available,
            balance.qty_on_hand - balance.qty_reserved,
        )
        if available <= ZERO:
            continue
        quantity = min(remaining, available)
        balance.qty_reserved += quantity
        balance.qty_available = balance.qty_on_hand - balance.qty_reserved
        balance.updated_at = now
        changed_balances.append(balance)
        allocations.append(
            InventoryReservationAllocation(
                reservation=locked,
                balance=balance,
                quantity=quantity,
                allocated_at=now,
            )
        )
        remaining -= quantity
        if remaining <= ZERO:
            break

    reserved_quantity = locked.requested_quantity - remaining
    if reserved_quantity <= ZERO:
        raise ValidationError("No available stock matches this Reservation scope.")
    if remaining > ZERO and not locked.allow_partial:
        raise ValidationError(
            f"Insufficient available stock. Requested: {locked.requested_quantity}; "
            f"available: {reserved_quantity}. Enable partial reservation to continue."
        )

    InventoryStockBalance.objects.bulk_update(
        changed_balances,
        ["qty_reserved", "qty_available", "updated_at"],
        batch_size=500,
    )
    InventoryReservationAllocation.objects.bulk_create(
        allocations,
        batch_size=500,
    )
    locked.reserved_quantity = reserved_quantity
    locked.status = (
        InventoryReservation.Status.RESERVED
        if remaining <= ZERO
        else InventoryReservation.Status.PARTIAL
    )
    locked.reserved_by = actor
    locked.reserved_at = now
    locked.save(
        update_fields=[
            "reserved_quantity",
            "status",
            "reserved_by",
            "reserved_at",
            "updated_at",
        ]
    )
    return locked


@transaction.atomic
def release_inventory_reservation(reservation, actor):
    if actor is None:
        raise ValidationError("A user is required to release a Reservation.")
    reservation_id = getattr(reservation, "pk", reservation)
    locked = InventoryReservation.objects.select_for_update(of=("self",)).get(
        pk=reservation_id
    )
    if locked.status not in {
        InventoryReservation.Status.RESERVED,
        InventoryReservation.Status.PARTIAL,
    }:
        raise ValidationError("Only active Reservations can be released.")
    Warehouse.objects.select_for_update(of=("self",)).get(pk=locked.warehouse_id)
    _assert_warehouses_not_frozen([locked.warehouse_id])
    allocations, balances = _locked_reservation_allocations(locked)
    _assert_warehouses_not_frozen([locked.warehouse_id])

    now = timezone.now()
    for allocation in allocations:
        balance = balances[allocation.balance_id]
        if balance.qty_reserved < allocation.quantity:
            raise ValidationError("Reserved stock changed unexpectedly; release was rolled back.")
        balance.qty_reserved -= allocation.quantity
        balance.qty_available = balance.qty_on_hand - balance.qty_reserved
        balance.updated_at = now
    InventoryStockBalance.objects.bulk_update(
        list(balances.values()),
        ["qty_reserved", "qty_available", "updated_at"],
        batch_size=500,
    )
    locked.status = InventoryReservation.Status.RELEASED
    locked.released_by = actor
    locked.released_at = now
    locked.save(
        update_fields=["status", "released_by", "released_at", "updated_at"]
    )
    return locked


@transaction.atomic
def consume_inventory_reservation(reservation, actor):
    """Post one immutable outbound move per allocation and consume the reservation."""
    if actor is None:
        raise ValidationError("A user is required to consume a Reservation.")
    reservation_id = getattr(reservation, "pk", reservation)
    locked = (
        InventoryReservation.objects.select_for_update(of=("self",))
        .select_related("product")
        .get(pk=reservation_id)
    )
    if locked.status not in {
        InventoryReservation.Status.RESERVED,
        InventoryReservation.Status.PARTIAL,
    }:
        raise ValidationError("Only active Reservations can be consumed.")
    Warehouse.objects.select_for_update(of=("self",)).get(pk=locked.warehouse_id)
    _assert_warehouses_not_frozen([locked.warehouse_id])
    allocations, balances = _locked_reservation_allocations(locked)
    _assert_warehouses_not_frozen([locked.warehouse_id])

    total_quantity = sum(
        (allocation.quantity for allocation in allocations),
        ZERO,
    )
    if total_quantity != locked.reserved_quantity:
        raise ValidationError("Reservation allocation total no longer matches its reserved quantity.")
    for allocation in allocations:
        balance = balances[allocation.balance_id]
        if allocation.stock_move_id:
            raise ValidationError("This Reservation allocation was already consumed.")
        if (
            balance.company_id != locked.company_id
            or balance.product_id != locked.product_id
            or balance.warehouse_id != locked.warehouse_id
        ):
            raise ValidationError("A Reservation allocation moved outside its original scope.")
        if not balance.location.active or balance.location.is_expired_location:
            raise ValidationError("Reserved stock is in an inactive or expired location.")
        if balance.lot_id and (
            balance.lot.status != InventoryLotSerial.Status.ACTIVE
            or balance.lot.is_expired
        ):
            raise ValidationError("Reserved stock belongs to an inactive or expired lot/serial.")
        if (
            balance.qty_reserved < allocation.quantity
            or balance.qty_on_hand < allocation.quantity
        ):
            raise ValidationError("Reserved stock is no longer sufficient; consumption was rolled back.")

    product = Product.objects.select_for_update(of=("self",)).get(pk=locked.product_id)
    if (
        locked.ownership_type == InventoryStockBalance.OwnershipType.COMPANY
        and product.current_stock < total_quantity
    ):
        raise ValidationError(
            f"Global product stock is insufficient. Available: {product.current_stock}."
        )
    stock_moves = [
        StockMove(
            company_id=locked.company_id,
            product_id=locked.product_id,
            warehouse_id=locked.warehouse_id,
            direction=StockMove.Direction.OUT,
            quantity=allocation.quantity,
            reference=locked.reference,
            movement_date=timezone.localdate(),
            note=f"Consumed Inventory Reservation {locked.reference}.",
            created_by=actor,
        )
        for allocation in allocations
    ]
    StockMove.objects.bulk_create(stock_moves, batch_size=500)
    InventoryMovementDetail.objects.bulk_create(
        [
            InventoryMovementDetail(
                stock_move=move,
                location_id=balances[allocation.balance_id].location_id,
                lot_id=balances[allocation.balance_id].lot_id,
                ownership_type=locked.ownership_type,
                owner_vendor_id=locked.owner_vendor_id,
            )
            for allocation, move in zip(allocations, stock_moves)
        ],
        batch_size=500,
    )

    now = timezone.now()
    events = []
    affected_lot_ids = set()
    for allocation, move in zip(allocations, stock_moves):
        balance = balances[allocation.balance_id]
        balance.qty_on_hand -= allocation.quantity
        balance.qty_reserved -= allocation.quantity
        balance.qty_available = balance.qty_on_hand - balance.qty_reserved
        balance.last_move_id = move.pk
        balance.updated_at = now
        allocation.stock_move_id = move.pk
        if balance.lot_id:
            affected_lot_ids.add(balance.lot_id)
        events.append(
            InventoryBalanceEvent(
                stock_move=move,
                balance=balance,
                direction=StockMove.Direction.OUT,
                quantity=allocation.quantity,
            )
        )
    InventoryStockBalance.objects.bulk_update(
        list(balances.values()),
        ["qty_on_hand", "qty_reserved", "qty_available", "last_move", "updated_at"],
        batch_size=500,
    )
    InventoryBalanceEvent.objects.bulk_create(events, batch_size=500)
    _emit_inventory_accounting_events(stock_moves)
    InventoryReservationAllocation.objects.bulk_update(
        allocations,
        ["stock_move"],
        batch_size=500,
    )
    if locked.ownership_type == InventoryStockBalance.OwnershipType.COMPANY:
        product.current_stock -= total_quantity
        product.updated_at = now
        Product.objects.bulk_update([product], ["current_stock", "updated_at"])

    if affected_lot_ids:
        lot_totals = {
            row["lot_id"]: row["quantity"] or ZERO
            for row in InventoryStockBalance.objects.filter(lot_id__in=affected_lot_ids)
            .order_by()
            .values("lot_id")
            .annotate(quantity=Sum("qty_on_hand"))
        }
        lots = list(
            InventoryLotSerial.objects.select_for_update(of=("self",))
            .filter(pk__in=affected_lot_ids)
            .order_by("pk")
        )
        for lot in lots:
            lot.quantity = lot_totals.get(lot.pk, ZERO)
            lot.status = (
                InventoryLotSerial.Status.ACTIVE
                if lot.quantity > ZERO
                else InventoryLotSerial.Status.OUT
            )
            lot.updated_at = now
        InventoryLotSerial.objects.bulk_update(
            lots,
            ["quantity", "status", "updated_at"],
            batch_size=500,
        )

    locked.status = InventoryReservation.Status.CONSUMED
    locked.consumed_by = actor
    locked.consumed_at = now
    locked.save(
        update_fields=["status", "consumed_by", "consumed_at", "updated_at"]
    )
    return locked


@transaction.atomic
def cancel_inventory_reservation(reservation, actor):
    if actor is None:
        raise ValidationError("A user is required to cancel a Reservation.")
    reservation_id = getattr(reservation, "pk", reservation)
    locked = InventoryReservation.objects.select_for_update(of=("self",)).get(
        pk=reservation_id
    )
    if locked.status != InventoryReservation.Status.DRAFT:
        raise ValidationError("Only Draft Reservations can be cancelled.")
    now = timezone.now()
    locked.status = InventoryReservation.Status.CANCELLED
    locked.cancelled_by = actor
    locked.cancelled_at = now
    locked.save(
        update_fields=["status", "cancelled_by", "cancelled_at", "updated_at"]
    )
    return locked


def reserve_inventory_action(instance, actor):
    return reserve_inventory(instance.pk, actor)


def release_inventory_reservation_action(instance, actor):
    return release_inventory_reservation(instance.pk, actor)


def consume_inventory_reservation_action(instance, actor):
    return consume_inventory_reservation(instance.pk, actor)


def cancel_inventory_reservation_action(instance, actor):
    return cancel_inventory_reservation(instance.pk, actor)


def _bounded_reservation_ids(reservations):
    reservation_ids = sorted(
        {
            int(getattr(reservation, "pk", reservation))
            for reservation in reservations
            if getattr(reservation, "pk", reservation)
        }
    )
    if len(reservation_ids) > MAX_RESERVATION_BATCH:
        raise ValidationError(
            f"Reservation batch operations support at most {MAX_RESERVATION_BATCH} "
            "requests per transaction."
        )
    if not reservation_ids:
        raise ValidationError("Select at least one Reservation.")
    return reservation_ids


@transaction.atomic
def reserve_inventory_batch(reservations, actor, *, allow_zero=False):
    """Reserve a bounded demand batch with fixed-query row locking."""
    if actor is None:
        raise ValidationError("A user is required to reserve inventory.")
    reservation_ids = _bounded_reservation_ids(reservations)
    locked = list(
        InventoryReservation.objects.select_for_update(of=("self",))
        .filter(pk__in=reservation_ids)
        .select_related("product", "warehouse", "location", "lot")
        .order_by("pk")
    )
    if len(locked) != len(reservation_ids):
        raise ValidationError("One or more Reservations no longer exist.")
    if any(row.status != InventoryReservation.Status.DRAFT for row in locked):
        raise ValidationError("Batch reservation requires Draft Reservations.")
    if any(row.product.product_type != Product.ProductType.STOCKABLE for row in locked):
        raise ValidationError("Only stockable products can be reserved.")

    warehouse_ids = sorted({row.warehouse_id for row in locked})
    list(
        Warehouse.objects.select_for_update(of=("self",))
        .filter(pk__in=warehouse_ids)
        .order_by("pk")
    )
    _assert_warehouses_not_frozen(warehouse_ids)

    scope_filter = Q(pk__in=[])
    for row in locked:
        scope_filter |= Q(
            company_id=row.company_id,
            warehouse_id=row.warehouse_id,
            product_id=row.product_id,
        )
    candidates = list(
        InventoryStockBalance.objects.select_for_update(of=("self",))
        .filter(
            scope_filter,
            ownership_type=InventoryStockBalance.OwnershipType.COMPANY,
            owner_vendor__isnull=True,
            location__usage=InventoryLocation.Usage.INTERNAL,
            location__active=True,
            location__is_expired_location=False,
            qty_available__gt=ZERO,
        )
        .filter(
            Q(lot__isnull=True)
            | Q(
                lot__status=InventoryLotSerial.Status.ACTIVE,
                lot__expiration_date__isnull=True,
            )
            | Q(
                lot__status=InventoryLotSerial.Status.ACTIVE,
                lot__expiration_date__gte=timezone.localdate(),
            )
        )
        .select_related("location", "lot")
        .order_by("pk")[: MAX_BATCH_RESERVATION_CANDIDATES + 1]
    )
    if len(candidates) > MAX_BATCH_RESERVATION_CANDIDATES:
        raise ValidationError(
            f"Batch allocation supports at most {MAX_BATCH_RESERVATION_CANDIDATES} "
            "candidate stock positions. Narrow the Picking location or lot scope."
        )
    _assert_warehouses_not_frozen(warehouse_ids)

    candidates_by_scope = defaultdict(list)
    for balance in candidates:
        candidates_by_scope[
            (balance.company_id, balance.warehouse_id, balance.product_id)
        ].append(balance)
    for scope_candidates in candidates_by_scope.values():
        scope_candidates.sort(key=_reservation_candidate_sort_key)

    now = timezone.now()
    changed_balances = {}
    allocations = []
    changed_reservations = []
    for reservation in locked:
        remaining = reservation.requested_quantity
        scope_candidates = candidates_by_scope.get(
            (reservation.company_id, reservation.warehouse_id, reservation.product_id),
            (),
        )
        for balance in scope_candidates:
            if reservation.location_id and balance.location_id != reservation.location_id:
                continue
            if reservation.lot_id and balance.lot_id != reservation.lot_id:
                continue
            available = min(
                balance.qty_available,
                balance.qty_on_hand - balance.qty_reserved,
            )
            if available <= ZERO:
                continue
            quantity = min(remaining, available)
            balance.qty_reserved += quantity
            balance.qty_available = balance.qty_on_hand - balance.qty_reserved
            balance.updated_at = now
            changed_balances[balance.pk] = balance
            allocations.append(
                InventoryReservationAllocation(
                    reservation=reservation,
                    balance=balance,
                    quantity=quantity,
                    allocated_at=now,
                )
            )
            remaining -= quantity
            if remaining <= ZERO:
                break
        reserved_quantity = reservation.requested_quantity - remaining
        if reserved_quantity <= ZERO:
            if allow_zero:
                continue
            raise ValidationError(
                f"No available stock matches Reservation {reservation.reference}."
            )
        if remaining > ZERO and not reservation.allow_partial:
            raise ValidationError(
                f"Insufficient available stock for Reservation {reservation.reference}."
            )
        reservation.reserved_quantity = reserved_quantity
        reservation.status = (
            InventoryReservation.Status.RESERVED
            if remaining <= ZERO
            else InventoryReservation.Status.PARTIAL
        )
        reservation.reserved_by = actor
        reservation.reserved_at = now
        reservation.updated_at = now
        changed_reservations.append(reservation)

    if changed_balances:
        InventoryStockBalance.objects.bulk_update(
            list(changed_balances.values()),
            ["qty_reserved", "qty_available", "updated_at"],
            batch_size=500,
        )
    if allocations:
        InventoryReservationAllocation.objects.bulk_create(
            allocations,
            batch_size=500,
        )
    if changed_reservations:
        InventoryReservation.objects.bulk_update(
            changed_reservations,
            [
                "reserved_quantity",
                "status",
                "reserved_by",
                "reserved_at",
                "updated_at",
            ],
            batch_size=MAX_RESERVATION_BATCH,
        )
    return {row.pk: row for row in locked}


@transaction.atomic
def release_inventory_reservations_batch(reservations, actor):
    if actor is None:
        raise ValidationError("A user is required to release Reservations.")
    reservation_ids = _bounded_reservation_ids(reservations)
    locked = list(
        InventoryReservation.objects.select_for_update(of=("self",))
        .filter(pk__in=reservation_ids)
        .order_by("pk")
    )
    if len(locked) != len(reservation_ids):
        raise ValidationError("One or more Reservations no longer exist.")
    active_statuses = {
        InventoryReservation.Status.RESERVED,
        InventoryReservation.Status.PARTIAL,
    }
    if any(row.status not in active_statuses for row in locked):
        raise ValidationError("Batch release requires active Reservations.")
    warehouse_ids = sorted({row.warehouse_id for row in locked})
    list(
        Warehouse.objects.select_for_update(of=("self",))
        .filter(pk__in=warehouse_ids)
        .order_by("pk")
    )
    _assert_warehouses_not_frozen(warehouse_ids)
    allocations = list(
        InventoryReservationAllocation.objects.select_for_update(of=("self",))
        .filter(reservation_id__in=reservation_ids)
        .order_by("balance_id", "pk")[: MAX_BATCH_RESERVATION_CANDIDATES + 1]
    )
    if len(allocations) > MAX_BATCH_RESERVATION_CANDIDATES:
        raise ValidationError("Reservation allocation batch exceeds the supported limit.")
    allocation_totals = defaultdict(Decimal)
    release_by_balance = defaultdict(Decimal)
    for allocation in allocations:
        allocation_totals[allocation.reservation_id] += allocation.quantity
        release_by_balance[allocation.balance_id] += allocation.quantity
    if any(
        allocation_totals[row.pk] != row.reserved_quantity
        for row in locked
    ):
        raise ValidationError("Reservation allocation totals changed unexpectedly.")
    balances = list(
        InventoryStockBalance.objects.select_for_update(of=("self",))
        .filter(pk__in=sorted(release_by_balance))
        .order_by("pk")
    )
    if len(balances) != len(release_by_balance):
        raise ValidationError("One or more reserved stock positions no longer exist.")
    _assert_warehouses_not_frozen(warehouse_ids)
    now = timezone.now()
    for balance in balances:
        quantity = release_by_balance[balance.pk]
        if balance.qty_reserved < quantity:
            raise ValidationError("Reserved stock changed unexpectedly; release was rolled back.")
        balance.qty_reserved -= quantity
        balance.qty_available = balance.qty_on_hand - balance.qty_reserved
        balance.updated_at = now
    InventoryStockBalance.objects.bulk_update(
        balances,
        ["qty_reserved", "qty_available", "updated_at"],
        batch_size=500,
    )
    for reservation in locked:
        reservation.status = InventoryReservation.Status.RELEASED
        reservation.released_by = actor
        reservation.released_at = now
        reservation.updated_at = now
    InventoryReservation.objects.bulk_update(
        locked,
        ["status", "released_by", "released_at", "updated_at"],
        batch_size=MAX_RESERVATION_BATCH,
    )
    return locked


@transaction.atomic
def consume_inventory_reservations_batch(reservations, actor):
    """Consume a bounded set of full reservations with fixed-query ledger writes."""
    if actor is None:
        raise ValidationError("A user is required to consume Reservations.")
    reservation_ids = _bounded_reservation_ids(reservations)
    locked = list(
        InventoryReservation.objects.select_for_update(of=("self",))
        .filter(pk__in=reservation_ids)
        .order_by("pk")
    )
    if len(locked) != len(reservation_ids):
        raise ValidationError("One or more Reservations no longer exist.")
    active_statuses = {
        InventoryReservation.Status.RESERVED,
        InventoryReservation.Status.PARTIAL,
    }
    if any(row.status not in active_statuses for row in locked):
        raise ValidationError("Batch consumption requires active Reservations.")
    warehouse_ids = sorted({row.warehouse_id for row in locked})
    list(
        Warehouse.objects.select_for_update(of=("self",))
        .filter(pk__in=warehouse_ids)
        .order_by("pk")
    )
    _assert_warehouses_not_frozen(warehouse_ids)
    allocations = list(
        InventoryReservationAllocation.objects.select_for_update(of=("self",))
        .filter(reservation_id__in=reservation_ids)
        .order_by("balance_id", "pk")[: MAX_BATCH_RESERVATION_CANDIDATES + 1]
    )
    if not allocations or len(allocations) > MAX_BATCH_RESERVATION_CANDIDATES:
        raise ValidationError("Reservation allocation batch is empty or exceeds the limit.")
    if any(allocation.stock_move_id for allocation in allocations):
        raise ValidationError("One or more Reservation allocations were already consumed.")
    allocation_totals = defaultdict(Decimal)
    quantity_by_balance = defaultdict(Decimal)
    for allocation in allocations:
        allocation_totals[allocation.reservation_id] += allocation.quantity
        quantity_by_balance[allocation.balance_id] += allocation.quantity
    if any(
        allocation_totals[row.pk] != row.reserved_quantity
        for row in locked
    ):
        raise ValidationError("Reservation allocation totals changed unexpectedly.")
    balances = {
        row.pk: row
        for row in InventoryStockBalance.objects.select_for_update(of=("self",))
        .filter(pk__in=sorted(quantity_by_balance))
        .select_related("location", "lot")
        .order_by("pk")
    }
    if len(balances) != len(quantity_by_balance):
        raise ValidationError("One or more reserved stock positions no longer exist.")
    _assert_warehouses_not_frozen(warehouse_ids)
    reservation_by_id = {row.pk: row for row in locked}
    for allocation in allocations:
        reservation = reservation_by_id[allocation.reservation_id]
        balance = balances[allocation.balance_id]
        if (
            balance.company_id != reservation.company_id
            or balance.product_id != reservation.product_id
            or balance.warehouse_id != reservation.warehouse_id
            or balance.ownership_type != reservation.ownership_type
            or balance.owner_vendor_id != reservation.owner_vendor_id
        ):
            raise ValidationError("A Reservation allocation moved outside its original scope.")
        if not balance.location.active or balance.location.is_expired_location:
            raise ValidationError("Reserved stock is in an inactive or expired location.")
        if balance.lot_id and (
            balance.lot.status != InventoryLotSerial.Status.ACTIVE
            or balance.lot.is_expired
        ):
            raise ValidationError("Reserved stock belongs to an inactive or expired lot/serial.")
    for balance_id, quantity in quantity_by_balance.items():
        balance = balances[balance_id]
        if balance.qty_reserved < quantity or balance.qty_on_hand < quantity:
            raise ValidationError("Reserved stock is no longer sufficient.")

    product_deltas = defaultdict(Decimal)
    for reservation in locked:
        if reservation.ownership_type == InventoryStockBalance.OwnershipType.COMPANY:
            product_deltas[reservation.product_id] += reservation.reserved_quantity
    products = Product.objects.select_for_update(of=("self",)).filter(
        pk__in=sorted(product_deltas)
    ).in_bulk()
    for product_id, quantity in product_deltas.items():
        if products[product_id].current_stock < quantity:
            raise ValidationError(
                f"Global product stock is insufficient for {products[product_id]}."
            )

    stock_moves = []
    for allocation in allocations:
        reservation = reservation_by_id[allocation.reservation_id]
        stock_moves.append(
            StockMove(
                company_id=reservation.company_id,
                product_id=reservation.product_id,
                warehouse_id=reservation.warehouse_id,
                direction=StockMove.Direction.OUT,
                quantity=allocation.quantity,
                reference=reservation.reference,
                movement_date=timezone.localdate(),
                note=f"Consumed Inventory Reservation {reservation.reference}.",
                created_by=actor,
            )
        )
    StockMove.objects.bulk_create(stock_moves, batch_size=500)
    InventoryMovementDetail.objects.bulk_create(
        [
            InventoryMovementDetail(
                stock_move=move,
                location_id=balances[allocation.balance_id].location_id,
                lot_id=balances[allocation.balance_id].lot_id,
                ownership_type=reservation_by_id[allocation.reservation_id].ownership_type,
                owner_vendor_id=reservation_by_id[allocation.reservation_id].owner_vendor_id,
            )
            for allocation, move in zip(allocations, stock_moves)
        ],
        batch_size=500,
    )

    now = timezone.now()
    events = []
    affected_lot_ids = set()
    for allocation, move in zip(allocations, stock_moves):
        balance = balances[allocation.balance_id]
        balance.qty_on_hand -= allocation.quantity
        balance.qty_reserved -= allocation.quantity
        balance.qty_available = balance.qty_on_hand - balance.qty_reserved
        balance.last_move_id = move.pk
        balance.updated_at = now
        allocation.stock_move_id = move.pk
        if balance.lot_id:
            affected_lot_ids.add(balance.lot_id)
        events.append(
            InventoryBalanceEvent(
                stock_move=move,
                balance=balance,
                direction=StockMove.Direction.OUT,
                quantity=allocation.quantity,
            )
        )
    InventoryStockBalance.objects.bulk_update(
        list(balances.values()),
        ["qty_on_hand", "qty_reserved", "qty_available", "last_move", "updated_at"],
        batch_size=500,
    )
    InventoryBalanceEvent.objects.bulk_create(events, batch_size=500)
    _emit_inventory_accounting_events(stock_moves)
    InventoryReservationAllocation.objects.bulk_update(
        allocations,
        ["stock_move"],
        batch_size=500,
    )
    if product_deltas:
        for product_id, quantity in product_deltas.items():
            product = products[product_id]
            product.current_stock -= quantity
            product.updated_at = now
        Product.objects.bulk_update(
            list(products.values()),
            ["current_stock", "updated_at"],
            batch_size=MAX_RESERVATION_BATCH,
        )

    if affected_lot_ids:
        lot_totals = {
            row["lot_id"]: row["quantity"] or ZERO
            for row in InventoryStockBalance.objects.filter(lot_id__in=affected_lot_ids)
            .order_by()
            .values("lot_id")
            .annotate(quantity=Sum("qty_on_hand"))
        }
        lots = list(
            InventoryLotSerial.objects.select_for_update(of=("self",))
            .filter(pk__in=affected_lot_ids)
            .order_by("pk")
        )
        for lot in lots:
            lot.quantity = lot_totals.get(lot.pk, ZERO)
            lot.status = (
                InventoryLotSerial.Status.ACTIVE
                if lot.quantity > ZERO
                else InventoryLotSerial.Status.OUT
            )
            lot.updated_at = now
        InventoryLotSerial.objects.bulk_update(
            lots,
            ["quantity", "status", "updated_at"],
            batch_size=500,
        )
    for reservation in locked:
        reservation.status = InventoryReservation.Status.CONSUMED
        reservation.consumed_by = actor
        reservation.consumed_at = now
        reservation.updated_at = now
    InventoryReservation.objects.bulk_update(
        locked,
        ["status", "consumed_by", "consumed_at", "updated_at"],
        batch_size=MAX_RESERVATION_BATCH,
    )
    return locked


def _locked_picking_lines(picking):
    lines = list(
        InventoryPickingLine.objects.select_for_update(of=("self",))
        .filter(picking=picking)
        .select_related("product", "location", "lot", "current_reservation")
        .order_by("pk")[: MAX_PICKING_LINES + 1]
    )
    if not lines:
        raise ValidationError("The Picking has no demand lines.")
    if len(lines) > MAX_PICKING_LINES:
        raise ValidationError(f"A Picking supports at most {MAX_PICKING_LINES} lines.")
    return lines


def _cancel_draft_picking_reservations(lines, actor, *, now=None):
    draft_reservations = [
        line.current_reservation
        for line in lines
        if line.current_reservation
        and line.current_reservation.status == InventoryReservation.Status.DRAFT
    ]
    if not draft_reservations:
        return 0
    now = now or timezone.now()
    for reservation in draft_reservations:
        reservation.status = InventoryReservation.Status.CANCELLED
        reservation.cancelled_by = actor
        reservation.cancelled_at = now
        reservation.updated_at = now
    InventoryReservation.objects.bulk_update(
        draft_reservations,
        ["status", "cancelled_by", "cancelled_at", "updated_at"],
        batch_size=MAX_RESERVATION_BATCH,
    )
    return len(draft_reservations)


@transaction.atomic
def confirm_inventory_picking(picking, actor):
    if actor is None:
        raise ValidationError("A user is required to confirm a Picking.")
    picking_id = getattr(picking, "pk", picking)
    locked = InventoryPicking.objects.select_for_update(of=("self",)).get(pk=picking_id)
    if locked.status != InventoryPicking.Status.DRAFT:
        raise ValidationError("Only Draft Pickings can be confirmed.")
    lines = _locked_picking_lines(locked)
    if any(line.reserved_quantity != ZERO or line.done_quantity != ZERO for line in lines):
        raise ValidationError("Draft Picking lines cannot already contain processed quantities.")
    now = timezone.now()
    locked.status = InventoryPicking.Status.CONFIRMED
    locked.confirmed_by = actor
    locked.confirmed_at = now
    locked.save(update_fields=["status", "confirmed_by", "confirmed_at", "updated_at"])
    return locked


@transaction.atomic
def check_inventory_picking_availability(picking, actor):
    if actor is None:
        raise ValidationError("A user is required to check Picking availability.")
    picking_id = getattr(picking, "pk", picking)
    locked = InventoryPicking.objects.select_for_update(of=("self",)).get(pk=picking_id)
    if locked.status not in {
        InventoryPicking.Status.CONFIRMED,
        InventoryPicking.Status.PARTIAL,
    }:
        raise ValidationError("Only Waiting or Partially Available Pickings can check availability.")
    lines = _locked_picking_lines(locked)
    active_statuses = {
        InventoryReservation.Status.RESERVED,
        InventoryReservation.Status.PARTIAL,
    }
    active_ids = [
        line.current_reservation_id
        for line in lines
        if line.current_reservation
        and line.current_reservation.status in active_statuses
    ]
    if active_ids:
        release_inventory_reservations_batch(active_ids, actor)
    _cancel_draft_picking_reservations(lines, actor)

    reservations = [
        InventoryReservation(
            company_id=locked.company_id,
            branch_id=locked.branch_id,
            warehouse_id=locked.warehouse_id,
            product_id=line.product_id,
            location_id=line.location_id,
            lot_id=line.lot_id,
            reference=f"{locked.reference}-L{line.pk}-{uuid4().hex[:6].upper()}",
            requested_quantity=line.requested_quantity,
            allow_partial=True,
            notes=f"Generated by Picking {locked.reference}.",
        )
        for line in lines
    ]
    InventoryReservation.objects.bulk_create(
        reservations,
        batch_size=MAX_RESERVATION_BATCH,
    )
    reservation_map = reserve_inventory_batch(reservations, actor, allow_zero=True)
    total_reserved = ZERO
    fully_reserved = True
    for line, reservation in zip(lines, reservations):
        reservation = reservation_map[reservation.pk]
        line.current_reservation_id = reservation.pk
        line.reserved_quantity = reservation.reserved_quantity
        line.done_quantity = min(line.done_quantity, line.reserved_quantity)
        line.updated_at = timezone.now()
        total_reserved += line.reserved_quantity
        if line.reserved_quantity != line.requested_quantity:
            fully_reserved = False
    InventoryPickingLine.objects.bulk_update(
        lines,
        ["current_reservation", "reserved_quantity", "done_quantity", "updated_at"],
        batch_size=MAX_PICKING_LINES,
    )
    now = timezone.now()
    if fully_reserved:
        locked.status = InventoryPicking.Status.READY
    elif total_reserved > ZERO:
        locked.status = InventoryPicking.Status.PARTIAL
    else:
        locked.status = InventoryPicking.Status.CONFIRMED
    locked.availability_checked_by = actor
    locked.availability_checked_at = now
    locked.save(
        update_fields=[
            "status",
            "availability_checked_by",
            "availability_checked_at",
            "updated_at",
        ]
    )
    return locked


@transaction.atomic
def unreserve_inventory_picking(picking, actor):
    if actor is None:
        raise ValidationError("A user is required to unreserve a Picking.")
    picking_id = getattr(picking, "pk", picking)
    locked = InventoryPicking.objects.select_for_update(of=("self",)).get(pk=picking_id)
    if locked.status not in {
        InventoryPicking.Status.PARTIAL,
        InventoryPicking.Status.READY,
    }:
        raise ValidationError("Only Partially Available or Ready Pickings can be unreserved.")
    lines = _locked_picking_lines(locked)
    _release_inventory_packing(locked, actor)
    active_ids = [
        line.current_reservation_id
        for line in lines
        if line.current_reservation
        and line.current_reservation.status
        in {InventoryReservation.Status.RESERVED, InventoryReservation.Status.PARTIAL}
    ]
    if active_ids:
        release_inventory_reservations_batch(active_ids, actor)
    _cancel_draft_picking_reservations(lines, actor)
    now = timezone.now()
    for line in lines:
        line.reserved_quantity = ZERO
        line.done_quantity = ZERO
        line.updated_at = now
    InventoryPickingLine.objects.bulk_update(
        lines,
        ["reserved_quantity", "done_quantity", "updated_at"],
        batch_size=MAX_PICKING_LINES,
    )
    locked.status = InventoryPicking.Status.CONFIRMED
    locked.save(update_fields=["status", "updated_at"])
    return locked


@transaction.atomic
def set_inventory_picking_done_quantities(picking, actor):
    if actor is None:
        raise ValidationError("A user is required to set Picking done quantities.")
    picking_id = getattr(picking, "pk", picking)
    locked = InventoryPicking.objects.select_for_update(of=("self",)).get(pk=picking_id)
    if locked.status not in {
        InventoryPicking.Status.PARTIAL,
        InventoryPicking.Status.READY,
    }:
        raise ValidationError("Done quantities require a Partially Available or Ready Picking.")
    lines = _locked_picking_lines(locked)
    now = timezone.now()
    for line in lines:
        line.done_quantity = line.reserved_quantity
        line.updated_at = now
    InventoryPickingLine.objects.bulk_update(
        lines,
        ["done_quantity", "updated_at"],
        batch_size=MAX_PICKING_LINES,
    )
    return locked


@transaction.atomic
def validate_inventory_picking(
    picking,
    actor,
    *,
    create_backorder=True,
    package_policy="preserve",
    route_policy="native",
):
    if actor is None:
        raise ValidationError("A user is required to validate a Picking.")
    if package_policy not in {"preserve", "require_packed", "skip"}:
        raise ValidationError("Unsupported package policy.")
    if route_policy not in {"native", "defer"}:
        raise ValidationError("Unsupported route policy.")
    picking_id = getattr(picking, "pk", picking)
    locked = InventoryPicking.objects.select_for_update(of=("self",)).get(pk=picking_id)
    if locked.status not in {
        InventoryPicking.Status.PARTIAL,
        InventoryPicking.Status.READY,
    }:
        raise ValidationError("Only Partially Available or Ready Pickings can be validated.")
    lines = _locked_picking_lines(locked)
    if not any(line.done_quantity > ZERO for line in lines):
        raise ValidationError("Set at least one done quantity before Validate.")
    for line in lines:
        if line.done_quantity != line.reserved_quantity:
            raise ValidationError(
                "Done quantity must match the reserved quantity; use Unreserve and "
                "Check Availability to change the allocation."
            )
    reservation_ids = [
        line.current_reservation_id
        for line in lines
        if line.done_quantity > ZERO and line.current_reservation_id
    ]
    if not reservation_ids:
        raise ValidationError("The Picking has no active reservations to consume.")
    consume_inventory_reservations_batch(reservation_ids, actor)
    InventoryPickingScanMove.objects.filter(
        picking=locked,
        status=InventoryPickingScanMove.Status.OPEN,
    ).update(
        status=InventoryPickingScanMove.Status.POSTED,
        updated_at=timezone.now(),
    )
    _cancel_draft_picking_reservations(lines, actor)
    if package_policy == "require_packed":
        _assert_inventory_picking_packed(locked)
    if package_policy != "skip":
        _dispatch_inventory_packages(locked, actor)

    backorder_lines = [
        line for line in lines if line.requested_quantity > line.done_quantity
    ]
    if backorder_lines and create_backorder:
        backorder = InventoryPicking.objects.create(
            company_id=locked.company_id,
            branch_id=locked.branch_id,
            warehouse_id=locked.warehouse_id,
            reference="",
            scheduled_date=locked.scheduled_date,
            responsible_id=locked.responsible_id,
            destination_name=locked.destination_name,
            destination_address=locked.destination_address,
            backorder_of=locked,
            notes=f"Backorder of {locked.reference}.",
        )
        InventoryPickingLine.objects.bulk_create(
            [
                InventoryPickingLine(
                    picking=backorder,
                    product_id=line.product_id,
                    location_id=line.location_id,
                    lot_id=line.lot_id,
                    requested_quantity=line.requested_quantity - line.done_quantity,
                )
                for line in backorder_lines
            ],
            batch_size=MAX_PICKING_LINES,
        )
    now = timezone.now()
    locked.status = InventoryPicking.Status.DONE
    locked.completed_by = actor
    locked.completed_at = now
    locked.save(
        update_fields=["status", "completed_by", "completed_at", "updated_at"]
    )
    return locked


@transaction.atomic
def cancel_inventory_picking(picking, actor):
    if actor is None:
        raise ValidationError("A user is required to cancel a Picking.")
    picking_id = getattr(picking, "pk", picking)
    locked = InventoryPicking.objects.select_for_update(of=("self",)).get(pk=picking_id)
    if locked.status not in {
        InventoryPicking.Status.DRAFT,
        InventoryPicking.Status.CONFIRMED,
        InventoryPicking.Status.PARTIAL,
        InventoryPicking.Status.READY,
    }:
        raise ValidationError("This Picking can no longer be cancelled.")
    lines = _locked_picking_lines(locked)
    _release_inventory_packing(locked, actor)
    active_ids = [
        line.current_reservation_id
        for line in lines
        if line.current_reservation
        and line.current_reservation.status
        in {InventoryReservation.Status.RESERVED, InventoryReservation.Status.PARTIAL}
    ]
    if active_ids:
        release_inventory_reservations_batch(active_ids, actor)
    _cancel_draft_picking_reservations(lines, actor)
    now = timezone.now()
    for line in lines:
        line.reserved_quantity = ZERO
        line.done_quantity = ZERO
        line.updated_at = now
    InventoryPickingLine.objects.bulk_update(
        lines,
        ["reserved_quantity", "done_quantity", "updated_at"],
        batch_size=MAX_PICKING_LINES,
    )
    locked.status = InventoryPicking.Status.CANCELLED
    InventoryPickingScanMove.objects.filter(
        picking=locked,
        status=InventoryPickingScanMove.Status.OPEN,
    ).update(
        status=InventoryPickingScanMove.Status.CANCELLED,
        updated_at=now,
    )
    locked.cancelled_by = actor
    locked.cancelled_at = now
    locked.save(
        update_fields=["status", "cancelled_by", "cancelled_at", "updated_at"]
    )
    return locked


@transaction.atomic
def reset_inventory_picking_to_draft(picking, actor):
    if actor is None:
        raise ValidationError("A user is required to reset a Picking.")
    picking_id = getattr(picking, "pk", picking)
    locked = InventoryPicking.objects.select_for_update(of=("self",)).get(pk=picking_id)
    if locked.status != InventoryPicking.Status.CANCELLED:
        raise ValidationError("Only Cancelled Pickings can be reset to Draft.")
    lines = _locked_picking_lines(locked)
    now = timezone.now()
    for line in lines:
        line.current_reservation_id = None
        line.reserved_quantity = ZERO
        line.done_quantity = ZERO
        line.updated_at = now
    InventoryPickingLine.objects.bulk_update(
        lines,
        ["current_reservation", "reserved_quantity", "done_quantity", "updated_at"],
        batch_size=MAX_PICKING_LINES,
    )
    locked.status = InventoryPicking.Status.DRAFT
    locked.confirmed_by = None
    locked.confirmed_at = None
    locked.availability_checked_by = None
    locked.availability_checked_at = None
    locked.cancelled_by = None
    locked.cancelled_at = None
    locked.save(
        update_fields=[
            "status",
            "confirmed_by",
            "confirmed_at",
            "availability_checked_by",
            "availability_checked_at",
            "cancelled_by",
            "cancelled_at",
            "updated_at",
        ]
    )
    return locked


def confirm_inventory_picking_action(instance, actor):
    return confirm_inventory_picking(instance.pk, actor)


def check_inventory_picking_availability_action(instance, actor):
    return check_inventory_picking_availability(instance.pk, actor)


def unreserve_inventory_picking_action(instance, actor):
    return unreserve_inventory_picking(instance.pk, actor)


def set_inventory_picking_done_quantities_action(instance, actor):
    return set_inventory_picking_done_quantities(instance.pk, actor)


def validate_inventory_picking_action(instance, actor):
    return validate_inventory_picking(instance.pk, actor)


def cancel_inventory_picking_action(instance, actor):
    return cancel_inventory_picking(instance.pk, actor)


def reset_inventory_picking_to_draft_action(instance, actor):
    return reset_inventory_picking_to_draft(instance.pk, actor)


def _require_bounded_reorder_rules(reorder_rules):
    rule_ids = sorted({rule.pk for rule in reorder_rules if rule.pk})
    if len(rule_ids) > MAX_REPLENISHMENT_RULE_BATCH:
        raise ValidationError(
            f"Inventory replenishment evaluation supports at most "
            f"{MAX_REPLENISHMENT_RULE_BATCH} rules per transaction."
        )
    if not rule_ids and reorder_rules:
        raise ValidationError("Every reorder rule must be saved before evaluation.")
    return rule_ids


@transaction.atomic
def evaluate_replenishment_rules(reorder_rules, *, as_of=None):
    """Refresh read-only replenishment snapshots with fixed-query aggregation."""
    supplied = list(reorder_rules)
    rule_ids = _require_bounded_reorder_rules(supplied)
    if not rule_ids:
        return 0
    rules = list(
        InventoryReorderRule.objects.select_for_update(of=("self",))
        .filter(pk__in=rule_ids)
        .select_related("product", "warehouse", "source_warehouse", "vendor")
        .order_by("pk")
    )
    if len(rules) != len(rule_ids):
        raise ValidationError("One or more reorder rules no longer exist.")

    pair_filter = Q(pk__in=[])
    for rule in rules:
        pair_filter |= Q(product_id=rule.product_id, warehouse_id=rule.warehouse_id)
    available_by_pair = {
        (row["product_id"], row["warehouse_id"]): row["available"] or ZERO
        # scale-guard: allow SG002 — grouped output is bounded by 250 validated rule pairs
        for row in InventoryStockBalance.objects.filter(pair_filter)
        .order_by()
        .values("product_id", "warehouse_id")
        .annotate(available=Sum("qty_available"))
    }
    snapshots = {
        row.rule_id: row
        for row in InventoryReplenishmentSnapshot.objects.select_for_update(of=("self",))
        .filter(rule_id__in=rule_ids)
        .order_by("rule_id")
    }

    evaluated_at = timezone.now()
    evaluation_date = as_of or timezone.localdate()
    due_count = 0
    new_snapshots = []
    changed_snapshots = []
    for rule in rules:
        available = available_by_pair.get((rule.product_id, rule.warehouse_id), ZERO)
        if not rule.active:
            status = InventoryReplenishmentSnapshot.Status.INACTIVE
            suggested = ZERO
        elif available <= rule.minimum_quantity:
            status = InventoryReplenishmentSnapshot.Status.DUE
            suggested = (
                rule.reorder_quantity
                if rule.reorder_quantity > ZERO
                else max(rule.maximum_quantity - available, ZERO)
            )
            due_count += 1
        else:
            status = InventoryReplenishmentSnapshot.Status.HEALTHY
            suggested = ZERO
        values = {
            "company_id": rule.company_id,
            "branch_id": rule.branch_id,
            "product_id": rule.product_id,
            "warehouse_id": rule.warehouse_id,
            "route": rule.route,
            "source_warehouse_id": rule.source_warehouse_id,
            "vendor_id": rule.vendor_id,
            "quantity_available": available,
            "minimum_quantity": rule.minimum_quantity,
            "maximum_quantity": rule.maximum_quantity,
            "suggested_quantity": suggested,
            "need_by_date": evaluation_date + timedelta(days=rule.lead_time_days),
            "status": status,
            "evaluated_at": evaluated_at,
        }
        snapshot = snapshots.get(rule.pk)
        if snapshot is None:
            new_snapshots.append(
                InventoryReplenishmentSnapshot(rule_id=rule.pk, **values)
            )
        else:
            for field_name, value in values.items():
                setattr(snapshot, field_name, value)
            snapshot.updated_at = evaluated_at
            changed_snapshots.append(snapshot)
    if new_snapshots:
        InventoryReplenishmentSnapshot.objects.bulk_create(
            new_snapshots,
            batch_size=MAX_REPLENISHMENT_RULE_BATCH,
        )
    if changed_snapshots:
        InventoryReplenishmentSnapshot.objects.bulk_update(
            changed_snapshots,
            [
                "company",
                "branch",
                "product",
                "warehouse",
                "route",
                "source_warehouse",
                "vendor",
                "quantity_available",
                "minimum_quantity",
                "maximum_quantity",
                "suggested_quantity",
                "need_by_date",
                "status",
                "evaluated_at",
                "updated_at",
            ],
            batch_size=MAX_REPLENISHMENT_RULE_BATCH,
        )
    _materialize_internal_replenishment_transfers(
        [*new_snapshots, *changed_snapshots],
        transfer_date=evaluation_date,
    )
    return due_count


@transaction.atomic
def _materialize_internal_replenishment_transfers(snapshots, *, transfer_date):
    """Create linked Draft transfers for due Internal snapshots in one batch."""
    snapshot_ids = sorted({snapshot.pk for snapshot in snapshots if snapshot.pk})
    if not snapshot_ids:
        return 0
    candidates = list(
        InventoryReplenishmentSnapshot.objects.select_for_update(of=("self",))
        .filter(
            pk__in=snapshot_ids,
            status=InventoryReplenishmentSnapshot.Status.DUE,
            route=InventoryReorderRule.Route.INTERNAL,
            inventory_transfer__isnull=True,
            suggested_quantity__gt=ZERO,
        )
        .select_related("product", "warehouse", "source_warehouse")
        .order_by("pk")[: MAX_REPLENISHMENT_RULE_BATCH + 1]
    )
    if len(candidates) > MAX_REPLENISHMENT_RULE_BATCH:
        raise ValidationError(
            f"Internal replenishment transfer creation supports at most "
            f"{MAX_REPLENISHMENT_RULE_BATCH} snapshots."
        )
    if not candidates:
        return 0
    transfers = []
    for snapshot in candidates:
        if snapshot.source_warehouse_id == snapshot.warehouse_id:
            raise ValidationError("Internal replenishment source and destination warehouses must differ.")
        if snapshot.source_warehouse.company_id != snapshot.company_id:
            raise ValidationError("Internal replenishment warehouses must use one company scope.")
        transfers.append(
            InventoryTransfer(
                company_id=snapshot.company_id,
                branch_id=snapshot.branch_id,
                reference=f"IT-REP-{transfer_date:%Y%m%d}-{uuid4().hex[:8].upper()}",
                source_warehouse_id=snapshot.source_warehouse_id,
                destination_warehouse_id=snapshot.warehouse_id,
                transfer_date=transfer_date,
                notes=f"Generated automatically from Inventory replenishment snapshot {snapshot.pk}.",
            )
        )
    # scale-guard: allow SG003 — complete Internal-route hand-off is bounded by
    # the validated 250-snapshot evaluation transaction.
    InventoryTransfer.objects.bulk_create(
        transfers,
        batch_size=MAX_REPLENISHMENT_RULE_BATCH,
    )
    InventoryTransferLine.objects.bulk_create(
        [
            InventoryTransferLine(
                transfer=transfer,
                product_id=snapshot.product_id,
                quantity=snapshot.suggested_quantity,
            )
            for snapshot, transfer in zip(candidates, transfers)
        ],
        batch_size=MAX_REPLENISHMENT_RULE_BATCH,
    )
    now = timezone.now()
    for snapshot, transfer in zip(candidates, transfers):
        snapshot.inventory_transfer_id = transfer.pk
        snapshot.updated_at = now
    InventoryReplenishmentSnapshot.objects.bulk_update(
        candidates,
        ["inventory_transfer", "updated_at"],
        batch_size=MAX_REPLENISHMENT_RULE_BATCH,
    )
    return len(transfers)


@transaction.atomic
def create_purchase_request_from_replenishment(snapshot, actor):
    """Create one idempotent Purchase Request for a due Buy snapshot.

    Inventory owns the replenishment decision; Purchase owns the resulting
    procurement document. The link is persisted on the snapshot so retries
    return the original request instead of creating duplicate demand.
    """
    from modules.purchase.models import PurchaseRequest, PurchaseRequestLine

    if not actor or not getattr(actor, "is_authenticated", False):
        raise ValidationError("A logged-in user is required to create a Purchase Request.")
    locked = (
        InventoryReplenishmentSnapshot.objects.select_for_update(of=("self",))
        .select_related("product", "warehouse", "vendor")
        .get(pk=snapshot.pk)
    )
    if locked.purchase_request_id:
        return locked
    if locked.status != InventoryReplenishmentSnapshot.Status.DUE:
        raise ValidationError("Only a due replenishment snapshot can create a Purchase Request.")
    if locked.route != InventoryReorderRule.Route.BUY:
        raise ValidationError("Only Buy replenishment snapshots can create a Purchase Request.")
    if locked.suggested_quantity <= ZERO:
        raise ValidationError("The replenishment snapshot has no positive suggested quantity.")

    suffix = uuid4().hex[:8].upper()
    vendor_note = (
        f" Suggested vendor: {locked.vendor.name}."
        if locked.vendor_id
        else " No vendor was configured on the reorder rule."
    )
    purchase_request = PurchaseRequest.objects.create(
        company_id=locked.company_id,
        number=f"PR-INV-{timezone.localdate():%Y%m%d}-{suffix}",
        requestor=actor,
        request_date=timezone.localdate(),
        required_date=locked.need_by_date,
        destination_warehouse_id=locked.warehouse_id,
        justification=(
            f"Inventory replenishment for {locked.product.sku} at "
            f"{locked.warehouse.code}."
        ),
        notes=(
            f"Generated from Inventory replenishment snapshot {locked.pk}."
            f"{vendor_note}"
        ),
        status=PurchaseRequest.Status.DRAFT,
    )
    PurchaseRequestLine.objects.create(
        request=purchase_request,
        product_id=locked.product_id,
        description=f"Replenish {locked.product.sku} - {locked.product.name}",
        quantity=locked.suggested_quantity,
        expected_date=locked.need_by_date,
        destination_warehouse_id=locked.warehouse_id,
        line_status=PurchaseRequestLine.Status.DRAFT,
    )
    locked.purchase_request_id = purchase_request.pk
    locked.updated_at = timezone.now()
    locked.save(update_fields=["purchase_request", "updated_at"])
    return locked


@transaction.atomic
def create_inventory_transfer_from_replenishment(snapshot, actor):
    """Create one native Inventory Transfer for a due Internal rule."""
    if not actor or not getattr(actor, "is_authenticated", False):
        raise ValidationError("A logged-in user is required to create an Inventory Transfer.")
    locked = (
        InventoryReplenishmentSnapshot.objects.select_for_update(of=("self",))
        .select_related("product", "warehouse", "source_warehouse")
        .get(pk=snapshot.pk)
    )
    if locked.inventory_transfer_id:
        return locked
    if locked.status != InventoryReplenishmentSnapshot.Status.DUE:
        raise ValidationError("Only a due replenishment snapshot can create an Inventory Transfer.")
    if locked.route != InventoryReorderRule.Route.INTERNAL:
        raise ValidationError("Only Internal replenishment snapshots can create an Inventory Transfer.")
    if not locked.source_warehouse_id:
        raise ValidationError("The Internal replenishment rule has no source warehouse.")
    if locked.suggested_quantity <= ZERO:
        raise ValidationError("The replenishment snapshot has no positive suggested quantity.")

    suffix = uuid4().hex[:8].upper()
    transfer = InventoryTransfer.objects.create(
        company_id=locked.company_id,
        branch_id=locked.branch_id,
        reference=f"IT-REP-{timezone.localdate():%Y%m%d}-{suffix}",
        source_warehouse_id=locked.source_warehouse_id,
        destination_warehouse_id=locked.warehouse_id,
        transfer_date=timezone.localdate(),
        notes=f"Generated from Inventory replenishment snapshot {locked.pk} by {actor}. ",
    )
    InventoryTransferLine.objects.create(
        transfer=transfer,
        product_id=locked.product_id,
        quantity=locked.suggested_quantity,
    )
    locked.inventory_transfer_id = transfer.pk
    locked.updated_at = timezone.now()
    locked.save(update_fields=["inventory_transfer", "updated_at"])
    return locked


def _locked_inventory_transfer_with_lines(transfer):
    transfer_id = getattr(transfer, "pk", transfer)
    locked = (
        InventoryTransfer.objects.select_for_update(of=("self",))
        .select_related("source_warehouse", "destination_warehouse")
        .get(pk=transfer_id)
    )
    lines = list(
        InventoryTransferLine.objects.select_for_update(of=("self",))
        .filter(transfer_id=locked.pk)
        .select_related("product")
        .order_by("pk")[: MAX_INVENTORY_TRANSFER_LINES + 1]
    )
    if len(lines) > MAX_INVENTORY_TRANSFER_LINES:
        raise ValidationError(
            f"Inventory Transfer supports at most {MAX_INVENTORY_TRANSFER_LINES} lines."
        )
    if not lines:
        raise ValidationError("Add at least one Inventory Transfer line.")
    if locked.source_warehouse_id == locked.destination_warehouse_id:
        raise ValidationError("Source and destination warehouses must differ.")
    if locked.source_warehouse.company_id != locked.destination_warehouse.company_id:
        raise ValidationError("Source and destination warehouses must belong to one company.")
    for line in lines:
        if line.quantity <= ZERO:
            raise ValidationError("Every transfer quantity must be greater than zero.")
        if line.product.company_id != locked.source_warehouse.company_id:
            raise ValidationError("Every transfer product must belong to the warehouse company.")
        if line.source_location_id and line.source_location.warehouse_id != locked.source_warehouse_id:
            raise ValidationError("Source location must belong to the source warehouse.")
        if line.destination_location_id and line.destination_location.warehouse_id != locked.destination_warehouse_id:
            raise ValidationError("Destination location must belong to the destination warehouse.")
        if line.lot_id and line.lot.product_id != line.product_id:
            raise ValidationError("Transfer lot must belong to the transfer product.")
        if line.ownership_type == InventoryStockBalance.OwnershipType.VENDOR and not line.owner_vendor_id:
            raise ValidationError("Vendor-owned transfer requires an owner vendor.")
        if line.ownership_type == InventoryStockBalance.OwnershipType.COMPANY and line.owner_vendor_id:
            raise ValidationError("Company-owned transfer cannot have an owner vendor.")
        if line.owner_vendor_id and line.owner_vendor.company_id != locked.source_warehouse.company_id:
            raise ValidationError("Transfer owner vendor must belong to the transfer company.")
    return locked, lines


@transaction.atomic
def ready_inventory_transfer(transfer, actor=None):
    locked, _lines = _locked_inventory_transfer_with_lines(transfer)
    if locked.status != InventoryTransfer.Status.DRAFT:
        raise ValidationError("Only a Draft Inventory Transfer can be marked Ready.")
    if getattr(locked, "approval_status", "approved") != "approved":
        raise ValidationError("Inventory Transfer must be approved before it can be marked Ready.")
    locked.status = InventoryTransfer.Status.READY
    locked.save(update_fields=["status", "updated_at"])
    return locked


@transaction.atomic
def dispatch_inventory_transfer(transfer, actor=None):
    locked, _lines = _locked_inventory_transfer_with_lines(transfer)
    if locked.status != InventoryTransfer.Status.READY:
        raise ValidationError("Only a Ready Inventory Transfer can be dispatched.")
    locked.status = InventoryTransfer.Status.IN_TRANSIT
    locked.save(update_fields=["status", "updated_at"])
    return locked


@transaction.atomic
def complete_inventory_transfer(transfer, actor):
    locked, lines = _locked_inventory_transfer_with_lines(transfer)
    if locked.status != InventoryTransfer.Status.IN_TRANSIT:
        raise ValidationError("Only an In Transit Inventory Transfer can be completed.")
    if actor is None:
        raise ValidationError("A user is required to post Inventory Transfers.")
    if any(line.source_stock_move_id or line.destination_stock_move_id for line in lines):
        raise ValidationError("This Inventory Transfer already has posted stock movements.")

    product_ids = sorted({line.product_id for line in lines})
    products = Product.objects.select_for_update().in_bulk(product_ids)
    requested = defaultdict(Decimal)
    for line in lines:
        requested[line.product_id] += line.quantity
    source_balances = {
        row["product_id"]: row["balance"] or ZERO
        for row in StockMove.objects.filter(
            company_id=locked.source_warehouse.company_id,
            warehouse_id=locked.source_warehouse_id,
            product_id__in=product_ids,
        )
        .order_by()
        .values("product_id")
        .annotate(
            balance=Sum(
                Case(
                    When(direction=StockMove.Direction.IN, then=F("quantity")),
                    default=-F("quantity"),
                    output_field=DecimalField(max_digits=18, decimal_places=3),
                )
            )
        )
    }
    for product_id, quantity in requested.items():
        available = source_balances.get(product_id, ZERO)
        if available < quantity:
            raise ValidationError(
                f"Insufficient stock for {products[product_id]} in "
                f"{locked.source_warehouse}. Available: {available}."
            )

    note = f"Inventory transfer {locked.reference}."
    stock_moves = []
    for line in lines:
        stock_moves.extend(
            [
                StockMove(
                    company_id=locked.source_warehouse.company_id,
                    product_id=line.product_id,
                    warehouse_id=locked.source_warehouse_id,
                    direction=StockMove.Direction.OUT,
                    quantity=line.quantity,
                    reference=locked.reference,
                    movement_date=locked.transfer_date,
                    note=note,
                    created_by=actor,
                ),
                StockMove(
                    company_id=locked.destination_warehouse.company_id,
                    product_id=line.product_id,
                    warehouse_id=locked.destination_warehouse_id,
                    direction=StockMove.Direction.IN,
                    quantity=line.quantity,
                    reference=locked.reference,
                    movement_date=locked.transfer_date,
                    note=note,
                    created_by=actor,
                ),
            ]
        )
    StockMove.objects.bulk_create(stock_moves, batch_size=MAX_INVENTORY_TRANSFER_LINES * 2)
    default_locations = ensure_default_internal_locations(
        [locked.source_warehouse_id, locked.destination_warehouse_id]
    )
    movement_details = []
    for index, line in enumerate(lines):
        movement_details.extend(
            [
                InventoryMovementDetail(
                    stock_move=stock_moves[index * 2],
                    location_id=(
                        line.source_location_id
                        or default_locations[locked.source_warehouse_id].pk
                    ),
                    lot_id=line.lot_id,
                    ownership_type=line.ownership_type,
                    owner_vendor_id=line.owner_vendor_id,
                ),
                InventoryMovementDetail(
                    stock_move=stock_moves[index * 2 + 1],
                    location_id=(
                        line.destination_location_id
                        or default_locations[locked.destination_warehouse_id].pk
                    ),
                    lot_id=line.lot_id,
                    ownership_type=line.ownership_type,
                    owner_vendor_id=line.owner_vendor_id,
                ),
            ]
        )
    InventoryMovementDetail.objects.bulk_create(
        movement_details,
        batch_size=MAX_INVENTORY_TRANSFER_LINES * 2,
    )
    apply_stock_moves_to_balances(stock_moves)
    now = timezone.now()
    for index, line in enumerate(lines):
        line.source_stock_move_id = stock_moves[index * 2].pk
        line.destination_stock_move_id = stock_moves[index * 2 + 1].pk
        line.updated_at = now
    InventoryTransferLine.objects.bulk_update(
        lines,
        ["source_stock_move", "destination_stock_move", "updated_at"],
        batch_size=MAX_INVENTORY_TRANSFER_LINES,
    )
    locked.status = InventoryTransfer.Status.DONE
    locked.save(update_fields=["status", "updated_at"])
    return locked


@transaction.atomic
def cancel_inventory_transfer(transfer, actor=None):
    transfer_id = getattr(transfer, "pk", transfer)
    locked = InventoryTransfer.objects.select_for_update().get(pk=transfer_id)
    if locked.status not in {InventoryTransfer.Status.DRAFT, InventoryTransfer.Status.READY}:
        raise ValidationError("Only a Draft or Ready Inventory Transfer can be cancelled.")
    locked.status = InventoryTransfer.Status.CANCELLED
    locked.save(update_fields=["status", "updated_at"])
    return locked


def submit_inventory_approval(target, actor=None):
    del actor
    if getattr(target, "status", None) != target.Status.DRAFT:
        raise ValidationError("Only Draft Inventory documents can be submitted for approval.")
    target.approval_status = target.ApprovalStatus.PENDING
    target.save(update_fields=["approval_status", "updated_at"])
    return target


def inventory_approval_lifecycle(target, action, actor=None, reason=""):
    del actor, reason
    if action == "reset" and target.approval_status == target.ApprovalStatus.REJECTED:
        target.approval_status = target.ApprovalStatus.APPROVED
        target.save(update_fields=["approval_status", "updated_at"])
        return target
    if action == "cancel" and target.status == target.Status.DRAFT:
        target.status = target.Status.CANCELLED
        target.save(update_fields=["status", "updated_at"])
        return target
    raise ValidationError("This Inventory document has no supported approval lifecycle action.")


def inventory_approval_result(target, action, actor=None, reason=""):
    del actor
    if target.approval_status != target.ApprovalStatus.PENDING:
        raise ValidationError("Only a pending Inventory approval can be decided.")
    if action == "approve":
        target.approval_status = target.ApprovalStatus.APPROVED
    elif action == "reject":
        target.approval_status = target.ApprovalStatus.REJECTED
        if hasattr(target, "notes") and reason:
            target.notes = f"{target.notes}\nRejected: {reason}".strip()
    else:
        raise ValidationError("Unsupported Inventory approval decision.")
    fields = ["approval_status", "updated_at"]
    if hasattr(target, "notes") and action == "reject":
        fields.append("notes")
    target.save(update_fields=fields)
    return target


@transaction.atomic
def create_inventory_route_execution(route_rule, *, product, quantity, actor, lot=None, notes=""):
    if actor is None:
        raise ValidationError("A user is required to create a route execution.")
    rule = InventoryRouteRule.objects.select_related(
        "warehouse", "source_location", "destination_location", "intermediate_location"
    ).get(pk=getattr(route_rule, "pk", route_rule))
    if not rule.active:
        raise ValidationError("Only active route rules can create executions.")
    if not rule.source_location_id or not rule.destination_location_id:
        raise ValidationError("Route rules require source and destination locations before execution.")
    execution = InventoryRouteExecution.objects.create(
        company_id=rule.company_id,
        branch_id=rule.warehouse.branch_id,
        warehouse_id=rule.warehouse_id,
        route_rule=rule,
        product=product,
        lot=lot,
        quantity=quantity,
        created_by=actor,
        notes=notes,
    )
    pairs = []
    if rule.route_type == InventoryRouteRule.RouteType.CROSS_DOCK and rule.intermediate_location_id:
        pairs = [
            ("cross_dock_in", rule.source_location, rule.intermediate_location),
            ("cross_dock_out", rule.intermediate_location, rule.destination_location),
        ]
    else:
        pairs = [(rule.route_type, rule.source_location, rule.destination_location)]
    InventoryRouteStep.objects.bulk_create(
        [
            InventoryRouteStep(
                execution=execution,
                sequence=(index + 1) * 10,
                step_type=step_type,
                source_location=source,
                destination_location=destination,
            )
            for index, (step_type, source, destination) in enumerate(pairs)
        ],
        batch_size=10,
    )
    return execution


@transaction.atomic
def start_inventory_route_execution(execution, actor=None):
    locked = InventoryRouteExecution.objects.select_for_update(of=("self",)).get(pk=getattr(execution, "pk", execution))
    if locked.approval_status != InventoryRouteExecution.ApprovalStatus.APPROVED:
        raise ValidationError("Route execution must be approved before starting.")
    if locked.status != InventoryRouteExecution.Status.DRAFT:
        raise ValidationError("Only Draft route executions can start.")
    if not locked.steps.exists():
        raise ValidationError("Route execution has no steps.")
    locked.status = InventoryRouteExecution.Status.IN_PROGRESS
    locked.save(update_fields=["status", "updated_at"])
    return locked


@transaction.atomic
def complete_inventory_route_step(execution, actor):
    if actor is None:
        raise ValidationError("A user is required to complete a route step.")
    locked = InventoryRouteExecution.objects.select_for_update(of=("self",)).select_related("product", "warehouse", "lot").get(pk=getattr(execution, "pk", execution))
    if locked.status != InventoryRouteExecution.Status.IN_PROGRESS:
        raise ValidationError("Only an In Progress route execution can complete a step.")
    step = (
        InventoryRouteStep.objects.select_for_update(of=("self",))
        .filter(execution_id=locked.pk, status=InventoryRouteStep.Status.PENDING)
        .select_related("source_location", "destination_location")
        .order_by("sequence", "pk")
        .first()
    )
    if step is None:
        raise ValidationError("No pending route step remains.")
    balance_query = InventoryStockBalance.objects.select_for_update(of=("self",)).filter(
        company_id=locked.company_id,
        warehouse_id=locked.warehouse_id,
        product_id=locked.product_id,
        location_id=step.source_location_id,
        lot_id=locked.lot_id,
        ownership_type=InventoryStockBalance.OwnershipType.COMPANY,
        owner_vendor__isnull=True,
    )
    balance = balance_query.first()
    if balance is None or balance.qty_available < locked.quantity:
        raise ValidationError("The route source location has insufficient available stock.")
    moves = [
        StockMove(
            company_id=locked.company_id,
            product_id=locked.product_id,
            warehouse_id=locked.warehouse_id,
            direction=StockMove.Direction.OUT,
            quantity=locked.quantity,
            reference=locked.reference,
            movement_date=timezone.localdate(),
            note=f"Route step {step.step_type} out.",
            created_by=actor,
        ),
        StockMove(
            company_id=locked.company_id,
            product_id=locked.product_id,
            warehouse_id=locked.warehouse_id,
            direction=StockMove.Direction.IN,
            quantity=locked.quantity,
            reference=locked.reference,
            movement_date=timezone.localdate(),
            note=f"Route step {step.step_type} in.",
            created_by=actor,
        ),
    ]
    StockMove.objects.bulk_create(moves, batch_size=2)
    InventoryMovementDetail.objects.bulk_create(
        [
            InventoryMovementDetail(stock_move=moves[0], location=step.source_location, lot=locked.lot),
            InventoryMovementDetail(stock_move=moves[1], location=step.destination_location, lot=locked.lot),
        ],
        batch_size=2,
    )
    apply_stock_moves_to_balances(moves)
    now = timezone.now()
    step.status = InventoryRouteStep.Status.DONE
    step.source_stock_move_id = moves[0].pk
    step.destination_stock_move_id = moves[1].pk
    step.completed_at = now
    step.updated_at = now
    step.save(update_fields=["status", "source_stock_move", "destination_stock_move", "completed_at", "updated_at"])
    if not InventoryRouteStep.objects.filter(execution_id=locked.pk, status=InventoryRouteStep.Status.PENDING).exists():
        locked.status = InventoryRouteExecution.Status.DONE
        locked.completed_by = actor
        locked.completed_at = now
        locked.save(update_fields=["status", "completed_by", "completed_at", "updated_at"])
    return locked


@transaction.atomic
def cancel_inventory_route_execution(execution, actor=None):
    locked = InventoryRouteExecution.objects.select_for_update(of=("self",)).get(pk=getattr(execution, "pk", execution))
    if locked.status not in {InventoryRouteExecution.Status.DRAFT, InventoryRouteExecution.Status.IN_PROGRESS}:
        raise ValidationError("Only Draft or In Progress route executions can be cancelled.")
    locked.status = InventoryRouteExecution.Status.CANCELLED
    locked.save(update_fields=["status", "updated_at"])
    locked.steps.filter(status=InventoryRouteStep.Status.PENDING).update(status=InventoryRouteStep.Status.CANCELLED, updated_at=timezone.now())
    return locked


@transaction.atomic
def post_inventory_vendor_receipt(receipt, actor):
    if actor is None:
        raise ValidationError("A user is required to post a vendor receipt.")
    locked = InventoryVendorReceipt.objects.select_for_update(of=("self",)).select_related("vendor", "product", "location").get(pk=getattr(receipt, "pk", receipt))
    if locked.status != InventoryVendorReceipt.Status.DRAFT:
        raise ValidationError("Only Draft vendor receipts can be posted.")
    move = StockMove.objects.bulk_create([
        StockMove(
            company_id=locked.company_id,
            product_id=locked.product_id,
            warehouse_id=locked.warehouse_id,
            direction=StockMove.Direction.IN,
            quantity=locked.quantity,
            reference=locked.reference,
            movement_date=locked.receipt_date,
            note=f"Vendor-owned receipt from {locked.vendor}.",
            created_by=actor,
        )
    ], batch_size=1)[0]
    InventoryMovementDetail.objects.create(
        stock_move=move,
        location=locked.location,
        lot=locked.lot,
        ownership_type=InventoryStockBalance.OwnershipType.VENDOR,
        owner_vendor=locked.vendor,
    )
    apply_stock_moves_to_balances([move])
    layer = InventoryCostLayer.objects.filter(stock_move_id=move.pk).first()
    if layer is not None:
        layer.unit_cost = locked.unit_cost
        layer.total_cost = locked.quantity * locked.unit_cost
        layer.remaining_quantity = locked.quantity
        layer.updated_at = timezone.now()
        layer.save(update_fields=["unit_cost", "total_cost", "remaining_quantity", "updated_at"])
        InventoryStockBalance.objects.filter(
            company_id=locked.company_id,
            warehouse_id=locked.warehouse_id,
            product_id=locked.product_id,
            location_id=locked.location_id,
            lot_id=locked.lot_id,
            ownership_type=InventoryStockBalance.OwnershipType.VENDOR,
            owner_vendor_id=locked.vendor_id,
        ).update(unit_cost=locked.unit_cost, updated_at=timezone.now())
    now = timezone.now()
    locked.status = InventoryVendorReceipt.Status.POSTED
    locked.stock_move_id = move.pk
    locked.posted_by = actor
    locked.posted_at = now
    locked.save(update_fields=["status", "stock_move", "posted_by", "posted_at", "updated_at"])
    return locked


@transaction.atomic
def reverse_inventory_vendor_receipt(receipt, actor):
    if actor is None:
        raise ValidationError("A user is required to reverse a vendor receipt.")
    locked = InventoryVendorReceipt.objects.select_for_update(of=("self",)).select_related("stock_move", "vendor", "location", "lot").get(pk=getattr(receipt, "pk", receipt))
    if locked.status != InventoryVendorReceipt.Status.POSTED or not locked.stock_move_id:
        raise ValidationError("Only a posted vendor receipt can be reversed.")
    move = StockMove.objects.bulk_create([
        StockMove(
            company_id=locked.company_id,
            product_id=locked.product_id,
            warehouse_id=locked.warehouse_id,
            direction=StockMove.Direction.OUT,
            quantity=locked.quantity,
            reference=f"REV-{locked.reference}"[:80],
            movement_date=timezone.localdate(),
            note=f"Reversal of vendor receipt {locked.reference}.",
            created_by=actor,
        )
    ], batch_size=1)[0]
    InventoryMovementDetail.objects.create(
        stock_move=move,
        location=locked.location,
        lot=locked.lot,
        ownership_type=InventoryStockBalance.OwnershipType.VENDOR,
        owner_vendor=locked.vendor,
    )
    apply_stock_moves_to_balances([move])
    locked.status = InventoryVendorReceipt.Status.REVERSED
    locked.save(update_fields=["status", "updated_at"])
    return locked
