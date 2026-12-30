import csv
import json
from datetime import date

from django.core.management.base import BaseCommand, CommandError

from core.models import Warehouse
from modules.inventory.services import inventory_valuation_report


class Command(BaseCommand):
    help = "Materialize and print the bounded Inventory valuation report."

    def add_arguments(self, parser):
        parser.add_argument("--company", type=int, required=True, dest="company_id")
        parser.add_argument("--warehouse", type=int, action="append", dest="warehouse_ids")
        parser.add_argument("--date", default=None, help="Valuation date in YYYY-MM-DD format.")
        parser.add_argument("--format", choices=["json", "csv"], default="json")

    def handle(self, *args, **options):
        valuation_date = None
        if options.get("date"):
            try:
                valuation_date = date.fromisoformat(options["date"])
            except ValueError as exc:
                raise CommandError("--date must use YYYY-MM-DD format.") from exc
        warehouse_ids = options.get("warehouse_ids") or []
        if warehouse_ids:
            valid = set(
                Warehouse.objects.filter(
                    company_id=options["company_id"], pk__in=warehouse_ids
                ).values_list("pk", flat=True)
            )
            missing = sorted(set(warehouse_ids) - valid)
            if missing:
                raise CommandError(f"Warehouse(s) outside the company scope: {missing}.")
        rows = inventory_valuation_report(
            options["company_id"], warehouse_ids=warehouse_ids, as_of=valuation_date
        )
        if options["format"] == "csv":
            writer = csv.writer(self.stdout)
            writer.writerow(["valuation_date", "warehouse", "product", "sku", "quantity", "unit_cost", "total_value"])
            for row in rows:
                writer.writerow([
                    row.valuation_date.isoformat(),
                    row.warehouse.code,
                    row.product.name,
                    row.product.sku,
                    str(row.quantity),
                    str(row.unit_cost),
                    str(row.total_value),
                ])
            return
        self.stdout.write(
            json.dumps(
                [
                    {
                        "valuation_date": row.valuation_date.isoformat(),
                        "warehouse": row.warehouse.code,
                        "warehouse_id": row.warehouse_id,
                        "product": row.product.name,
                        "sku": row.product.sku,
                        "product_id": row.product_id,
                        "quantity": str(row.quantity),
                        "unit_cost": str(row.unit_cost),
                        "total_value": str(row.total_value),
                    }
                    for row in rows
                ],
                sort_keys=True,
            )
        )
