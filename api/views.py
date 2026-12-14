"""REST endpoints following api/openapi.yaml. Plain Django views to stay light; DRF can wrap them later.

Identity (api/identity.py) and SMS (api/sms.py) are adapters. Without DEMO_MODE and real credentials they return 503 (E4)
instead of faking success. Not built yet: the chatbot and submission to the university (PU adapter, D6.2).
"""
import json
import random
import re
from datetime import timedelta
from difflib import SequenceMatcher
from functools import wraps

from django.conf import settings
from django.core import signing
from django.core.exceptions import ValidationError
from django.db import DatabaseError, connection, transaction
from django.http import HttpResponse, JsonResponse
from django.utils import timezone
from django.views.decorators.csrf import csrf_exempt

from accounts.crypto import lookup_hash
from accounts.models import ConsentLog, OtpChallenge, Profile, User, VerificationAttempt
from applications.models import Application, AuditTrail, Reminder, Shortlist
from applications.validation import validate_application_payload
from catalog.models import Program
from results.models import BoardResult, EntryTestScore, ReviewItem, StudentResult

from . import engine
from .identity import self_declared, verifier

LEVEL_CLASS = {"matric_10": 10, "inter_1": 11, "inter_2": 12}
CNIC_RE, MOBILE_RE = re.compile(r"^\d{13}$"), re.compile(r"^03\d{9}$")


def normalize_mobile(raw):
    """0300-1234567, 0300 1234567, +92 300 1234567, 00923001234567 and 923001234567 all become 03001234567."""
    d = re.sub(r"[\s\-()]", "", str(raw))
    d = re.sub(r"^(\+92|0092|92)", "0", d)
    return d if MOBILE_RE.match(d) else None


DISCLAIMER = "An estimate from past data, not a guarantee of admission."


class ApiError(Exception):
    def __init__(self, status, code, message, **extra):
        self.status, self.body = status, {"code": code, "message": message, **extra}


def endpoint(*methods, auth=True):
    def deco(fn):
        @wraps(fn)
        def wrapper(request, **kw):
            if request.method not in methods:
                return JsonResponse({"code": "method_not_allowed", "message": "Method not allowed."}, status=405)
            try:
                request.json = {}
                if request.body and request.content_type == "application/json":
                    try:
                        request.json = json.loads(request.body)
                    except ValueError:
                        raise ApiError(400, "bad_request", "Malformed JSON.")
                if auth:
                    token = request.headers.get("Authorization", "").removeprefix("Bearer ")
                    try:
                        uid = signing.loads(token, salt="auth", max_age=86400)["uid"]
                        request.user_obj = User.objects.get(pk=uid)
                    except (signing.BadSignature, User.DoesNotExist):
                        raise ApiError(401, "unauthorized", "Sign in first.")
                    request.profile = request.user_obj.profile
                out = fn(request, **kw)
                if isinstance(out, HttpResponse):
                    return out
                status, body = out if isinstance(out, tuple) else (200, out)
                return JsonResponse(body, safe=False, status=status)
            except ApiError as e:
                return JsonResponse(e.body, status=e.status)
        return csrf_exempt(wrapper)  # token auth in a header, no cookies, so CSRF does not apply
    return deco


def need(body, *keys):
    missing = [k for k in keys if body.get(k) in (None, "")]
    if missing:
        raise ApiError(422, "invalid", "Validation failed.", fields={k: ["Required."] for k in missing})


def ids(request, name):
    try:
        return [int(x) for x in request.GET.get(name, "").split(",") if x]
    except ValueError:
        raise ApiError(400, "bad_request", f"{name} must be integers.")


# ---- step 1-2: consent and identity -------------------------------------------------

@endpoint("POST", auth=False)
def consent(request):
    b = request.json
    if b.get("granted") is not True:
        raise ApiError(422, "consent_required", "You cannot continue without consent.")
    need(b, "policy_version")
    c = ConsentLog.objects.create(kind="data_processing", granted=True, policy_version=b["policy_version"])
    g = b.get("guardian")
    if g:
        g["mobile"] = normalize_mobile(g.get("mobile", ""))
        if not (CNIC_RE.match(g.get("cnic", "")) and g["mobile"]):
            raise ApiError(422, "invalid", "Validation failed.", fields={"guardian": ["Valid CNIC and mobile required."]})
        ConsentLog.objects.create(kind="guardian", granted=True, policy_version=b["policy_version"],
                                  guardian_cnic_enc=g["cnic"], guardian_mobile_enc=g["mobile"])
    return 201, {"consent_id": c.id, "guardian_otp_required": False}  # shortcut: guardian OTP not built


def _send_otp(cnic_hash, mobile, consent_row, challenge=None, cnic=None, identity=None):
    code = f"{random.randint(0, 999999):06d}"
    now = timezone.now()
    if challenge:
        challenge.code_hash, challenge.sent_count = lookup_hash(code), challenge.sent_count + 1
        challenge.expires_at, challenge.last_sent_at, challenge.wrong_attempts = now + timedelta(minutes=5), now, 0
        challenge.save()
    else:
        challenge = OtpChallenge.objects.create(target_hash=lookup_hash(mobile), cnic_hash=cnic_hash, mobile_enc=mobile,
                                                consent=consent_row, purpose="student", cnic_enc=cnic, identity=identity or {}, code_hash=lookup_hash(code),
                                                expires_at=now + timedelta(minutes=5))
    return challenge, code


@endpoint("POST", auth=False)
def verify_cnic(request):
    b = request.json
    need(b, "consent_id", "cnic", "mobile")
    cnic = str(b["cnic"]).replace("-", "")
    mobile = normalize_mobile(b["mobile"])
    bad = {k: [m] for k, ok, m in (("cnic", CNIC_RE.match(cnic), "Must be 13 digits."), ("mobile", mobile, "Use a Pakistani mobile like 0300 1234567 or +92 300 1234567.")) if not ok}
    if bad:
        raise ApiError(422, "invalid", "Please fix the highlighted details.", fields=bad)
    consent_row = ConsentLog.objects.filter(pk=b["consent_id"], granted=True).first()
    if not consent_row:
        raise ApiError(403, "forbidden", "Consent is required before verification.")
    h = lookup_hash(cnic)
    recent = VerificationAttempt.objects.filter(cnic_hash=h, succeeded=False, created_at__gte=timezone.now() - timedelta(minutes=30))
    fails = recent.count()
    if settings.LOCKOUT_ENABLED and fails >= 3:
        raise ApiError(403, "locked", "Too many failed attempts. Try again in 30 minutes.", attempts_left=0)
    ident = verifier.lookup(cnic)
    if not ident and settings.ALLOW_UNVERIFIED_IDENTITY:
        if not b.get("name"):
            raise ApiError(422, "identity_details_required", "NADRA is simulated and does not know this CNIC. Enter your details; your profile will be labelled unverified.")
        ident = self_declared(b.get("name"), b.get("father_name"), b.get("date_of_birth"))
        if not ident:
            raise ApiError(422, "invalid", "Please fix the highlighted details.", fields={"name": ["Name, father's name and a valid date of birth are required."]})
    if not ident:
        VerificationAttempt.objects.create(cnic_hash=h, succeeded=False)
        raise ApiError(403, "verification_failed", "Check the number or contact support.", **({"attempts_left": 2 - fails} if settings.LOCKOUT_ENABLED else {}))
    VerificationAttempt.objects.create(cnic_hash=h, succeeded=True)
    ch, code = _send_otp(h, mobile, consent_row, cnic=cnic, identity=vars(ident))
    out = {"challenge_id": ch.id, "otp_expires_in": 300}
    if settings.SHOW_DEV_OTP:
        out["dev_otp"] = code  # stands in for the SMS gateway
    return out


@endpoint("POST", auth=False)
def verify_otp(request):
    b = request.json
    need(b, "challenge_id", "code")
    ch = OtpChallenge.objects.filter(pk=b["challenge_id"], consumed_at__isnull=True).first()
    if not ch:
        raise ApiError(404, "not_found", "Unknown or used code request.")
    if ch.wrong_attempts >= 5:
        raise ApiError(403, "locked", "Too many wrong codes. Request a new code.")
    if ch.expires_at < timezone.now() or ch.code_hash != lookup_hash(str(b["code"])):
        ch.wrong_attempts += 1
        ch.save(update_fields=["wrong_attempts"])
        raise ApiError(401, "otp_invalid", "Wrong or expired code.")
    ident = ch.identity
    name, father, dob, cnic = ident["name"], ident["father_name"], ident["date_of_birth"], ch.cnic_enc
    with transaction.atomic():
        user = User.objects.filter(cnic_hash=ch.cnic_hash).first()
        if not user:
            user = User(username=f"s{ch.cnic_hash[:12]}", mobile_verified_at=timezone.now(), mobile_enc=ch.mobile_enc)
            user.set_cnic(cnic)
            user.save()
        prof, _ = Profile.objects.get_or_create(user=user)
        prof.full_name, prof.father_name, prof.date_of_birth = name, father, dob
        prof.identity_verified_at = timezone.now() if ident["verified"] else None
        prof.save()
        if ch.consent and not ch.consent.user:
            ch.consent.user = user
            ch.consent.save(update_fields=["user"])
        ch.consumed_at = timezone.now()
        ch.save(update_fields=["consumed_at"])
    return {"access_token": signing.dumps({"uid": user.id}, salt="auth"),
            "profile": {"full_name": name, "father_name": father, "date_of_birth": dob, "identity_verified": ident["verified"]}}


@endpoint("POST", auth=False)
def resend_otp(request):
    need(request.json, "challenge_id")
    ch = OtpChallenge.objects.filter(pk=request.json["challenge_id"], consumed_at__isnull=True).first()
    if not ch:
        raise ApiError(404, "not_found", "Unknown or used code request.")
    if ch.sent_count >= 3:
        raise ApiError(422, "resend_limit", "Resend limit reached.")
    if timezone.now() - ch.last_sent_at < timedelta(seconds=60):
        raise ApiError(422, "resend_limit", "Wait 60 seconds before requesting another code.")
    ch, code = _send_otp(ch.cnic_hash, ch.mobile_enc, ch.consent, challenge=ch)
    out = {"resends_left": 3 - ch.sent_count}
    if settings.SHOW_DEV_OTP:
        out["dev_otp"] = code
    return out


# ---- steps 3-4: results ---------------------------------------------------------------

def _result_json(r):
    return {"id": r.id, "level": r.level, "board": r.board, "roll_number": r.roll_number, "year": r.year,
            "exam_group": r.exam_group, "marks_obtained": r.marks_obtained, "marks_total": r.marks_total,
            "percentage": engine.pct(r.marks_obtained, r.marks_total) if r.marks_obtained is not None else None,
            "status": r.status, "source": r.source}


def _same_person(a, b):
    return SequenceMatcher(None, a.lower().strip(), b.lower().strip()).ratio() >= 0.85


@endpoint("POST")
def fetch_results(request):
    exams = request.json.get("exams")
    if not exams or not isinstance(exams, list):
        raise ApiError(400, "bad_request", "exams is required.")
    prof = request.profile
    for e in exams:
        if e.get("level") not in LEVEL_CLASS or not all(e.get(k) for k in ("board", "roll_number", "year")):
            raise ApiError(400, "bad_request", "Each exam needs level, board, roll_number and year.")
        try:
            roll, year = int(e["roll_number"]), int(e["year"])
        except (TypeError, ValueError):
            raise ApiError(400, "bad_request", "roll_number and year must be numbers.")
        rec = StudentResult.objects.filter(roll_number=roll, class_level=LEVEL_CLASS[e["level"]], year=year, board=e["board"]).first()
        if not rec:
            raise ApiError(404, "result_not_found", "Re-check board, year and roll number.")
        # shortcut: the parser has no father's name yet (D2.1), so only the student's name is matched.
        if not rec.name or not _same_person(rec.name, prof.full_name):
            item = ReviewItem.objects.create(profile=prof, reason="name_mismatch", detail=f"roll {roll} ({e['level']})")
            raise ApiError(422, "name_mismatch", "Sent to manual review.", review_id=item.id)
        BoardResult.objects.update_or_create(profile=prof, level=e["level"], defaults=dict(
            board=rec.board, roll_number=roll, year=year, exam_group=rec.group or "", marks_obtained=rec.marks,
            marks_total=engine.TOTALS[e["level"]], source="gazette", status="verified", gazette_record_id=rec.id))
    rows = list(prof.board_results.order_by("level"))
    return {"results": [_result_json(r) for r in rows]}


@endpoint("POST")
def manual_result(request):
    """E2/A4: marks typed by the student. Labelled pending verification everywhere.

    shortcut: the result-card / IBCC certificate upload is not stored yet; a reviewer would need it to verify.
    """
    b = request.json
    need(b, "level", "board", "roll_number", "year", "marks_obtained", "marks_total")
    if b["level"] not in engine.TOTALS:
        raise ApiError(422, "invalid", "Validation failed.", fields={"level": ["Unknown exam level."]})
    try:
        roll, year, got, total = (int(b[k]) for k in ("roll_number", "year", "marks_obtained", "marks_total"))
    except (TypeError, ValueError):
        raise ApiError(422, "invalid", "Validation failed.", fields={"marks_obtained": ["Numbers only."]})
    if not 0 <= got <= total or total <= 0:
        raise ApiError(422, "invalid", "Validation failed.", fields={"marks_obtained": ["Marks must be between 0 and the total."]})
    if b["level"] in ("inter_1", "inter_2") and not b.get("exam_group"):
        raise ApiError(422, "invalid", "Validation failed.", fields={"exam_group": ["Intermediate group is required."]})
    r, _ = BoardResult.objects.update_or_create(profile=request.profile, level=b["level"], defaults=dict(
        board=b["board"], roll_number=roll, year=year, exam_group=b.get("exam_group", ""), marks_obtained=got, marks_total=total,
        source="self_reported", status="pending_verification", gazette_record_id=None))
    return 201, _result_json(r)


@endpoint("POST")
def confirm_results(request):
    if "confirmed" not in request.json:
        raise ApiError(400, "bad_request", "confirmed is required.")
    if request.json["confirmed"]:
        return {"review_id": None}
    item = ReviewItem.objects.create(profile=request.profile, reason="name_mismatch", detail=request.json.get("flag_note", "flagged by student"))
    return {"review_id": item.id}


@endpoint("GET")
def me(request):
    """Resume state for the UI (not in the OpenAPI contract yet)."""
    p = request.profile
    m, i, prov = engine.student_percentages(p)
    return {"profile": {"identity_verified": p.identity_verified_at is not None, "full_name": p.full_name, "father_name": p.father_name, "date_of_birth": str(p.date_of_birth),
                        "interest_fields": p.interest_fields},
            "results": [_result_json(r) for r in p.board_results.order_by("level")],
            "percentages": {"matric": m, "inter": i, "provisional": prov, "group": engine.inter_group(p)},
            "entry_tests": [{"test_name": t.test_name, "year": t.year, "score": t.score, "total": t.total} for t in p.entry_tests.all()],
            "shortlist": list(p.shortlist.values_list("program_id", flat=True))}


# ---- steps 5-7: interests, universities, tests --------------------------------------------

def _eligible_programs(prof, fields=None):
    qs = Program.visible.select_related("university").prefetch_related("merits")
    if fields:
        qs = qs.filter(field__in=fields)
    return [p for p in qs if not engine.eligibility(prof, p)]


@endpoint("PUT")
def set_interests(request):
    f = request.json.get("fields")
    if not isinstance(f, list) or not f:
        raise ApiError(422, "invalid", "Validation failed.", fields={"fields": ["Pick at least one field."]})
    prof = request.profile
    prof.interest_fields, prof.questionnaire_answers = f, request.json.get("questionnaire_answers", {})
    prof.save()
    ok = {p.field for p in _eligible_programs(prof)}
    g = engine.inter_group(prof)
    return {"eligible_fields": [x for x in f if x in ok],
            "hidden_fields": [{"field": x, "reason": engine.HIDDEN_REASON.get(x, f"No {x.replace('_', ' ')} program accepts the {g} group")} for x in f if x not in ok]}


@endpoint("GET")
def universities(request):
    prof, q = request.profile, request.GET
    fields = [x for x in q.get("fields", "").split(",") if x]
    out = {}
    for p in _eligible_programs(prof, fields):
        out[p.university_id] = p.university
    res = []
    for u in sorted(out.values(), key=lambda u: u.name):
        if q.get("sector") and u.sector != q["sector"] or q.get("city") and u.city.lower() != q["city"].lower():
            continue
        if q.get("hostel") == "true" and not u.hostel_available:
            continue
        if q.get("max_fee") and not any((p.fee_per_semester or 0) <= int(q["max_fee"]) for p in u.programs.all()):
            continue
        res.append({"id": u.id, "name": u.name, "city": u.city, "sector": u.sector, "hec_recognised": u.hec_recognised,
                    "hostel_available": u.hostel_available, "source_url": u.source_url, "last_verified_date": str(u.last_verified_date)})
    return res


@endpoint("PUT")
def set_entry_tests(request):
    tests = request.json.get("tests")
    if not isinstance(tests, list):
        raise ApiError(400, "bad_request", "tests is required.")
    prof = request.profile
    with transaction.atomic():
        prof.entry_tests.all().delete()
        for t in tests:
            need(t, "test_name", "year")
            s, tot = t.get("score"), t.get("total")
            if (s is None) != (tot is None) or (s is not None and not 0 <= float(s) <= float(tot) or tot is not None and float(tot) <= 0):
                raise ApiError(422, "invalid", "Validation failed.", fields={"score": ["Score must be between 0 and total."]})
            EntryTestScore.objects.create(profile=prof, test_name=t["test_name"], year=t["year"], score=s, total=tot)
    return [{"test_name": t.test_name, "year": t.year, "score": t.score, "total": t.total} for t in prof.entry_tests.all()]


# ---- steps 8-9: explorer and chances ---------------------------------------------------

def _program_json(p, ev):
    last = p.merits.order_by("-year").first()
    return {"id": p.id, "university": p.university.name, "name": p.name,
            "accreditation": {"body": p.accreditation_body, "status": p.accreditation_status},
            "eligibility": {"required_groups": p.required_groups, "min_percentage": float(p.min_percentage) if p.min_percentage else None},
            "merit_formula": {"matric": float(p.weight_matric), "inter": float(p.weight_inter), "test": float(p.weight_test)},
            "required_test": p.required_test, "aggregate": ev.get("aggregate"), "test_status": ev.get("test_status"),
            "past_merits": [{"year": m.year, "category": m.category, "closing_merit": float(m.closing_merit),
                             "source_url": m.source_url, "last_verified_date": str(m.last_verified_date)} for m in p.merits.order_by("year")],
            "fees": {"admission": p.fee_admission, "per_semester": p.fee_per_semester, "hostel": p.fee_hostel},
            "seats": p.seats, "deadline": str(p.deadline) if p.deadline else None,
            "source_url": p.source_url, "last_verified_date": str(p.last_verified_date),
            "warning": "Not accredited by " + p.accreditation_body + ". Never recommended." if p.accreditation_status == "not_accredited"
            else "This university is not HEC-recognised. Never recommended." if not p.university.hec_recognised else None}


@endpoint("GET")
def explore(request):
    uids = ids(request, "university_ids")
    if not uids:
        raise ApiError(400, "bad_request", "university_ids is required.")
    fields = [x for x in request.GET.get("fields", "").split(",") if x]
    out = []
    for p in _eligible_programs(request.profile, fields):
        if p.university_id in uids:
            out.append(_program_json(p, engine.evaluate(request.profile, p)))
    return out


def _need_model():
    if not engine.model_ready():
        raise ApiError(503, "chance_model_unavailable", "Chances are not available yet: the chance model has not been trained on real merit data.")


@endpoint("GET")
def chances(request):
    _need_model()
    pids = ids(request, "program_ids")
    if not pids:
        raise ApiError(400, "bad_request", "program_ids is required.")
    progs = list(Program.visible.filter(pk__in=pids).select_related("university"))
    if not progs:
        raise ApiError(404, "not_found", "No such programs.")
    out = []
    for p in progs:
        ev = engine.evaluate(request.profile, p)
        c = ev.get("chance")
        if c:
            out.append({"program_id": p.id, "program": p.name, "university": p.university.name, "aggregate": ev["aggregate"],
                        "last_closing_merit": float(p.merits.filter(category="open").order_by("-year").first().closing_merit),
                        "chance_low": c["chance_low"], "chance_high": c["chance_high"], "category": c["category"],
                        "provisional": ev["provisional"], "reason": c["reason"], "test_status": ev["test_status"]})
    return {"disclaimer": DISCLAIMER, "chances": out}


# ---- step 10: guidance ------------------------------------------------------------------

@endpoint("GET")
def recommendations(request):
    _need_model()
    prof = request.profile
    recs = engine.recommend(prof, Program.visible.select_related("university").prefetch_related("merits"))
    if not recs:
        raise ApiError(404, "not_found", "No eligible programs yet.")
    caps, balanced = {"reach": 2, "likely": 3, "safe": 2}, {"reach": [], "likely": [], "safe": []}
    for r in recs:
        if r["category"] in balanced and len(balanced[r["category"]]) < caps[r["category"]]:
            balanced[r["category"]].append(r["program"].id)
    return {"recommendations": [{"rank": i + 1, "program_id": r["program"].id, "program": r["program"].name,
                                 "university": r["program"].university.name, "score": r["score"], "category": r["category"],
                                 "reason": r["reason"]} for i, r in enumerate(recs)], "balanced_list": balanced}


@endpoint("GET")
def alternates(request):
    pid = ids(request, "program_id")
    if not pid:
        raise ApiError(400, "bad_request", "program_id is required.")
    base = Program.visible.filter(pk=pid[0]).select_related("university").first()
    if not base:
        raise ApiError(404, "not_found", "No such program.")
    prof, alts = request.profile, []
    for p in Program.visible.select_related("university").prefetch_related("merits").exclude(pk=base.pk):
        ev = engine.evaluate(prof, p)
        c = ev.get("chance")
        if not c or p.accreditation_status == "not_accredited" or not p.university.hec_recognised or c["chance_mid"] < engine.thresholds()[1]:
            continue
        if p.university_id == base.university_id and p.field == base.field:
            kind, why = "related_program_same_university", f"Same field at {p.university.name}, higher chance."
        elif p.name == base.name:
            kind, why = "same_program_other_university", f"Same program at {p.university.name}."
        else:
            continue
        alts.append({"type": kind, "program_id": p.id, "program": f"{p.name}, {p.university.name}", "chance_low": c["chance_low"],
                     "chance_high": c["chance_high"], "reason": why})
    ev = engine.evaluate(prof, base)
    if base.required_test and ev.get("test_status") == "pending":
        alts.append({"type": "open_entry_test", "detail": f"Take the {base.required_test}: your chance here is an estimate until you have a score."})
    gap = engine.gap_year(prof, base, ev)
    return {"alternates": alts, "gap_year_plan": gap}


@endpoint("PUT")
def set_shortlist(request):
    pids = request.json.get("program_ids")
    if not isinstance(pids, list):
        raise ApiError(400, "bad_request", "program_ids is required.")
    chans = [c for c in request.json.get("reminder_channels", []) if c in ("email", "sms")]
    progs = list(Program.visible.filter(pk__in=pids))
    if len(progs) != len(set(pids)):
        raise ApiError(404, "not_found", "Unknown program.")
    prof, made = request.profile, 0
    with transaction.atomic():
        prof.shortlist.all().delete()
        prof.reminders.all().delete()
        for p in progs:
            Shortlist.objects.create(profile=prof, program=p)
            if p.deadline:
                for c in chans:
                    Reminder.objects.create(profile=prof, program=p, channel=c, remind_at=timezone.make_aware(
                        timezone.datetime.combine(p.deadline - timedelta(days=7), timezone.datetime.min.time())))
                    made += 1
    return {"reminders_created": made}


def _payload(prof, program):
    m, i = (prof.board_results.filter(level=l).first() for l in ("matric_10", "inter_1"))
    i2 = prof.board_results.filter(level="inter_2", marks_obtained__isnull=False).first()
    u = prof.user
    def exam(r, ob, tot):
        d = {"board": r.board, "roll_number": r.roll_number, "year": r.year, "marks_obtained": ob, "marks_total": tot}
        if r.exam_group:
            d["group"] = r.exam_group
        return d

    inter = exam(i2, i.marks_obtained + i2.marks_obtained, i.marks_total + i2.marks_total) if i2 else exam(i, i.marks_obtained, i.marks_total)
    academics = {"matric": exam(m, m.marks_obtained, m.marks_total), "inter": inter}
    if program.required_test:
        t = prof.entry_tests.filter(test_name=program.required_test, score__isnull=False).first()
        if t:
            academics["entry_test"] = {"name": t.test_name, "year": t.year, "score": float(t.score), "total": float(t.total)}
    return {"applicant": {"full_name": prof.full_name, "father_name": prof.father_name, "cnic": u.cnic_enc,
                          "date_of_birth": str(prof.date_of_birth), "mobile": u.mobile_enc},
            "academics": academics, "program": {"university": program.university.name, "name": program.name}}


def _missing(payload):
    from applications.validation import _validator
    out = []
    for e in _validator.iter_errors(payload):
        if e.validator == "required":
            path = ".".join([*map(str, e.path), re.match(r"'(.+?)'", e.message).group(1)])
            if path != "approval":
                out.append(path)
    return out


def _app_json(a, note=None):
    out = {"id": a.id, "program_id": a.program_id, "program": a.program.name, "university": a.program.university.name,
           "status": a.status, "missing_fields": _missing(a.payload), "payload": a.payload, "external_ref": a.external_ref}
    if note:
        out["note"] = note
    return out


def _own_app(request, pk):
    a = Application.objects.filter(pk=pk).select_related("program__university").first()
    if not a:
        raise ApiError(404, "not_found", "Not found.")
    if a.profile_id != request.profile.id:
        raise ApiError(403, "forbidden", "Not allowed.")
    return a


@endpoint("POST")
def create_application(request):
    need(request.json, "program_id")
    prog = Program.visible.filter(pk=request.json["program_id"]).select_related("university").first()
    if not prog:
        raise ApiError(404, "not_found", "No such program.")
    prof = request.profile
    ev = engine.evaluate(prof, prog)
    if "ineligible" in ev or prog.accreditation_status == "not_accredited" or not prog.university.hec_recognised:
        raise ApiError(422, "not_eligible", ev.get("ineligible", "This program is not accredited or its university is not HEC-recognised."))
    if prof.board_results.filter(level__in=["matric_10", "inter_1"]).count() < 2:
        raise ApiError(422, "no_results", "Fetch your results first.")
    if prof.applications.filter(program=prog, status__in=["approved", "submitted"]).exists():
        raise ApiError(422, "already_applied", "You already approved an application to this program.")
    a, _ = Application.objects.update_or_create(profile=prof, program=prog, status__in=["draft", "awaiting_approval"],
                                                defaults=dict(status="awaiting_approval", payload=_payload(prof, prog)))
    return 201, _app_json(a)


@endpoint("GET")
def application(request, pk):
    return _app_json(_own_app(request, pk))


@endpoint("POST")
def approve_application(request, pk):
    a = _own_app(request, pk)
    if request.json.get("approved") is not True:
        raise ApiError(422, "invalid", "Validation failed.", fields={"approved": ["Explicit approval is required."]})
    if a.status not in ("awaiting_approval", "draft"):
        raise ApiError(422, "invalid", f"Application is already {a.status}.")
    fresh = _payload(request.profile, a.program)
    sent = {k: v for k, v in request.json.get("payload", {}).items() if k != "approval"}
    if sent != fresh:
        raise ApiError(422, "payload_mismatch", "The data you approved differs from your verified records. Reload and review again.")
    now = timezone.now()
    fresh["approval"] = {"approved": True, "approved_at": now.isoformat()}
    try:
        validate_application_payload(fresh)
    except ValidationError as e:
        raise ApiError(422, "invalid", "Validation failed.", fields={"payload": e.messages})
    a.payload, a.status, a.approved_at = fresh, "approved", now
    a.save()
    AuditTrail.objects.create(actor=request.user_obj, action="application.approved", object_type="application", object_id=str(a.pk),
                              metadata={"program": a.program.name, "university": a.program.university.name})
    return 202, _app_json(a, note="Your approval is recorded. Submission to the university is not enabled yet, so nothing has been sent.")




@endpoint("POST")
def withdraw_application(request, pk):
    a = _own_app(request, pk)
    if a.status == "submitted":
        raise ApiError(422, "invalid", "Already submitted; it cannot be withdrawn here.")
    a.status = "withdrawn"
    a.save()
    AuditTrail.objects.create(actor=request.user_obj, action="application.withdrawn", object_type="application", object_id=str(a.pk))
    return _app_json(a)


@endpoint("GET")
def applications_list(request):
    return [_app_json(a) for a in request.profile.applications.select_related("program__university").order_by("-id")]


# ---- step 11 -------------------------------------------------------------------------------

@endpoint("POST")
def chatbot(request):
    raise ApiError(503, "service_unavailable", "The chatbot is not built yet (deliverable D5).")


@endpoint("GET")
def report(request):
    prof = request.profile
    m, i, prov = engine.student_percentages(prof)
    items = []
    for s in prof.shortlist.select_related("program__university"):
        ev = engine.evaluate(prof, s.program)
        c = ev.get("chance") or {}
        items.append({"program": s.program.name, "university": s.program.university.name, "aggregate": ev.get("aggregate"),
                      "category": c.get("category"), "chance_low": c.get("chance_low"), "chance_high": c.get("chance_high"),
                      "deadline": str(s.program.deadline) if s.program.deadline else None})
    return {"profile": {"full_name": prof.full_name, "father_name": prof.father_name, "matric": m, "inter": i, "provisional": prov,
                        "group": engine.inter_group(prof)}, "programs": items, "disclaimer": DISCLAIMER}


@endpoint("DELETE")
def delete_account(request):
    request.user_obj.delete()
    return HttpResponse(status=204)


@endpoint("GET", auth=False)
def config(request):
    t = settings.CHANCE_THRESHOLDS
    return {"demo": settings.DEMO_MODE, "chance_thresholds": {"safe": t[0], "likely": t[1], "reach": t[2]}}


@endpoint("GET", auth=False)
def healthz(request):
    try:
        with connection.cursor() as c:
            c.execute("select 1")
    except DatabaseError:
        raise ApiError(503, "unhealthy", "Database unavailable.")
    return {"status": "ok"}
