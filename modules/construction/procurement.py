"""Construction-owned Purchase allocation and receiving bridge.

The bridge keeps Construction metrics rebuildable from its allocation rows.  It
does not duplicate Purchase budget ledger rows; Purchase remains the owner of
the product-budget reservation/commitment ledger.
"""

from collections import defaultdict
from decimal import Decimal

from django.core.exceptions import ValidationError
from django.db import transaction
from django.utils import timezone

from modules.purchase.models import (
    PurchaseOrder,
    PurchaseOrderLinePricingProvenance,
    PurchaseRequest,
    PurchaseRequestLine,
)

from .models import (
    ConstructionCostSheetItem,
    ConstructionCostSheetResource,
    ConstructionMaterialDemand,
    ConstructionMaterialDemandLine,
    ConstructionProcurementLine,
)


ZERO = Decimal("0")
ACTIVE_REQUEST_STATUSES = frozenset(
    {
        PurchaseRequest.Status.APPROVED,
        PurchaseRequest.Status.PARTIALLY_APPROVED,
        PurchaseRequest.Status.PARTIALLY_RFQ,
        PurchaseRequest.Status.RFQ,
        PurchaseRequest.Status.PARTIALLY_ORDERED,
        PurchaseRequest.Status.FULLY_ORDERED,
        PurchaseRequest.Status.IN_PROGRESS,
    }
)
ACTIVE_ORDER_STATUSES = frozenset(
    {
        PurchaseOrder.Status.WAITING_APPROVAL,
        PurchaseOrder.Status.CONFIRMED,
        PurchaseOrder.Status.COMPLETED,
        PurchaseOrder.Status.CLOSED,
    }
)
MAX_CONSTRUCTION_LINES = 500


def _money(value):
    return Decimal(str(value or 0)).quantize(Decimal("0.01"))


def _bounded(rows, label):
    rows = list(rows)
    if len(rows) > MAX_CONSTRUCTION_LINES:
        raise ValidationError(f"{label} exceeds the {MAX_CONSTRUCTION_LINES}-line construction limit.")
    return rows


def _quantity(value):
    return Decimal(str(value or 0)).quantize(Decimal("0.001"))


def _request_is_active(request):
    return bool(request and request.status in ACTIVE_REQUEST_STATUSES)


def _order_is_active(order):
    return bool(order and order.status in ACTIVE_ORDER_STATUSES)


def _resource_for_demand_line(demand_line):
    if demand_line.cost_sheet_resource_id:
        return demand_line.cost_sheet_resource
    candidates = list(
        ConstructionCostSheetResource.objects.filter(
            cost_sheet_item__cost_sheet__project_id=demand_line.demand.project_id,
            product_id=demand_line.product_id,
        ).select_related("cost_sheet_item__cost_sheet")[:2]
    )
    if len(candidates) > 1:
        raise ValidationError(
            f"Select a Cost Sheet Resource for {demand_line.product}; more than one project resource matches."
        )
    return candidates[0] if candidates else None


def _sync_resource_and_item_totals(resource_totals, item_totals, cost_sheet_totals):
    resources = list(
        ConstructionCostSheetResource.objects.select_for_update(of=("self",))
        .filter(pk__in=resource_totals)
        .select_related("cost_sheet_item")
    )
    items = list(
        ConstructionCostSheetItem.objects.select_for_update(of=("self",)).filter(pk__in=item_totals)
    )
    now = timezone.now()
    for resource in resources:
        totals = resource_totals[resource.pk]
        budget_quantity = _quantity(resource.quantity)
        budget_amount = _money(resource.revised_cost)
        resource.reserved_quantity = totals["reserved_quantity"]
        resource.procurement_reserved_quantity = totals["reserved_quantity"]
        resource.procurement_reserved_amount = totals["reserved_amount"]
        resource.procurement_committed_quantity = totals["committed_quantity"]
        resource.procurement_committed_amount = totals["committed_amount"]
        resource.procurement_quantity_compatible = True
        resource.updated_at = now
    for item in items:
        totals = item_totals[item.pk]
        budget_quantity = _quantity(item.quantity + item.quantity_adjustment)
        budget_amount = _money(item.revised_cost)
        item.procurement_reserved_quantity = totals["reserved_quantity"]
        item.procurement_reserved_amount = totals["reserved_amount"]
        item.procurement_committed_quantity = totals["committed_quantity"]
        item.procurement_committed_amount = totals["committed_amount"]
        item.procurement_remaining_quantity = budget_quantity - totals["reserved_quantity"] - totals["committed_quantity"]
        item.procurement_remaining_amount = budget_amount - totals["reserved_amount"] - totals["committed_amount"]
        item.procurement_quantity_compatible = True
        item.updated_at = now

    if resources:
        for resource in resources:
            totals = resource_totals[resource.pk]
            resource.procurement_remaining_quantity = _quantity(
                resource.quantity - totals["reserved_quantity"] - totals["committed_quantity"]
            )
            resource.procurement_remaining_amount = _money(
                resource.revised_cost - totals["reserved_amount"] - totals["committed_amount"]
            )
        ConstructionCostSheetResource.objects.bulk_update(
            resources,
            [
                "reserved_quantity",
                "procurement_reserved_quantity",
                "procurement_reserved_amount",
                "procurement_committed_quantity",
                "procurement_committed_amount",
                "procurement_remaining_quantity",
                "procurement_remaining_amount",
                "procurement_quantity_compatible",
                "updated_at",
            ],
            batch_size=500,
        )
    if items:
        ConstructionCostSheetItem.objects.bulk_update(
            items,
            [
                "procurement_reserved_quantity",
                "procurement_reserved_amount",
                "procurement_committed_quantity",
                "procurement_committed_amount",
                "procurement_remaining_quantity",
                "procurement_remaining_amount",
                "procurement_quantity_compatible",
                "updated_at",
            ],
            batch_size=500,
        )


@transaction.atomic
def sync_construction_procurement_metrics(*, resource_ids=None, item_ids=None):
    """Rebuild Construction reservation/commitment/delivery metrics idempotently."""

    allocation_qs = ConstructionProcurementLine.objects.select_for_update(of=("self",)).select_related(
        "project",
        "cost_sheet",
        "cost_sheet_item",
        "cost_sheet_resource",
        "purchase_request_line__request",
        "purchase_order_line__order",
    )
    affected_cost_sheet_ids = set()
    if resource_ids:
        affected_cost_sheet_ids.update(
            ConstructionProcurementLine.objects.filter(
                cost_sheet_resource_id__in=list(resource_ids)
            ).values_list("cost_sheet_id", flat=True)
        )
    elif item_ids:
        affected_cost_sheet_ids.update(
            ConstructionProcurementLine.objects.filter(
                cost_sheet_item_id__in=list(item_ids)
            ).values_list("cost_sheet_id", flat=True)
        )
    if affected_cost_sheet_ids:
        allocation_qs = allocation_qs.filter(cost_sheet_id__in=affected_cost_sheet_ids)
    allocations = list(allocation_qs)
    if not allocations:
        return 0

    resource_totals = defaultdict(lambda: {"reserved_quantity": ZERO, "reserved_amount": ZERO, "committed_quantity": ZERO, "committed_amount": ZERO})
    item_totals = defaultdict(lambda: {"reserved_quantity": ZERO, "reserved_amount": ZERO, "committed_quantity": ZERO, "committed_amount": ZERO})
    cost_sheet_totals = defaultdict(lambda: ZERO)
    demand_totals = defaultdict(lambda: {"allocated_quantity": ZERO, "delivered_quantity": ZERO})

    for allocation in allocations:
        request_line = allocation.purchase_request_line
        order_line = allocation.purchase_order_line
        request = request_line.request if request_line else None
        order = order_line.order if order_line else None
        ordered_quantity = _quantity(order_line.quantity) if _order_is_active(order) else ZERO
        ordered_rate = _money(order_line.unit_price) if _order_is_active(order) else _money(
            request_line.estimated_unit_price if request_line else allocation.unit_rate
        )
        approved_quantity = _quantity(request_line.approval_base_quantity) if request_line else ZERO
        reserved_quantity = max(approved_quantity - ordered_quantity, ZERO) if _request_is_active(request) else ZERO
        received_quantity = _quantity(order_line.received_quantity) if _order_is_active(order) else ZERO
        rate = ordered_rate or _money(allocation.unit_rate)
        reserved_amount = _money(reserved_quantity * rate)
        committed_amount = _money(ordered_quantity * rate)

        allocation.reserved_quantity = reserved_quantity
        allocation.ordered_quantity = ordered_quantity
        allocation.received_quantity = received_quantity
        allocation.unit_rate = rate
        allocation.updated_at = timezone.now()
        resource_totals[allocation.cost_sheet_resource_id]["reserved_quantity"] += reserved_quantity
        resource_totals[allocation.cost_sheet_resource_id]["reserved_amount"] += reserved_amount
        resource_totals[allocation.cost_sheet_resource_id]["committed_quantity"] += ordered_quantity
        resource_totals[allocation.cost_sheet_resource_id]["committed_amount"] += committed_amount
        item_totals[allocation.cost_sheet_item_id]["reserved_quantity"] += reserved_quantity
        item_totals[allocation.cost_sheet_item_id]["reserved_amount"] += reserved_amount
        item_totals[allocation.cost_sheet_item_id]["committed_quantity"] += ordered_quantity
        item_totals[allocation.cost_sheet_item_id]["committed_amount"] += committed_amount
        cost_sheet_totals[allocation.cost_sheet_id] += committed_amount
        if request_line:
            demand_totals[request_line.pk]["allocated_quantity"] += reserved_quantity + ordered_quantity
            demand_totals[request_line.pk]["delivered_quantity"] += received_quantity

    ConstructionProcurementLine.objects.bulk_update(
        allocations,
        ["reserved_quantity", "ordered_quantity", "received_quantity", "unit_rate", "updated_at"],
        batch_size=500,
    )
    _sync_resource_and_item_totals(resource_totals, item_totals, cost_sheet_totals)
    if cost_sheet_totals:
        from .models import ConstructionCostSheet

        sheets = list(ConstructionCostSheet.objects.select_for_update(of=("self",)).filter(pk__in=cost_sheet_totals))
        for sheet in sheets:
            sheet.committed_amount = _money(cost_sheet_totals[sheet.pk])
            sheet.updated_at = timezone.now()
        ConstructionCostSheet.objects.bulk_update(sheets, ["committed_amount", "updated_at"], batch_size=500)
    if demand_totals:
        demand_lines = list(
            ConstructionMaterialDemandLine.objects.select_for_update(of=("self",)).filter(purchase_request_line_id__in=demand_totals)
        )
        for demand_line in demand_lines:
            totals = demand_totals[demand_line.purchase_request_line_id]
            demand_line.allocated_quantity = totals["allocated_quantity"]
            demand_line.delivered_quantity = totals["delivered_quantity"]
            demand_line.updated_at = timezone.now()
        ConstructionMaterialDemandLine.objects.bulk_update(
            demand_lines, ["allocated_quantity", "delivered_quantity", "updated_at"], batch_size=500
        )
    return len(allocations)


def ensure_construction_allocation(request_line, resource, *, budget_decision="allow"):
    if not resource:
        return None
    allocation = (
        ConstructionProcurementLine.objects.filter(purchase_request_line=request_line).order_by("pk").first()
    )
    defaults = {
        "project_id": resource.cost_sheet_item.cost_sheet.project_id,
        "cost_sheet_id": resource.cost_sheet_item.cost_sheet_id,
        "cost_sheet_item_id": resource.cost_sheet_item_id,
        "cost_sheet_resource_id": resource.pk,
    }
    if allocation is None:
        allocation = ConstructionProcurementLine.objects.create(
            purchase_request_line=request_line,
            reserved_quantity=ZERO,
            ordered_quantity=ZERO,
            received_quantity=ZERO,
            unit_rate=_money(request_line.estimated_unit_price or resource.unit_rate),
            budget_decision=budget_decision,
            **defaults,
        )
    else:
        allocation.budget_decision = budget_decision
        allocation.unit_rate = _money(request_line.estimated_unit_price or resource.unit_rate)
        allocation.save(update_fields=["budget_decision", "unit_rate", "updated_at"])
    return allocation


@transaction.atomic
def sync_construction_purchase_order_allocations(order):
    """Attach PO lines to their Construction PR allocation and rebuild metrics."""

    provenances = _bounded(
        PurchaseOrderLinePricingProvenance.objects.filter(order_line__order_id=order.pk)
        .select_related("order_line", "purchase_request_line")
        .order_by("pk")[: MAX_CONSTRUCTION_LINES + 1],
        "Purchase Order pricing provenance",
    )
    request_line_ids = sorted(
        {provenance.purchase_request_line_id for provenance in provenances if provenance.purchase_request_line_id}
    )
    allocations_by_request_line = {}
    if request_line_ids:
        allocations = _bounded(
            ConstructionProcurementLine.objects.filter(
                purchase_request_line_id__in=request_line_ids
            )
            .select_related("cost_sheet_resource", "cost_sheet_item")
            .order_by("purchase_request_line_id", "pk")[: MAX_CONSTRUCTION_LINES + 1],
            "Construction Purchase Order allocations",
        )
        for allocation in allocations:
            allocations_by_request_line.setdefault(allocation.purchase_request_line_id, allocation)

    touched_resources = set()
    touched_items = set()
    changed_allocations = []
    now = timezone.now()
    for provenance in provenances:
        if not provenance.purchase_request_line_id:
            continue
        allocation = allocations_by_request_line.get(provenance.purchase_request_line_id)
        if allocation is None:
            continue
        if allocation.purchase_order_line_id and allocation.purchase_order_line_id != provenance.order_line_id:
            raise ValidationError("A Construction PR line cannot be split across PO lines in this adapted bridge.")
        allocation.purchase_order_line_id = provenance.order_line_id
        allocation.updated_at = now
        changed_allocations.append(allocation)
        touched_resources.add(allocation.cost_sheet_resource_id)
        touched_items.add(allocation.cost_sheet_item_id)
    if changed_allocations:
        ConstructionProcurementLine.objects.bulk_update(
            changed_allocations,
            ["purchase_order_line", "updated_at"],
            batch_size=MAX_CONSTRUCTION_LINES,
        )
    if touched_resources or touched_items:
        sync_construction_procurement_metrics(
            resource_ids=touched_resources or None,
            item_ids=None if touched_resources else touched_items,
        )
    return order


@transaction.atomic
def sync_construction_purchase_request_allocations(request):
    allocation_rows = _bounded(
        ConstructionProcurementLine.objects.filter(
            purchase_request_line__request_id=request.pk,
        ).values_list("cost_sheet_resource_id", "cost_sheet_item_id").order_by("pk")[: MAX_CONSTRUCTION_LINES + 1],
        "Construction Purchase Request allocations",
    )
    resource_ids = {resource_id for resource_id, _item_id in allocation_rows if resource_id}
    item_ids = {item_id for _resource_id, item_id in allocation_rows if item_id}
    if resource_ids:
        return sync_construction_procurement_metrics(resource_ids=resource_ids)
    if item_ids:
        return sync_construction_procurement_metrics(item_ids=item_ids)
    return 0


@transaction.atomic
def create_construction_purchase_request(demand_id, user):
    """Create or reconcile one PR from a material demand, including allocations."""

    demand = ConstructionMaterialDemand.objects.select_for_update().select_related("project__company").get(pk=demand_id)
    demand_lines = _bounded(
        demand.lines.select_for_update(of=("self",))
        .select_related("product", "cost_sheet_resource", "purchase_request_line")
        .order_by("pk")[: MAX_CONSTRUCTION_LINES + 1],
        "Construction Material Demand",
    )
    if not demand_lines:
        raise ValidationError("Add at least one material demand line.")
    request, created = PurchaseRequest.objects.get_or_create(
        company=demand.project.company,
        number=f"CST-PR-{demand.pk}",
        defaults={
            "requestor": user,
            "request_date": demand.request_date,
            "required_date": demand.required_date,
            "destination_warehouse": demand.warehouse,
            "justification": f"Construction material demand {demand.number}",
            "notes": demand.notes,
        },
    )
    if not created and request.status not in {PurchaseRequest.Status.DRAFT, PurchaseRequest.Status.REJECTED}:
        linked_quantities = dict(request.lines.values_list("construction_material_demand_lines__pk", "quantity"))
        for demand_line in demand_lines:
            if demand_line.pk in linked_quantities and linked_quantities[demand_line.pk] != demand_line.requested_quantity:
                raise ValidationError("An approved Construction Purchase Request cannot be resized from its demand.")

    resolved_request_lines = {}
    lookup_by_key = {}
    for demand_line in demand_lines:
        request_line = demand_line.purchase_request_line
        if request_line and request_line.request_id == request.pk:
            resolved_request_lines[demand_line.pk] = request_line
            continue
        description = demand_line.description or demand_line.product.name
        lookup_by_key.setdefault((demand_line.product_id, description), demand_line)

    if lookup_by_key:
        existing_lines = _bounded(
            PurchaseRequestLine.objects.filter(
                request_id=request.pk,
                product_id__in=sorted({product_id for product_id, _description in lookup_by_key}),
                description__in=sorted({description for _product_id, description in lookup_by_key}),
            ).order_by("product_id", "pk")[: MAX_CONSTRUCTION_LINES + 1],
            "Construction Purchase Request lines",
        )
        existing_by_key = {}
        for request_line in existing_lines:
            existing_by_key.setdefault((request_line.product_id, request_line.description), request_line)
        new_keys = [key for key in lookup_by_key if key not in existing_by_key]
        new_request_lines = [
            PurchaseRequestLine(
                request=request,
                product_id=product_id,
                description=description,
                quantity=lookup_by_key[(product_id, description)].requested_quantity,
                estimated_unit_price=lookup_by_key[(product_id, description)].product.purchase_price,
                destination_warehouse=demand.warehouse,
            )
            for product_id, description in new_keys
        ]
        if new_request_lines:
            PurchaseRequestLine.objects.bulk_create(
                new_request_lines,
                batch_size=MAX_CONSTRUCTION_LINES,
            )
            existing_by_key.update(zip(new_keys, new_request_lines))
        for demand_line in demand_lines:
            if demand_line.pk in resolved_request_lines:
                continue
            description = demand_line.description or demand_line.product.name
            resolved_request_lines[demand_line.pk] = existing_by_key[(demand_line.product_id, description)]

    request_lines = []
    for demand_line in demand_lines:
        request_line = resolved_request_lines[demand_line.pk]
        if request.status in {PurchaseRequest.Status.DRAFT, PurchaseRequest.Status.REJECTED}:
            request_line.quantity = demand_line.requested_quantity
            request_line.estimated_unit_price = demand_line.product.purchase_price
            request_line.destination_warehouse = demand.warehouse
            request_line.save(update_fields=["quantity", "estimated_unit_price", "destination_warehouse", "updated_at"])
        demand_line.purchase_request_line_id = request_line.pk
        demand_line.save(update_fields=["purchase_request_line", "updated_at"])
        request_lines.append(request_line)

        resource = _resource_for_demand_line(demand_line)
        if resource:
            from .services import procurement_budget_decision

            decision, _snapshot, _digest = procurement_budget_decision(
                resource, demand_line.requested_quantity, request_line.estimated_unit_price or resource.unit_rate
            )
            if decision == "block":
                raise ValidationError(f"Construction budget blocks {demand_line.product} for this Purchase Request.")
            demand_line.cost_sheet_resource_id = resource.pk
            demand_line.save(update_fields=["cost_sheet_resource", "updated_at"])
            ensure_construction_allocation(request_line, resource, budget_decision=decision)

    final_allocations = _bounded(
        ConstructionProcurementLine.objects.filter(purchase_request_line__in=request_lines)
        .order_by("pk")[: MAX_CONSTRUCTION_LINES + 1],
        "Construction Purchase Request allocations",
    )
    sync_construction_procurement_metrics(
        resource_ids={line.cost_sheet_resource_id for line in final_allocations if line.cost_sheet_resource_id}
    )
    return request
