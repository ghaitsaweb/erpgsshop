from django.core.management.base import BaseCommand, CommandError

from core.models import StockMove
from modules.finance.services import post_inventory_stock_moves


MAX_ACCOUNTING_BATCH = 250


class Command(BaseCommand):
    help = "Replay Inventory StockMove accounting adapters for bulk-created movements."

    def add_arguments(self, parser):
        parser.add_argument("--batch-size", type=int, default=100)
        parser.add_argument("--after-id", type=int, default=0)

    def handle(self, *args, **options):
        batch_size = options["batch_size"]
        if batch_size < 1 or batch_size > MAX_ACCOUNTING_BATCH:
            raise CommandError(f"--batch-size must be between 1 and {MAX_ACCOUNTING_BATCH}.")
        cursor = max(options["after_id"], 0)
        processed = 0
        while True:
            # scale-guard: allow SG001 — accounting replay uses bounded keyset batches.
            moves = list(
                StockMove.objects.filter(pk__gt=cursor)
                .select_related("product")
                .order_by("pk")[:batch_size]
            )
            if not moves:
                break
            # The Finance adapter is idempotent by (source, move, event type).
            post_inventory_stock_moves(moves)
            processed += len(moves)
            cursor = moves[-1].pk
        self.stdout.write(self.style.SUCCESS(f"Inventory accounting replay complete: {processed} moves."))
