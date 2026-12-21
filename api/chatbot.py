"""D5 grounded chatbot.

Answers come only from verified catalog rows (valid source link + verification date). Retrieval-only mode composes the answer
from those rows and needs no API key. An optional generator (LLM) may only *rephrase* the retrieved facts; it never sees personal
data, is never called without facts, and its output is dropped in favour of the retrieval answer if it adds a number or a link that
is not in the facts. Citations always come from the retrieved rows, never from model output.

Nothing here stores or logs the question. It is masked first (scrub) and only the masked text is used anywhere."""
import re
from dataclasses import dataclass
from datetime import date

from django.conf import settings
from django.core.exceptions import ValidationError

from catalog.models import Merit, Program, University, check_source_url
from config.logging_redact import PATTERNS

# ---- masking ---------------------------------------------------------------------------------

_I = re.IGNORECASE
MASKS = [(rx, rep) for rx, rep in PATTERNS[:3]] + [  # CNIC (dashed, 13 digits), Pakistani mobile
    (re.compile(r"[\w.+-]+@[\w-]+\.[\w.-]+"), "[email]"),
    (re.compile(r"\broll\s*(?:no\.?|number|#)?\s*[:#-]?\s*\d+", _I), "[roll]"),
    (re.compile(r"(?<![\d.])\d{1,4}(?:\.\d+)?\s*(?:/|out of)\s*\d{3,4}(?!\d)", _I), "[marks]"),  # 850/1100, 850 out of 1100
    (re.compile(r"(?<![\d.])\d{2,4}(?:\.\d+)?\s*marks?\b", _I), "[marks]"),
    (re.compile(r"\b(?:marks?|scored?|got|obtained|aggregate|percentage|percent|gpa|cgpa)\b[^\d\n]{0,20}\d{2,4}(?:\.\d+)?\s*%?", _I), "[marks]"),
    (re.compile(r"(?<![\w.])\d{1,3}(?:\.\d+)?\s*%"), "[marks]"),  # any percentage: conservative, it may be the student's own
    (re.compile(r"(?<!\d)\d{9,}(?!\d)"), "[number]"),
]
NOTE = " (Personal numbers in your question were hidden and not used.)"


def scrub(text):
    """Mask CNICs, phone numbers, emails, roll numbers and anything that looks like marks. Heuristic: a safety layer, not proof."""
    out = text
    for rx, rep in MASKS:
        out = rx.sub(rep, out)
    return out, out != text


# ---- facts -----------------------------------------------------------------------------------

@dataclass
class Fact:
    text: str
    url: str
    verified: date
    kind: str
    program_id: int | None = None
    university_id: int | None = None


def _ok(row):
    """A row is verified when it has a real (non-placeholder) source link and a verification date that is not in the future."""
    try:
        check_source_url(row.source_url)
    except ValidationError:
        return False
    return bool(row.last_verified_date) and row.last_verified_date <= date.today()


def _pkr(n):
    return f"PKR {n:,}"


def universities():
    qs = University.objects.filter(name=settings.PLATFORM_UNIVERSITY)
    qs = qs if settings.DEMO_MODE else qs.filter(is_demo=False)
    return [u for u in qs if _ok(u)]


def catalog_loaded():
    return bool(universities())


def university_facts(u):
    f = [f"{u.name} is a {u.sector} university in {u.city}", "HEC recognised" if u.hec_recognised else "not on record as HEC recognised",
         "has hostel facilities" if u.hostel_available else "has no hostel on record"]
    return [Fact(f"{f[0]}; {f[1]}; {f[2]}.", u.source_url, u.last_verified_date, "university", None, u.id)]


def program_facts(p):
    """One Fact per topic, each cited to the program row it came from (merits cite their own row)."""
    label, out = f"{p.name} at {p.university.name}", []

    def add(kind, text):
        out.append(Fact(f"{label}: {text}", p.source_url, p.last_verified_date, kind, p.id, p.university_id))

    if _ok(p):
        fees = [f"{n} {_pkr(v)}" for n, v in (("admission fee", p.fee_admission), ("fee per semester", p.fee_per_semester),
                                             ("hostel fee", p.fee_hostel)) if v is not None]
        if fees:
            add("fees", "; ".join(fees) + ".")
        if p.deadline:
            add("deadline", f"application deadline {p.deadline:%d %B %Y}.")
        if p.seats:
            add("seats", f"{p.seats} seats.")
        elig = []
        if p.required_groups:
            elig.append("Intermediate group: " + ", ".join(p.required_groups))
        if p.min_percentage is not None:
            elig.append(f"minimum {p.min_percentage:g}% in Intermediate")
        if elig:
            add("eligibility", "; ".join(elig) + ".")
        w = f"merit formula: Matric {float(p.weight_matric) * 100:g}%, Intermediate {float(p.weight_inter) * 100:g}%"
        if p.required_test:
            add("test", f"requires the {p.required_test}; it counts {float(p.weight_test) * 100:g}% of merit.")
            w += f", {p.required_test} {float(p.weight_test) * 100:g}%"
        add("formula", w + ".")
        acc = {"accredited": f"accredited by {p.accreditation_body}", "not_accredited": f"NOT accredited by {p.accreditation_body or 'its council'}",
               "not_required": "no council accreditation is required for this program"}[p.accreditation_status]
        add("accreditation", acc + ".")
    for m in Merit.objects.filter(program=p, category="open").order_by("-year")[:3]:
        if _ok(m):
            out.append(Fact(f"{label}: closing merit {float(m.closing_merit):g}% in {m.year} (open merit).", m.source_url,
                            m.last_verified_date, "merit", p.id, p.university_id))
    return out


# ---- retrieval -------------------------------------------------------------------------------

STOP = {"a", "an", "the", "of", "in", "at", "for", "and", "to", "is", "are", "what", "how", "much", "does", "do", "i", "me", "my", "it",
        "about", "tell", "please", "can", "will", "there", "which", "on", "or", "with", "this", "that", "program", "programme", "degree"}
GENERIC_UNI = {"university", "institute", "college", "of", "the", "and", "for", "in"}
GENERIC_PROG = {"bs", "bsc", "ba", "b", "sc", "bachelor", "bachelors", "honours", "hons", "of", "in", "the", "and", "degree", "program"}
TOPICS = {  # topic -> phrases found in the question
    "fees": ("fee", "tuition", "cost", "charges", "price", "afford", "expensive", "cheap"),
    "deadline": ("deadline", "last date", "due date", "apply by", "closing date", "when does", "when do", "closes"),
    "merit": ("merit", "cutoff", "cut off", "cut-off", "closing", "competitive"),
    "seats": ("seat", "intake", "capacity"),
    "test": ("test", "ecat", "mdcat", "nat ", "entry exam"),
    "eligibility": ("eligib", "group", "minimum", "require", "qualif", "pre-medical", "pre-engineering", "fsc", "ics", "i.com"),
    "formula": ("formula", "weightage", "weight", "calculated", "calculate"),
    "accreditation": ("accredit", "pec", "pmdc", "nceac", "pbc", "recogni", "hec", "approved", "legit"),
    "university": ("hostel", "sector", "public", "private", "located", "city", "where"),
}
OVERVIEW = ("about", "detail", "info", "overview", "summary", "describe")
SUMMARY = ("fees", "deadline", "seats", "merit")  # what "tell me about <program>" returns


def _toks(s):
    return {t[:-1] if len(t) > 3 and t.endswith("s") else t for t in re.findall(r"[a-z0-9]+", s.lower())}


def _uni_match(u, q):
    words = re.findall(r"[A-Za-z]+", u.name)
    core = _toks(" ".join(w for w in words if w.lower() not in GENERIC_UNI))
    acr = "".join(w[0] for w in words if w.lower() not in {"of", "the", "and", "for"}).lower()
    alias = any(a.strip() and _toks(a) <= q for a in (u.aliases or []))
    return (bool(core) and core <= q) or (len(acr) >= 3 and acr in q) or alias


def _prog_match(p, q):
    core = _toks(" ".join(w for w in re.findall(r"[A-Za-z]+", p.name) if w.lower() not in GENERIC_PROG))
    return bool(core) and core <= q


def retrieve(question, university_id=None, program_id=None):
    """Return (facts, entity) where entity is a university/program the question is about (for the 'official page' pointer)."""
    low = question.lower() + " "
    q = _toks(question) - STOP
    topics = {t for t, keys in TOPICS.items() if any(k in low for k in keys)}
    if not topics and any(w in low for w in OVERVIEW):  # "tell me about X": a short summary; anything else we cannot match is unanswerable
        topics = {"overview"}
    unis = universities()
    if university_id:
        unis = [u for u in unis if u.id == university_id]
    named = [u for u in unis if _uni_match(u, q)] if not university_id else unis
    progs = Program.visible.select_related("university").filter(university__in=[u.id for u in unis]).order_by("university__name", "name")
    if program_id:
        progs = progs.filter(pk=program_id)
        prog_hits = list(progs)
    else:
        prog_hits = [p for p in progs if _prog_match(p, q) and (not named or p.university in named)]
    if prog_hits:
        want = SUMMARY if topics == {"overview"} else topics
        facts = [f for p in prog_hits for f in program_facts(p) if f.kind in want]
        if topics & {"university", "overview"}:
            facts += [f for u in {p.university for p in prog_hits} for f in university_facts(u)]
        entity = prog_hits[0] if len(prog_hits) == 1 else None
        return facts[:settings.CHATBOT_MAX_FACTS], entity or (named[0] if len(named) == 1 else None)
    if named:
        entity = named[0] if len(named) == 1 else None
        facts = [f for u in named for f in university_facts(u)] if topics and topics <= {"university", "overview"} else []
        if not facts and topics - {"university", "overview"}:  # a topic about programs but no program named: list that university's programs
            facts = [f for p in progs.filter(university__in=named) for f in program_facts(p) if f.kind in topics]
        return facts[:settings.CHATBOT_MAX_FACTS], entity
    return [], None


# ---- answer ----------------------------------------------------------------------------------

def compose(facts):
    """Retrieval-only answer: the facts, in plain sentences, each numbered to its source."""
    src, lines = [], []
    for f in facts:
        key = (f.url, f.verified.isoformat())
        if key not in src:
            src.append(key)
        lines.append(f"{f.text} [{src.index(key) + 1}]")
    return " ".join(lines), [{"url": u, "last_verified_date": d} for u, d in src]


def refusal(entity):
    page = getattr(entity, "source_url", None)
    where = f"the official page: {page}" if page else "the university's official admissions page"
    return ("I don't know: I have no verified information that answers this. Please check " + where +
            ". I can answer questions about fees, deadlines, seats, eligibility, merit history, tests, accreditation and hostels "
            "for universities and programs in our verified list.")


_NUM = re.compile(r"\d[\d,]*(?:\.\d+)?")


def _nums(s):
    return {n.replace(",", "").rstrip(".") for n in _NUM.findall(re.sub(r"\[\d+\]", "", s))}


def guard(generated, facts):
    """Accept generator output only if it adds no number and no link beyond the retrieved facts."""
    allowed = set().union(*[_nums(f.text) | _nums(f.verified.isoformat()) | _nums(f.url) for f in facts])
    urls = {f.url for f in facts}
    return (bool(generated.strip()) and _nums(generated) <= allowed and all(u in urls for u in re.findall(r"https?://\S+", generated)))


PROVIDERS = {}  # name -> callable(question, facts) -> str. Deliberately empty: no LLM provider has been chosen yet.


class ChatUnavailable(Exception):
    pass


def generator():
    """None in retrieval-only mode. Raises ChatUnavailable when the configured mode cannot run (no silent fallback)."""
    mode = settings.CHATBOT_BACKEND
    if mode == "retrieval":
        return None
    if mode == "llm" and settings.CHATBOT_LLM_PROVIDER in PROVIDERS:
        return PROVIDERS[settings.CHATBOT_LLM_PROVIDER]
    raise ChatUnavailable("The chatbot is not configured: no language-model provider is set up.")


def answer(question, university_id=None, program_id=None):
    gen = generator()
    if not catalog_loaded():
        raise ChatUnavailable("The chatbot has no verified university data to answer from yet.")
    clean, masked = scrub(question)
    facts, entity = retrieve(clean, university_id, program_id)
    note = NOTE if masked else ""
    if not facts:
        return {"answer": refusal(entity) + note, "refused": True, "sources": []}
    text, sources = compose(facts)
    if gen:
        try:
            out = gen(clean, facts)
            if guard(out, facts):
                text = out
        except Exception:  # a failing provider must not take the grounded answer down with it
            pass
    return {"answer": text + note, "refused": False, "sources": sources}
