"""Database-backed rate limits shared by all gunicorn workers. Limits come from settings.RATE_LIMITS.

Fixed window per key, counted with single UPDATE statements, so two requests at the same instant cannot both take the last slot
(the database serialises UPDATEs on one row). A fixed window allows up to twice the limit across a window boundary; that is the
accepted trade-off for a counter that stays one row per key."""
import random
from datetime import timedelta

from django.conf import settings
from django.db import IntegrityError, transaction
from django.db.models import F
from django.utils import timezone

from accounts.crypto import lookup_hash
from accounts.models import RateLimitBucket


class RateLimited(Exception):
    def __init__(self, retry_after):
        self.retry_after = retry_after


def client_ip(request):
    """Behind our own proxy the last X-Forwarded-For entry is the address the proxy saw; otherwise trust only the socket."""
    if settings.BEHIND_PROXY:
        parts = [p.strip() for p in request.META.get("HTTP_X_FORWARDED_FOR", "").split(",") if p.strip()]
        if parts:
            return parts[-1]
    return request.META.get("REMOTE_ADDR", "unknown")


def hit(scope, who):
    """Count one request for (scope, who); raise RateLimited when over the limit. Rejected requests are not counted."""
    if not settings.RATE_LIMIT_ENABLED:
        return
    limit, window = settings.RATE_LIMITS[scope]
    key = lookup_hash(f"rl:{scope}:{who}")
    now = timezone.now()
    since = now - timedelta(seconds=window)
    q = RateLimitBucket.objects.filter(key=key)
    if q.filter(window_start__gt=since, count__lt=limit).update(count=F("count") + 1):
        return  # took a slot in the current window
    if q.filter(window_start__lte=since).update(window_start=now, count=1):
        return  # the old window had ended: this request opens a new one
    if not q.exists():
        try:
            with transaction.atomic():
                RateLimitBucket.objects.create(key=key, window_start=now, count=1)
            return
        except IntegrityError:  # someone created it a moment ago: count against theirs
            return hit(scope, who)
    b = q.first()
    if b is None or b.window_start <= since:  # window rolled over between the checks
        return hit(scope, who)
    if random.random() < 0.01:  # housekeeping: drop buckets idle for a day
        RateLimitBucket.objects.filter(window_start__lt=now - timedelta(days=1)).delete()
    raise RateLimited(max(1, int((b.window_start + timedelta(seconds=window) - now).total_seconds()) + 1))
