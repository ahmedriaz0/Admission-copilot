"""Right to erasure: remove a student from every store this application controls (D8.1)."""
from datetime import timedelta

from django.db import transaction
from django.utils import timezone

from .crypto import lookup_hash
from .models import ConsentLog, OtpChallenge, RateLimitBucket, VerificationAttempt


def _bucket_key(scope, who):
    return lookup_hash(f"rl:{scope}:{who}")


@transaction.atomic
def erase_student(user):
    """Deletes the account and everything keyed to the student's CNIC or mobile, including guardian details and card files.

    Cascades from the user cover: profile, board results, subject marks, entry tests, review items, result-card rows (their
    files are removed on commit), applications, shortlist, reminders and consent rows. This function also removes what has no
    link to the user row: OTP challenges (they hold identity details), CNIC verification attempts and rate-limit counters.
    Kept on purpose: AuditTrail rows, which carry no personal data (see docs/security_checklist.md)."""
    cnic_hashes, mobiles = {user.cnic_hash} if user.cnic_hash else set(), {user.mobile_enc} if user.mobile_enc else set()
    for g in ConsentLog.objects.filter(user=user, kind="guardian"):
        if g.guardian_cnic_enc:
            cnic_hashes.add(lookup_hash(g.guardian_cnic_enc))
        if g.guardian_mobile_enc:
            mobiles.add(g.guardian_mobile_enc)
    OtpChallenge.objects.filter(cnic_hash__in=cnic_hashes).delete()
    OtpChallenge.objects.filter(target_hash__in=[lookup_hash(m) for m in mobiles]).delete()
    VerificationAttempt.objects.filter(cnic_hash__in=cnic_hashes).delete()
    keys = [_bucket_key("cnic_target", h) for h in cnic_hashes] + [_bucket_key("sms_mobile", m) for m in mobiles]
    RateLimitBucket.objects.filter(key__in=keys).delete()
    user.delete()


def purge_stale(now=None):
    """Housekeeping for rows nobody needs any more. Returns how many were removed per kind."""
    now = now or timezone.now()
    day, week = now - timedelta(days=1), now - timedelta(days=7)
    return {
        "otp_challenges": OtpChallenge.objects.filter(expires_at__lt=day).delete()[0],
        "verification_attempts": VerificationAttempt.objects.filter(created_at__lt=day).delete()[0],
        "rate_limit_buckets": RateLimitBucket.objects.filter(window_start__lt=day).delete()[0],
        # consent given at step 1 by someone who never finished signing up
        "abandoned_consents": ConsentLog.objects.filter(user__isnull=True, created_at__lt=week, student_consent__isnull=True).delete()[0],
    }
