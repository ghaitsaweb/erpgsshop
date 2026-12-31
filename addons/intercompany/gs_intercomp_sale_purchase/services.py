from django.core.exceptions import ValidationError
from django.db import transaction
from django.utils import timezone

from core.models import Contact, Product, PurchaseOrder, PurchaseOrderLine, SaleOrder, SaleOrderLine, Warehouse
from modules.purchase.models import PurchaseRequest, PurchaseRequestLine


MAX_INTERCOMPANY_LINES = 500


def _allowed_company_ids(user):
    if user.is_superuser:
        return None
    return set(user.employee_profiles.values_list("company_id", flat=True))


@transaction.atomic
def create_intercompany_purchase_request(order, *, target_company_id, warehouse_id, actor):
    """Create or reconcile a target-company PR from a confirmed Sale Order."""

    if actor is None:
        raise ValidationError("A user is required to create an intercompany request.")
    source = (
        SaleOrder.objects.select_for_update()
        .select_related("company")
        .get(pk=getattr(order, "pk", order))
    )
    if source.status not in {SaleOrder.Status.SALE, SaleOrder.Status.CLOSED}:
        raise ValidationError("Only a confirmed or closed Sales Order can create an intercompany request.")
    try:
        target_company_id = int(target_company_id)
        warehouse_id = int(warehouse_id)
    except (TypeError, ValueError) as exc:
        raise ValidationError("Select a valid target company and warehouse.") from exc
    if target_company_id == source.company_id:
        raise ValidationError("The intercompany target must differ from the Sales Order company.")
    allowed = _allowed_company_ids(actor)
    if allowed is not None and target_company_id not in allowed:
        raise ValidationError("You do not have access to the target company.")
    destination = Warehouse.objects.filter(
        pk=warehouse_id,
        company_id=target_company_id,
        active=True,
    ).first()
    if destination is None:
        raise ValidationError("The selected warehouse does not belong to the target company.")
    lines = list(
        source.lines.filter(product__isnull=False)
        .select_related("product")
        .order_by("pk")[: MAX_INTERCOMPANY_LINES + 1]
    )
    if len(lines) > MAX_INTERCOMPANY_LINES:
        raise ValidationError(f"Intercompany handoff supports at most {MAX_INTERCOMPANY_LINES} lines.")
    if not lines:
        raise ValidationError("The Sales Order has no product lines to hand off.")
    skus = [line.product.sku for line in lines]
    target_products = {
        product.sku: product
        for product in Product.objects.filter(
            company_id=target_company_id,
            sku__in=skus,
            active=True,
        ).order_by("sku", "pk")
    }
    missing = sorted(set(skus) - set(target_products))
    if missing:
        raise ValidationError("Create target-company product mappings for SKU(s): " + ", ".join(missing))
    request_number = f"IC-PR-{source.company.code}-{source.number}-{target_company_id}"[:40]
    request, _created = PurchaseRequest.objects.get_or_create(
        company_id=target_company_id,
        number=request_number,
        defaults={
            "requestor": actor,
            "request_date": timezone.localdate(),
            "required_date": source.delivery_date or timezone.localdate(),
            "destination_warehouse_id": destination.pk,
            "currency": source.currency,
            "justification": f"Intercompany procurement handoff from Sales Order {source.number}.",
            "status": PurchaseRequest.Status.DRAFT,
            "notes": f"Source company {source.company.code}; source Sales Order {source.number}.",
        },
    )
    if request.status != PurchaseRequest.Status.DRAFT:
        return request
    existing = {
        row.product_id: row
        for row in PurchaseRequestLine.objects.filter(request_id=request.pk).order_by("pk")
    }
    create_rows = []
    update_rows = []
    for source_line in lines:
        target_product = target_products[source_line.product.sku]
        current = existing.get(target_product.pk)
        if current is None:
            create_rows.append(
                PurchaseRequestLine(
                    request_id=request.pk,
                    product_id=target_product.pk,
                    description=f"Intercompany {source_line.product.name}",
                    quantity=source_line.quantity,
                    estimated_unit_price=target_product.purchase_price,
                    expected_date=source_line.delivery_date or source.delivery_date or timezone.localdate(),
                    destination_warehouse_id=destination.pk,
                )
            )
        elif current.line_status == PurchaseRequestLine.Status.DRAFT:
            current.quantity = source_line.quantity
            current.estimated_unit_price = target_product.purchase_price
            current.expected_date = source_line.delivery_date or source.delivery_date or timezone.localdate()
            current.destination_warehouse_id = destination.pk
            current.updated_at = timezone.now()
            update_rows.append(current)
    if create_rows:
        PurchaseRequestLine.objects.bulk_create(create_rows, batch_size=250)
    if update_rows:
        PurchaseRequestLine.objects.bulk_update(
            update_rows,
            ["quantity", "estimated_unit_price", "expected_date", "destination_warehouse", "updated_at"],
            batch_size=250,
        )
    return request


@transaction.atomic
def create_intercompany_sale_order(order, *, target_company_id, customer_id, actor):
    """Create or reconcile a target-company Sale Order from a Purchase Order."""

    if actor is None:
        raise ValidationError("A user is required to create an intercompany sale.")
    source = (
        PurchaseOrder.objects.select_for_update()
        .select_related("company")
        .get(pk=getattr(order, "pk", order))
    )
    if source.status not in {
        PurchaseOrder.Status.CONFIRMED,
        PurchaseOrder.Status.COMPLETED,
        PurchaseOrder.Status.CLOSED,
    }:
        raise ValidationError("Only an approved, completed, or closed Purchase Order can create an intercompany sale.")
    try:
        target_company_id = int(target_company_id)
        customer_id = int(customer_id)
    except (TypeError, ValueError) as exc:
        raise ValidationError("Select a valid target company and customer.") from exc
    if target_company_id == source.company_id:
        raise ValidationError("The intercompany target must differ from the Purchase Order company.")
    allowed = _allowed_company_ids(actor)
    if allowed is not None and target_company_id not in allowed:
        raise ValidationError("You do not have access to the target company.")
    customer = Contact.objects.filter(
        pk=customer_id,
        company_id=target_company_id,
        active=True,
        contact_type__in=[Contact.ContactType.CUSTOMER, Contact.ContactType.BOTH],
    ).first()
    if customer is None:
        raise ValidationError("The selected customer does not belong to the target company.")
    lines = list(
        PurchaseOrderLine.objects.filter(order_id=source.pk)
        .select_related("product")
        .order_by("pk")[: MAX_INTERCOMPANY_LINES + 1]
    )
    if len(lines) > MAX_INTERCOMPANY_LINES:
        raise ValidationError(f"Intercompany handoff supports at most {MAX_INTERCOMPANY_LINES} lines.")
    if not lines:
        raise ValidationError("The Purchase Order has no product lines to hand off.")
    skus = [line.product.sku for line in lines]
    target_products = {
        product.sku: product
        for product in Product.objects.filter(
            company_id=target_company_id,
            sku__in=skus,
            active=True,
        ).order_by("sku", "pk")
    }
    missing = sorted(set(skus) - set(target_products))
    if missing:
        raise ValidationError("Create target-company product mappings for SKU(s): " + ", ".join(missing))
    customer_reference = f"IC-PO-{source.company.code}-{source.number}"[:120]
    sale = SaleOrder.objects.filter(
        company_id=target_company_id,
        customer_reference=customer_reference,
    ).order_by("pk").first()
    if sale is None:
        sale = SaleOrder.objects.create(
            company_id=target_company_id,
            customer_id=customer.pk,
            order_date=source.order_date,
            delivery_date=source.order_date,
            customer_reference=customer_reference,
            currency=source.currency,
            notes=f"Intercompany sale generated from Purchase Order {source.number}.",
        )
    elif sale.customer_id != customer.pk:
        raise ValidationError("An intercompany sale already exists with a different target customer.")
    existing = {
        row.product_id: row
        for row in SaleOrderLine.objects.filter(order_id=sale.pk).order_by("pk")
    }
    create_rows = []
    for source_line in lines:
        target_product = target_products[source_line.product.sku]
        current = existing.get(target_product.pk)
        if current is None:
            create_rows.append(
                SaleOrderLine(
                    order_id=sale.pk,
                    product_id=target_product.pk,
                    description=f"Intercompany {source_line.product.name}",
                    quantity=source_line.quantity,
                    uom=target_product.unit,
                    unit_price=target_product.sale_price,
                    delivery_date=source.order_date,
                )
            )
    if create_rows:
        SaleOrderLine.objects.bulk_create(create_rows, batch_size=250)
    return sale
