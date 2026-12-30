from datetime import date

from django.core.management.base import BaseCommand, CommandError

from core.models import Company
from modules.inventory.models import InventoryLocation, InventoryReorderRule
from modules.inventory.services import (
    MAX_OPERATIONAL_LOCATION_BATCH,
    MAX_REPLENISHMENT_RULE_BATCH,
    evaluate_replenishment_rules,
    materialize_inventory_valuation,
    refresh_inventory_location_capacity,
)


class Command(BaseCommand):
    help = "Refresh Inventory replenishment, location capacity, and valuation snapshots."

    def add_arguments(self, parser):
        parser.add_argument("--company", type=int, required=True, dest="company_id")
        parser.add_argument("--batch-size", type=int, default=100)
        parser.add_argument("--date", default=None, help="Valuation date in YYYY-MM-DD format.")

    def handle(self, *args, **options):
        batch_size = options["batch_size"]
        if batch_size < 1 or batch_size > MAX_REPLENISHMENT_RULE_BATCH:
            raise CommandError(
                f"--batch-size must be between 1 and {MAX_REPLENISHMENT_RULE_BATCH}."
            )
        if not Company.objects.filter(pk=options["company_id"]).exists():
            raise CommandError("Company does not exist.")
        valuation_date = None
        if options.get("date"):
            try:
                valuation_date = date.fromisoformat(options["date"])
            except ValueError as exc:
                raise CommandError("--date must use YYYY-MM-DD format.") from exc

        cursor = 0
        evaluated = 0
        due = 0
        while True:
            # scale-guard: allow SG001 — scheduler uses bounded keyset batches.
            rules = list(
                InventoryReorderRule.objects.filter(
                    company_id=options["company_id"], pk__gt=cursor
                )
                .select_related("product", "warehouse", "source_warehouse", "vendor")
                .order_by("pk")[:batch_size]
            )
            if not rules:
                break
            due += evaluate_replenishment_rules(rules, as_of=valuation_date)
            evaluated += len(rules)
            cursor = rules[-1].pk

        capacity_cursor = 0
        capacity = 0
        while True:
            # scale-guard: allow SG001 — capacity refresh uses bounded keyset batches.
            locations = list(
                InventoryLocation.objects.filter(
                    company_id=options["company_id"], pk__gt=capacity_cursor
                )
                .order_by("pk")[:MAX_OPERATIONAL_LOCATION_BATCH]
            )
            if not locations:
                break
            capacity += refresh_inventory_location_capacity([row.pk for row in locations])
            capacity_cursor = locations[-1].pk

        valuation_rows = materialize_inventory_valuation(
            options["company_id"], as_of=valuation_date
        )
        self.stdout.write(
            self.style.SUCCESS(
                f"Operational refresh complete: {evaluated} rules ({due} due), "
                f"{capacity} locations, {valuation_rows} valuation rows."
            )
        )
