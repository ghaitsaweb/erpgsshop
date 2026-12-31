from decimal import Decimal

from django.contrib.auth import get_user_model
from django.core.exceptions import ValidationError
from django.test import TestCase

from core.models import Company, Product, Warehouse
from modules.organization.models import Branch

from .models import (
    InventoryLotSerial,
    InventoryPicking,
    InventoryPickingLine,
    InventoryPickingScanEvent,
    InventoryScannerProfile,
)
from .picking_scanner import import_inventory_picking_barcodes


class InventoryPickingBarcodeTests(TestCase):
    def setUp(self):
        self.company = Company.objects.create(name="Picking Scanner Co", code="PSCAN")
        self.branch = Branch.objects.get(company=self.company, is_main=True)
        self.warehouse = Warehouse.objects.create(
            company=self.company,
            branch=self.branch,
            code="PSCAN-WH",
            name="Picking Scanner Warehouse",
        )
        self.operator = get_user_model().objects.create_user(
            username="picking-scanner-operator",
            password="test-password",
        )
        self._request_sequence = 0

    def _import(self, picking, scans, **kwargs):
        self._request_sequence += 1
        prepared = [
            {**scan, "client_request_id": scan.get(
                "client_request_id",
                f"picking-scan-test-{self._request_sequence}-{index}",
            )}
            for index, scan in enumerate(scans)
        ]
        return import_inventory_picking_barcodes(
            picking,
            prepared,
            actor=self.operator,
            **kwargs,
        )

    def _product(self, sequence):
        return Product.objects.create(
            company=self.company,
            sku=f"PSCAN-{sequence}",
            barcode=f"PSCAN-BAR-{sequence}",
            name=f"Picking Scanner Product {sequence}",
            product_type=Product.ProductType.STOCKABLE,
        )

    def _picking(self, *lines):
        picking = InventoryPicking.objects.create(
            company=self.company,
            branch=self.branch,
            warehouse=self.warehouse,
            destination_name="Mobile Dispatch",
        )
        for product, quantity, lot in lines:
            InventoryPickingLine.objects.create(
                picking=picking,
                product=product,
                lot=lot,
                requested_quantity=quantity,
                reserved_quantity=quantity,
            )
        picking.status = InventoryPicking.Status.READY
        picking.save(update_fields=["status", "updated_at"])
        return picking

    def test_product_scan_increments_done_quantity_in_one_batch(self):
        product = self._product(1)
        picking = self._picking((product, Decimal("5"), None))

        result = self._import(
            picking,
            [
                {"barcode": product.barcode, "qty": "2"},
                {"product_id": product.pk, "qty": "1"},
            ],
        )

        line = picking.lines.get()
        self.assertEqual(line.done_quantity, Decimal("3"))
        self.assertEqual(Decimal(result[-1]["done_quantity"]), Decimal("3"))

    def test_duplicate_product_lines_require_lot_and_lot_scan_resolves_exact_line(self):
        product = self._product(2)
        first_lot = InventoryLotSerial.objects.create(
            company=self.company,
            product=product,
            name="LOT-A",
            barcode="PSCAN-LOT-A",
        )
        second_lot = InventoryLotSerial.objects.create(
            company=self.company,
            product=product,
            name="LOT-B",
            barcode="PSCAN-LOT-B",
        )
        picking = self._picking(
            (product, Decimal("2"), first_lot),
            (product, Decimal("3"), second_lot),
        )

        with self.assertRaisesMessage(ValidationError, "multiple Picking lines"):
            self._import(picking, [{"barcode": product.barcode}])

        self._import(picking, [{"barcode": second_lot.barcode}])
        self.assertEqual(picking.lines.get(lot=first_lot).done_quantity, Decimal("0"))
        self.assertEqual(picking.lines.get(lot=second_lot).done_quantity, Decimal("1"))

    def test_scan_cannot_exceed_reserved_or_scan_unknown_demand(self):
        product = self._product(3)
        other = self._product(4)
        picking = self._picking((product, Decimal("2"), None))

        with self.assertRaisesMessage(ValidationError, "exceeds its reserved quantity"):
            self._import(picking, [{"barcode": product.barcode, "qty": "3"}])
        with self.assertRaisesMessage(ValidationError, "not a demand line"):
            self._import(picking, [{"barcode": other.barcode}])

    def test_warehouse_profile_can_require_lot_scans(self):
        product = self._product(5)
        lot = InventoryLotSerial.objects.create(
            company=self.company,
            product=product,
            name="LOT-PROFILE",
            barcode="PSCAN-LOT-PROFILE",
        )
        picking = self._picking((product, Decimal("2"), lot))
        profile = InventoryScannerProfile.objects.create(
            company=self.company,
            warehouse=self.warehouse,
            code="PICK-HW",
            name="Hardware Picker",
            allow_lot_scan=False,
        )
        with self.assertRaisesMessage(ValidationError, "does not allow lot"):
            self._import(
                picking,
                [{"barcode": lot.barcode}],
                scanner_profile=profile,
            )

    def test_request_id_is_idempotent_and_upca_fallback_resolves(self):
        product = self._product(6)
        product.barcode = "0987654321098"
        product.save(update_fields=["barcode", "updated_at"])
        picking = self._picking((product, Decimal("5"), None))

        first = self._import(
            picking,
            [{"barcode": "987654321098", "qty": "2", "client_request_id": "scan-replay-1"}],
        )
        duplicate = self._import(
            picking,
            [{"barcode": "0987654321098", "qty": "2", "client_request_id": "scan-replay-1"}],
        )

        line = picking.lines.get()
        self.assertEqual(line.done_quantity, Decimal("2"))
        self.assertFalse(first[0]["idempotent"])
        self.assertTrue(duplicate[0]["idempotent"])
        self.assertEqual(InventoryPickingScanEvent.objects.filter(picking=picking).count(), 1)
