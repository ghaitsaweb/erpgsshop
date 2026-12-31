"""Pick/Pack/Delivery shipment-chain services."""

from collections import defaultdict

from django.core.exceptions import ValidationError
from django.db import transaction
from django.utils import timezone

from .models import InventoryPicking, InventoryShipmentChain, InventoryShipmentChainLine


MAX_CHAIN_LINES = 500


def _require_actor(actor):
    if actor is None or not getattr(actor, "is_authenticated", False):
        raise ValidationError("An authenticated operator is required for shipment chains.")


def _locked_pickings(picking_ids):
    try:
        ids = sorted({int(value) for value in picking_ids if value not in (None, "")})
    except (TypeError, ValueError) as exc:
        raise ValidationError("Shipment-chain Picking IDs must be integers.") from exc
    if len(ids) not in {2, 3}:
        raise ValidationError("A shipment chain requires Pick and Pack, plus an optional Delivery Picking.")
    rows = list(
        InventoryPicking.objects.select_for_update(of=("self",))
        .filter(pk__in=ids)
        .select_related("warehouse", "branch")
        .order_by("pk")
    )
    if len(rows) != len(ids):
        raise ValidationError("One or more shipment-chain Pickings were not found.")
    if any(row.status in {InventoryPicking.Status.CANCELLED, InventoryPicking.Status.DONE} for row in rows):
        raise ValidationError("Cancelled or Done Pickings cannot enter a new shipment chain.")
    first = rows[0]
    if any(row.company_id != first.company_id or row.warehouse_id != first.warehouse_id for row in rows[1:]):
        raise ValidationError("All shipment-chain Pickings must share company and warehouse.")
    return {row.pk: row for row in rows}


def _line_candidates(picking):
    return list(
        picking.lines.select_related("product", "lot", "location")
        .order_by("product_id", "lot_id", "pk")
    )


def _pair_lines(chain, source_picking, target_picking, sequence):
    source_lines = _line_candidates(source_picking)
    target_lines = _line_candidates(target_picking)
    if not source_lines or not target_lines:
        raise ValidationError("Every shipment-chain stage must contain demand lines.")

    remaining = {line.pk: line.requested_quantity for line in source_lines}
    source_by_key = defaultdict(list)
    for line in source_lines:
        source_by_key[(line.product_id, line.lot_id)].append(line)

    created = []
    for target_line in target_lines:
        need = target_line.requested_quantity
        candidates = source_by_key.get((target_line.product_id, target_line.lot_id), [])
        for source_line in candidates:
            available = remaining[source_line.pk]
            if available <= 0:
                continue
            quantity = min(available, need)
            created.append(
                InventoryShipmentChainLine(
                    chain=chain,
                    sequence=sequence,
                    source_picking=source_picking,
                    source_line=source_line,
                    target_picking=target_picking,
                    target_line=target_line,
                    product_id=target_line.product_id,
                    quantity=quantity,
                    source_location_id=source_line.location_id,
                )
            )
            remaining[source_line.pk] -= quantity
            need -= quantity
            if need <= 0:
                break
        if need > 0:
            raise ValidationError(
                f"Shipment chain target demand for {target_line.product} exceeds the previous stage."
            )
    if len(created) > MAX_CHAIN_LINES:
        raise ValidationError(f"A shipment chain supports at most {MAX_CHAIN_LINES} demand links.")
    InventoryShipmentChainLine.objects.bulk_create(created, batch_size=MAX_CHAIN_LINES)
    return len(created)


@transaction.atomic
def create_inventory_shipment_chain(
    *,
    source_picking,
    packing_picking,
    delivery_picking=None,
    actor,
    chain_version=InventoryShipmentChain.ChainVersion.V2,
    reference="",
    responsible=None,
):
    _require_actor(actor)
    picking_ids = [
        getattr(source_picking, "pk", source_picking),
        getattr(packing_picking, "pk", packing_picking),
    ]
    if delivery_picking not in (None, ""):
        picking_ids.append(getattr(delivery_picking, "pk", delivery_picking))
    locked = _locked_pickings(picking_ids)
    source = locked[int(picking_ids[0])]
    packing = locked[int(picking_ids[1])]
    delivery = locked[int(picking_ids[2])] if len(picking_ids) == 3 else None
    if chain_version == InventoryShipmentChain.ChainVersion.V2 and delivery is None:
        raise ValidationError("Version v2 requires Pick, Pack, and Delivery Pickings.")
    if chain_version == InventoryShipmentChain.ChainVersion.V1 and delivery is not None:
        raise ValidationError("Version v1 supports only Pick and Pack Pickings.")

    chain = InventoryShipmentChain(
        company_id=source.company_id,
        branch_id=source.branch_id,
        warehouse_id=source.warehouse_id,
        reference=reference,
        chain_version=chain_version,
        source_picking=source,
        packing_picking=packing,
        delivery_picking=delivery,
        responsible=responsible or actor,
    )
    chain.save()
    _pair_lines(chain, source, packing, 1)
    if delivery is not None:
        _pair_lines(chain, packing, delivery, 2)
    chain.status = InventoryShipmentChain.Status.READY
    chain.save(update_fields=["status", "updated_at"])
    return chain


def _chain_pickings(chain):
    result = [chain.source_picking, chain.packing_picking]
    if chain.delivery_picking_id:
        result.append(chain.delivery_picking)
    return result


@transaction.atomic
def start_inventory_shipment_chain(chain, actor):
    _require_actor(actor)
    locked = InventoryShipmentChain.objects.select_for_update(of=("self",)).get(pk=getattr(chain, "pk", chain))
    if locked.status != InventoryShipmentChain.Status.READY:
        raise ValidationError("Only Ready shipment chains can be started.")
    if not locked.lines.exists():
        raise ValidationError("A shipment chain must have demand links before it starts.")
    if any(picking.status in {InventoryPicking.Status.CANCELLED, InventoryPicking.Status.DONE} for picking in _chain_pickings(locked)):
        raise ValidationError("A shipment chain cannot start with a cancelled or completed stage.")
    locked.status = InventoryShipmentChain.Status.IN_PROGRESS
    locked.started_at = timezone.now()
    locked.save(update_fields=["status", "started_at", "updated_at"])
    return locked


@transaction.atomic
def refresh_inventory_shipment_chain(chain, actor=None):
    if actor is not None:
        _require_actor(actor)
    locked = InventoryShipmentChain.objects.select_for_update(of=("self",)).get(pk=getattr(chain, "pk", chain))
    stages = _chain_pickings(locked)
    statuses = {stage.status for stage in stages}
    if InventoryPicking.Status.CANCELLED in statuses:
        locked.status = InventoryShipmentChain.Status.CANCELLED
        locked.cancelled_at = locked.cancelled_at or timezone.now()
        locked.save(update_fields=["status", "cancelled_at", "updated_at"])
    elif all(stage.status == InventoryPicking.Status.DONE for stage in stages):
        locked.status = InventoryShipmentChain.Status.DONE
        locked.completed_at = locked.completed_at or timezone.now()
        locked.save(update_fields=["status", "completed_at", "updated_at"])
    elif locked.status == InventoryShipmentChain.Status.READY and len(statuses - {InventoryPicking.Status.DRAFT}) > 0:
        locked.status = InventoryShipmentChain.Status.IN_PROGRESS
        locked.started_at = locked.started_at or timezone.now()
        locked.save(update_fields=["status", "started_at", "updated_at"])
    return locked


@transaction.atomic
def cancel_inventory_shipment_chain(chain, actor):
    _require_actor(actor)
    locked = InventoryShipmentChain.objects.select_for_update(of=("self",)).get(pk=getattr(chain, "pk", chain))
    if locked.status not in {InventoryShipmentChain.Status.DRAFT, InventoryShipmentChain.Status.READY, InventoryShipmentChain.Status.IN_PROGRESS}:
        raise ValidationError("This shipment chain can no longer be cancelled.")
    if any(picking.status == InventoryPicking.Status.DONE for picking in _chain_pickings(locked)):
        raise ValidationError("A shipment chain with a completed stage cannot be cancelled.")
    locked.status = InventoryShipmentChain.Status.CANCELLED
    locked.cancelled_at = timezone.now()
    locked.save(update_fields=["status", "cancelled_at", "updated_at"])
    return locked

