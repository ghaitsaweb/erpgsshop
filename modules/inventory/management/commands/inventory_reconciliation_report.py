from django.core.management.base import BaseCommand, CommandError

from modules.inventory.services import reconcile_inventory_valuation


class Command(BaseCommand):
    help = "Refresh and print bounded Inventory valuation/accounting reconciliation rows."

    def add_arguments(self, parser):
        parser.add_argument("company_id", type=int)
        parser.add_argument("--date", dest="as_of")
        parser.add_argument("--warehouse", dest="warehouse_ids", action="append", type=int)

    def handle(self, *args, **options):
        as_of = None
        if options.get("as_of"):
            from datetime import date

            try:
                as_of = date.fromisoformat(options["as_of"])
            except ValueError as exc:
                raise CommandError("--date must use YYYY-MM-DD.") from exc
        rows = reconcile_inventory_valuation(
            options["company_id"],
            as_of=as_of,
            warehouse_ids=options.get("warehouse_ids"),
        )
        self.stdout.write("warehouse_id,inventory_value,accounting_value,variance,status")
        for row in rows:
            self.stdout.write(
                f"{row.warehouse_id},{row.inventory_value},{row.accounting_value},{row.variance},{row.status}"
            )
