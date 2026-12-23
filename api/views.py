"""REST endpoints following api/openapi.yaml. Plain Django views to stay light; DRF can wrap them later.

Identity (api/identity.py) and SMS (api/sms.py) are adapters. Without DEMO_MODE and real credentials they return 503 (E4)
instead of faking success. Not built yet: the chatbot and submission to the university (PU adapter, D6.2).
"""
import hashlib
import json
import random
import re
from datetime import date, timedelta
from functools import wraps

from django.conf import settings
from django.core import signing
from django.core.exceptions import ValidationError
from django.db import DatabaseError, connection, transaction
from django.http import HttpResponse, JsonResponse
from django.utils import timezone
from django.views.decorators.csrf import csrf_exempt

from accounts.crypto import lookup_hash
from accounts.erasure import erase_student
from accounts.models import ConsentLog, OtpChallenge, Profile, User, VerificationAttempt
from applications.models import Application, AuditTrail, Reminder, Shortlist
from applications import datapack as datapack_mod
from applications import payload
from applications.pu import adapter as pu_adapter, requirements as pu_req
from applications.validation import validate_application_payload
from catalog.models import Program
from results import gazette, storage
from results.models import BoardResult, EntryTestScore, ResultCard, ReviewItem, SubjectMark

from . import chatbot as chat, engine, readiness
from .identity import IdentityUnavailable, get_verifier, self_declared
from .ratelimit import RateLimited, client_ip, hit
from .sms import SmsUnavailable, send_sms

LEVEL_CLASS = {"matric_10": 10, "inter_1": 11, "inter_2": 12}
CARD_TYPES = {b"%PDF-": "application/pdf", b"\xff\xd8\xff": "image/jpeg", b"\x89PNG\r\n\x1a\n": "image/png"}  # by file signature, not by name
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
                if request.content_type == "application/json" and request.body:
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
            except RateLimited as e:
                return JsonResponse({"code": "rate_limited", "message": f"Too many requests. Try again in {e.retry_after} seconds.",
                                     "retry_after": e.retry_after}, status=429, headers={"Retry-After": str(e.retry_after)})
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

def _age(dob_iso):
    d = date.fromisoformat(str(dob_iso))
    t = date.today()
    return t.year - d.year - ((t.month, t.day) < (d.month, d.day))


def _guardian_confirmed(user=None, consent_row=None):
    """True if a guardian confirmed by OTP, either for this signup's consent or earlier for this account."""
    q = ConsentLog.objects.filter(kind="guardian", guardian_confirmed_at__isnull=False)
    return (bool(consent_row) and q.filter(student_consent=consent_row).exists()) or (bool(user) and q.filter(user=user).exists())


def _guardian_gate(profile):
    """Students under 18 cannot apply until a parent or guardian has confirmed by OTP (flow A1)."""
    if profile.date_of_birth and _age(profile.date_of_birth) < 18 and not _guardian_confirmed(user=profile.user):
        raise ApiError(403, "guardian_required", "A parent or guardian must confirm your registration by OTP before you can apply.")


@endpoint("POST", auth=False)
def consent(request):
    b = request.json
    hit("consent_ip", client_ip(request))
    if b.get("granted") is not True:
        raise ApiError(422, "consent_required", "You cannot continue without consent.")
    need(b, "policy_version")
    g = b.get("guardian")
    if g:
        g["mobile"] = normalize_mobile(g.get("mobile", ""))
        g["cnic"] = str(g.get("cnic", "")).replace("-", "")
        if not (CNIC_RE.match(g["cnic"]) and g["mobile"]):
            raise ApiError(422, "invalid", "Validation failed.", fields={"guardian": ["Valid CNIC and mobile required."]})
    with transaction.atomic():  # if the guardian's SMS cannot be sent, nothing is kept
        c = ConsentLog.objects.create(kind="data_processing", granted=True, policy_version=b["policy_version"])
        out = {"consent_id": c.id, "guardian_otp_required": bool(g)}
        if g:
            row = ConsentLog.objects.create(kind="guardian", granted=True, policy_version=b["policy_version"], student_consent=c,
                                            guardian_cnic_enc=g["cnic"], guardian_mobile_enc=g["mobile"])
            ch, code = _send_otp(lookup_hash(g["cnic"]), g["mobile"], c, identity={"guardian_log_id": row.id}, purpose="guardian")
            out["guardian_challenge_id"] = ch.id
            if settings.SHOW_DEV_OTP:
                out["dev_otp"] = code
    return 201, out


def _send_otp(cnic_hash, mobile, consent_row, challenge=None, cnic=None, identity=None, purpose="student"):
    hit("sms_mobile", mobile)
    purpose = challenge.purpose if challenge else purpose
    code = f"{random.randint(0, 999999):06d}"
    now = timezone.now()
    if challenge:
        challenge.code_hash, challenge.sent_count = lookup_hash(code), challenge.sent_count + 1
        challenge.expires_at, challenge.last_sent_at, challenge.wrong_attempts = now + timedelta(minutes=5), now, 0
        challenge.save()
    else:
        challenge = OtpChallenge.objects.create(target_hash=lookup_hash(mobile), cnic_hash=cnic_hash, mobile_enc=mobile,
                                                consent=consent_row, purpose=purpose, cnic_enc=cnic, identity=identity or {}, code_hash=lookup_hash(code),
                                                expires_at=now + timedelta(minutes=5))
    try:
        who = "confirm that you are the parent or guardian of a student registering" if purpose == "guardian" else "sign in"
        send_sms(mobile, f"Your Admission Copilot code is {code}. Use it to {who}. It expires in 5 minutes.")
    except SmsUnavailable:
        if not challenge.consumed_at and challenge.sent_count == 1:
            challenge.delete()  # nothing was delivered, so leave no usable code behind
        raise ApiError(503, "service_unavailable", "We could not send the code right now. Please try again shortly.")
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
    consent_row = ConsentLog.objects.filter(pk=b["consent_id"], granted=True, kind="data_processing").first()
    if not consent_row:
        raise ApiError(403, "forbidden", "Consent is required before verification.")
    h = lookup_hash(cnic)
    hit("cnic_ip", client_ip(request))
    hit("cnic_target", h)
    recent = VerificationAttempt.objects.filter(cnic_hash=h, succeeded=False, created_at__gte=timezone.now() - timedelta(minutes=30))
    fails = recent.count()
    if settings.LOCKOUT_ENABLED and fails >= 3:
        raise ApiError(403, "locked", "Too many failed attempts. Try again in 30 minutes.", attempts_left=0)
    ident = None
    if settings.IDENTITY_BACKEND != "none":  # NADRA (or the demo simulation) is asked first
        try:
            ident = get_verifier().lookup(cnic)
        except IdentityUnavailable:
            raise ApiError(503, "service_unavailable", "Identity verification is temporarily unavailable. Your progress is saved; please try again later.")
    elif not settings.ALLOW_UNVERIFIED_IDENTITY:
        raise ApiError(503, "service_unavailable", "Identity verification is temporarily unavailable. Your progress is saved; please try again later.")
    if not ident and settings.ALLOW_UNVERIFIED_IDENTITY:
        if not b.get("name"):
            raise ApiError(422, "identity_details_required", "Enter your name, father's name and date of birth. Your profile will be labelled unverified.")
        ident = self_declared(b.get("name"), b.get("father_name"), b.get("date_of_birth"))
        if not ident:
            raise ApiError(422, "invalid", "Please fix the highlighted details.", fields={"name": ["Name, father's name and a valid date of birth are required."]})
    if not ident:
        VerificationAttempt.objects.create(cnic_hash=h, succeeded=False)
        raise ApiError(403, "verification_failed", "Check the number or contact support.", **({"attempts_left": 2 - fails} if settings.LOCKOUT_ENABLED else {}))
    if _age(ident.date_of_birth) < 18:  # age comes from the identity record, so ticking or not ticking "under 18" changes nothing
        existing = User.objects.filter(cnic_hash=h).first()
        if not _guardian_confirmed(user=existing, consent_row=consent_row):
            raise ApiError(422, "guardian_required", "You are under 18. A parent or guardian must confirm by OTP first: go back, tick \"I am under 18\" and add their details.")
        g = consent_row.guardian_rows.filter(guardian_confirmed_at__isnull=False).first()
        if g and (g.guardian_mobile_enc == mobile or g.guardian_cnic_enc == cnic):
            raise ApiError(422, "invalid", "The guardian must be a different person.", fields={"guardian": ["Use your parent's or guardian's own CNIC and mobile."]})
    VerificationAttempt.objects.create(cnic_hash=h, succeeded=True)
    ch, code = _send_otp(h, mobile, consent_row, cnic=cnic, identity=vars(ident))
    out = {"challenge_id": ch.id, "otp_expires_in": 300}
    if settings.SHOW_DEV_OTP:
        out["dev_otp"] = code  # stands in for the SMS gateway
    return out


@endpoint("POST", auth=False)
def verify_otp(request):
    b = request.json
    hit("otp_ip", client_ip(request))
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
    if ch.purpose == "guardian":
        with transaction.atomic():
            ConsentLog.objects.filter(pk=ch.identity["guardian_log_id"]).update(guardian_confirmed_at=timezone.now())
            ch.consumed_at = timezone.now()
            ch.save(update_fields=["consumed_at"])
        return {"guardian_confirmed": True}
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
            ch.consent.guardian_rows.filter(user__isnull=True).update(user=user)
        ch.consumed_at, ch.identity, ch.cnic_enc = timezone.now(), {}, None  # the pending identity is no longer needed
        ch.save(update_fields=["consumed_at", "identity", "cnic_enc"])
    return {"access_token": signing.dumps({"uid": user.id}, salt="auth"),
            "profile": {"full_name": name, "father_name": father, "date_of_birth": dob, "identity_verified": ident["verified"]}}


@endpoint("POST", auth=False)
def resend_otp(request):
    hit("resend_ip", client_ip(request))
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
            "status": r.status, "source": r.source, "card_uploaded": hasattr(r, "card")}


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
        try:
            rec = gazette.find(roll, LEVEL_CLASS[e["level"]], year, e["board"])
        except DatabaseError:
            raise ApiError(503, "service_unavailable", "The results database is temporarily unavailable. Please try again later.")
        if not rec:
            raise ApiError(404, "result_not_found", "Re-check board, year and roll number.")
        # Father's name is compared too as soon as the parser's table has it (results/gazette.py).
        if not gazette.belongs_to(rec, prof):
            item = ReviewItem.objects.create(profile=prof, reason="name_mismatch", detail=f"roll {roll} ({e['level']})")
            raise ApiError(422, "name_mismatch", "Sent to manual review.", review_id=item.id)
        br, _ = BoardResult.objects.update_or_create(profile=prof, level=e["level"], defaults=dict(
            board=rec.board, roll_number=roll, year=year, exam_group=rec.group or "", marks_obtained=rec.marks,
            marks_total=engine.TOTALS[e["level"]], source="gazette", status="verified", gazette_record_id=rec.id,
            father_name=rec.father_name or ""))
        br.subjects.all().delete()
        if rec.subjects:
            SubjectMark.objects.bulk_create([SubjectMark(board_result=br, subject=s, marks_obtained=m, marks_total=t) for s, m, t in rec.subjects])
        ResultCard.objects.filter(board_result=br).delete()  # the gazette now vouches for it; keep no extra personal document
    rows = list(prof.board_results.order_by("level"))
    return {"results": [_result_json(r) for r in rows]}


@endpoint("POST")
def manual_result(request):
    """E2/A4: marks typed by the student. Labelled pending verification everywhere. A result card can be attached afterwards."""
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
    if BoardResult.objects.filter(profile=request.profile, level=b["level"], status="verified").exists():
        raise ApiError(409, "result_locked", "This result has been verified and can no longer be edited. Use \"Something is wrong\" to ask for a review.")
    r, _ = BoardResult.objects.update_or_create(profile=request.profile, level=b["level"], defaults=dict(
        board=b["board"], roll_number=roll, year=year, exam_group=b.get("exam_group", ""), marks_obtained=got, marks_total=total,
        source="self_reported", status="pending_verification", gazette_record_id=None))
    r.subjects.all().delete()  # subject marks belonged to the replaced result
    return 201, _result_json(r)


@endpoint("GET", "POST", "DELETE")
def result_card(request, pk):
    """Result card (PDF, JPG or PNG) for one of the student's self-reported results. Stored encrypted, never served publicly."""
    r = BoardResult.objects.filter(pk=pk, profile=request.profile).first()
    if not r:
        raise ApiError(404, "not_found", "No such result.")
    card = ResultCard.objects.filter(board_result=r).first()
    if request.method == "GET":
        if not card:
            raise ApiError(404, "not_found", "No result card uploaded for this result.")
        resp = HttpResponse(storage.load(card.storage_name), content_type=card.content_type)
        resp["Content-Disposition"] = f'attachment; filename="result-card-{r.level}"'
        resp["X-Content-Type-Options"] = "nosniff"
        resp["Cache-Control"] = "private, no-store"
        return resp
    if request.method == "DELETE":
        if card:
            card.delete()
        return HttpResponse(status=204)
    if r.source != "self_reported":
        raise ApiError(409, "not_needed", "This result is already verified against the gazette; no result card is needed.")
    if int(request.META.get("CONTENT_LENGTH") or 0) > settings.RESULT_CARD_MAX_BYTES + 65536:  # refuse before reading the upload
        raise ApiError(413, "file_too_large", f"The file is too large. The limit is {settings.RESULT_CARD_MAX_BYTES // (1024 * 1024)} MB.")
    f = request.FILES.get("file")
    if not f:
        raise ApiError(422, "invalid", "Validation failed.", fields={"file": ["Choose a PDF, JPG or PNG file."]})
    if f.size > settings.RESULT_CARD_MAX_BYTES:
        raise ApiError(413, "file_too_large", f"The file is too large. The limit is {settings.RESULT_CARD_MAX_BYTES // (1024 * 1024)} MB.")
    data = f.read()
    kind = next((t for sig, t in CARD_TYPES.items() if data.startswith(sig)), None)
    if not data or kind is None:
        raise ApiError(422, "invalid", "Validation failed.", fields={"file": ["Only PDF, JPG or PNG files are accepted."]})
    name = storage.save(data)
    try:
        with transaction.atomic():
            ResultCard.objects.filter(board_result=r).delete()
            card = ResultCard.objects.create(board_result=r, profile=request.profile, storage_name=name, content_type=kind,
                                             size=len(data), sha256=hashlib.sha256(data).hexdigest())
            if not ReviewItem.objects.filter(board_result=r, reason="card_uploaded", resolved_at__isnull=True).exists():
                ReviewItem.objects.create(profile=request.profile, board_result=r, reason="card_uploaded", detail=f"{r.level}, roll {r.roll_number}")
    except Exception:
        storage.remove(name)
        raise
    return 201, {"result_id": r.id, "content_type": kind, "size": len(data)}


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
           "status": a.status, "missing_fields": _missing(payload.full(a)), "payload": payload.full(a), "external_ref": a.external_ref,
           "mode": a.mode, "status_label": pu_adapter.MOCK_NOTE if a.mock_ref else a.status,
           "mock_submission": {"reference": a.mock_ref, "at": a.mock_submitted_at.isoformat(), "note": pu_adapter.MOCK_NOTE} if a.mock_ref else None}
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
    _guardian_gate(request.profile)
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
                                                defaults=dict(status="awaiting_approval", payload=payload.strip(_payload(prof, prog))))
    return 201, _app_json(a)


@endpoint("GET")
def application(request, pk):
    return _app_json(_own_app(request, pk))


def _requirements_json(a):
    rows = pu_req.evaluate(a.program, _payload(a.profile, a.program), a.extra)
    return {"form": pu_req.FORM_NAME, "notice": pu_req.NOTICE, "fields": rows, "missing": pu_req.missing_keys(rows)}


@endpoint("GET")
def requirements(request, pk):
    """What the application form needs, what is already filled from the student's records, and what is still missing."""
    return _requirements_json(_own_app(request, pk))


@endpoint("PUT")
def set_items(request, pk):
    """Answer only the items the profile does not hold."""
    a = _own_app(request, pk)
    if a.status not in ("draft", "awaiting_approval"):
        raise ApiError(422, "invalid", f"Application is already {a.status}.")
    items = request.json.get("items")
    if not isinstance(items, dict) or not items:
        raise ApiError(422, "invalid", "Validation failed.", fields={"items": ["Required."]})
    errors = {k: [m] for k, v in items.items() if (m := pu_req.check_item(k, v))}
    if errors:
        raise ApiError(422, "invalid", "Validation failed.", fields=errors)
    a.extra = {**a.extra, **{k: v.strip() for k, v in items.items()}}
    a.save(update_fields=["extra"])
    return _requirements_json(a)


@endpoint("POST")
def mock_submit(request, pk):
    """DEMO ONLY: send an approved application to the local mock portal. Nothing is sent to PU."""
    _guardian_gate(request.profile)
    a = _own_app(request, pk)
    if not pu_adapter.mock_enabled():
        raise ApiError(403, "mock_disabled", "Mock submission is only available in demo mode.")
    if a.status != "approved":
        raise ApiError(422, "not_approved", "Approve the application first.")
    if a.mock_ref:
        raise ApiError(422, "already_mock_submitted", "This application was already sent to the mock portal.")
    # 127.0.0.1, not "localhost": avoids a slow IPv6 attempt first on Windows
    try:
        ref = pu_adapter.submit(a, _payload(a.profile, a.program), f"{request.scheme}://127.0.0.1:{request.get_port()}/mock-pu", transport=pu_adapter.http_post)
    except pu_adapter.AdapterError as e:
        raise ApiError(e.status, e.code, str(e))
    a.mock_ref, a.mock_submitted_at, a.mode = ref, timezone.now(), "mock"
    a.save()
    AuditTrail.objects.create(actor=request.user_obj, action="application.mock_submitted", object_type="application", object_id=str(a.pk),
                              metadata={"program": a.program.name, "mock": True})
    return _app_json(a, note=pu_adapter.MOCK_NOTE)


@endpoint("POST")
def approve_application(request, pk):
    _guardian_gate(request.profile)
    a = _own_app(request, pk)
    if request.json.get("approved") is not True:
        raise ApiError(422, "invalid", "Validation failed.", fields={"approved": ["Explicit approval is required."]})
    if a.status not in ("awaiting_approval", "draft"):
        raise ApiError(422, "invalid", f"Application is already {a.status}.")
    fresh = _payload(request.profile, a.program)
    sent = {k: v for k, v in request.json.get("payload", {}).items() if k != "approval"}
    if sent != fresh:
        raise ApiError(422, "payload_mismatch", "The data you approved differs from your verified records. Reload and review again.")
    missing = pu_req.missing_keys(pu_req.evaluate(a.program, fresh, a.extra))
    if missing:
        raise ApiError(422, "missing_items", "Some items are still missing. Fill them in before approving.", fields={"items": missing})
    now = timezone.now()
    fresh["approval"] = {"approved": True, "approved_at": now.isoformat()}
    try:
        validate_application_payload(fresh)
    except ValidationError as e:
        raise ApiError(422, "invalid", "Validation failed.", fields={"payload": e.messages})
    a.payload, a.status, a.approved_at = payload.strip(fresh), "approved", now  # no CNIC or mobile is stored
    a.save()
    AuditTrail.objects.create(actor=request.user_obj, action="application.approved", object_type="application", object_id=str(a.pk),
                              metadata={"program": a.program.name, "university": a.program.university.name})
    return 202, _app_json(a, note="Your approval is recorded. Submission to the university is not enabled yet, so nothing has been sent.")


@endpoint("GET")
def datapack(request, pk):
    """Guided mode (D6.3): pre-filled PDF or JSON for submitting by hand on the official portal. No adapter, no submission."""
    _guardian_gate(request.profile)
    a = _own_app(request, pk)
    if a.status != "approved":
        raise ApiError(422, "not_approved", "Approve the application first: a data pack is only made for approved applications.")
    fmt = request.GET.get("format", "pdf")
    if fmt not in ("pdf", "json"):
        raise ApiError(422, "invalid", "Validation failed.", fields={"format": ["Use pdf or json."]})
    fresh = _payload(request.profile, a.program)
    if {k: v for k, v in a.payload.items() if k != "approval"} != payload.strip(fresh):
        raise ApiError(409, "payload_stale", "Your records changed after you approved this application. Withdraw it and apply again.")
    try:
        content = datapack_mod.to_json(a) if fmt == "json" else datapack_mod.build_pdf(a)
    except ValidationError as e:
        raise ApiError(422, "invalid", "Validation failed.", fields={"payload": e.messages})
    if a.mode != "data_pack" and not a.mock_ref:  # a mock submission keeps its own mode
        a.mode = "data_pack"
        a.save(update_fields=["mode"])
    AuditTrail.objects.create(actor=request.user_obj, action="application.datapack", object_type="application", object_id=str(a.pk),
                              metadata={"format": fmt})
    r = HttpResponse(content, content_type="application/pdf" if fmt == "pdf" else "application/json")
    r["Content-Disposition"] = f'attachment; filename="application-{a.pk}.{fmt}"'
    r["Cache-Control"] = "no-store"
    r["X-Content-Type-Options"] = "nosniff"
    return r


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
    return [_app_json(a) for a in request.profile.applications.filter(program__university__name=settings.PLATFORM_UNIVERSITY)
            .select_related("program__university").order_by("-id")]


# ---- step 11 -------------------------------------------------------------------------------

@endpoint("POST")
def chatbot(request):
    q = request.json.get("question")
    if not isinstance(q, str) or not q.strip():
        raise ApiError(422, "invalid", "Validation failed.", fields={"question": ["Required."]})
    if len(q) > settings.CHATBOT_MAX_QUESTION:
        raise ApiError(422, "invalid", "Validation failed.", fields={"question": [f"At most {settings.CHATBOT_MAX_QUESTION} characters."]})
    ids = {}
    for k in ("university_id", "program_id"):
        v = request.json.get(k)
        if v is not None and (isinstance(v, bool) or not isinstance(v, int)):
            raise ApiError(422, "invalid", "Validation failed.", fields={k: ["Must be an integer."]})
        ids[k] = v
    hit("chat_user", request.user_obj.pk)
    try:
        return chat.answer(q.strip(), **ids)
    except chat.ChatUnavailable as e:
        raise ApiError(503, "service_unavailable", str(e))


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
    erase_student(request.user_obj)
    return HttpResponse(status=204)


@endpoint("GET", auth=False)
def config(request):
    t = settings.CHANCE_THRESHOLDS
    return {"demo": settings.DEMO_MODE, "chance_thresholds": {"safe": t[0], "likely": t[1], "reach": t[2]}, "not_ready": readiness.student_not_ready()}


@endpoint("GET", auth=False)
def healthz(request):
    try:
        with connection.cursor() as c:
            c.execute("select 1")
    except DatabaseError:
        raise ApiError(503, "unhealthy", "Database unavailable.")
    return {"status": "ok"}
