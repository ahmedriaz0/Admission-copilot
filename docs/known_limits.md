# Known limits

What the platform does not do, or does only partly, today. Read this before telling a student, a university or the panel what
the platform guarantees. This platform serves the University of the Punjab (PU) only. Each item says what it means in practice and what would close it.

## Identity

**No NADRA verification.** The pilot identity mode is self-declared: the student types their name, father's name and date of
birth. Every such profile is labelled "identity unverified". Nothing proves the student is who they say they are. The only
checks are indirect: results are matched to the official gazette on name and (once the parser provides it) father's name, and a
reviewer checks uploaded result cards. The NADRA adapter slot exists (`IDENTITY_BACKEND=nadra`) but has no client and is never a fallback.
*Closes when:* a NADRA client is integrated, with written authority to use it.

**The date of birth decides who is a minor, and the student types it.** A student who states an adult date of birth is treated
as an adult and skips the guardian step. With self-declared identity this cannot be prevented, only reviewed afterwards.
*Closes with:* NADRA verification, or reviewers comparing the date of birth on the uploaded card.

**Guardian CNIC is format-checked only.** We check that it has 13 digits, and that the guardian's CNIC and mobile are not the
student's. We do not check that the CNIC exists, belongs to an adult, or belongs to this student's parent. What is proved is
that someone holding the guardian's mobile phone entered the code. *Closes with:* NADRA lookup of the guardian.

**Under-18 probe leak (matters only if NADRA is added later).** With NADRA, `verify-cnic` would answer "you are under 18" only
for a CNIC that NADRA knows, so someone who knows a CNIC could learn that a real person with that CNIC is a minor. Today, with self-declared
identity, the age comes from what the caller types, so nothing about a real person is revealed. Before adding NADRA, change the
response so a minor and an unknown CNIC look the same until the phone code is verified. Rate limits slow probing but do not stop it.

## Review is the safety net, and it is manual

**Manual review dependency.** Self-reported marks are labelled pending until a reviewer verifies them against the uploaded
result card or a gazette record. The review queue is the main control against false marks. If nobody works the queue, results stay
"pending verification" for ever, and applications built on them are marked unverified. There is no deadline, escalation or
second reviewer yet. A reviewer sees the card, the student's declared details and the gazette comparison, but the decision is human judgement: a
forged card that looks right will be verified. *Closes with:* a staffing plan for the queue, a second-reviewer rule for high-stakes
cases, and gazette coverage (so most students are matched automatically).

**A name mismatch cannot be repaired by a reviewer.** A reviewer can dismiss the item. The student then enters marks by hand
and uploads a card. There is no "link this gazette record to this student" action.

**Rejecting a result does not change applications already approved with it.** Approved payloads are snapshots.

## The chance model

**Pooled forecast error.** One typical error (sigma) is used for every program. Programs whose closing merit swings a lot are
shown with the same spread as stable ones, so their ranges are too narrow, and stable programs get ranges that are too wide.
Revisit per-program or per-group error once real data exists.

**Accuracy is measured on simulated applicants.** Real applicants' outcomes are not available. The report tests the model on
imagined applicants placed around each program's actual closing merit, and says so. Any figure you quote must carry that wording.

**It is off until real data exists.** With no real, calibrated model trained, the chances and recommendations endpoints
return 503. It needs open-merit closing merits for 3+ years and at least 30 past forecasts (a program with N years gives N-2, so about 30 programs x 3 years or 15 programs x 4 years) plus 10 programs that have the latest year. Open merit only; quota merits are ignored.

**Merits change.** Programs whose newest merit is older than two years get no chance.

## Data and operations

**Catalog accuracy is only as good as the CSVs.** The importer enforces a source link, a verification date and consistent weights.
It cannot tell whether the figure on the page was copied correctly. Re-verify every admission cycle.

**Gazette dependence.** Matching needs the parser's database. Without it, students can still type their marks in. The parser does not
yet provide father's name or subject-wise marks (see `gazette_parser_contract.md`). Until it does, name matching uses the student's name only, and the
subject-wise gap-year plan falls back to an overall estimate.

**Rate limits use a fixed window.** A client can make up to twice the limit across a window boundary. Limits are per client address,
per CNIC and per mobile number. Many students behind one shared network address (a school, a mobile carrier) share the
address limit.

**Erasure covers this application only.** It does not reach database backups (they age out on the backup schedule), Twilio's
message logs (delete them in the Twilio console or set its retention), server and Nginx access logs (IP addresses and paths, no
CNIC or marks), or anything a student already downloaded. The audit trail is kept on purpose; it holds no personal data.

**No key rotation.** Changing `FIELD_ENCRYPTION_KEY` makes existing CNICs, mobile numbers and result cards unreadable. A
re-encryption tool has not been built.

The same key also keys the CNIC and mobile hashes stored in each application's snapshot (`identity_hashes`). Rotating it would make every
stored hash mismatch, so every approved application would be reported as stale (409 `payload_stale`) until it is withdrawn and re-made. A key
rotation therefore needs a re-hash step for applications as well as the re-encryption tool.

**No live submission to PU.** Applications are approved and recorded; nothing is sent to PU. We have no permission from PU, so
the platform never logs in to, scrapes or submits to PU's portal, and there is no code path that could.

**The PU adapter is a mock.** `applications/pu/` holds a generic field list (labelled "not PU's real form"), an adapter and a local
mock portal. They work only when `DEMO_MODE=1` and `PU_SUBMISSION_BACKEND=mock`, use test data, and the adapter's client refuses any
host except this machine. A mock submission keeps the status `approved` and is always shown as "Mock submission: nothing was sent
to PU". Real students use the guided data pack. *Closes when:* PU gives written permission and its real field list; then replace
`applications/pu/requirements.py` and decide on a live adapter (a new decision, not a switch).

**Real merit data is incomplete.** Per the team, only PU's official 2025 merits are available; 2024 and 2026 are missing. The chance
model needs three years of merits per program, so chances stay off in production until the earlier years are found and verified.

## Chatbot, data pack and recommendations

**Chatbot answers only what the catalog holds.** It uses keyword matching, so unusual wording may get "I don't know". It cannot answer
"what documents do I need" until verified document lists exist (see `proposal_required_documents.md`). Masking of CNIC, phone, marks and similar
numbers is heuristic. No language-model provider is connected; `CHATBOT_BACKEND=llm` returns 503 until one is chosen.

**Guided-mode data pack is a helper, not a submission.** Nothing is sent anywhere. The pack also shows a check against the (mock) field list. The steps are
generic because we hold no verified portal-specific instructions. The PDF prints Latin characters only (other characters show as `?`; the JSON
is exact). The pack is refused if the student's records changed after approval. The stored application snapshot holds no CNIC or mobile number, only keyed hashes of them; the pack reads the numbers from the encrypted user record. Migration `applications.0002` removes the plain numbers from older rows and can be reversed only by copying the numbers back from the student's current record. Backups taken before it still contain them.

**Recommendation weights are provisional.** 60% chance and 40% interest fit are a starting point, not a validated optimum. Interest fit is
binary (1.0 if the field matches a chosen field, 0.3 if not). Ranking is only available once the chance model is trained on real merits.
