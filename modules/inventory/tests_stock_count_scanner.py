from decimal import Decimal

from django.contrib.auth import get_user_model
from django.core.exceptions import ValidationError
from django.test import TestCase

from core.models import Company, Product, Warehouse
from modules.organization.models import Branch

from .models import InventoryLocation, InventoryStockCount, InventoryStockCountLine
from .stock_count_scanner import import_stock_count_barcodes


class InventoryStockCountBarcodeTests(TestCase):
    def setUp(self):
        self.company = Company.objects.create(name="Scanner Co", code="SCAN")
        self.branch = Branch.objects.get(company=self.company, is_main=True)
        self.warehouse = Warehouse.objects.create(
            company=self.company,
            branch=self.branch,
            code="SCAN-WH",
            name="Scanner Warehouse",
        )
        self.location = InventoryLocation.objects.create(
            company=self.company,
            branch=self.branch,
            warehouse=self.warehouse,
            name="Count Bin",
        )
        self.user = get_user_model().objects.create_user(
            username="scanner-user",
            password="test-only-password",
        )

    def _product(self, sequence, *, barcode=None):
        return Product.objects.create(
            company=self.company,
            sku=f"SCAN-{sequence}",
            barcode=barcode or f"SCAN-BAR-{sequence}",
            name=f"Scanner Product {sequence}",
            product_type=Product.ProductType.STOCKABLE,
        )

    def _count(self, *, selected_products=None):
        count = InventoryStockCount.objects.create(
            company=self.company,
            branch=self.branch,
            warehouse=self.warehouse,
            inventoried_product=(
                InventoryStockCount.ProductScope.SELECTED
                if selected_products is not None
                else InventoryStockCount.ProductScope.ALL
            ),
        )
        count.locations.add(self.location)
        if selected_products is not None:
            count.products.set(selected_products)
        count.status = InventoryStockCount.Status.IN_PROGRESS
        count.save(update_fields=["status", "updated_at"])
        return count

    def test_scan_creates_and_increments_manual_line(self):
        product = self._product(1)
        count = self._count()

        first = import_stock_count_barcodes(count, [{"barcode": product.barcode, "qty": 1}])
        second = import_stock_count_barcodes(count, [{"barcode": product.barcode, "qty": "2"}])

        line = InventoryStockCountLine.objects.get(stock_count=count, product=product)
        self.assertEqual(line.system_qty, Decimal("0"))
        self.assertEqual(line.counted_qty, Decimal("3"))
        self.assertEqual(line.difference_qty, Decimal("3"))
        self.assertEqual(first[0]["counted_quantity"], "1")
        self.assertEqual(Decimal(second[0]["counted_quantity"]), Decimal("3"))

    def test_scan_accepts_product_id_payload_and_rejects_out_of_scope_product(self):
        allowed = self._product(2)
        outside = self._product(3)
        count = self._count(selected_products=[allowed])

        result = import_stock_count_barcodes(count, [{"product_id": allowed.pk}])
        self.assertEqual(result[0]["product_id"], allowed.pk)

        with self.assertRaisesMessage(ValidationError, "outside the Stock Count scope"):
            import_stock_count_barcodes(count, [{"barcode": outside.barcode}])

    def test_scan_requires_in_progress_count_and_selected_location(self):
        product = self._product(4)
        count = self._count()
        count.status = InventoryStockCount.Status.COMPLETED
        count.save(update_fields=["status", "updated_at"])

        with self.assertRaisesMessage(ValidationError, "In Progress"):
            import_stock_count_barcodes(count, [{"barcode": product.barcode}])

        count.status = InventoryStockCount.Status.IN_PROGRESS
        count.save(update_fields=["status", "updated_at"])
        count.locations.clear()
        with self.assertRaisesMessage(ValidationError, "at least one location"):
            import_stock_count_barcodes(count, [{"barcode": product.barcode}])

    def test_scan_rejects_non_stockable_and_invalid_quantity(self):
        service = Product.objects.create(
            company=self.company,
            sku="SCAN-SERVICE",
            barcode="SCAN-SERVICE-BAR",
            name="Scanner Service",
            product_type=Product.ProductType.SERVICE,
        )
        count = self._count()

        with self.assertRaisesMessage(ValidationError, "does not exist"):
            import_stock_count_barcodes(count, [{"barcode": service.barcode}])
        with self.assertRaisesMessage(ValidationError, "greater than zero"):
            import_stock_count_barcodes(count, [{"barcode": "missing", "qty": 0}])
