from decimal import Decimal

from django.core.exceptions import ValidationError
from django.db import transaction
from django.db.models import F
from django.utils import timezone

from core.models import SaleOrder, SaleOrderLine
from core.sales import _validate_sale_order_ready, allocate_sale_document_number
from modules.finance.sale_invoice_extension import create_and_post_sales_order_invoice
from modules.inventory.models import InventoryLocation, InventoryPicking, InventoryPickingLine
from modules.inventory.services import (
    check_inventory_picking_availability,
    confirm_inventory_picking,
    set_inventory_picking_done_quantities,
    validate_inventory_picking,
)
from modules.apphub.workflow_hooks import run_before_workflow_hooks

from .models import DirectSale


def _direct_number(order):
    return f"DSO-{timezone.localdate():%Y%m%d}-{order.pk:06d}"[:40]


def _stock_lines(order):
    return list(
        order.lines.select_related("product").filter(
            display_type="",
            product__product_type="stockable",
            quantity__gt=0,
        ).order_by("pk")[:501]
    )


def _create_outbound_picking(direct_sale, order, actor):
    lines = _stock_lines(order)
    if len(lines) > 500:
        raise ValidationError("A Direct Sale supports at most 500 stock lines.")
    if not lines:
        return None

    picking = InventoryPicking.objects.create(
        company_id=order.company_id,
        branch_id=direct_sale.branch_id,
        warehouse_id=direct_sale.warehouse_id,
        reference=f"{order.number}-DO",
        scheduled_date=order.delivery_date or timezone.localdate(),
        responsible=actor,
        destination_name=order.customer.name,
        destination_address=order.delivery_address,
        notes=f"Generated from Direct Sale {order.number}.",
    )
    InventoryPickingLine.objects.bulk_create(
        [
            InventoryPickingLine(
                picking=picking,
                product_id=line.product_id,
                requested_quantity=line.quantity,
            )
            for line in lines
        ],
        batch_size=500,
    )
    return picking


def _mark_delivered(order):
    now = timezone.now()
    lines = list(
        order.lines.filter(display_type="", product__product_type="stockable").order_by("pk")
    )
    if lines:
        for line in lines:
            line.delivered_quantity = line.quantity
            line.updated_at = now
        SaleOrderLine.objects.bulk_update(
            lines,
            ["delivered_quantity", "updated_at"],
            batch_size=500,
        )


@transaction.atomic
def confirm_direct_sale(direct_sale, actor):
    if actor is None or not getattr(actor, "is_authenticated", False):
        raise ValidationError("An authenticated user is required to confirm a Direct Sale.")
    locked = (
        DirectSale.objects.select_for_update()
        .select_related("sale_order", "warehouse", "invoice", "picking")
        .get(pk=direct_sale.pk)
    )
    order = SaleOrder.objects.select_for_update().get(pk=locked.sale_order_id)
    if locked.status not in {DirectSale.Status.DRAFT, DirectSale.Status.FAILED}:
        raise ValidationError("Only Draft or Failed Direct Sales can be confirmed.")
    if order.status not in {SaleOrder.Status.DRAFT, SaleOrder.Status.SENT}:
        raise ValidationError("The linked Sales Order must still be a quotation.")
    _validate_sale_order_ready(order)
    run_before_workflow_hooks(order, "confirm", actor)

    order.quotation_reference = order.quotation_reference or order.number
    order.number = _direct_number(order)
    order.status = SaleOrder.Status.SALE
    order.confirmation_date = timezone.now()
    order.save(update_fields=["number", "status", "quotation_reference", "confirmation_date", "updated_at"])

    locked.status = DirectSale.Status.CONFIRMED
    locked.confirmed_at = timezone.now()
    locked.failure_message = ""
    locked.save(update_fields=["status", "confirmed_at", "failure_message", "updated_at"])

    picking = _create_outbound_picking(locked, order, actor)
    if picking is not None:
        locked.picking = picking
        locked.save(update_fields=["picking", "updated_at"])
        confirm_inventory_picking(picking, actor)
        picking = check_inventory_picking_availability(picking, actor)
        if picking.status != InventoryPicking.Status.READY:
            locked.status = DirectSale.Status.WAITING_STOCK
            locked.failure_message = "Stock is not fully available for the Direct Sale."
            locked.save(update_fields=["status", "failure_message", "updated_at"])
            raise ValidationError(locked.failure_message)
        if locked.auto_done_do:
            set_inventory_picking_done_quantities(picking, actor)
            validate_inventory_picking(picking, actor)
            _mark_delivered(order)

    locked = DirectSale.objects.select_for_update().get(pk=locked.pk)
    invoice_order = create_and_post_sales_order_invoice(order, actor)
    locked.invoice_id = invoice_order.invoice_accounting.settlement_invoice_id
    locked.status = DirectSale.Status.INVOICE_POSTED
    locked.save(update_fields=["invoice", "status", "updated_at"])

    if picking is None or picking.status == InventoryPicking.Status.DONE:
        locked.status = DirectSale.Status.PAYMENT_PENDING
        locked.completed_at = timezone.now()
        locked.save(update_fields=["status", "completed_at", "updated_at"])
    return locked


def confirm_direct_sale_action(order, actor):
    direct_sale = DirectSale.objects.get(sale_order_id=order.pk)
    confirm_direct_sale(direct_sale, actor)
    return SaleOrder.objects.get(pk=order.pk)


def direct_sale_is_confirmable(order):
    direct_sale = DirectSale.objects.filter(sale_order_id=order.pk).only("status").first()
    return bool(direct_sale and direct_sale.status in {DirectSale.Status.DRAFT, DirectSale.Status.FAILED})
