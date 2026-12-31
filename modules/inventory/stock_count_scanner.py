"""Bounded product-barcode imports for physical Inventory Stock Counts."""

from collections import defaultdict
from decimal import Decimal, InvalidOperation

from django.core.exceptions import ValidationError
from django.db import transaction
from django.db.models import Q

from core.models import Product

from .models import (
    InventoryLotSerial,
    InventoryPackage,
    InventoryPackageAllocation,
    InventoryStockCount,
    InventoryStockCountLine,
)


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
    lot_identifiers = set()
    package_identifiers = set()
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
        lot_identifier = item.get("lot_id") or item.get("lot_barcode") or item.get("lot")
        package_identifier = item.get("package_id") or item.get("package_barcode") or item.get("package")
        if not barcode and product_id is None and lot_identifier in (None, "") and package_identifier in (None, ""):
            raise ValidationError("Scanned product is missing.")
        if lot_identifier not in (None, ""):
            lot_identifiers.add(str(lot_identifier).strip())
        if package_identifier not in (None, ""):
            package_identifiers.add(str(package_identifier).strip())
        quantity = _scan_quantity(item.get("qty", 1))
        normalized.append(
            (
                barcode,
                product_id,
                str(lot_identifier).strip() if lot_identifier not in (None, "") else "",
                str(package_identifier).strip() if package_identifier not in (None, "") else "",
                quantity,
            )
        )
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

    package_filter = Q()
    package_ids = set()
    for value in package_identifiers:
        if value.isdigit():
            package_ids.add(int(value))
    if package_ids:
        package_filter |= Q(pk__in=sorted(package_ids))
    if package_identifiers:
        package_filter |= Q(barcode__in=sorted(package_identifiers)) | Q(code__in=sorted(package_identifiers))
    packages_by_key = {}
    if package_filter:
        packages = InventoryPackage.objects.filter(
            package_filter,
            company_id=locked.company_id,
            active=True,
        ).select_related("owner_warehouse", "current_warehouse")[: MAX_STOCK_COUNT_SCANS + 1]
        for package in packages:
            if package.owner_warehouse_id != locked.warehouse_id and package.current_warehouse_id != locked.warehouse_id:
                continue
            packages_by_key[str(package.pk)] = package
            packages_by_key[package.code] = package
            if package.barcode:
                packages_by_key[package.barcode] = package
    if package_identifiers:
        expanded = []
        matched_package_ids = []
        for barcode, product_id, lot_identifier, package_identifier, quantity in normalized:
            if not package_identifier:
                expanded.append((barcode, product_id, lot_identifier, quantity))
                continue
            package = packages_by_key.get(package_identifier)
            if package is None:
                raise ValidationError(f"Package {package_identifier} does not exist in the active warehouse.")
            matched_package_ids.append(package.pk)
        allocations = list(
            InventoryPackageAllocation.objects.filter(package_id__in=sorted(set(matched_package_ids)))
            .select_related("picking_line__product", "picking_line__lot")
            .order_by("package_id", "pk")[: MAX_STOCK_COUNT_SCANS + 1]
        )
        if len(allocations) > MAX_STOCK_COUNT_SCANS:
            raise ValidationError(f"A Stock Count package scan matched more than {MAX_STOCK_COUNT_SCANS} contents.")
        allocations_by_package = defaultdict(list)
        for allocation in allocations:
            allocations_by_package[allocation.package_id].append(allocation)
            products_by_key[allocation.picking_line.product_id] = allocation.picking_line.product
        for barcode, product_id, lot_identifier, package_identifier, quantity in normalized:
            if not package_identifier:
                continue
            package = packages_by_key[package_identifier]
            contents = allocations_by_package.get(package.pk, [])
            if not contents:
                raise ValidationError(f"Package {package_identifier} has no countable contents.")
            for allocation in contents:
                allocation_lot_id = allocation.picking_line.lot_id
                if allocation_lot_id:
                    lot_identifiers.add(str(allocation_lot_id))
                expanded.append(
                    (
                        "",
                        allocation.picking_line.product_id,
                        str(allocation_lot_id) if allocation_lot_id else "",
                        allocation.quantity * quantity,
                    )
                )
        normalized = expanded
    else:
        normalized = [
            (barcode, product_id, lot_identifier, quantity)
            for barcode, product_id, lot_identifier, _package_identifier, quantity in normalized
        ]

    lot_filter = Q()
    lot_ids = set()
    lot_values = {value for value in lot_identifiers if value}
    for value in lot_values:
        if value.isdigit():
            lot_ids.add(int(value))
    if lot_ids:
        lot_filter |= Q(pk__in=sorted(lot_ids))
    if lot_values:
        lot_filter |= Q(barcode__in=sorted(lot_values)) | Q(name__in=sorted(lot_values))
    lots_by_key = {}
    if lot_filter:
        lots = InventoryLotSerial.objects.filter(
            lot_filter,
            company_id=locked.company_id,
        ).select_related("product")[: MAX_STOCK_COUNT_SCANS + 1]
        for lot in lots:
            lots_by_key[str(lot.pk)] = lot
            if lot.barcode:
                lots_by_key[lot.barcode] = lot
            lots_by_key[lot.name] = lot
    lot_product_ids = {lot.product_id for lot in lots_by_key.values()}
    if lot_product_ids:
        for product in Product.objects.filter(
            pk__in=sorted(lot_product_ids),
            company_id=locked.company_id,
            product_type=Product.ProductType.STOCKABLE,
            active=True,
        ).order_by("pk"):
            products_by_key[product.pk] = product

    allowed_product_ids = None
    if locked.inventoried_product == InventoryStockCount.ProductScope.SELECTED:
        allowed_product_ids = set(
            locked.products.filter(company_id=locked.company_id).values_list("pk", flat=True)
        )

    quantities = defaultdict(Decimal)
    for barcode, product_id, lot_identifier, quantity in normalized:
        product = products_by_key.get(product_id) if product_id is not None else products_by_key.get(barcode)
        lot = lots_by_key.get(lot_identifier) if lot_identifier else None
        if lot_identifier and lot is None:
            raise ValidationError(f"Lot/serial {lot_identifier} does not exist in the active company.")
        if lot is not None:
            if product is not None and lot.product_id != product.pk:
                raise ValidationError("Scanned lot/serial does not belong to the selected product.")
            product = product or products_by_key.get(lot.product_id)
        if product is None:
            identity = product_id or barcode
            raise ValidationError(f"Scanned product {identity} does not exist in the active company.")
        if allowed_product_ids is not None and product.pk not in allowed_product_ids:
            raise ValidationError(
                f"Product '{product}' is outside the Stock Count scope and cannot be added via scanner."
            )
        if lot is not None and lot.tracking_type == InventoryLotSerial.TrackingType.SERIAL and quantity > 1:
            raise ValidationError("A serial-number Stock Count scan cannot exceed one unit.")
        quantities[(product.pk, lot.pk if lot is not None else None)] += quantity

    product_ids = sorted({product_id for product_id, _lot_id in quantities})
    existing_lines = {
        (line.product_id, line.lot_id): line
        for line in InventoryStockCountLine.objects.select_for_update(of=("self",))
        .filter(stock_count=locked, location_id=location_id, product_id__in=product_ids)
        .order_by("pk")
    }
    new_lines = []
    changed_lines = []
    counted_quantities = {}
    for (product_id, lot_id), quantity in quantities.items():
        line = existing_lines.get((product_id, lot_id))
        if line is None:
            counted_quantities[(product_id, lot_id)] = quantity
            line = InventoryStockCountLine(
                stock_count=locked,
                product_id=product_id,
                location_id=location_id,
                lot_id=lot_id,
                system_qty=Decimal("0"),
                counted_qty=quantity,
                difference_qty=quantity,
                line_source=InventoryStockCountLine.LineSource.MANUAL,
            )
            new_lines.append(line)
        else:
            line.counted_qty += quantity
            line.difference_qty = line.counted_qty - line.system_qty
            counted_quantities[(product_id, lot_id)] = line.counted_qty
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
            "lot_id": lot_id,
            "quantity": str(quantity),
            "counted_quantity": str(counted_quantities[(product_id, lot_id)]),
        }
        for (product_id, lot_id), quantity in quantities.items()
    ]
