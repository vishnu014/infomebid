from django.conf import settings
from django.core.management.base import BaseCommand

from apps.auctions.services.clock import run_forever


class Command(BaseCommand):
    help = "Run the server-authoritative auction clock (closes expired lots, announces going once/twice)."

    def add_arguments(self, parser):
        parser.add_argument("--interval", type=float, default=settings.AUCTION_CLOCK_INTERVAL)

    def handle(self, *args, **opts):
        self.stdout.write(self.style.SUCCESS(f"Auction clock started (every {opts['interval']}s). Ctrl+C to stop."))
        try:
            run_forever(opts["interval"])
        except KeyboardInterrupt:
            self.stdout.write("Clock stopped.")
