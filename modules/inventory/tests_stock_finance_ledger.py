from decimal import Decimal

from django.contrib.auth import get_user_model
from django.core.exceptions import ValidationError
from django.db import connection
from django.db.models import Sum
from django.test import TestCase
from django.test.utils import CaptureQueriesContext

from core.models import Company, Product, StockMove, Warehouse
from modules.finance.models import (
    Account,
    AccountJournal,
    AccountingIntegrationEvent,
    InventoryAccountingSettings,
    InventoryWarehouseAccountingRule,
    ProductAccountingRule,
)
from modules.organization.models import Branch

from .models import InventoryStockFinanceLedger, InventoryValuationReconciliation
from .services import (
    apply_stock_moves_to_balances,
    ensure_inventory_cost_layers,
    reconcile_inventory_valuation,
)
from modules.finance.services import post_inventory_stock_moves


class InventoryStockFinanceLedgerTests(TestCase):
    def setUp(self):
        self.company = Company.objects.create(code="SFL", name="Stock Finance Ledger Co")
        self.branch = Branch.objects.get(company=self.company, is_main=True)
        self.warehouse = Warehouse.objects.create(
            company=self.company,
            branch=self.branch,
            code="SFL-WH",
            name="Stock Finance Warehouse",
        )
        self.user = get_user_model().objects.create_user(username="sfl-user")
        self.inventory = Account.objects.create(
            company=self.company,
            code="SFL-1100",
            name="Inventory",
            account_type=Account.AccountType.ASSET,
        )
        self.cogs = Account.objects.create(
            company=self.company,
            code="SFL-5100",
            name="COGS",
            account_type=Account.AccountType.EXPENSE,
        )
        self.variance = Account.objects.create(
            company=self.company,
            code="SFL-5190",
            name="Inventory Variance",
            account_type=Account.AccountType.EXPENSE,
        )
        self.journal = AccountJournal.objects.create(
            company=self.company,
            code="SFL-J",
            name="Stock Finance Journal",
        )
        InventoryAccountingSettings.objects.create(
            company=self.company,
            journal=self.journal,
            inventory_account=self.inventory,
            cogs_account=self.cogs,
            variance_account=self.variance,
            auto_post=False,
        )

    def test_negative_stock_is_settled_by_later_receipt_and_is_idempotent(self):
        product = Product.objects.create(
            company=self.company,
            sku="SFL-SKU",
            name="Settlement Product",
            product_type=Product.ProductType.STOCKABLE,
            purchase_price=Decimal("10.00"),
        )
        outbound = StockMove.objects.bulk_create(
            [
                StockMove(
                    company=self.company,
                    product=product,
                    warehouse=self.warehouse,
                    direction=StockMove.Direction.OUT,
                    quantity=Decimal("5"),
                    reference="SFL-GI-1",
                    created_by=self.user,
                )
            ]
        )[0]
        post_inventory_stock_moves([outbound])

        product.purchase_price = Decimal("12.00")
        product.save(update_fields=["purchase_price", "updated_at"])
        inbound = StockMove.objects.bulk_create(
            [
                StockMove(
                    company=self.company,
                    product=product,
                    warehouse=self.warehouse,
                    direction=StockMove.Direction.IN,
                    quantity=Decimal("5"),
                    reference="SFL-GR-1",
                    created_by=self.user,
                )
            ]
        )[0]
        ensure_inventory_cost_layers([inbound])
        post_inventory_stock_moves([inbound])

        settlement = InventoryStockFinanceLedger.objects.get(
            kind=InventoryStockFinanceLedger.Kind.NEG_SETTLE,
            stock_move=inbound,
        )
        self.assertEqual(settlement.quantity, Decimal("5.000"))
        self.assertEqual(settlement.value, Decimal("10.000000"))
        self.assertEqual(
            InventoryStockFinanceLedger.objects.get(
                kind=InventoryStockFinanceLedger.Kind.COGS_REVAL,
                stock_move=inbound,
            ).value,
            Decimal("10.000000"),
        )
        revaluation = AccountingIntegrationEvent.objects.get(
            source_id=inbound.pk,
            event_type="inventory_negative_cogs_revaluation",
        )
        self.assertEqual(revaluation.amount, Decimal("10.00"))
        self.assertEqual(
            AccountingIntegrationEvent.objects.filter(
                source_id=inbound.pk,
                event_type="inventory_negative_cogs_revaluation",
            ).count(),
            1,
        )

        post_inventory_stock_moves([inbound])
        self.assertEqual(
            InventoryStockFinanceLedger.objects.filter(
                kind=InventoryStockFinanceLedger.Kind.NEG_SETTLE,
                stock_move=inbound,
            ).count(),
            1,
        )

    def test_stock_finance_ledger_rows_are_immutable(self):
        product = Product.objects.create(
            company=self.company,
            sku="SFL-IMM",
            name="Immutable Product",
            purchase_price=Decimal("8.00"),
        )
        move = StockMove.objects.bulk_create(
            [
                StockMove(
                    company=self.company,
                    product=product,
                    warehouse=self.warehouse,
                    direction=StockMove.Direction.IN,
                    quantity=Decimal("1"),
                    reference="SFL-IMM-GR",
                    created_by=self.user,
                )
            ]
        )[0]
        post_inventory_stock_moves([move])
        row = InventoryStockFinanceLedger.objects.get(stock_move=move, kind=InventoryStockFinanceLedger.Kind.IN)
        row.value = Decimal("99")
        with self.assertRaises(ValidationError):
            row.save()
        with self.assertRaises(ValidationError):
            row.delete()

    def test_negative_stock_settlement_cannot_overconsume_across_batch_receipts(self):
        product = Product.objects.create(
            company=self.company,
            sku="SFL-BATCH-SETTLE",
            name="Batch Settlement Product",
            purchase_price=Decimal("10.00"),
        )
        outbound = StockMove.objects.bulk_create(
            [
                StockMove(
                    company=self.company,
                    product=product,
                    warehouse=self.warehouse,
                    direction=StockMove.Direction.OUT,
                    quantity=Decimal("5"),
                    reference="SFL-BATCH-GI",
                    created_by=self.user,
                )
            ]
        )[0]
        post_inventory_stock_moves([outbound])
        product.purchase_price = Decimal("12.00")
        product.save(update_fields=["purchase_price", "updated_at"])
        inbounds = StockMove.objects.bulk_create(
            [
                StockMove(
                    company=self.company,
                    product=product,
                    warehouse=self.warehouse,
                    direction=StockMove.Direction.IN,
                    quantity=quantity,
                    reference=f"SFL-BATCH-GR-{quantity}",
                    created_by=self.user,
                )
                for quantity in (Decimal("3"), Decimal("3"))
            ]
        )
        ensure_inventory_cost_layers(inbounds)
        post_inventory_stock_moves(inbounds)
        settlements = InventoryStockFinanceLedger.objects.filter(
            kind=InventoryStockFinanceLedger.Kind.NEG_SETTLE,
        )
        self.assertEqual(settlements.count(), 2)
        self.assertEqual(settlements.aggregate(total=Sum("quantity"))["total"], Decimal("5.000"))
        self.assertEqual(
            InventoryStockFinanceLedger.objects.filter(
                kind=InventoryStockFinanceLedger.Kind.COGS_REVAL,
            ).aggregate(total=Sum("value"))["total"],
            Decimal("10.000000"),
        )

    def test_zero_cost_stock_move_still_has_finance_ledger_provenance(self):
        product = Product.objects.create(
            company=self.company,
            sku="SFL-ZERO",
            name="Zero Cost Product",
            purchase_price=Decimal("0.00"),
        )
        move = StockMove.objects.bulk_create(
            [
                StockMove(
                    company=self.company,
                    product=product,
                    warehouse=self.warehouse,
                    direction=StockMove.Direction.IN,
                    quantity=Decimal("1"),
                    reference="SFL-ZERO-GR",
                    created_by=self.user,
                )
            ]
        )[0]
        self.assertIsNone(post_inventory_stock_moves([move])[0])
        row = InventoryStockFinanceLedger.objects.get(
            stock_move=move,
            kind=InventoryStockFinanceLedger.Kind.IN,
        )
        self.assertEqual(row.value, Decimal("0.000000"))

    def test_warehouse_reconciliation_uses_each_warehouse_accounting_total(self):
        second_warehouse = Warehouse.objects.create(
            company=self.company,
            branch=self.branch,
            code="SFL-WH-2",
            name="Second Stock Finance Warehouse",
        )
        InventoryAccountingSettings.objects.filter(company=self.company).update(auto_post=True)
        product = Product.objects.create(
            company=self.company,
            sku="SFL-RECON",
            name="Reconciliation Product",
            purchase_price=Decimal("10.00"),
        )
        moves = StockMove.objects.bulk_create(
            [
                StockMove(
                    company=self.company,
                    product=product,
                    warehouse=self.warehouse,
                    direction=StockMove.Direction.IN,
                    quantity=Decimal("1"),
                    reference="SFL-RECON-1",
                    created_by=self.user,
                ),
                StockMove(
                    company=self.company,
                    product=product,
                    warehouse=second_warehouse,
                    direction=StockMove.Direction.IN,
                    quantity=Decimal("2"),
                    reference="SFL-RECON-2",
                    created_by=self.user,
                ),
            ]
        )
        apply_stock_moves_to_balances(moves)
        rows = reconcile_inventory_valuation(self.company.pk)
        by_warehouse = {row.warehouse_id: row for row in rows}
        self.assertEqual(by_warehouse[self.warehouse.pk].inventory_value, Decimal("10.000000"))
        self.assertEqual(by_warehouse[self.warehouse.pk].accounting_value, Decimal("10.000000"))
        self.assertEqual(by_warehouse[second_warehouse.pk].inventory_value, Decimal("20.000000"))
        self.assertEqual(by_warehouse[second_warehouse.pk].accounting_value, Decimal("20.000000"))
        self.assertEqual(
            by_warehouse[self.warehouse.pk].status,
            InventoryValuationReconciliation.Status.MATCHED,
        )

    def test_stock_finance_batch_query_count_is_constant(self):
        counts = []
        for size, prefix in ((2, "SFL-SMALL"), (12, "SFL-LARGE")):
            products = Product.objects.bulk_create(
                [
                    Product(
                        company=self.company,
                        sku=f"{prefix}-{index}",
                        name=f"{prefix} Product {index}",
                        purchase_price=Decimal("4.00"),
                    )
                    for index in range(size)
                ],
                batch_size=500,
            )
            moves = StockMove.objects.bulk_create(
                [
                    StockMove(
                        company=self.company,
                        product=product,
                        warehouse=self.warehouse,
                        direction=StockMove.Direction.IN,
                        quantity=Decimal("1"),
                        reference=f"{prefix}-GR-{index}",
                        created_by=self.user,
                    )
                    for index, product in enumerate(products)
                ],
                batch_size=500,
            )
            with CaptureQueriesContext(connection) as captured:
                post_inventory_stock_moves(moves)
            counts.append(len(captured))
        self.assertEqual(counts[0], counts[1])

    def test_warehouse_account_rule_overrides_product_account_rule(self):
        product = Product.objects.create(
            company=self.company,
            sku="SFL-WH-RULE",
            name="Warehouse Rule Product",
            purchase_price=Decimal("7.00"),
        )
        product_account = Account.objects.create(
            company=self.company,
            code="SFL-1120",
            name="Product Inventory",
            account_type=Account.AccountType.ASSET,
        )
        warehouse_account = Account.objects.create(
            company=self.company,
            code="SFL-1130",
            name="Warehouse Inventory",
            account_type=Account.AccountType.ASSET,
        )
        ProductAccountingRule.objects.create(
            company=self.company,
            scope=ProductAccountingRule.Scope.PRODUCT,
            reference=product.sku,
            inventory_account=product_account,
        )
        InventoryWarehouseAccountingRule.objects.create(
            company=self.company,
            warehouse=self.warehouse,
            inventory_account=warehouse_account,
        )
        move = StockMove.objects.bulk_create(
            [
                StockMove(
                    company=self.company,
                    product=product,
                    warehouse=self.warehouse,
                    direction=StockMove.Direction.IN,
                    quantity=Decimal("2"),
                    reference="SFL-WH-RULE-GR",
                    created_by=self.user,
                )
            ]
        )[0]
        post_inventory_stock_moves([move])
        event = AccountingIntegrationEvent.objects.get(source_id=move.pk, event_type="stock_in")
        self.assertEqual(event.payload["lines"][0]["account_id"], warehouse_account.pk)
