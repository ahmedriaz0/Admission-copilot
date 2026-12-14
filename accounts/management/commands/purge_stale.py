"""Run daily (cron or a scheduled job): removes expired OTP challenges and other rows nobody needs."""
from django.core.management.base import BaseCommand

from accounts.erasure import purge_stale


class Command(BaseCommand):
    help = "Delete expired OTP challenges, old verification attempts and rate-limit counters, and abandoned consents."

    def handle(self, *a, **o):
        for k, n in purge_stale().items():
            self.stdout.write(f"{k}: {n} removed")
