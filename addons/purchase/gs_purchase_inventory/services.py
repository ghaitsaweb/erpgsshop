"""Purchase stock-check services mirroring HMX ``core_purchase_inventory``.

The add-on owns the behavior and snapshot tables.  It consumes the existing
inventory balance ledger through bounded grouped queries and never changes the
Purchase or Inventory core workflow directly.
"""

from dataclasses import dataclass
from decimal import Decimal

from django.core.exceptions import ValidationError
from django.db import models, transaction
from django.db.models import DecimalField, ExpressionWrapper, F, Sum, Value
from django.db.models.functions import Coalesce
from django.utils import timezone

from core.models import Product, PurchaseOrder, PurchaseOrderLine
from modules.apphub.workflow_hooks import register_before_workflow_hook
from modules.inventory.models import InventoryStockBalance
from modules.purchase.models import (
    PurchaseQuotation,
    PurchaseQuotationLine,
    PurchaseRequest,
    PurchaseRequestLine,
)
from modules.purchase.services import MAX_PURCHASE_DOCUMENT_LINES

from .models import (
    PurchaseInventorySetting,
    PurchaseOrderStockCheck,
    PurchaseOrderStockCheckLine,
    PurchaseQuotationStockCheck,
    PurchaseQuotationStockCheckLine,
    PurchaseRequestStockCheck,
    PurchaseRequestStockCheckLine,
)


ZERO = Decimal("0")
STOCKABLE = Product.ProductType.STOCKABLE
CHECKABLE_PO_STATUSES = (PurchaseOrder.Status.DRAFT, PurchaseOrder.Status.SENT)
CHECKABLE_RFQ_STATUSES = (PurchaseQuotation.Status.DRAFT, PurchaseQuotation.Status.SENT)
INCOMING_PO_STATUSES = (
    PurchaseOrder.Status.CONFIRMED,
    PurchaseOrder.Status.COMPLETED,
    PurchaseOrder.Status.CLOSED,
)


@dataclass(frozen=True)
class StockCheckSettings:
    is_pr_stock_check_required: bool = True
    is_pr_stock_reason_required: bool = True
    pr_stock_check_failure_policy: str = PurchaseInventorySetting.FailurePolicy.BLOCK
    pr_overstock_threshold: Decimal = ZERO
    is_po_stock_check_required: bool = True


def get_stock_check_settings(company_id):
    values = (
        PurchaseInventorySetting.objects.filter(company_id=company_id)
        .values(
            "is_pr_stock_check_required",
            "is_pr_stock_reason_required",
            "pr_stock_check_failure_policy",
            "pr_overstock_threshold",
            "is_po_stock_check_required",
        )
        .first()
    )
    if values is None:
        return StockCheckSettings()
    return StockCheckSettings(**values)


def is_pr_stock_check_available(instance):
    return get_stock_check_settings(instance.company_id).is_pr_stock_check_required


def is_po_stock_check_available(instance):
    return get_stock_check_settings(instance.company_id).is_po_stock_check_required


def _bounded_lines(queryset, label):
    rows = list(queryset.order_by("pk")[: MAX_PURCHASE_DOCUMENT_LINES + 1])
    if len(rows) > MAX_PURCHASE_DOCUMENT_LINES:
        raise ValidationError(
            f"{label} exceeds the operational limit of {MAX_PURCHASE_DOCUMENT_LINES} lines."
        )
    return rows


def _stock_positions(company_id, product_ids, warehouse_ids):
    if not product_ids or not warehouse_ids:
        return {}
    rows = (
        InventoryStockBalance.objects.filter(
            company_id=company_id,
            product_id__in=product_ids,
            warehouse_id__in=warehouse_ids,
            lot__isnull=True,
            ownership_type=InventoryStockBalance.OwnershipType.COMPANY,
            owner_vendor__isnull=True,
        )
        .values("product_id", "warehouse_id")
        .annotate(
            on_hand=Coalesce(Sum("qty_on_hand"), Value(ZERO)),
            reserved=Coalesce(Sum("qty_reserved"), Value(ZERO)),
        )
    )
    return {
        (row["product_id"], row["warehouse_id"]): (
            row["on_hand"],
            row["reserved"],
        )
        for row in rows
    }


def _incoming_positions(company_id, product_ids, warehouse_ids):
    """Group open confirmed purchase quantities in one database query."""
    if not product_ids or not warehouse_ids:
        return {}
    pending_quantity = ExpressionWrapper(
        F("quantity") - F("received_quantity"),
        output_field=DecimalField(max_digits=18, decimal_places=3),
    )
    rows = (
        PurchaseOrderLine.objects.filter(
            order__company_id=company_id,
            order__status__in=INCOMING_PO_STATUSES,
            product_id__in=product_ids,
            received_quantity__lt=F("quantity"),
        )
        .annotate(
            target_warehouse_id=Coalesce(
                "warehouse_id",
                "order__warehouse_id",
                output_field=models.IntegerField(),
            )
        )
        .filter(target_warehouse_id__in=warehouse_ids)
        .values("product_id", "target_warehouse_id")
        .annotate(incoming=Sum(pending_quantity))
    )
    return {
        (row["product_id"], row["target_warehouse_id"]): row["incoming"] or ZERO
        for row in rows
    }


def _latest_request_check(request):
    return request.purchase_inventory_stock_checks.order_by("-checked_at", "-pk").first()


def _latest_order_check(order):
    return order.purchase_inventory_stock_checks.order_by("-checked_at", "-pk").first()


def _latest_quotation_check(quotation):
    return quotation.purchase_inventory_stock_checks.order_by("-checked_at", "-pk").first()


def _request_lines_current(request, check):
    if check is None:
        return False
    lines = _bounded_lines(
        PurchaseRequestLine.objects.filter(request_id=request.pk).select_related(
            "product", "destination_warehouse"
        ),
        "Purchase Request",
    )
    snapshots = {
        row.request_line_id: row
        for row in check.lines.all()
    }
    eligible = [line for line in lines if line.product_id and line.product.product_type == STOCKABLE]
    if len(eligible) != len(snapshots):
        return False
    for line in eligible:
        snapshot = snapshots.get(line.pk)
        warehouse_id = line.destination_warehouse_id or request.destination_warehouse_id
        if snapshot is None or snapshot.product_id != line.product_id or snapshot.warehouse_id != warehouse_id:
            return False
        if snapshot.requested_qty != line.quantity:
            return False
    return True


def _order_lines_current(order, check):
    if check is None:
        return False
    lines = _bounded_lines(
        PurchaseOrderLine.objects.filter(order_id=order.pk).select_related(
            "product", "warehouse", "order__warehouse"
        ),
        "Purchase Order",
    )
    snapshots = {row.order_line_id: row for row in check.lines.all()}
    if len(lines) != len(snapshots):
        return False
    for line in lines:
        snapshot = snapshots.get(line.pk)
        warehouse_id = line.warehouse_id or order.warehouse_id
        if snapshot is None or snapshot.product_id != line.product_id or snapshot.warehouse_id != warehouse_id:
            return False
        if snapshot.requested_qty != line.quantity:
            return False
    return True


def _quotation_lines_current(quotation, check):
    if check is None:
        return False
    lines = _bounded_lines(
        PurchaseQuotationLine.objects.filter(quotation_id=quotation.pk).select_related(
            "product", "quotation__warehouse"
        ),
        "Purchase Quotation",
    )
    snapshots = {row.quotation_line_id: row for row in check.lines.all()}
    if len(lines) != len(snapshots):
        return False
    for line in lines:
        snapshot = snapshots.get(line.pk)
        if snapshot is None or snapshot.product_id != line.product_id or snapshot.warehouse_id != quotation.warehouse_id:
            return False
        if snapshot.requested_qty != line.quantity:
            return False
    return True


def _request_status(recommendations):
    if not recommendations:
        return "proceed"
    if "potential_overstock" in recommendations:
        return "potential_overstock"
    if "review_required" in recommendations:
        return "review_required"
    return "proceed"


@transaction.atomic
def run_purchase_request_stock_check(request, actor=None, *, final=False):
    request = PurchaseRequest.objects.select_for_update().get(pk=request.pk)
    settings = get_stock_check_settings(request.company_id)
    now = timezone.now()
    lines = _bounded_lines(
        PurchaseRequestLine.objects.filter(request_id=request.pk).select_related(
            "product", "destination_warehouse"
        ),
        "Purchase Request",
    )
    check = PurchaseRequestStockCheck.objects.create(
        request=request,
        status="pending",
        checked_at=now,
        checked_by=actor,
        is_final=final,
    )
    eligible = [line for line in lines if line.product_id and line.product.product_type == STOCKABLE]
    if not eligible:
        check.status = "proceed"
        check.save(update_fields=["status", "updated_at"])
        return check
    if not request.destination_warehouse_id or not request.destination_warehouse.active:
        message = "An active destination warehouse is required for the Purchase Request stock check."
        check.status = "failed"
        check.error_message = message
        check.save(update_fields=["status", "error_message", "updated_at"])
        if final and settings.pr_stock_check_failure_policy == PurchaseInventorySetting.FailurePolicy.BLOCK:
            raise ValidationError(message)
        return check

    missing_warehouse = [
        line for line in eligible if not (line.destination_warehouse_id or request.destination_warehouse_id)
    ]
    if missing_warehouse or any(
        (line.destination_warehouse or request.destination_warehouse).company_id != request.company_id
        or not (line.destination_warehouse or request.destination_warehouse).active
        for line in eligible
    ):
        message = "Each stockable Purchase Request line requires an active warehouse in the request company."
        check.status = "failed"
        check.error_message = message
        check.save(update_fields=["status", "error_message", "updated_at"])
        if final and settings.pr_stock_check_failure_policy == PurchaseInventorySetting.FailurePolicy.BLOCK:
            raise ValidationError(message)
        return check

    product_ids = sorted({line.product_id for line in eligible})
    warehouse_ids = sorted({line.destination_warehouse_id or request.destination_warehouse_id for line in eligible})
    positions = _stock_positions(request.company_id, product_ids, warehouse_ids)
    incoming = _incoming_positions(request.company_id, product_ids, warehouse_ids)
    rows = []
    recommendations = []
    for line in eligible:
        warehouse_id = line.destination_warehouse_id or request.destination_warehouse_id
        on_hand, reserved = positions.get((line.product_id, warehouse_id), (ZERO, ZERO))
        available = on_hand - reserved
        incoming_qty = incoming.get((line.product_id, warehouse_id), ZERO)
        shortage = max(line.quantity - available, ZERO)
        excess = max(available - line.quantity, ZERO)
        recommendation = (
            "proceed"
            if shortage > ZERO
            else "potential_overstock"
            if excess > settings.pr_overstock_threshold
            else "review_required"
        )
        recommendations.append(recommendation)
        rows.append(
            PurchaseRequestStockCheckLine(
                stock_check=check,
                request_line=line,
                product=line.product,
                warehouse_id=warehouse_id,
                requested_qty=line.quantity,
                on_hand=on_hand,
                reserved=reserved,
                available=available,
                incoming=incoming_qty,
                shortage=shortage,
                potential_excess=excess,
                recommendation=recommendation,
            )
        )
    PurchaseRequestStockCheckLine.objects.bulk_create(rows, batch_size=500)
    check.status = _request_status(recommendations)
    check.save(update_fields=["status", "updated_at"])
    return check


def validate_purchase_request_stock_before_workflow(*, instance, action, actor=None):
    if action not in {"submit", "approve", "stock-check-approve"}:
        return
    settings = get_stock_check_settings(instance.company_id)
    if not settings.is_pr_stock_check_required:
        return
    latest = _latest_request_check(instance)
    if not _request_lines_current(instance, latest):
        latest = run_purchase_request_stock_check(instance, actor, final=True)
    if latest.status == "failed":
        if settings.pr_stock_check_failure_policy == PurchaseInventorySetting.FailurePolicy.BLOCK:
            raise ValidationError(
                latest.error_message or "Purchase Request cannot continue because stock check failed."
            )
        lines = _bounded_lines(
            PurchaseRequestLine.objects.filter(request_id=instance.pk),
            "Purchase Request",
        )
        if settings.is_pr_stock_reason_required and not any(
            (line.approval_justification or "").strip() for line in lines
        ):
            raise ValidationError("A reason is required for a stock-check exception.")
    elif settings.is_pr_stock_reason_required and latest.status in {"review_required", "potential_overstock"}:
        lines = _bounded_lines(
            PurchaseRequestLine.objects.filter(request_id=instance.pk),
            "Purchase Request",
        )
        if not any((line.approval_justification or "").strip() for line in lines):
            raise ValidationError("A reason is required when stock availability needs review.")


@transaction.atomic
def run_purchase_order_stock_check(order, actor=None):
    order = PurchaseOrder.objects.select_for_update().get(pk=order.pk)
    settings = get_stock_check_settings(order.company_id)
    now = timezone.now()
    lines = _bounded_lines(
        PurchaseOrderLine.objects.filter(order_id=order.pk).select_related(
            "product", "warehouse", "order__warehouse"
        ),
        "Purchase Order",
    )
    check = PurchaseOrderStockCheck.objects.create(order=order, checked_at=now, checked_by=actor)
    eligible = [line for line in lines if line.product_id and line.product.product_type == STOCKABLE]
    product_ids = sorted({line.product_id for line in eligible})
    warehouse_ids = sorted({line.warehouse_id or order.warehouse_id for line in eligible if line.warehouse_id or order.warehouse_id})
    positions = _stock_positions(order.company_id, product_ids, warehouse_ids)
    incoming = _incoming_positions(order.company_id, product_ids, warehouse_ids)
    rows = []
    for line in lines:
        warehouse_id = line.warehouse_id or order.warehouse_id
        if line.product_id is None or line.product.product_type != STOCKABLE:
            rows.append(
                PurchaseOrderStockCheckLine(
                    stock_check=check,
                    order_line=line,
                    product=line.product,
                    warehouse_id=warehouse_id,
                    requested_qty=line.quantity,
                    availability_status=PurchaseOrderStockCheckLine.AvailabilityStatus.NOT_APPLICABLE,
                )
            )
            continue
        if not warehouse_id:
            rows.append(
                PurchaseOrderStockCheckLine(
                    stock_check=check,
                    order_line=line,
                    product=line.product,
                    requested_qty=line.quantity,
                    availability_status=PurchaseOrderStockCheckLine.AvailabilityStatus.NO_STOCK_DATA,
                    error_message="Destination warehouse is required.",
                )
            )
            continue
        position = positions.get((line.product_id, warehouse_id))
        if position is None:
            rows.append(
                PurchaseOrderStockCheckLine(
                    stock_check=check,
                    order_line=line,
                    product=line.product,
                    warehouse_id=warehouse_id,
                    requested_qty=line.quantity,
                    availability_status=PurchaseOrderStockCheckLine.AvailabilityStatus.NO_STOCK_DATA,
                )
            )
            continue
        on_hand, reserved = position
        available = on_hand - reserved
        incoming_qty = incoming.get((line.product_id, warehouse_id), ZERO)
        shortage = max(line.quantity - available, ZERO)
        recommended = shortage
        status = (
            PurchaseOrderStockCheckLine.AvailabilityStatus.FULLY_AVAILABLE
            if available >= line.quantity
            else PurchaseOrderStockCheckLine.AvailabilityStatus.PARTIALLY_AVAILABLE
        )
        rows.append(
            PurchaseOrderStockCheckLine(
                stock_check=check,
                order_line=line,
                product=line.product,
                warehouse_id=warehouse_id,
                requested_qty=line.quantity,
                on_hand=on_hand,
                reserved=reserved,
                available=available,
                incoming=incoming_qty,
                shortage=shortage,
                recommended_qty=recommended,
                availability_status=status,
                overpurchase_warning=available > line.quantity,
            )
        )
    PurchaseOrderStockCheckLine.objects.bulk_create(rows, batch_size=500)
    return check


def validate_purchase_order_stock_before_workflow(*, instance, action, actor=None):
    if action not in {"confirm", "request-approval"}:
        return
    settings = get_stock_check_settings(instance.company_id)
    if not settings.is_po_stock_check_required:
        return
    latest = _latest_order_check(instance)
    if not _order_lines_current(instance, latest):
        latest = run_purchase_order_stock_check(instance, actor)
    if latest.error_message:
        raise ValidationError(latest.error_message)


@transaction.atomic
def run_purchase_quotation_stock_check(quotation, actor=None):
    quotation = PurchaseQuotation.objects.select_for_update().get(pk=quotation.pk)
    now = timezone.now()
    lines = _bounded_lines(
        PurchaseQuotationLine.objects.filter(quotation_id=quotation.pk).select_related(
            "product", "quotation__warehouse"
        ),
        "Purchase Quotation",
    )
    check = PurchaseQuotationStockCheck.objects.create(
        quotation=quotation,
        checked_at=now,
        checked_by=actor,
    )
    eligible = [line for line in lines if line.product_id and line.product.product_type == STOCKABLE]
    product_ids = sorted({line.product_id for line in eligible})
    warehouse_ids = [quotation.warehouse_id] if quotation.warehouse_id and eligible else []
    positions = _stock_positions(quotation.company_id, product_ids, warehouse_ids)
    incoming = _incoming_positions(quotation.company_id, product_ids, warehouse_ids)
    rows = []
    for line in lines:
        if line.product_id is None or line.product.product_type != STOCKABLE:
            rows.append(
                PurchaseQuotationStockCheckLine(
                    stock_check=check,
                    quotation_line=line,
                    product=line.product,
                    warehouse_id=quotation.warehouse_id,
                    requested_qty=line.quantity,
                    availability_status=PurchaseQuotationStockCheckLine.AvailabilityStatus.NOT_APPLICABLE,
                )
            )
            continue
        if not quotation.warehouse_id:
            rows.append(
                PurchaseQuotationStockCheckLine(
                    stock_check=check,
                    quotation_line=line,
                    product=line.product,
                    requested_qty=line.quantity,
                    availability_status=PurchaseQuotationStockCheckLine.AvailabilityStatus.NO_STOCK_DATA,
                    error_message="Destination warehouse is required.",
                )
            )
            continue
        position = positions.get((line.product_id, quotation.warehouse_id))
        if position is None:
            rows.append(
                PurchaseQuotationStockCheckLine(
                    stock_check=check,
                    quotation_line=line,
                    product=line.product,
                    warehouse_id=quotation.warehouse_id,
                    requested_qty=line.quantity,
                    availability_status=PurchaseQuotationStockCheckLine.AvailabilityStatus.NO_STOCK_DATA,
                )
            )
            continue
        on_hand, reserved = position
        available = on_hand - reserved
        incoming_qty = incoming.get((line.product_id, quotation.warehouse_id), ZERO)
        shortage = max(line.quantity - available, ZERO)
        rows.append(
            PurchaseQuotationStockCheckLine(
                stock_check=check,
                quotation_line=line,
                product=line.product,
                warehouse_id=quotation.warehouse_id,
                requested_qty=line.quantity,
                on_hand=on_hand,
                reserved=reserved,
                available=available,
                incoming=incoming_qty,
                shortage=shortage,
                recommended_qty=shortage,
                availability_status=(
                    PurchaseQuotationStockCheckLine.AvailabilityStatus.FULLY_AVAILABLE
                    if available >= line.quantity
                    else PurchaseQuotationStockCheckLine.AvailabilityStatus.PARTIALLY_AVAILABLE
                ),
                overpurchase_warning=available > line.quantity,
            )
        )
    PurchaseQuotationStockCheckLine.objects.bulk_create(rows, batch_size=500)
    return check


def validate_purchase_quotation_stock_before_workflow(*, instance, action, actor=None):
    if action != "select":
        return
    settings = get_stock_check_settings(instance.company_id)
    if not settings.is_po_stock_check_required:
        return
    latest = _latest_quotation_check(instance)
    if not _quotation_lines_current(instance, latest):
        latest = run_purchase_quotation_stock_check(instance, actor)
    if latest.error_message:
        raise ValidationError(latest.error_message)


def apply_recommended_quotation_quantities_action(quotation, actor):
    if not isinstance(quotation, PurchaseQuotation):
        raise ValidationError("Recommended quantities are only available for Purchase Quotations.")
    if quotation.status not in CHECKABLE_RFQ_STATUSES:
        raise ValidationError("Recommended quantities can only be applied to a Draft or Sent RFQ.")
    latest = _latest_quotation_check(quotation)
    if latest is None or not _quotation_lines_current(quotation, latest):
        raise ValidationError("Run Check Stock before applying recommended quantities.")
    updates = [
        (line.quotation_line_id, line.recommended_qty)
        for line in latest.lines.all()
        if line.recommended_qty is not None
        and line.recommended_qty > ZERO
        and line.availability_status
        not in {
            PurchaseQuotationStockCheckLine.AvailabilityStatus.PENDING,
            PurchaseQuotationStockCheckLine.AvailabilityStatus.ERROR,
            PurchaseQuotationStockCheckLine.AvailabilityStatus.NO_STOCK_DATA,
            PurchaseQuotationStockCheckLine.AvailabilityStatus.NOT_APPLICABLE,
        }
    ]
    if not updates:
        raise ValidationError("No recommended quantities are available to apply.")
    line_map = dict(updates)
    lines = list(PurchaseQuotationLine.objects.filter(quotation_id=quotation.pk, pk__in=line_map))
    for line in lines:
        line.quantity = line_map[line.pk]
    PurchaseQuotationLine.objects.bulk_update(lines, ["quantity", "updated_at"], batch_size=500)
    run_purchase_quotation_stock_check(quotation, actor)
    return quotation


def register_purchase_inventory_workflow_hooks():
    register_before_workflow_hook(
        "gsshop_purchase.purchaserequest",
        "submit",
        validate_purchase_request_stock_before_workflow,
    )
    register_before_workflow_hook(
        "gsshop_purchase.purchaserequest",
        "approve",
        validate_purchase_request_stock_before_workflow,
    )
    register_before_workflow_hook(
        "gsshop_purchase.purchaserequest",
        "stock-check-approve",
        validate_purchase_request_stock_before_workflow,
    )
    register_before_workflow_hook(
        "core.purchaseorder",
        "request-approval",
        validate_purchase_order_stock_before_workflow,
    )
    register_before_workflow_hook(
        "core.purchaseorder",
        "confirm",
        validate_purchase_order_stock_before_workflow,
    )
    register_before_workflow_hook(
        "gsshop_purchase.purchasequotation",
        "select",
        validate_purchase_quotation_stock_before_workflow,
    )


def check_stock_action(instance, actor):
    if isinstance(instance, PurchaseRequest):
        run_purchase_request_stock_check(instance, actor)
    elif isinstance(instance, PurchaseOrder):
        run_purchase_order_stock_check(instance, actor)
    elif isinstance(instance, PurchaseQuotation):
        run_purchase_quotation_stock_check(instance, actor)
    else:
        raise ValidationError("Stock check is only available for Purchase Requests and Purchase Orders.")
    return instance


def apply_recommended_quantities_action(order, actor):
    if isinstance(order, PurchaseQuotation):
        return apply_recommended_quotation_quantities_action(order, actor)
    if not isinstance(order, PurchaseOrder):
        raise ValidationError("Recommended quantities are only available for Purchase Orders.")
    if order.status not in CHECKABLE_PO_STATUSES:
        raise ValidationError("Recommended quantities can only be applied to a Draft or Sent Purchase Order.")
    latest = _latest_order_check(order)
    if latest is None or not _order_lines_current(order, latest):
        raise ValidationError("Run Check Stock before applying recommended quantities.")
    updates = [
        (line.order_line_id, line.recommended_qty)
        for line in latest.lines.all()
        if line.recommended_qty is not None
        and line.recommended_qty > ZERO
        and line.availability_status
        not in {
            PurchaseOrderStockCheckLine.AvailabilityStatus.PENDING,
            PurchaseOrderStockCheckLine.AvailabilityStatus.ERROR,
            PurchaseOrderStockCheckLine.AvailabilityStatus.NO_STOCK_DATA,
            PurchaseOrderStockCheckLine.AvailabilityStatus.NOT_APPLICABLE,
        }
    ]
    if not updates:
        raise ValidationError("No recommended quantities are available to apply.")
    line_map = dict(updates)
    lines = list(PurchaseOrderLine.objects.filter(order_id=order.pk, pk__in=line_map))
    for line in lines:
        line.quantity = line_map[line.pk]
    PurchaseOrderLine.objects.bulk_update(lines, ["quantity", "updated_at"], batch_size=500)
    run_purchase_order_stock_check(order, actor)
    return order
