"""Bounded barcode lookup shared by Inventory mobile/import adapters."""

from django.core.exceptions import ValidationError

from .models import InventoryLocation, InventoryLotSerial, InventoryPackage


MAX_BARCODE_LENGTH = 255


def lookup_inventory_barcode(barcode, *, company_id=None):
    """Return the first matching Inventory physical identity.

    Inventory keeps barcode ownership on locations, lots/serials and packages.
    Each field is unique in its own table, so the lookup is deliberately three
    bounded queries instead of a cross-module polymorphic table.  The response
    is JSON-ready for a mobile scanner or a small HTTP adapter.
    """
    value = str(barcode or "").strip()
    if not value:
        raise ValidationError("Barcode is required.")
    if len(value) > MAX_BARCODE_LENGTH:
        raise ValidationError(f"Barcode cannot exceed {MAX_BARCODE_LENGTH} characters.")

    scopes = []
    if company_id:
        scopes.append({"company_id": company_id})
    else:
        scopes.append({})

    location = InventoryLocation.objects.filter(barcode=value, **scopes[0]).select_related(
        "warehouse"
    ).first()
    if location:
        return {
            "entity_type": "location",
            "id": location.pk,
            "barcode": location.barcode,
            "label": location.complete_name,
            "warehouse_id": location.warehouse_id,
        }

    lot = InventoryLotSerial.objects.filter(barcode=value, **scopes[0]).select_related(
        "product"
    ).first()
    if lot:
        return {
            "entity_type": "lot",
            "id": lot.pk,
            "barcode": lot.barcode,
            "label": lot.name,
            "product_id": lot.product_id,
            "product_sku": lot.product.sku,
        }

    package = InventoryPackage.objects.filter(barcode=value, **scopes[0]).select_related(
        "package_type", "current_warehouse", "current_location"
    ).first()
    if package:
        return {
            "entity_type": "package",
            "id": package.pk,
            "barcode": package.barcode,
            "label": package.code,
            "package_type_id": package.package_type_id,
            "warehouse_id": package.current_warehouse_id,
            "location_id": package.current_location_id,
        }
    return None
