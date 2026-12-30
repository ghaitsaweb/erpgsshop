"""Bounded product-barcode imports for physical Inventory Stock Counts."""

from collections import defaultdict
from decimal import Decimal, InvalidOperation

from django.core.exceptions import ValidationError
from django.db import transaction
from django.db.models import Q

from core.models import Product

from .models import InventoryStockCount, InventoryStockCountLine


MAX_STOCK_COUNT_SCANS = 1000
QTY_QUANTUM = Decimal("0.001")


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


@transaction.atomic
def import_stock_count_barcodes(stock_count, scans):
    """Apply product scans to one In Progress Stock Count.

    This mirrors HMX's Product Barcode Scanner contract: a scan increments the
    existing product/location line, or creates a manual line at the first
    selected location with a zero system quantity.  Product scope is checked
    before any write and all rows are updated in bounded bulk operations.
    """
    if not isinstance(scans, list) or not scans:
        raise ValidationError("No items scanned. Please scan at least one barcode before importing.")
    if len(scans) > MAX_STOCK_COUNT_SCANS:
        raise ValidationError(f"A Stock Count import supports at most {MAX_STOCK_COUNT_SCANS} scans.")

    stock_count_id = getattr(stock_count, "pk", stock_count)
    locked = (
        InventoryStockCount.objects.select_for_update(of=("self",))
        .get(pk=stock_count_id)
    )
    if locked.status != InventoryStockCount.Status.IN_PROGRESS:
        raise ValidationError("Products can only be imported when the Stock Count is In Progress.")

    location_id = locked.locations.order_by("pk").values_list("pk", flat=True).first()
    if not location_id:
        raise ValidationError("Stock Count must have at least one location before importing products.")

    normalized = []
    barcode_values = set()
    explicit_product_ids = set()
    for item in scans:
        if not isinstance(item, dict):
            raise ValidationError("Scanned product data is invalid.")
        barcode = str(item.get("barcode") or item.get("code") or "").strip()
        product_id = item.get("product_id")
        if product_id in (None, "") and str(item.get("product_barcode", "")).isdigit():
            product_id = int(item["product_barcode"])
        if product_id not in (None, ""):
            try:
                product_id = int(product_id)
            except (TypeError, ValueError) as exc:
                raise ValidationError("Scanned product is invalid.") from exc
            if product_id <= 0:
                raise ValidationError("Scanned product is invalid.")
            explicit_product_ids.add(product_id)
        if not barcode and product_id is None:
            raise ValidationError("Scanned product is missing.")
        quantity = _scan_quantity(item.get("qty", 1))
        normalized.append((barcode, product_id, quantity))
        if barcode:
            barcode_values.add(barcode)

    product_filter = Q(pk__in=explicit_product_ids)
    if barcode_values:
        product_filter |= Q(barcode__in=sorted(barcode_values)) | Q(sku__in=sorted(barcode_values))
    # scale-guard: this lookup is bounded by the validated MAX_STOCK_COUNT_SCANS limit.
    products = list(
        Product.objects.filter(
            product_filter,
            company_id=locked.company_id,
            product_type=Product.ProductType.STOCKABLE,
            active=True,
        ).order_by("pk")[: MAX_STOCK_COUNT_SCANS + 1]
    )
    if len(products) > MAX_STOCK_COUNT_SCANS:
        raise ValidationError(f"A Stock Count import matched more than {MAX_STOCK_COUNT_SCANS} products.")
    products_by_key = {}
    for product in products:
        products_by_key[product.pk] = product
        if product.barcode:
            products_by_key[product.barcode] = product
        products_by_key[product.sku] = product

    allowed_product_ids = None
    if locked.inventoried_product == InventoryStockCount.ProductScope.SELECTED:
        allowed_product_ids = set(
            locked.products.filter(company_id=locked.company_id).values_list("pk", flat=True)
        )

    quantities = defaultdict(Decimal)
    for barcode, product_id, quantity in normalized:
        product = products_by_key.get(product_id) if product_id is not None else products_by_key.get(barcode)
        if product is None:
            identity = product_id or barcode
            raise ValidationError(f"Scanned product {identity} does not exist in the active company.")
        if allowed_product_ids is not None and product.pk not in allowed_product_ids:
            raise ValidationError(
                f"Product '{product}' is outside the Stock Count scope and cannot be added via scanner."
            )
        quantities[product.pk] += quantity

    product_ids = sorted(quantities)
    existing_lines = {
        line.product_id: line
        for line in InventoryStockCountLine.objects.select_for_update(of=("self",))
        .filter(stock_count=locked, location_id=location_id, lot__isnull=True, product_id__in=product_ids)
        .order_by("pk")
    }
    new_lines = []
    changed_lines = []
    counted_quantities = {}
    for product_id in product_ids:
        quantity = quantities[product_id]
        line = existing_lines.get(product_id)
        if line is None:
            counted_quantities[product_id] = quantity
            line = InventoryStockCountLine(
                stock_count=locked,
                product_id=product_id,
                location_id=location_id,
                system_qty=Decimal("0"),
                counted_qty=quantity,
                difference_qty=quantity,
                line_source=InventoryStockCountLine.LineSource.MANUAL,
            )
            new_lines.append(line)
        else:
            line.counted_qty += quantity
            line.difference_qty = line.counted_qty - line.system_qty
            counted_quantities[product_id] = line.counted_qty
            changed_lines.append(line)
    if new_lines:
        InventoryStockCountLine.objects.bulk_create(new_lines, batch_size=500)
    if changed_lines:
        InventoryStockCountLine.objects.bulk_update(
            changed_lines,
            ["counted_qty", "difference_qty", "updated_at"],
            batch_size=500,
        )
    return [
        {
            "product_id": product_id,
            "quantity": str(quantities[product_id]),
            "counted_quantity": str(counted_quantities[product_id]),
        }
        for product_id in product_ids
    ]
