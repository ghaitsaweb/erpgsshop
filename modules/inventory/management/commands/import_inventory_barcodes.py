import csv

from django.core.management.base import BaseCommand, CommandError
from django.db import transaction

from modules.inventory.models import InventoryLocation, InventoryLotSerial, InventoryPackage


MAX_IMPORT_ROWS = 1000
ENTITY_MODELS = {
    "location": InventoryLocation,
    "lot": InventoryLotSerial,
    "package": InventoryPackage,
}


class Command(BaseCommand):
    help = "Import bounded Inventory location, lot, and package barcodes from CSV."

    def add_arguments(self, parser):
        parser.add_argument("csv_path")
        parser.add_argument("--company", type=int, required=True, dest="company_id")
        parser.add_argument("--dry-run", action="store_true")
        parser.add_argument("--batch-size", type=int, default=250)

    def handle(self, *args, **options):
        batch_size = options["batch_size"]
        if batch_size < 1 or batch_size > MAX_IMPORT_ROWS:
            raise CommandError(f"--batch-size must be between 1 and {MAX_IMPORT_ROWS}.")
        updates = {key: [] for key in ENTITY_MODELS}
        seen = set()
        total = 0
        with open(options["csv_path"], newline="", encoding="utf-8-sig") as source:
            reader = csv.DictReader(source)
            required = {"entity_type", "id", "barcode"}
            if not reader.fieldnames or not required.issubset(set(reader.fieldnames)):
                raise CommandError("CSV headers must include entity_type,id,barcode.")
            with transaction.atomic():
                for row in reader:
                    total += 1
                    if total > MAX_IMPORT_ROWS:
                        raise CommandError(f"Barcode import is limited to {MAX_IMPORT_ROWS} rows.")
                    entity_type = (row.get("entity_type") or "").strip().lower()
                    if entity_type not in ENTITY_MODELS:
                        raise CommandError(f"Unsupported entity_type: {entity_type}.")
                    try:
                        record_id = int(row.get("id") or 0)
                    except ValueError as exc:
                        raise CommandError(f"Invalid id on row {total}.") from exc
                    barcode = (row.get("barcode") or "").strip()
                    if not record_id or not barcode:
                        raise CommandError(f"id and barcode are required on row {total}.")
                    key = (entity_type, record_id)
                    if key in seen:
                        raise CommandError(f"Duplicate record on row {total}: {key}.")
                    seen.add(key)
                    model = ENTITY_MODELS[entity_type]
                    record = model.objects.filter(
                        pk=record_id, company_id=options["company_id"]
                    ).first()
                    if record is None:
                        raise CommandError(
                            f"{entity_type} {record_id} is not in company {options['company_id']}."
                        )
                    record.barcode = barcode
                    updates[entity_type].append(record)
                    if len(updates[entity_type]) >= batch_size:
                        model.objects.bulk_update(updates[entity_type], ["barcode"], batch_size=batch_size)
                        updates[entity_type] = []
                if not options["dry_run"]:
                    for entity_type, records in updates.items():
                        if records:
                            ENTITY_MODELS[entity_type].objects.bulk_update(
                                records, ["barcode"], batch_size=batch_size
                            )
                else:
                    transaction.set_rollback(True)
        self.stdout.write(
            self.style.SUCCESS(
                f"Inventory barcode import {'validated' if options['dry_run'] else 'completed'}: {total} rows."
            )
        )
