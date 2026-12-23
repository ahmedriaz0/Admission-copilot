"""D6.3 guided-mode data pack: a pre-filled PDF and the same data as JSON, for the student to submit themselves on the university's
official portal. Nothing here contacts a university. There is no per-university adapter (no written permission from any university).

The JSON is exactly the approved payload and must validate against schemas/application_input.schema.json before it is handed out.
Fees and deadlines are printed only from catalog rows that carry a verified source; instructions are generic, because we hold no
verified portal-specific steps."""
import io
import json
from datetime import date

from django.conf import settings
from reportlab.lib import colors
from reportlab.lib.pagesizes import A4
from reportlab.lib.styles import getSampleStyleSheet
from reportlab.lib.units import mm
from reportlab.platypus import Paragraph, SimpleDocTemplate, Spacer, Table, TableStyle
from xml.sax.saxutils import escape

from api.chatbot import _ok
from . import payload
from .pu import requirements as pu_req
from .validation import validate_application_payload

LEVEL_NAMES = {"matric_10": "Matric (Class 10)", "inter_1": "Intermediate Part-I", "inter_2": "Intermediate Part-II"}
STATUS_TEXT = {"verified": "verified", "pending_verification": "entered by you, not yet verified", "rejected": "rejected"}


def to_json(app):
    p = payload.full(app)  # the CNIC and mobile come from the encrypted user record, not from the stored snapshot
    validate_application_payload(p)  # raises ValidationError: never hand out a pack that fails the schema
    return json.dumps(p, indent=2, ensure_ascii=False)


def _t(s):
    """Built-in PDF fonts cover Latin text only. Anything else prints as '?'; the JSON file always has the exact text."""
    return escape(str(s).encode("latin-1", "replace").decode("latin-1"))


def _cnic(c):
    return f"{c[:5]}-{c[5:12]}-{c[12]}"


def _pct(a, b):
    return f"{100 * a / b:.1f}%"


def _how_confirmed(profile):
    out = []
    for r in profile.board_results.order_by("level"):
        how = "from the official gazette" if r.source == "gazette" else "typed in by you"
        out.append((LEVEL_NAMES.get(r.level, r.level), f"{how}; {STATUS_TEXT.get(r.status, r.status)}"))
    return out


def steps(program):
    uni = program.university
    page = f"{uni.source_url} (we last checked this page on {uni.last_verified_date:%d %B %Y})" if _ok(uni) else "the university's official website"
    deadline = (f"{program.deadline:%d %B %Y} (we last checked on {program.last_verified_date:%d %B %Y}; confirm it on the portal)"
                if program.deadline and _ok(program) else "not on record with us: find it on the official page")
    return [
        f"Open the university's official admissions page: {page}. Make sure the address belongs to the university itself; never use a link from a message or an agent.",
        f"Check the application deadline: {deadline}.",
        "Follow the portal's own sign-up and application steps. Use your own mobile number and email, and keep the login details to yourself.",
        "Type your details exactly as shown in section 1 and 2 of this pack. The JSON file holds the same values, for copying.",
        "Upload the documents the portal asks for. The portal's list is the one that counts: we do not hold a verified list of required documents.",
        "Pay only through the method the official site shows, and check the amount there. The fees in section 3 may have changed.",
        "Save the confirmation or tracking number the portal gives you, and a copy of the final page.",
        "Keep this pack private (it holds your CNIC) and delete it when you no longer need it.",
    ]


def build_pdf(app):
    p, prog, prof = payload.full(app), app.program, app.profile
    uni, a = prog.university, p["applicant"]
    ss = getSampleStyleSheet()
    h, body, small = ss["Heading2"], ss["BodyText"], ss["BodyText"].clone("small", fontSize=8, textColor=colors.HexColor("#555555"))

    def table(rows, widths):
        t = Table([[Paragraph(f"<b>{_t(k)}</b>", body), Paragraph(_t(v), body)] for k, v in rows], colWidths=widths)
        t.setStyle(TableStyle([("VALIGN", (0, 0), (-1, -1), "TOP"), ("LINEBELOW", (0, 0), (-1, -1), 0.25, colors.HexColor("#cccccc"))]))
        return t

    el = [Paragraph("Application data pack", ss["Title"]),
          Paragraph(f"<b>{_t(prog.name)}</b>, {_t(uni.name)}", ss["Heading3"]),
          Paragraph(f"Prepared {date.today():%d %B %Y} from the records you approved on {app.approved_at:%d %B %Y}. "
                    "<b>Nothing has been submitted for you.</b> You submit this yourself on the university's official portal.", body),
          Paragraph("1. Your details", h),
          table([("Full name", a["full_name"]), ("Father's name", a["father_name"]), ("CNIC", _cnic(a["cnic"])),
                 ("Date of birth", a["date_of_birth"]), ("Mobile", a["mobile"])], [45 * mm, 125 * mm]),
          Paragraph("2. Your results", h)]
    rows = [("Matric (Class 10)", p["academics"]["matric"]), ("Intermediate (Part-I + Part-II, combined)" if
            p["academics"]["inter"]["marks_total"] > 700 else "Intermediate", p["academics"]["inter"])]
    for k, e in rows:
        el.append(table([(k, f"{e['board']}, roll no. {e['roll_number']}, {e['year']}" + (f", {e['group']}" if e.get("group") else "")),
                         ("Marks", f"{e['marks_obtained']} out of {e['marks_total']} ({_pct(e['marks_obtained'], e['marks_total'])})")],
                        [45 * mm, 125 * mm]))
        el.append(Spacer(1, 3 * mm))
    t = p["academics"].get("entry_test")
    if t:
        el.append(table([(f"{t['name']} ({t['year']})", f"{t['score']:g} out of {t['total']:g}")], [45 * mm, 125 * mm]))
    el.append(Paragraph("How we hold these results: " + "; ".join(f"{k}: {v}" for k, v in _how_confirmed(prof)) +
                        ". The portal compares your marks with the board's record, so enter them exactly as they appear on your result card.", small))
    el += [Paragraph("3. Program and fees on record", h)]
    facts = [("Program", f"{prog.name}, {uni.name}")]
    if _ok(prog):
        for lab, v in (("Admission fee", prog.fee_admission), ("Fee per semester", prog.fee_per_semester), ("Hostel fee", prog.fee_hostel)):
            if v is not None:
                facts.append((lab, f"PKR {v:,}"))
        facts.append(("Source of these figures", f"{prog.source_url} (checked {prog.last_verified_date:%d %B %Y})"))
    else:
        facts.append(("Fees", "No verified figures on record. Check the official page."))
    rows = pu_req.evaluate(prog, p, app.extra)
    done = sum(r["status"] == "filled" for r in rows)
    el += [table(facts, [45 * mm, 125 * mm]), Paragraph("4. Checked against the field list", h),
           Paragraph(f"{done} of {len(rows)} items are filled. " + _t(pu_req.NOTICE) + " Check the portal's own form for the final list.", small),
           table([(r["label"], r["value"] if r["value"] is not None and r["status"] == "filled" else
                   ("on file" if r["status"] == "filled" else "MISSING")) for r in rows], [45 * mm, 125 * mm]),
           Paragraph("5. Step by step", h)]
    for i, s in enumerate(steps(prog), 1):
        el.append(Paragraph(f"{i}. {_t(s)}", body))
    el.append(Spacer(1, 4 * mm))
    el.append(Paragraph("Admission Copilot gives guidance only. It is not part of any university and cannot guarantee admission. "
                        "If any detail above is wrong, correct it in the app before you apply.", small))
    buf = io.BytesIO()
    SimpleDocTemplate(buf, pagesize=A4, leftMargin=20 * mm, rightMargin=20 * mm, topMargin=18 * mm, bottomMargin=18 * mm,
                      title="Application data pack", author="Admission Copilot", pageCompression=0).build(el)
    return buf.getvalue()
