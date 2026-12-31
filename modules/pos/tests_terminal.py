import json
from datetime import time
from decimal import Decimal

from django.contrib.auth import get_user_model
from django.test import TestCase
from django.urls import reverse
from django.utils import timezone

from core.models import Company, Product, Warehouse
from modules.finance.models import Account, AccountJournal, JournalEntry, POSAccountingSettings, POSOrderAccounting

from .models import KitchenTicket, POSOrder, POSOrderLine, POSRegister, POSSession, RestaurantTable
from .retail_models import (
    POSArea,
    POSPayment,
    POSPaymentMethod,
    POSProfile,
    POSReservation,
    POSReservationLine,
)


class POSTerminalFlowTests(TestCase):
    def setUp(self):
        self.user = get_user_model().objects.create_superuser("terminal-admin", "terminal@example.com", "secret")
        self.company = Company.objects.create(code="TERM", name="Terminal Company", currency="IDR")
        self.warehouse = Warehouse.objects.create(company=self.company, code="MAIN", name="Main Warehouse")
        self.product = Product.objects.create(
            company=self.company, sku="COFFEE-1", barcode="8990001", name="Coffee", sale_price=Decimal("25000"), purchase_price=Decimal("9000")
        )
        self.profile = POSProfile.objects.create(
            company=self.company, code="FNB", name="Main F&B", profile_type=POSProfile.ProfileType.FNB,
            warehouse=self.warehouse, use_area_table=True,
        )
        self.register = POSRegister.objects.create(
            company=self.company, profile=self.profile, code="REG-1", name="Main Register",
            warehouse=self.warehouse, register_type=POSRegister.RegisterType.FNB,
        )
        self.session = POSSession.objects.create(register=self.register, opened_by=self.user, opening_cash=Decimal("100000"))
        self.payment_method = POSPaymentMethod.objects.create(
            company=self.company, code="CASH", name="Cash", method_type="cash",
        )
        cash = Account.objects.create(company=self.company, code="1100", name="Cash", account_type=Account.AccountType.ASSET)
        revenue = Account.objects.create(company=self.company, code="4100", name="POS Sales", account_type=Account.AccountType.INCOME)
        journal = AccountJournal.objects.create(
            company=self.company, code="POS", name="POS Sales Journal", journal_type=AccountJournal.JournalType.SALES,
            default_debit_account=cash, default_credit_account=revenue,
        )
        POSAccountingSettings.objects.create(
            profile=self.profile, journal=journal, sales_account=revenue, cash_account=cash,
        )
        self.client.force_login(self.user)

    def _post_json(self, url, payload):
        return self.client.post(url, data=json.dumps(payload), content_type="application/json")

    def test_terminal_get_renders_products_tables_and_payment_methods(self):
        table = RestaurantTable.objects.create(register=self.register, name="T-01", area="Main", seats=2)

        response = self.client.get(reverse("pos_terminal"))

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Coffee")
        self.assertContains(response, "T-01")
        self.assertContains(response, "Cash")

    def test_terminal_payment_posts_order_accounting_and_kitchen_ticket(self):
        table = RestaurantTable.objects.create(register=self.register, name="T-01", area="Main", seats=2)

        created = self._post_json(
            reverse("pos_terminal_order_create"),
            {
                "session_id": self.session.pk,
                "order_type": "dine_in",
                "table_id": table.pk,
                "items": [{"product_id": self.product.pk, "quantity": "2"}],
            },
        )
        self.assertEqual(created.status_code, 201, created.content)
        order_id = created.json()["order"]["id"]
        order = POSOrder.objects.get(pk=order_id)
        self.assertEqual(order.total, Decimal("50000.00"))
        table.refresh_from_db()
        self.assertEqual(table.status, RestaurantTable.Status.OCCUPIED)

        paid = self._post_json(
            reverse("pos_terminal_order_pay", args=[order.pk]),
            {"payment_method_id": self.payment_method.pk, "reference": "CASH-001"},
        )

        self.assertEqual(paid.status_code, 200, paid.content)
        order.refresh_from_db()
        accounting = POSOrderAccounting.objects.get(order=order)
        self.assertEqual(order.status, POSOrder.Status.PAID)
        self.assertEqual(order.paid_amount, order.total)
        self.assertEqual(POSPayment.objects.get(order=order).amount, Decimal("50000.00"))
        self.assertEqual(accounting.status, POSOrderAccounting.Status.POSTED)
        self.assertEqual(accounting.journal_entry.status, JournalEntry.Status.POSTED)
        self.assertEqual(KitchenTicket.objects.filter(order=order).count(), 1)
        self.assertEqual(order.lines.get().fnb_state, "queued")

    def test_terminal_rejects_payments_without_pos_accounting_configuration(self):
        POSAccountingSettings.objects.filter(profile=self.profile).delete()
        created = self._post_json(
            reverse("pos_terminal_order_create"),
            {"session_id": self.session.pk, "order_type": "retail", "items": [{"product_id": self.product.pk}]},
        )
        order_id = created.json()["order"]["id"]

        paid = self._post_json(
            reverse("pos_terminal_order_pay", args=[order_id]),
            {"payment_method_id": self.payment_method.pk},
        )

        self.assertEqual(paid.status_code, 400)
        order = POSOrder.objects.get(pk=order_id)
        self.assertEqual(order.status, POSOrder.Status.OPEN)
        self.assertFalse(POSPayment.objects.filter(order=order).exists())

    def test_terminal_holds_order_and_supports_split_payment(self):
        created = self._post_json(
            reverse("pos_terminal_order_create"),
            {"session_id": self.session.pk, "order_type": "retail", "items": [{"product_id": self.product.pk}]},
        )
        self.assertEqual(created.status_code, 201, created.content)
        order_id = created.json()["order"]["id"]

        state = self.client.get(reverse("pos_terminal_state"), {"session_id": self.session.pk})
        self.assertEqual(state.status_code, 200)
        self.assertEqual(state.json()["orders"][0]["status"], POSOrder.Status.OPEN)

        first = self._post_json(
            reverse("pos_terminal_order_pay", args=[order_id]),
            {"payment_method_id": self.payment_method.pk, "amount": "10000"},
        )
        self.assertEqual(first.status_code, 200, first.content)
        self.assertEqual(first.json()["order"]["status"], POSOrder.Status.OPEN)
        self.assertEqual(first.json()["order"]["remaining_amount"], "15000.00")

        second = self._post_json(
            reverse("pos_terminal_order_pay", args=[order_id]),
            {"payment_method_id": self.payment_method.pk, "amount": "15000"},
        )
        self.assertEqual(second.status_code, 200, second.content)
        order = POSOrder.objects.get(pk=order_id)
        self.assertEqual(order.status, POSOrder.Status.PAID)
        self.assertEqual(POSPayment.objects.filter(order=order).count(), 2)
        self.assertEqual(POSOrderAccounting.objects.get(order=order).status, POSOrderAccounting.Status.POSTED)

    def test_terminal_converts_reservation_to_open_order(self):
        area = POSArea.objects.create(company=self.company, name="Main Floor")
        table = RestaurantTable.objects.create(
            register=self.register, name="R-01", area="Main Floor", pos_area=area, seats=2,
            status=RestaurantTable.Status.RESERVED,
        )
        reservation = POSReservation.objects.create(
            reference="RSV-001",
            profile=self.profile,
            guest_display_name="Walk-in Guest",
            reservation_date=timezone.localdate(),
            start_time=time(12, 0),
            area=area,
            primary_table=table,
            pax=2,
            state=POSReservation.State.CONFIRMED,
        )
        reservation.tables.add(table)
        POSReservationLine.objects.create(reservation=reservation, product=self.product, quantity=2)

        response = self._post_json(
            reverse("pos_terminal_order_create"),
            {"session_id": self.session.pk, "reservation_id": reservation.pk, "items": []},
        )
        self.assertEqual(response.status_code, 201, response.content)
        order = POSOrder.objects.get(pk=response.json()["order"]["id"])
        reservation.refresh_from_db()
        table.refresh_from_db()
        self.assertEqual(order.order_type, POSOrder.OrderType.DINE_IN)
        self.assertEqual(order.restaurant_table_id, table.pk)
        self.assertEqual(order.pax, 2)
        self.assertEqual(reservation.state, POSReservation.State.CONVERTED)
        self.assertEqual(reservation.converted_order_id, order.pk)
        self.assertEqual(table.status, RestaurantTable.Status.OCCUPIED)

    def test_terminal_kitchen_transition_and_cancel_release_table(self):
        table = RestaurantTable.objects.create(register=self.register, name="T-02", area="Main", seats=2)
        created = self._post_json(
            reverse("pos_terminal_order_create"),
            {
                "session_id": self.session.pk,
                "order_type": "dine_in",
                "table_id": table.pk,
                "items": [{"product_id": self.product.pk}],
            },
        )
        order_id = created.json()["order"]["id"]
        cancelled = self._post_json(reverse("pos_terminal_order_cancel", args=[order_id]), {})
        self.assertEqual(cancelled.status_code, 200, cancelled.content)
        table.refresh_from_db()
        self.assertEqual(table.status, RestaurantTable.Status.AVAILABLE)

        created = self._post_json(
            reverse("pos_terminal_order_create"),
            {
                "session_id": self.session.pk,
                "order_type": "dine_in",
                "table_id": table.pk,
                "items": [{"product_id": self.product.pk}],
            },
        )
        order_id = created.json()["order"]["id"]
        paid = self._post_json(
            reverse("pos_terminal_order_pay", args=[order_id]),
            {"payment_method_id": self.payment_method.pk},
        )
        self.assertEqual(paid.status_code, 200, paid.content)
        ticket = KitchenTicket.objects.get(order_id=order_id)
        for action, expected in (("prepare", KitchenTicket.Status.PREPARING), ("ready", KitchenTicket.Status.READY), ("serve", KitchenTicket.Status.SERVED)):
            response = self._post_json(
                reverse("pos_terminal_kitchen_action", args=[ticket.pk]), {"action": action}
            )
            self.assertEqual(response.status_code, 200, response.content)
            ticket.refresh_from_db()
            self.assertEqual(ticket.status, expected)
