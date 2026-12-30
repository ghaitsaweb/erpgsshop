from decimal import Decimal

from django.contrib.auth import get_user_model
from django.core.exceptions import ValidationError
from django.test import TestCase

from core.models import Company, Contact, Product, PurchaseOrder, PurchaseOrderLine, Warehouse

from .budget import (
    close_purchase_order_budget,
    commit_purchase_order_budget,
    release_purchase_order_budget,
    reserve_purchase_request_budget,
)
from .approval import apply_purchase_order_approval_result, apply_purchase_request_result
from .models import (
    ProductBudget,
    ProductBudgetGroup,
    PurchaseBudgetCommitment,
    PurchaseBudgetReservation,
    PurchaseOrderLinePricingProvenance,
    PurchaseRequest,
    PurchaseRequestLine,
)
from .services import confirm_purchase_order


class PurchaseBudgetLedgerParityTests(TestCase):
    def setUp(self):
        self.actor = get_user_model().objects.create_user("budget-ledger-user")
        self.company = Company.objects.create(code="BUD", name="Budget Parity Company")
        self.vendor = Contact.objects.create(
            company=self.company,
            code="BUD-VENDOR",
            name="Budget Vendor",
            contact_type=Contact.ContactType.VENDOR,
        )
        self.product = Product.objects.create(
            company=self.company,
            sku="BUD-PRODUCT",
            name="Budget Product",
            purchase_price=Decimal("100"),
        )
        self.warehouse = Warehouse.objects.create(
            company=self.company,
            code="BUD-WH",
            name="Budget Warehouse",
        )
        self.group = ProductBudgetGroup.objects.create(
            company=self.company,
            code="BUD-GROUP",
            name="Budget Group",
        )
        self.budget = ProductBudget.objects.create(
            company=self.company,
            group=self.group,
            product=self.product,
            year=2026,
            planned_amount=Decimal("1000"),
        )

    def _request(self, quantity=2, unit_price=300):
        request = PurchaseRequest.objects.create(
            company=self.company,
            number=f"PR-BUD-{PurchaseRequest.objects.count() + 1}",
            requestor=self.actor,
            justification="Budget ledger parity",
        )
        PurchaseRequestLine.objects.create(
            request=request,
            product=self.product,
            description=self.product.name,
            quantity=Decimal(str(quantity)),
            estimated_unit_price=Decimal(str(unit_price)),
        )
        return request

    def _order(self, number, quantity, unit_price, request_line=None):
        order = PurchaseOrder.objects.create(
            company=self.company,
            number=number,
            vendor=self.vendor,
            warehouse=self.warehouse,
            total=Decimal(str(quantity)) * Decimal(str(unit_price)),
        )
        line = PurchaseOrderLine.objects.create(
            order=order,
            product=self.product,
            description=self.product.name,
            warehouse=self.warehouse,
            quantity=Decimal(str(quantity)),
            unit_price=Decimal(str(unit_price)),
        )
        if request_line:
            PurchaseOrderLinePricingProvenance.objects.create(
                order_line=line,
                purchase_request_line=request_line,
            )
        return order, line

    def test_pr_reservation_is_idempotent_and_po_takes_only_its_value(self):
        request = self._request(quantity=2, unit_price=300)
        reserve_purchase_request_budget(request, self.actor)
        reserve_purchase_request_budget(request, self.actor)

        self.budget.refresh_from_db()
        self.assertEqual(self.budget.reserved_amount, Decimal("600.00"))
        self.assertEqual(PurchaseBudgetReservation.objects.count(), 1)

        order, lines = self._order("PO-BUD-1", 1, 350, request.lines.get())
        commit_purchase_order_budget(order, [lines], self.actor)
        commit_purchase_order_budget(order, [lines], self.actor)

        self.budget.refresh_from_db()
        self.assertEqual(self.budget.reserved_amount, Decimal("250.00"))
        self.assertEqual(self.budget.committed_amount, Decimal("350.00"))
        self.assertEqual(PurchaseBudgetCommitment.objects.filter(purchase_order=order).count(), 1)

        release_purchase_order_budget(order, self.actor)
        self.budget.refresh_from_db()
        self.assertEqual(self.budget.reserved_amount, Decimal("250.00"))
        self.assertEqual(self.budget.committed_amount, Decimal("0.00"))
        self.assertEqual(self.budget.available_amount, Decimal("750.00"))

    def test_po_close_releases_unreceived_value_and_retains_received_value(self):
        order, lines = self._order("PO-BUD-2", 10, 50)
        commit_purchase_order_budget(order, [lines], self.actor)
        lines.received_quantity = Decimal("4")
        lines.save(update_fields=["received_quantity", "updated_at"])

        close_purchase_order_budget(order, self.actor)

        self.budget.refresh_from_db()
        commitment = PurchaseBudgetCommitment.objects.get(purchase_order=order)
        self.assertEqual(self.budget.committed_amount, Decimal("200.00"))
        self.assertEqual(commitment.amount, Decimal("200.00"))
        self.assertEqual(commitment.status, PurchaseBudgetCommitment.Status.CLOSED)

    def test_reservation_rejects_overbudget_without_partial_write(self):
        request = self._request(quantity=4, unit_price=300)
        with self.assertRaises(ValidationError):
            reserve_purchase_request_budget(request, self.actor)

        self.budget.refresh_from_db()
        self.assertEqual(self.budget.reserved_amount, Decimal("0.00"))
        self.assertEqual(PurchaseBudgetReservation.objects.count(), 0)

    def test_purchase_approval_and_po_confirmation_invoke_budget_adapter(self):
        request = self._request(quantity=2, unit_price=300)
        request.status = PurchaseRequest.Status.PENDING
        request.save(update_fields=["status", "updated_at"])
        apply_purchase_request_result(request, "approve", self.actor)

        order, _line = self._order("PO-BUD-3", 1, 300, request.lines.get())
        confirm_purchase_order(order, self.actor)

        self.budget.refresh_from_db()
        self.assertEqual(self.budget.reserved_amount, Decimal("300.00"))
        self.assertEqual(self.budget.committed_amount, Decimal("300.00"))
        order.refresh_from_db()
        self.assertEqual(order.status, PurchaseOrder.Status.CONFIRMED)

    def test_po_rejection_releases_an_existing_commitment(self):
        order, lines = self._order("PO-BUD-4", 2, 100)
        commit_purchase_order_budget(order, [lines], self.actor)
        order.status = PurchaseOrder.Status.WAITING_APPROVAL
        order.save(update_fields=["status", "updated_at"])

        apply_purchase_order_approval_result(order, "reject", self.actor)

        self.budget.refresh_from_db()
        self.assertEqual(self.budget.committed_amount, Decimal("0.00"))
        order.refresh_from_db()
        self.assertEqual(order.status, PurchaseOrder.Status.REJECTED)
