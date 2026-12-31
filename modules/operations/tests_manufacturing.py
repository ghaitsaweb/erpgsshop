from datetime import timedelta
from decimal import Decimal

from django.contrib.auth import get_user_model
from django.core.exceptions import ValidationError
from django.test import TestCase
from django.utils import timezone

from core.models import Company, Product, StockMove, Warehouse

from addons.manufacturing.gs_manuf.models import BillOfMaterial, BillOfMaterialLine, ManufacturingOrder, ManufacturingOrderMaterial
from addons.manufacturing.gs_manuf.services import (
    complete_manufacturing_order,
    confirm_manufacturing_order,
    start_manufacturing_order,
)


class ManufacturingExecutionTests(TestCase):
    def setUp(self):
        self.company = Company.objects.create(code="MFG", name="Manufacturing Company")
        self.user = get_user_model().objects.create_user("mfg-operator", password="test-pass")
        self.warehouse = Warehouse.objects.create(company=self.company, code="MAIN", name="Main Warehouse")
        self.component = Product.objects.create(
            company=self.company,
            sku="RAW-001",
            name="Raw Material",
            purchase_price=Decimal("25"),
        )
        self.output = Product.objects.create(
            company=self.company,
            sku="FG-001",
            name="Finished Product",
            purchase_price=Decimal("40"),
        )
        StockMove.objects.create(
            company=self.company,
            product=self.component,
            warehouse=self.warehouse,
            direction=StockMove.Direction.IN,
            quantity=Decimal("10"),
            reference="OPENING-MFG",
            created_by=self.user,
        )
        self.bom = BillOfMaterial.objects.create(
            company=self.company,
            code="BOM-001",
            product=self.output,
            output_quantity=Decimal("1"),
        )
        BillOfMaterialLine.objects.create(
            bom=self.bom,
            component=self.component,
            quantity=Decimal("2"),
            warehouse=self.warehouse,
        )
        start = timezone.now()
        self.order = ManufacturingOrder.objects.create(
            company=self.company,
            number="MO-001",
            bom=self.bom,
            quantity=Decimal("3"),
            warehouse=self.warehouse,
            planned_start=start,
            planned_end=start + timedelta(hours=4),
            responsible=self.user,
        )

    def test_confirmation_snapshots_bom_materials(self):
        confirm_manufacturing_order(self.order, self.user)
        material = ManufacturingOrderMaterial.objects.get(manufacturing_order=self.order)
        self.assertEqual(self.order.__class__.objects.get(pk=self.order.pk).status, ManufacturingOrder.Status.CONFIRMED)
        self.assertEqual(material.required_quantity, Decimal("6.000"))

    def test_completion_consumes_components_and_receives_finished_product(self):
        confirm_manufacturing_order(self.order, self.user)
        start_manufacturing_order(self.order, self.user)
        completed = complete_manufacturing_order(self.order, self.user)
        self.assertEqual(completed.status, ManufacturingOrder.Status.DONE)
        self.assertEqual(completed.actual_quantity, Decimal("3.000"))
        self.assertEqual(completed.material_cost, Decimal("150.00"))
        self.component.refresh_from_db()
        self.output.refresh_from_db()
        self.assertEqual(self.component.current_stock, Decimal("4.000"))
        self.assertEqual(self.output.current_stock, Decimal("3.000"))
        material = ManufacturingOrderMaterial.objects.get(manufacturing_order=self.order)
        self.assertEqual(material.consumed_quantity, Decimal("6.000"))
        self.assertIsNotNone(material.stock_move_id)
        self.assertIsNotNone(completed.output_stock_move_id)

    def test_completion_rolls_back_when_component_stock_is_insufficient(self):
        self.order.quantity = Decimal("6")
        self.order.save(update_fields=["quantity", "updated_at"])
        confirm_manufacturing_order(self.order, self.user)
        start_manufacturing_order(self.order, self.user)
        with self.assertRaisesMessage(ValidationError, "Insufficient available stock"):
            complete_manufacturing_order(self.order, self.user)
        self.assertEqual(
            ManufacturingOrder.objects.get(pk=self.order.pk).status,
            ManufacturingOrder.Status.IN_PROGRESS,
        )
        self.assertFalse(StockMove.objects.filter(reference="MO-001").exists())

    def test_generic_erp_workflow_executes_production_actions(self):
        admin = get_user_model().objects.create_superuser(
            "mfg-admin",
            "mfg-admin@example.com",
            "test-pass",
        )
        self.client.force_login(admin)
        for action, expected in (
            ("confirm", ManufacturingOrder.Status.CONFIRMED),
            ("start", ManufacturingOrder.Status.IN_PROGRESS),
            ("complete", ManufacturingOrder.Status.DONE),
        ):
            response = self.client.post(
                f"/app/manufacturing-orders/{self.order.pk}/action/{action}/",
            )
            self.assertEqual(response.status_code, 302)
            self.assertEqual(
                ManufacturingOrder.objects.get(pk=self.order.pk).status,
                expected,
            )
