from decimal import Decimal

from django.contrib.auth import get_user_model
from django.core.exceptions import ValidationError
from django.test import TestCase
from django.utils import timezone

from core.models import Company, Contact, Product, PurchaseOrder, PurchaseOrderLine, Warehouse
from modules.operations.models import ConstructionProject
from modules.purchase.models import PurchaseOrderLinePricingProvenance, PurchaseRequestLine
from modules.purchase.services import create_goods_receipts, inspect_goods_receipt, receive_goods_receipt

from .models import (
    ConstructionCostSheet,
    ConstructionCostSheetItem,
    ConstructionCostSheetResource,
    ConstructionMaterialDemand,
    ConstructionMaterialDemandLine,
    ConstructionProcurementLine,
)
from .procurement import (
    create_construction_purchase_request,
    sync_construction_purchase_order_allocations,
    sync_construction_purchase_request_allocations,
)


class ConstructionPurchaseBridgeTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.user = get_user_model().objects.create_user(username="construction-bridge", password="test-password-123")
        cls.company = Company.objects.create(code="CBRG", name="Construction Bridge")
        cls.customer = Contact.objects.create(company=cls.company, code="CUS-CBRG", name="Construction Customer")
        cls.vendor = Contact.objects.create(
            company=cls.company,
            code="VND-CBRG",
            name="Construction Vendor",
            contact_type=Contact.ContactType.VENDOR,
        )
        cls.warehouse = Warehouse.objects.create(company=cls.company, code="WH-CBRG", name="Construction Warehouse")
        cls.project = ConstructionProject.objects.create(
            company=cls.company,
            code="PRJ-CBRG",
            name="Construction Bridge Project",
            customer=cls.customer,
            start_date=timezone.localdate(),
        )
        cls.product = Product.objects.create(
            company=cls.company,
            sku="MAT-CBRG",
            name="Construction Material",
            purchase_price=Decimal("100"),
        )
        cls.cost_sheet = ConstructionCostSheet.objects.create(
            project=cls.project,
            number="CS-CBRG",
            title="Bridge Cost Sheet",
            revised_cost=Decimal("1000"),
            procurement_validation_level="block",
            procurement_warning_threshold=Decimal("80"),
            procurement_block_threshold=Decimal("100"),
        )
        cls.cost_item = ConstructionCostSheetItem.objects.create(
            cost_sheet=cls.cost_sheet,
            product=cls.product,
            description="Material item",
            quantity=Decimal("10"),
            unit_cost=Decimal("100"),
            revised_cost=Decimal("1000"),
        )
        cls.resource = ConstructionCostSheetResource.objects.create(
            cost_sheet_item=cls.cost_item,
            product=cls.product,
            description="Material resource",
            quantity=Decimal("10"),
            unit_rate=Decimal("100"),
            revised_cost=Decimal("1000"),
        )

    def _demand(self, quantity=5):
        demand = ConstructionMaterialDemand.objects.create(
            project=self.project,
            warehouse=self.warehouse,
            number=f"MD-CBRG-{quantity}",
            request_date=timezone.localdate(),
            required_date=timezone.localdate(),
            requested_by=self.user,
        )
        ConstructionMaterialDemandLine.objects.create(
            demand=demand,
            product=self.product,
            cost_sheet_resource=self.resource,
            requested_quantity=Decimal(str(quantity)),
        )
        return demand

    def test_material_demand_creates_one_idempotent_pr_and_construction_allocation(self):
        demand = self._demand()

        first = create_construction_purchase_request(demand.pk, self.user)
        second = create_construction_purchase_request(demand.pk, self.user)

        self.assertEqual(first.pk, second.pk)
        self.assertEqual(first.lines.count(), 1)
        self.assertEqual(ConstructionProcurementLine.objects.count(), 1)
        demand.refresh_from_db()
        self.assertEqual(demand.lines.get().purchase_request_line_id, first.lines.get().pk)

    def test_pr_reservation_is_taken_over_by_po_and_receipt_updates_construction(self):
        demand = self._demand()
        request = create_construction_purchase_request(demand.pk, self.user)
        request.status = request.Status.APPROVED
        request.save(update_fields=["status", "updated_at"])
        request_line = request.lines.get()
        request_line.approved_quantity = request_line.quantity
        request_line.line_status = PurchaseRequestLine.Status.APPROVED
        request_line.save(update_fields=["approved_quantity", "line_status", "updated_at"])
        sync_construction_purchase_request_allocations(request)

        self.resource.refresh_from_db()
        self.assertEqual(self.resource.procurement_reserved_quantity, Decimal("5.000"))
        self.assertEqual(self.resource.procurement_committed_amount, Decimal("0.00"))

        order = PurchaseOrder.objects.create(
            company=self.company,
            number="PO-CBRG-001",
            vendor=self.vendor,
            warehouse=self.warehouse,
            status=PurchaseOrder.Status.CONFIRMED,
        )
        order_line = PurchaseOrderLine.objects.create(
            order=order,
            product=self.product,
            quantity=Decimal("5"),
            unit_price=Decimal("110"),
            warehouse=self.warehouse,
        )
        PurchaseOrderLinePricingProvenance.objects.create(
            order_line=order_line,
            purchase_request_line=request_line,
        )
        sync_construction_purchase_order_allocations(order)

        allocation = ConstructionProcurementLine.objects.get()
        self.assertEqual(allocation.ordered_quantity, Decimal("5.000"))
        self.resource.refresh_from_db()
        self.assertEqual(self.resource.procurement_reserved_quantity, Decimal("0.000"))
        self.assertEqual(self.resource.procurement_committed_amount, Decimal("550.00"))

        create_goods_receipts(order, self.user)
        receipt = order.goods_receipts.get()
        receipt_line = receipt.lines.get()
        receipt_line.received_quantity = Decimal("3")
        receipt_line.accepted_quantity = Decimal("3")
        receipt_line.save(update_fields=["received_quantity", "accepted_quantity", "updated_at"])
        inspect_goods_receipt(receipt, self.user)
        receive_goods_receipt(receipt, self.user)
        demand.refresh_from_db()
        self.assertEqual(demand.lines.get().delivered_quantity, Decimal("3.000"))

        order.status = PurchaseOrder.Status.CANCELLED
        order.save(update_fields=["status", "updated_at"])
        sync_construction_purchase_order_allocations(order)
        allocation.refresh_from_db()
        self.assertEqual(allocation.ordered_quantity, Decimal("0.000"))
        self.resource.refresh_from_db()
        self.assertEqual(self.resource.procurement_reserved_quantity, Decimal("5.000"))
        self.assertEqual(self.resource.procurement_committed_amount, Decimal("0.00"))

    def test_blocked_construction_budget_rolls_back_request_creation(self):
        demand = self._demand(quantity=11)

        with self.assertRaises(ValidationError):
            create_construction_purchase_request(demand.pk, self.user)

        self.assertFalse(demand.__class__.objects.filter(pk=demand.pk).first().lines.get().purchase_request_line_id)
        self.assertFalse(ConstructionProcurementLine.objects.exists())
