# D8.1 Security checklist

Tick each line before real students use the system, and again after any change to hosting. "Verify" says how to prove it.
Run `python manage.py check_readiness` first; it covers several of these automatically.

## 1. Secrets

- [ ] `DJANGO_SECRET_KEY`, `FIELD_ENCRYPTION_KEY`, database passwords and `TWILIO_AUTH_TOKEN` live only in the host's secret store or an `.env` file with permissions for the app user only (`chmod 600`). *Verify:* `git log -p` and `git status` show no secret; `.env` is in `.gitignore` and `.dockerignore` (it is).
- [ ] Production values differ from local ones. The built-in development key and all-zero encryption key are rejected outside debug. *Verify:* `check_readiness` shows `secret_key` and `encryption_key` OK.
- [ ] The gazette database role is read-only (`SELECT` on `student_results` and `student_subject_marks` only). *Verify:* try an `INSERT` with that role; it must fail.
- [ ] Twilio: use a restricted API key if your plan allows it, enable alerts for unusual spend, and set a daily usage limit. OTP SMS is the main way this system can cost money if abused.
- [ ] Rotate immediately if a secret is ever pasted into chat, a ticket or a commit. (Rotating `FIELD_ENCRYPTION_KEY` is **not supported** yet: see section 3. Prevention matters more than rotation here.)
- [ ] Only people who need them can read secrets. Reviewers need an admin login, not the `.env`.
- [ ] Admin accounts: unique strong passwords, one account per person, staff status removed when someone leaves. Reviewers get only the `results` view/change permissions they need, not superuser.

## 2. Backup and restore: the key and the card folder go together

Result cards are encrypted with a key derived from `FIELD_ENCRYPTION_KEY`; CNICs and mobile numbers in the database are encrypted with the same key.
**Either one alone is useless**: the key without the files, or the files without the key, recovers nothing. And a database restore without
the matching key leaves every CNIC and mobile unreadable.

- [ ] A copy of `FIELD_ENCRYPTION_KEY` is stored in **two** places that are separate from the server and from each other (for example a password manager and a printed sealed copy with a second person). It is never stored only on the server it protects.
- [ ] The key is **not** stored in the same backup as the card folder. A stolen backup of both would defeat the encryption.
- [ ] Backups run on a schedule: the database dump **and** `PRIVATE_STORAGE_ROOT`, taken at the same time (same snapshot), so cards and the rows that point to them match.
- [ ] Backups are encrypted and kept for a stated period (suggest 30 days), then destroyed. Write the period down: it is also the longest a deleted student's data can survive (section 4).
- [ ] **Restore drill** at least once before launch and after any change: restore the dump and the card folder to a scratch machine, set the key, run `python manage.py check_readiness`. `key_matches_data` must be OK (it opens one encrypted value and one stored card).
- [ ] `PRIVATE_STORAGE_ROOT` is a volume that survives container rebuilds (the compose file mounts one), not inside the image.

## 3. Encryption and data at rest

- [ ] CNIC, mobile and guardian details are stored encrypted (AES-256-GCM) with keyed hashes for lookup. Result cards are encrypted files, named at random, in a folder that is not served by Django or Nginx. *Verify:* `curl` any path under the site with the file name: 404.
- [ ] Uploaded files are accepted only as PDF, JPG or PNG by content signature, limited to `RESULT_CARD_MAX_BYTES`, and always downloaded as attachments with `nosniff`.
- [ ] The database disk itself is encrypted by the host (disk encryption) as a second layer: names, marks and dates of birth are stored in plain columns.
- [ ] Known gap: no key rotation tool (see `known_limits.md`).
- [ ] **Known gap (found while building the data pack): `Application.payload` is a plain JSON column and holds the student's CNIC and mobile number in clear text** (the approved snapshot must contain them, because the JSON Schema requires them). The `User` fields are encrypted; this copy is not. It is deleted with the student, and covered by disk encryption and backup protection, but it is the one place identity numbers sit unencrypted in the database. Proposed fix (not built): encrypt the payload column the same way as the other fields, or keep CNIC and mobile out of the stored snapshot and fill them in when the pack is generated.

## 4. Deleting a student's data everywhere

`DELETE /api/v1/user/delete-account` calls `accounts/erasure.py`. What it removes, and what it deliberately does not:

| Store | On deletion |
|---|---|
| Account, profile, board results, subject marks, entry tests, review items (with reviewer notes), shortlist, reminders, applications | Deleted |
| Result-card rows and the **encrypted card files** | Deleted (files removed as soon as the database change commits) |
| Student and guardian consent rows (including guardian CNIC and mobile) | Deleted |
| OTP challenges (hold the pending identity), CNIC verification attempts, counters keyed to the student's CNIC or mobile | Deleted |
| Audit trail | **Kept.** It holds only action names, ids, program and university names and reviewer ids, no personal data. Tested. |
| Rate-limit counters keyed to an IP address | Not tied to a student; they expire within the hour and `purge_stale` removes them daily |
| Database backups | Not edited. They age out on the retention period in section 2 |
| Twilio message logs (phone numbers and OTP text) | Outside our control: delete in the Twilio console or set its log retention to the shortest allowed |
| Server, Nginx and gunicorn access logs | IP address and request path only (no CNIC, phone or marks in URLs). Rotate and delete on a stated schedule |
| Copies the student downloaded themselves | Not recoverable |

- [ ] `python manage.py purge_stale` runs daily (cron or a scheduled job). *Verify:* run it; it prints counts.
- [ ] The retention periods above are written in the privacy notice shown at consent.
- [ ] *Verify erasure:* `api/test_privacy.py` creates a student with every kind of record, deletes them, and fails if any row or card file remains.

## 5. HTTPS and Nginx

A ready configuration is in `docs/deploy/nginx.conf`. Checklist:

- [ ] A valid certificate (Let's Encrypt or the host's) and HTTP redirects to HTTPS. HSTS is sent by Django when `DJANGO_DEBUG=0` and also in the Nginx file.
- [ ] gunicorn listens only on `127.0.0.1` or a private network, never on a public port. Only Nginx can reach it. (With `BEHIND_PROXY=1` the app trusts the proxy's forwarded headers; a publicly reachable gunicorn would let anyone fake them.)
- [ ] `client_max_body_size` is larger than `RESULT_CARD_MAX_BYTES` plus form overhead (the file uses 6 MB for the 5 MB limit).
- [ ] `/admin/` is reachable only from a VPN or office address list, or at least behind Nginx rate limiting. Reviewers see names, dates of birth and result cards there.
- [ ] Nginx adds a `limit_req` layer in front of `/api/v1/auth/` and `/api/v1/consent` (in the file). The application limits are the second layer.
- [ ] Nginx's access log format omits the query string and request body (in the file).
- [ ] Response headers: `X-Content-Type-Options`, `X-Frame-Options`, `Referrer-Policy` (in the file; Django adds nosniff too).
- [ ] *Verify:* SSL Labs grade A or better; `curl -I http://domain` gives 301 to https; `curl https://domain/api/v1/config` works; direct access to the gunicorn port from outside fails.

### X-Forwarded-For and `BEHIND_PROXY`

Rate limits count requests per client address. Behind Nginx the socket address is always Nginx's, so:

- With `BEHIND_PROXY=0` behind a proxy, **every student shares one address and one limit**: after a few requests the whole site returns 429. (`check_readiness` warns about this.)
- With `BEHIND_PROXY=1` the app uses the **last** entry of `X-Forwarded-For`, which is the address Nginx itself saw. The Nginx file **overwrites** the header with `$remote_addr`, so a client cannot supply its own.
- If a CDN or load balancer sits in front of Nginx, `$remote_addr` becomes the CDN's address. Then configure Nginx's `real_ip` module with the CDN's address ranges, or the limits will again lump everyone together.
- Never set `BEHIND_PROXY=1` when the app is reachable without the proxy.

## 6. What is logged

Review done by reading every logging call and testing the output.

- [x] The application writes logs in only one place (`api/sms.py`). The Twilio failure line logs the error class and text, never the message body (which holds the OTP). Console SMS logging (number and code) exists only in demo mode and the app refuses to start with it elsewhere.
- [x] Request logs from Django and gunicorn contain method, path, status and client address. No CNIC, phone number, name or marks appear in any URL; the API takes them only in JSON bodies.
- [x] A redacting formatter (`config/logging_redact.py`) is on the console handler. It masks CNICs (with or without dashes), Pakistani mobile numbers, OTP codes and the "Failing row contains (...)" lines that a database error can print, in messages **and tracebacks**. It is a safety net, not a licence to log personal data.
- [x] `api/test_privacy.py` runs a full signup, result entry, card upload and erasure with debug logging on and fails if a CNIC, phone, name, marks or roll number appears in any log line.
- [ ] Decide where logs go in production (a file or a log service) and who can read them; set a retention period (suggest 30 days).
- [ ] Never log request bodies, `request.json`, or model instances (`str(profile)` is safe, but a `repr` of a dict of answers is not). Review any new `log.` line before merging.
- [ ] Error pages: `DJANGO_DEBUG=0` in production so tracebacks with variable values are never shown to users.

## 7. Before go-live (one page)

- [ ] `python manage.py check_readiness` prints no MISSING.
- [ ] `python manage.py test` passes on the production database engine (CI runs PostgreSQL).
- [ ] Restore drill done (section 2). Erasure verified (section 4). HTTPS verified (section 5).
- [ ] A named person works the reviewer queue and a second person covers absence (`known_limits.md`).
- [ ] Incident plan: who to tell, and how to rotate secrets, if a database dump, a card folder or a secret is exposed. If the key and the card folder were exposed together, assume all stored identity data and cards are compromised.
