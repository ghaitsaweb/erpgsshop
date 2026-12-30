import json

from django.core.management.base import BaseCommand, CommandError

from modules.inventory.barcode import lookup_inventory_barcode


class Command(BaseCommand):
    help = "Resolve a physical Inventory barcode for mobile/scanner adapters."

    def add_arguments(self, parser):
        parser.add_argument("barcode")
        parser.add_argument("--company", type=int, dest="company_id")

    def handle(self, *args, **options):
        result = lookup_inventory_barcode(
            options["barcode"], company_id=options.get("company_id")
        )
        if result is None:
            raise CommandError("Barcode was not found in Inventory locations, lots, or packages.")
        self.stdout.write(json.dumps(result, sort_keys=True))
