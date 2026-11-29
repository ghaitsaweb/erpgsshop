from datetime import date

from django.core.management.base import BaseCommand, CommandError

from modules.hr.attendance_integrity import scan_attendance_integrity


class Command(BaseCommand):
    help = "Scan approved raw attendance for integrity anomalies in resumable batches."

    def add_arguments(self, parser):
        parser.add_argument("company_id", type=int)
        parser.add_argument("date_from", type=date.fromisoformat)
        parser.add_argument("date_to", type=date.fromisoformat)
        parser.add_argument("--batch-size", type=int, default=200)
        parser.add_argument("--after-employee-id", type=int, default=0)

    def handle(self, *args, **options):
        cursor = options["after_employee_id"]
        created = 0
        try:
            while True:
                result = scan_attendance_integrity(
                    options["company_id"],
                    options["date_from"],
                    options["date_to"],
                    after_employee_id=cursor,
                    batch_size=options["batch_size"],
                )
                created += result["created"]
                cursor = result["next_cursor"]
                if result["complete"]:
                    break
        except Exception as exc:
            raise CommandError(str(exc)) from exc
        self.stdout.write(self.style.SUCCESS(f"Created {created} integrity cases; cursor={cursor}."))
