from decimal import Decimal
from datetime import date, timedelta

from django.contrib.auth import get_user_model
from django.core.exceptions import ValidationError
from django.db import connection
from django.test import TestCase
from django.test.utils import CaptureQueriesContext
from django.urls import reverse

from core.models import Company, Contact, Product, PurchaseOrder, PurchaseOrderLine, StockMove, Warehouse
from modules.purchase.models import PurchaseQuotation, PurchaseQuotationLine, PurchaseRequest, PurchaseRequestLine

from .models import (
    PurchaseOrderStockCheckLine,
    PurchaseInventorySetting,
    PurchaseQuotationStockCheckLine,
    PurchaseRequestStockCheck,
)
from .services import (
    apply_recommended_quantities_action,
    run_purchase_order_stock_check,
    run_purchase_quotation_stock_check,
    run_purchase_request_stock_check,
)


class PurchaseInventoryParityTests(TestCase):
    def setUp(self):
        self.actor = get_user_model().objects.create_superuser(
            username="purchase-inventory-admin",
            password="test-password",
        )
        self.company = Company.objects.create(code="PINV", name="Purchase Inventory")
        self.vendor = Contact.objects.create(
            company=self.company,
            code="PINV-VEND",
            name="Inventory Vendor",
            contact_type=Contact.ContactType.VENDOR,
        )
        self.warehouse = Warehouse.objects.create(
            company=self.company,
            code="PINV-WH",
            name="Purchase Inventory Warehouse",
        )
        self.product = Product.objects.create(
            company=self.company,
            sku="PINV-STOCK",
            name="Stock Product",
            product_type=Product.ProductType.STOCKABLE,
        )

    def seed_stock(self, quantity=Decimal("6"), reserved=Decimal("1")):
        StockMove.objects.create(
            company=self.company,
            product=self.product,
            warehouse=self.warehouse,
            direction=StockMove.Direction.IN,
            quantity=quantity,
            reference="PINV-OPENING",
            created_by=self.actor,
        )
        balance = self.product.inventory_stock_balances.get(warehouse=self.warehouse)
        balance.qty_reserved = reserved
        balance.save(update_fields=["qty_reserved", "qty_available", "updated_at"])

    def request_with_line(self, quantity=Decimal("10")):
        request = PurchaseRequest.objects.create(
            company=self.company,
            number="PINV-PR-001",
            requestor=self.actor,
            destination_warehouse=self.warehouse,
            justification="Need stock parity test",
        )
        PurchaseRequestLine.objects.create(
            request=request,
            product=self.product,
            description=self.product.name,
            quantity=quantity,
            destination_warehouse=self.warehouse,
        )
        return request

    def order_with_line(self, quantity=Decimal("10")):
        order = PurchaseOrder.objects.create(
            company=self.company,
            number="PINV-PO-001",
            vendor=self.vendor,
            warehouse=self.warehouse,
        )
        line = PurchaseOrderLine.objects.create(
            order=order,
            product=self.product,
            quantity=quantity,
            unit_price=Decimal("10"),
        )
        return order, line

    def test_pr_stock_check_matches_hmx_shortage_contract_and_snapshots_are_immutable(self):
        self.seed_stock()
        request = self.request_with_line()

        check = run_purchase_request_stock_check(request, self.actor)
        snapshot = check.lines.get()

        self.assertEqual(check.status, "proceed")
        self.assertEqual(snapshot.available, Decimal("5"))
        self.assertEqual(snapshot.shortage, Decimal("5"))
        self.assertEqual(snapshot.recommendation, "proceed")
        self.assertEqual(PurchaseRequestStockCheck.objects.filter(request=request).count(), 1)
        with self.assertRaisesMessage(ValueError, "immutable"):
            snapshot.save()

        rerun = run_purchase_request_stock_check(request, self.actor)
        self.assertEqual(PurchaseRequestStockCheck.objects.filter(request=request).count(), 2)
        self.assertNotEqual(rerun.pk, check.pk)

    def test_po_check_and_apply_recommended_quantity_are_explicit(self):
        self.seed_stock()
        order, line = self.order_with_line()

        check = run_purchase_order_stock_check(order, self.actor)
        result = check.lines.get()
        self.assertEqual(result.availability_status, PurchaseOrderStockCheckLine.AvailabilityStatus.PARTIALLY_AVAILABLE)
        self.assertEqual(result.shortage, Decimal("5"))
        self.assertEqual(result.recommended_qty, Decimal("5"))
        line.refresh_from_db()
        self.assertEqual(line.quantity, Decimal("10"))

        apply_recommended_quantities_action(order, self.actor)
        line.refresh_from_db()
        self.assertEqual(line.quantity, Decimal("5"))
        self.assertEqual(order.purchase_inventory_stock_checks.count(), 2)

    def test_po_snapshot_becomes_pending_when_line_changes(self):
        self.seed_stock()
        order, line = self.order_with_line()
        check = run_purchase_order_stock_check(order, self.actor)
        self.assertTrue(check.is_current)

        line.quantity = Decimal("11")
        line.save(update_fields=["quantity", "updated_at"])
        check.refresh_from_db()
        self.assertFalse(check.is_current)

        refreshed = run_purchase_order_stock_check(order, self.actor)
        self.assertTrue(refreshed.is_current)

    def test_non_stockable_po_line_is_not_applicable(self):
        service = Product.objects.create(
            company=self.company,
            sku="PINV-SERVICE",
            name="Service",
            product_type=Product.ProductType.SERVICE,
        )
        order, _line = self.order_with_line()
        PurchaseOrderLine.objects.create(order=order, product=service, quantity=Decimal("2"))

        check = run_purchase_order_stock_check(order, self.actor)
        service_result = check.lines.get(product=service)
        self.assertEqual(
            service_result.availability_status,
            PurchaseOrderStockCheckLine.AvailabilityStatus.NOT_APPLICABLE,
        )

    def test_rfq_stock_check_and_recommended_quantity_match_po_contract(self):
        self.seed_stock()
        quotation = PurchaseQuotation.objects.create(
            company=self.company,
            number="PINV-RFQ-001",
            vendor=self.vendor,
            warehouse=self.warehouse,
            response_deadline=date.today() + timedelta(days=30),
        )
        quotation_line = PurchaseQuotationLine.objects.create(
            quotation=quotation,
            product=self.product,
            description=self.product.name,
            quantity=Decimal("10"),
        )

        check = run_purchase_quotation_stock_check(quotation, self.actor)
        result = check.lines.get(quotation_line=quotation_line)
        self.assertEqual(
            result.availability_status,
            PurchaseQuotationStockCheckLine.AvailabilityStatus.PARTIALLY_AVAILABLE,
        )
        self.assertEqual(result.recommended_qty, Decimal("5"))

        apply_recommended_quantities_action(quotation, self.actor)
        quotation_line.refresh_from_db()
        self.assertEqual(quotation_line.quantity, Decimal("5"))

    def test_stock_check_query_count_is_bounded_by_line_count(self):
        self.seed_stock()
        small = self.request_with_line()
        with CaptureQueriesContext(connection) as small_queries:
            run_purchase_request_stock_check(small, self.actor)

        large = PurchaseRequest.objects.create(
            company=self.company,
            number="PINV-PR-012",
            requestor=self.actor,
            destination_warehouse=self.warehouse,
            justification="Query growth test",
        )
        PurchaseRequestLine.objects.bulk_create(
            [
                PurchaseRequestLine(
                    request=large,
                    product=self.product,
                    description=self.product.name,
                    quantity=Decimal("1"),
                    destination_warehouse=self.warehouse,
                )
                for _index in range(12)
            ]
        )
        with CaptureQueriesContext(connection) as large_queries:
            run_purchase_request_stock_check(large, self.actor)

        self.assertLessEqual(len(large_queries), len(small_queries) + 1)

    def test_missing_pr_warehouse_is_blocked_when_final(self):
        request = self.request_with_line()
        request.destination_warehouse = None
        request.save(update_fields=["destination_warehouse", "updated_at"])
        with self.assertRaises(ValidationError):
            run_purchase_request_stock_check(request, self.actor, final=True)

    def test_settings_workspace_saves_active_company_configuration(self):
        self.client.force_login(self.actor)
        session = self.client.session
        session["active_company_id"] = self.company.pk
        session.save()
        response = self.client.post(
            reverse("purchase_inventory_settings"),
            {
                "is_pr_stock_check_required": "on",
                "is_pr_stock_reason_required": "on",
                "pr_stock_check_failure_policy": "exception",
                "pr_overstock_threshold": "2.500",
                "is_po_stock_check_required": "on",
            },
        )
        self.assertEqual(response.status_code, 302)
        setting = PurchaseInventorySetting.objects.get(company=self.company)
        self.assertEqual(setting.pr_stock_check_failure_policy, "exception")
        self.assertEqual(setting.pr_overstock_threshold, Decimal("2.500"))
