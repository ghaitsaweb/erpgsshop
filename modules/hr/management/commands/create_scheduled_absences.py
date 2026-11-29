from datetime import date

from django.core.management.base import BaseCommand, CommandError

from modules.hr.attendance_engine import create_scheduled_absences


class Command(BaseCommand):
    help = "Create absent attendance rows for active scheduled employees without attendance or approved leave."

    def add_arguments(self, parser):
        parser.add_argument("company_id", type=int)
        parser.add_argument("work_date", type=date.fromisoformat)
        parser.add_argument("--batch-size", type=int, default=200)
        parser.add_argument("--after-employee-id", type=int, default=0)

    def handle(self, *args, **options):
        cursor = options["after_employee_id"]
        created = 0
        try:
            while True:
                result = create_scheduled_absences(
                    options["company_id"],
                    options["work_date"],
                    after_employee_id=cursor,
                    batch_size=options["batch_size"],
                )
                created += result["created"]
                cursor = result["next_cursor"]
                if result["complete"]:
                    break
        except Exception as exc:
            raise CommandError(str(exc)) from exc
        self.stdout.write(self.style.SUCCESS(f"Created {created} absent rows; cursor={cursor}."))
