from datetime import date
from decimal import Decimal

from django.contrib.auth import get_user_model
from django.core.exceptions import ValidationError
from django.db import connection
from django.db.models import Sum
from django.test import TestCase
from django.test.utils import CaptureQueriesContext

from core.models import Company, Product, StockMove, Warehouse
from modules.organization.models import Branch
from modules.finance.models import (
    Account,
    AccountJournal,
    AccountingIntegrationEvent,
    InventoryAccountingSettings,
    ProductAccountingRule,
)
from modules.purchase.models import PurchaseRequest, PurchaseRequestLine

from .models import (
    InventoryBalanceEvent,
    InventoryCostLayer,
    InventoryCostLayerConsumption,
    InventoryLocation,
    InventoryLotSerial,
    InventoryMovementDetail,
    InventoryReorderRule,
    InventoryReplenishmentSnapshot,
    InventoryStockBalance,
    InventoryPutawayRule,
    InventoryTransfer,
    InventoryTransferLine,
    InventoryValuationSnapshot,
)
from .barcode import lookup_inventory_barcode
from .services import (
    apply_stock_moves_to_balances,
    create_inventory_transfer_from_replenishment,
    create_purchase_request_from_replenishment,
    complete_inventory_transfer,
    dispatch_inventory_transfer,
    evaluate_replenishment_rules,
    materialize_inventory_valuation,
    ready_inventory_transfer,
    refresh_inventory_location_capacity,
)


class InventoryBalanceServiceTests(TestCase):
    def setUp(self):
        self.company = Company.objects.create(name="Inventory Co", code="INV")
        self.branch = Branch.objects.get(company=self.company, is_main=True)
        self.warehouse = Warehouse.objects.create(
            company=self.company,
            branch=self.branch,
            code="WH-1",
            name="Main Warehouse",
        )
        self.user = get_user_model().objects.create_user(
            username="inventory-user",
            password="test-only-password",
        )

    def _product(self, sequence):
        return Product.objects.create(
            company=self.company,
            sku=f"SKU-{sequence}",
            name=f"Product {sequence}",
            product_type=Product.ProductType.STOCKABLE,
        )

    def _bulk_moves(self, count, *, warehouse=None, start=0):
        products = [self._product(start + index) for index in range(count)]
        moves = [
            StockMove(
                company=self.company,
                product=product,
                warehouse=warehouse or self.warehouse,
                direction=StockMove.Direction.IN,
                quantity=Decimal("5"),
                reference=f"REPLAY-{product.sku}",
                created_by=self.user,
            )
            for product in products
        ]
        StockMove.objects.bulk_create(moves)
        return moves

    def test_single_stock_move_signal_creates_default_location_and_balance(self):
        product = self._product(1)

        move = StockMove.objects.create(
            company=self.company,
            product=product,
            warehouse=self.warehouse,
            direction=StockMove.Direction.IN,
            quantity=Decimal("7"),
            reference="GR-1",
            created_by=self.user,
        )

        balance = InventoryStockBalance.objects.get(product=product)
        self.assertEqual(balance.qty_on_hand, Decimal("7"))
        self.assertEqual(balance.qty_available, Decimal("7"))
        self.assertEqual(balance.location.parent.name, "Stock")
        self.assertEqual(balance.location.name, "Main Stock")
        self.assertEqual(balance.last_move, move)
        self.assertTrue(InventoryBalanceEvent.objects.filter(stock_move=move).exists())

    def test_balance_replay_is_idempotent(self):
        move = self._bulk_moves(1)[0]

        self.assertEqual(apply_stock_moves_to_balances([move]), 1)
        self.assertEqual(apply_stock_moves_to_balances([move]), 0)

        balance = InventoryStockBalance.objects.get(product_id=move.product_id)
        self.assertEqual(balance.qty_on_hand, Decimal("5"))
        self.assertEqual(InventoryBalanceEvent.objects.filter(stock_move=move).count(), 1)

    def test_balance_sync_query_count_does_not_grow_with_move_count(self):
        small_moves = self._bulk_moves(2, start=10)
        with CaptureQueriesContext(connection) as small_context:
            apply_stock_moves_to_balances(small_moves)

        second_warehouse = Warehouse.objects.create(
            company=self.company,
            branch=self.branch,
            code="WH-2",
            name="Second Warehouse",
        )
        larger_moves = self._bulk_moves(12, warehouse=second_warehouse, start=100)
        with CaptureQueriesContext(connection) as larger_context:
            apply_stock_moves_to_balances(larger_moves)

        self.assertLessEqual(len(larger_context), len(small_context) + 1)

    def test_location_rejects_cross_warehouse_parent(self):
        other = Warehouse.objects.create(
            company=self.company,
            branch=self.branch,
            code="WH-OTHER",
            name="Other Warehouse",
        )
        root = InventoryLocation.objects.create(
            company=self.company,
            branch=self.branch,
            warehouse=self.warehouse,
            name="Root",
            usage=InventoryLocation.Usage.VIEW,
        )
        child = InventoryLocation(
            company=self.company,
            branch=self.branch,
            warehouse=other,
            parent=root,
            name="Invalid Child",
        )

        with self.assertRaisesMessage(ValidationError, "same company, branch, and warehouse"):
            child.full_clean()

    def test_replenishment_snapshot_tracks_due_then_healthy_stock(self):
        product = self._product(500)
        StockMove.objects.create(
            company=self.company,
            product=product,
            warehouse=self.warehouse,
            direction=StockMove.Direction.IN,
            quantity=Decimal("7"),
            reference="REPLENISH-OPENING",
            created_by=self.user,
        )
        rule = InventoryReorderRule.objects.create(
            company=self.company,
            branch=self.branch,
            product=product,
            warehouse=self.warehouse,
            minimum_quantity=Decimal("10"),
            maximum_quantity=Decimal("20"),
            reorder_quantity=Decimal("0"),
            lead_time_days=2,
        )

        self.assertEqual(evaluate_replenishment_rules([rule]), 1)
        snapshot = InventoryReplenishmentSnapshot.objects.get(rule=rule)
        self.assertEqual(snapshot.status, InventoryReplenishmentSnapshot.Status.DUE)
        self.assertEqual(snapshot.quantity_available, Decimal("7"))
        self.assertEqual(snapshot.suggested_quantity, Decimal("13"))

        StockMove.objects.create(
            company=self.company,
            product=product,
            warehouse=self.warehouse,
            direction=StockMove.Direction.IN,
            quantity=Decimal("10"),
            reference="REPLENISH-RECOVERY",
            created_by=self.user,
        )
        self.assertEqual(evaluate_replenishment_rules([rule]), 0)
        snapshot.refresh_from_db()
        self.assertEqual(snapshot.status, InventoryReplenishmentSnapshot.Status.HEALTHY)
        self.assertEqual(snapshot.quantity_available, Decimal("17"))
        self.assertEqual(snapshot.suggested_quantity, Decimal("0"))

    def test_due_buy_replenishment_creates_one_idempotent_purchase_request(self):
        product = self._product(510)
        rule = InventoryReorderRule.objects.create(
            company=self.company,
            branch=self.branch,
            product=product,
            warehouse=self.warehouse,
            route=InventoryReorderRule.Route.BUY,
            minimum_quantity=Decimal("5"),
            maximum_quantity=Decimal("12"),
            reorder_quantity=Decimal("4"),
        )
        evaluate_replenishment_rules([rule], as_of=date(2026, 12, 29))
        snapshot = InventoryReplenishmentSnapshot.objects.get(rule=rule)

        created = create_purchase_request_from_replenishment(snapshot, self.user)
        request = PurchaseRequest.objects.get(pk=created.purchase_request_id)
        line = PurchaseRequestLine.objects.get(request=request)

        self.assertEqual(request.destination_warehouse_id, self.warehouse.pk)
        self.assertEqual(request.required_date, date(2026, 12, 29))
        self.assertEqual(line.product_id, product.pk)
        self.assertEqual(line.quantity, Decimal("4"))
        self.assertEqual(
            create_purchase_request_from_replenishment(created, self.user).purchase_request_id,
            request.pk,
        )

    def test_internal_reorder_rule_requires_another_source_warehouse(self):
        product = self._product(501)
        rule = InventoryReorderRule(
            company=self.company,
            branch=self.branch,
            product=product,
            warehouse=self.warehouse,
            route=InventoryReorderRule.Route.INTERNAL,
            source_warehouse=self.warehouse,
            maximum_quantity=Decimal("10"),
        )

        with self.assertRaisesMessage(ValidationError, "must differ"):
            rule.full_clean()

    def test_location_capacity_refresh_uses_lot_dimensions(self):
        product = self._product(502)
        location = InventoryLocation.objects.create(
            company=self.company,
            branch=self.branch,
            warehouse=self.warehouse,
            name="Dimensional Bin",
            capacity_length=Decimal("10"),
            capacity_width=Decimal("10"),
            capacity_height=Decimal("10"),
        )
        lot = InventoryLotSerial.objects.create(
            company=self.company,
            product=product,
            name="LOT-DIMENSIONAL",
            length=Decimal("1"),
            width=Decimal("2"),
            height=Decimal("3"),
        )
        InventoryStockBalance.objects.create(
            company=self.company,
            product=product,
            warehouse=self.warehouse,
            location=location,
            lot=lot,
            qty_on_hand=Decimal("2"),
        )

        self.assertEqual(refresh_inventory_location_capacity([location.pk]), 1)
        location.refresh_from_db()
        self.assertEqual(location.occupied_volume, Decimal("12.000000000000"))
        self.assertEqual(location.available_volume, Decimal("988.000000000000"))

    def test_native_inventory_transfer_posts_balanced_stock_moves(self):
        destination = Warehouse.objects.create(
            company=self.company,
            branch=self.branch,
            code="WH-TRANSFER-DEST",
            name="Transfer Destination",
        )
        product = self._product(503)
        StockMove.objects.create(
            company=self.company,
            product=product,
            warehouse=self.warehouse,
            direction=StockMove.Direction.IN,
            quantity=Decimal("8"),
            reference="TRANSFER-OPENING",
            created_by=self.user,
        )
        transfer = InventoryTransfer.objects.create(
            company=self.company,
            branch=self.branch,
            reference="IT-FOUNDATION-1",
            source_warehouse=self.warehouse,
            destination_warehouse=destination,
            transfer_date=date(2026, 12, 29),
        )
        line = InventoryTransferLine.objects.create(
            transfer=transfer,
            product=product,
            quantity=Decimal("3"),
        )

        ready_inventory_transfer(transfer, self.user)
        dispatch_inventory_transfer(transfer, self.user)
        completed = complete_inventory_transfer(transfer, self.user)

        line.refresh_from_db()
        self.assertEqual(completed.status, InventoryTransfer.Status.DONE)
        self.assertIsNotNone(line.source_stock_move_id)
        self.assertIsNotNone(line.destination_stock_move_id)
        self.assertEqual(
            StockMove.objects.filter(reference="IT-FOUNDATION-1").count(), 2
        )
        self.assertEqual(
            InventoryStockBalance.objects.get(
                product=product,
                warehouse=self.warehouse,
            ).qty_on_hand,
            Decimal("5"),
        )
        self.assertEqual(
            InventoryStockBalance.objects.get(
                product=product,
                warehouse=destination,
            ).qty_on_hand,
            Decimal("3"),
        )

    def test_transfer_preserves_exact_location_and_lot_provenance(self):
        destination = Warehouse.objects.create(
            company=self.company,
            branch=self.branch,
            code="WH-TRANSFER-EXACT",
            name="Exact Destination",
        )
        product = self._product(504)
        source_location = InventoryLocation.objects.create(
            company=self.company,
            branch=self.branch,
            warehouse=self.warehouse,
            name="A-01",
        )
        destination_location = InventoryLocation.objects.create(
            company=self.company,
            branch=self.branch,
            warehouse=destination,
            name="B-01",
        )
        lot = InventoryLotSerial.objects.create(
            company=self.company,
            product=product,
            name="LOT-EXACT-504",
            barcode="LOT-EXACT-504",
        )
        opening = StockMove.objects.bulk_create([
            StockMove(
                company=self.company,
                product=product,
                warehouse=self.warehouse,
                direction=StockMove.Direction.IN,
                quantity=Decimal("8"),
                reference="EXACT-OPENING",
                created_by=self.user,
            )
        ])[0]
        InventoryMovementDetail.objects.create(
            stock_move=opening,
            location=source_location,
            lot=lot,
        )
        apply_stock_moves_to_balances([opening])
        transfer = InventoryTransfer.objects.create(
            company=self.company,
            branch=self.branch,
            reference="IT-EXACT-1",
            source_warehouse=self.warehouse,
            destination_warehouse=destination,
            transfer_date=date(2026, 12, 29),
        )
        line = InventoryTransferLine.objects.create(
            transfer=transfer,
            product=product,
            quantity=Decimal("3"),
            source_location=source_location,
            destination_location=destination_location,
            lot=lot,
        )
        ready_inventory_transfer(transfer, self.user)
        dispatch_inventory_transfer(transfer, self.user)
        complete_inventory_transfer(transfer, self.user)
        line.refresh_from_db()

        details = list(
            InventoryMovementDetail.objects.filter(
                stock_move_id__in=[line.source_stock_move_id, line.destination_stock_move_id]
            ).order_by("stock_move_id")
        )
        self.assertEqual([(row.location_id, row.lot_id) for row in details], [
            (source_location.pk, lot.pk),
            (destination_location.pk, lot.pk),
        ])
        self.assertEqual(
            InventoryStockBalance.objects.get(
                product=product, location=destination_location, lot=lot
            ).qty_on_hand,
            Decimal("3"),
        )

    def test_incoming_stock_uses_product_putaway_rule(self):
        product = self._product(505)
        putaway = InventoryLocation.objects.create(
            company=self.company,
            branch=self.branch,
            warehouse=self.warehouse,
            name="Putaway Bin",
        )
        InventoryPutawayRule.objects.create(
            company=self.company,
            warehouse=self.warehouse,
            product=product,
            destination_location=putaway,
            priority=10,
        )
        move = StockMove.objects.bulk_create([
            StockMove(
                company=self.company,
                product=product,
                warehouse=self.warehouse,
                direction=StockMove.Direction.IN,
                quantity=Decimal("4"),
                reference="PUTAWAY-505",
                created_by=self.user,
            )
        ])[0]
        apply_stock_moves_to_balances([move])
        balance = InventoryStockBalance.objects.get(product=product)
        self.assertEqual(balance.location_id, putaway.pk)
        self.assertEqual(balance.qty_on_hand, Decimal("4"))

    def test_internal_replenishment_creates_one_native_transfer(self):
        source = Warehouse.objects.create(
            company=self.company,
            branch=self.branch,
            code="WH-INTERNAL-SOURCE",
            name="Internal Source",
        )
        product = self._product(506)
        rule = InventoryReorderRule.objects.create(
            company=self.company,
            branch=self.branch,
            product=product,
            warehouse=self.warehouse,
            source_warehouse=source,
            route=InventoryReorderRule.Route.INTERNAL,
            minimum_quantity=Decimal("5"),
            maximum_quantity=Decimal("12"),
            reorder_quantity=Decimal("4"),
        )
        evaluate_replenishment_rules([rule], as_of=date(2026, 12, 29))
        snapshot = InventoryReplenishmentSnapshot.objects.get(rule=rule)
        self.assertIsNotNone(snapshot.inventory_transfer_id)
        created = create_inventory_transfer_from_replenishment(snapshot, self.user)
        transfer = InventoryTransfer.objects.get(pk=created.inventory_transfer_id)
        self.assertEqual(transfer.source_warehouse_id, source.pk)
        self.assertEqual(transfer.destination_warehouse_id, self.warehouse.pk)
        self.assertEqual(transfer.lines.get().quantity, Decimal("4"))
        self.assertEqual(
            create_inventory_transfer_from_replenishment(created, self.user).inventory_transfer_id,
            transfer.pk,
        )

    def test_valuation_materialization_uses_balance_cost(self):
        product = self._product(507)
        location = InventoryLocation.objects.create(
            company=self.company,
            branch=self.branch,
            warehouse=self.warehouse,
            name="Valuation Bin",
        )
        InventoryStockBalance.objects.create(
            company=self.company,
            product=product,
            warehouse=self.warehouse,
            location=location,
            qty_on_hand=Decimal("3"),
            unit_cost=Decimal("12.50"),
        )
        self.assertEqual(
            materialize_inventory_valuation(
                self.company.pk, as_of=date(2026, 12, 29)
            ),
            1,
        )
        snapshot = InventoryValuationSnapshot.objects.get(
            company=self.company, warehouse=self.warehouse, product=product
        )
        self.assertEqual(snapshot.quantity, Decimal("3"))
        self.assertEqual(snapshot.total_value, Decimal("37.500000"))

    def test_inventory_accounting_consumes_receipt_layers_fifo(self):
        product = self._product(508)
        inventory_account = Account.objects.create(
            company=self.company,
            code="1100",
            name="Inventory",
            account_type=Account.AccountType.ASSET,
        )
        cogs_account = Account.objects.create(
            company=self.company,
            code="5100",
            name="COGS",
            account_type=Account.AccountType.EXPENSE,
        )
        variance_account = Account.objects.create(
            company=self.company,
            code="5190",
            name="Inventory Variance",
            account_type=Account.AccountType.EXPENSE,
        )
        journal = AccountJournal.objects.create(
            company=self.company,
            code="INV",
            name="Inventory Journal",
        )
        InventoryAccountingSettings.objects.create(
            company=self.company,
            journal=journal,
            inventory_account=inventory_account,
            cogs_account=cogs_account,
            variance_account=variance_account,
            auto_post=False,
        )

        product.purchase_price = Decimal("10")
        product.save(update_fields=["purchase_price", "updated_at"])
        first_receipt = StockMove.objects.create(
            company=self.company,
            product=product,
            warehouse=self.warehouse,
            direction=StockMove.Direction.IN,
            quantity=Decimal("2"),
            reference="GR-FIFO-1",
            created_by=self.user,
        )
        product.purchase_price = Decimal("20")
        product.save(update_fields=["purchase_price", "updated_at"])
        second_receipt = StockMove.objects.create(
            company=self.company,
            product=product,
            warehouse=self.warehouse,
            direction=StockMove.Direction.IN,
            quantity=Decimal("2"),
            reference="GR-FIFO-2",
            created_by=self.user,
        )

        outbound = StockMove.objects.create(
            company=self.company,
            product=product,
            warehouse=self.warehouse,
            direction=StockMove.Direction.OUT,
            quantity=Decimal("3"),
            reference="GI-FIFO-1",
            created_by=self.user,
        )

        first_layer = InventoryCostLayer.objects.get(stock_move=first_receipt)
        second_layer = InventoryCostLayer.objects.get(stock_move=second_receipt)
        self.assertEqual(first_layer.remaining_quantity, Decimal("0"))
        self.assertEqual(second_layer.remaining_quantity, Decimal("1"))
        self.assertEqual(
            InventoryCostLayerConsumption.objects.filter(outbound_stock_move=outbound).count(),
            2,
        )
        self.assertEqual(
            InventoryCostLayerConsumption.objects.filter(outbound_stock_move=outbound).aggregate(
                total=Sum("amount")
            )["total"],
            Decimal("40.000000"),
        )
        event = AccountingIntegrationEvent.objects.get(
            source_id=outbound.pk,
            event_type="stock_out",
        )
        self.assertEqual(event.amount, Decimal("40.000000"))

    def test_inventory_accounting_uses_product_category_rule_fallback(self):
        product = self._product(509)
        configured_inventory = Account.objects.create(
            company=self.company,
            code="1110",
            name="Configured Inventory",
            account_type=Account.AccountType.ASSET,
        )
        category_inventory = Account.objects.create(
            company=self.company,
            code="1120",
            name="Stockable Category Inventory",
            account_type=Account.AccountType.ASSET,
        )
        cogs_account = Account.objects.create(
            company=self.company,
            code="5110",
            name="COGS",
            account_type=Account.AccountType.EXPENSE,
        )
        variance_account = Account.objects.create(
            company=self.company,
            code="5191",
            name="Inventory Variance",
            account_type=Account.AccountType.EXPENSE,
        )
        journal = AccountJournal.objects.create(
            company=self.company,
            code="INV-CAT",
            name="Inventory Category Journal",
        )
        InventoryAccountingSettings.objects.create(
            company=self.company,
            journal=journal,
            inventory_account=configured_inventory,
            cogs_account=cogs_account,
            variance_account=variance_account,
            auto_post=False,
        )
        ProductAccountingRule.objects.create(
            company=self.company,
            scope=ProductAccountingRule.Scope.CATEGORY,
            reference=Product.ProductType.STOCKABLE,
            inventory_account=category_inventory,
        )
        product.purchase_price = Decimal("12")
        product.save(update_fields=["purchase_price", "updated_at"])

        move = StockMove.objects.create(
            company=self.company,
            product=product,
            warehouse=self.warehouse,
            direction=StockMove.Direction.IN,
            quantity=Decimal("2"),
            reference="GR-CATEGORY-1",
            created_by=self.user,
        )

        event = AccountingIntegrationEvent.objects.get(
            source_id=move.pk,
            event_type="stock_in",
        )
        self.assertEqual(event.payload["lines"][0]["account_id"], category_inventory.pk)

    def test_barcode_lookup_is_company_scoped(self):
        location = InventoryLocation.objects.create(
            company=self.company,
            branch=self.branch,
            warehouse=self.warehouse,
            name="Scan Bin",
            barcode="SCAN-INV-1",
        )
        result = lookup_inventory_barcode("SCAN-INV-1", company_id=self.company.pk)
        self.assertEqual(result["entity_type"], "location")
        self.assertEqual(result["id"], location.pk)
        self.assertIsNone(lookup_inventory_barcode("SCAN-INV-1", company_id=999999))

    def test_replenishment_query_count_does_not_grow_with_rule_count(self):
        def build_rules(count, start):
            products = [self._product(start + index) for index in range(count)]
            return InventoryReorderRule.objects.bulk_create(
                [
                    InventoryReorderRule(
                        company=self.company,
                        branch=self.branch,
                        product=product,
                        warehouse=self.warehouse,
                        minimum_quantity=Decimal("2"),
                        maximum_quantity=Decimal("8"),
                    )
                    for product in products
                ]
            )

        small_rules = build_rules(2, 600)
        with CaptureQueriesContext(connection) as small_context:
            evaluate_replenishment_rules(small_rules)

        larger_rules = build_rules(12, 700)
        with CaptureQueriesContext(connection) as larger_context:
            evaluate_replenishment_rules(larger_rules)

        self.assertLessEqual(len(larger_context), len(small_context) + 1)
