"""Reviewer decisions on self-reported results (the safety net for self-declared identity)."""
from django.db import DatabaseError, transaction
from django.utils import timezone

from applications.models import AuditTrail

from . import gazette
from .models import BoardResult, ReviewItem

DECISIONS = ("verified", "rejected", "dismissed")


def gazette_comparison(item):
    """One plain sentence for the reviewer: what the gazette says about this result, compared with the student's profile.

    Returns (text, matches) where matches is True/False/None (None = nothing to compare)."""
    r = item.board_result
    if r is None:
        return f"No result is attached to this item ({item.detail or 'flagged by the student'}).", None
    try:
        rec = gazette.find(r.roll_number, {"matric_9": 9, "matric_10": 10, "inter_1": 11, "inter_2": 12}[r.level], r.year, r.board)
    except DatabaseError:
        return "The gazette database could not be reached.", None
    if rec is None:
        return "No gazette record exists for this board, roll number and year.", None
    p = item.profile
    name_ok = gazette.similar(rec.name, p.full_name)
    parts = [f"Gazette name '{rec.name}' {'matches' if name_ok else 'does NOT match'} the profile name '{p.full_name}'"]
    if rec.father_name is None:
        parts.append("the gazette table has no father's name yet")
        father_ok = True
    else:
        father_ok = gazette.similar(rec.father_name, p.father_name)
        parts.append(f"gazette father '{rec.father_name}' {'matches' if father_ok else 'does NOT match'} '{p.father_name}'")
    if rec.marks is not None and r.marks_obtained is not None:
        same = rec.marks == r.marks_obtained
        parts.append(f"gazette marks {rec.marks} {'equal' if same else 'DIFFER from'} the entered {r.marks_obtained}")
        return "; ".join(parts) + ".", name_ok and father_ok and same
    return "; ".join(parts) + ".", name_ok and father_ok


def status_line(item):
    """Short queue text combining the name-match state."""
    text, ok = gazette_comparison(item)
    return ("MATCH: " if ok else "CHECK: " if ok is False else "") + text


@transaction.atomic
def decide(item, reviewer, decision, note=""):
    """Apply a reviewer decision. Raises ValueError with a plain message if the decision is not allowed."""
    item = ReviewItem.objects.select_for_update().get(pk=item.pk)
    if item.resolved_at:
        raise ValueError("This item was already decided.")
    if decision not in DECISIONS:
        raise ValueError("Choose verified, rejected or dismissed.")
    note = (note or "").strip()
    r = item.board_result
    if decision in ("verified", "rejected") and r is None:
        raise ValueError("There is no result attached to this item; the only possible decision is 'dismissed'.")
    if decision in ("rejected", "dismissed") and not note:
        raise ValueError("Write a short reason for this decision.")
    if decision == "verified":
        has_card = hasattr(r, "card")
        _, matches = gazette_comparison(item)
        if not has_card and not matches:
            raise ValueError("Cannot verify: there is no result card and no matching gazette record to check the marks against.")
    if r is not None and decision != "dismissed":
        r.status = BoardResult.Status.VERIFIED if decision == "verified" else BoardResult.Status.REJECTED
        r.save(update_fields=["status"])
    item.decision, item.note, item.resolved_by, item.resolved_at = decision, note, reviewer, timezone.now()
    item.save(update_fields=["decision", "note", "resolved_by", "resolved_at"])
    # No personal data in the audit row (it is never deleted); the reviewer's note stays on the item and goes with the student.
    AuditTrail.objects.create(actor=reviewer, action=f"review.{decision}", object_type="board_result" if r else "review_item",
                              object_id=str(r.pk if r else item.pk), metadata={"review_item": item.pk, "reason": item.reason})
    return item
