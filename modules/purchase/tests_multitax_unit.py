from decimal import Decimal
from unittest import TestCase

from .models import calculate_purchase_tax


class PurchaseMultiTaxUnitTests(TestCase):
    def test_additive_components_are_bounded_and_ordered(self):
        components = [
            {"rate": Decimal("10"), "price_include": False},
            {"rate": Decimal("5"), "price_include": False},
        ]
        self.assertEqual(calculate_purchase_tax(Decimal("100"), components), Decimal("15"))

    def test_inclusive_component_extracts_tax_from_gross_base(self):
        components = [{"rate": Decimal("11"), "price_include": True}]
        self.assertEqual(
            calculate_purchase_tax(Decimal("111"), components).quantize(Decimal("0.01")),
            Decimal("11.00"),
        )

    def test_more_than_twenty_components_do_not_expand_work(self):
        components = [{"rate": Decimal("1"), "price_include": False}] * 30
        self.assertEqual(calculate_purchase_tax(Decimal("100"), components), Decimal("20"))

