from datetime import date

from django.core.management.base import BaseCommand

from apps.notifications.reminders import run_reminders


class Command(BaseCommand):
    help = "Send WhatsApp reminders for due services, AMC renewals and staff daily digests (idempotent)."

    def add_arguments(self, parser):
        parser.add_argument("--date", type=date.fromisoformat, help="Run as if today were YYYY-MM-DD")

    def handle(self, *args, **options):
        summary = run_reminders(today=options["date"])
        self.stdout.write(
            f"sent={summary.sent} failed={summary.failed} skipped={summary.skipped} already_done={summary.already_done}"
        )
        for err in summary.errors:
            self.stderr.write(err)
        if summary.failed:
            raise SystemExit(1)  # non-zero so cron/monitoring notices
