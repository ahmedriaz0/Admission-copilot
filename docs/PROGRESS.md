# Admission Copilot: progress so far (17 December 2026)

## What this is

Admission Copilot is a web app that helps students in Pakistan work out where they can apply for higher education. A student enters their results and interests. The app checks eligibility, shows realistic chances, suggests programs, answers questions, and prepares the application details. **It never submits anything to a university for you.** The student always does the final submission themselves.

The code is a Django app in the GitHub repo `ahmedriaz0/Admission-copilot` (branch `main`). It runs in "production mode" by default: if something is not set up (identity check, SMS, trained model), it says so honestly instead of pretending it works.

## What is built

1. **Safe-by-default setup.** Secrets live in environment variables, never in the code. Demo shortcuts only work in a clearly marked demo mode. Docker files, a CI pipeline and a health check are in place. When a service such as SMS or identity checking is not connected, the app answers "service unavailable" rather than faking success.

2. **A trustworthy university catalog.** Every university, program and merit figure must carry a source link and a "last verified" date. Staff can load data from CSV files through the admin page or a command, with a dry run and a clear report of any problems. Universities can have short names such as "PU" or "UET".

3. **A chance model, switched off on purpose.** It estimates admission chances from past closing merits. It refuses to run until it has been trained on real data and passes a reliability check, so students are never shown made-up percentages.

4. **Protection for students' data.**
   - Limits on repeated requests, which stop guessing and abuse.
   - Guardian consent by SMS code for students under 18.
   - Result-card uploads are checked and stored encrypted, outside any public folder.
   - Staff review: a queue where a reviewer compares an uploaded card with the official gazette and records a decision and a reason.
   - A student's data can be fully erased.
   - Logs never contain CNICs, phone numbers, names or marks.

5. **Readiness check, gap-year planner and recommendations.**
   - A readiness check tells staff exactly what is still missing before real students use the app. Students see a plain "not ready yet" notice instead of errors.
   - The gap-year planner shows, subject by subject, how many marks a student would need to win back to reach a "likely" chance.
   - Recommendation weights between chance and interest are adjustable. A report shows how much changing them moves the rankings.

6. **A grounded chatbot.** It answers only from verified catalog data and shows its source. If it cannot answer, it says so and points to the official page. CNICs, phone numbers and marks typed into a question are masked and never stored. No AI provider is connected. That choice is still yours.

7. **A "data pack" for manual applications.** For approved applications, the student can download a PDF or JSON file with their details and results, plus step-by-step instructions for submitting on the university's own portal.

8. **Documentation and tests.** There is a security checklist, a list of known limits, environment settings guidance, an Nginx config and a README. 222 automated tests pass locally, including checks that the live API matches the written API contract (`api/openapi.yaml`).

9. **Continuous integration works on PostgreSQL 16.** The first GitHub runs failed because the server had no secrets, there was no gazette table, and one readiness check broke the database transaction. All three are fixed: CI now uses clearly fake, CI-only values, the tests build their own stand-in gazette tables, and the readiness checks and gazette lookups run in savepoints. GitHub Actions runs #9 and #10 both passed on PostgreSQL 16.

10. **Demo and real launchers.** `dev-demo.ps1` starts a clearly labelled demo (own demo database, simulated identity, on-screen codes) and `dev-real.ps1` starts real mode after checking readiness. In demo mode the page no longer shows a "not ready" banner for things a demo does not need.

11. **No CNIC or mobile number in stored applications.** The saved application snapshot used to hold them in clear text. It now keeps only keyed hashes (to notice changes), and the numbers are read from the encrypted user record when a response or data pack is built. Migration `applications.0002` removes them from existing rows. Fixed in commits `91dc329` and `664ed1d`; the key-rotation limitation this creates is documented in `4c19d0c`.

## By the numbers

- 222 automated tests, all passing locally on SQLite. The last GitHub Actions run seen on PostgreSQL 16 (run #11) passed; the PU commits made since are not pushed, so they have not run on PostgreSQL yet.
- The work is 9 feature commits plus follow-up fixes on `main`. The PU-only and mock-adapter commits are local and not pushed.

## What it does not do yet

- **No real identity check.** There is no NADRA connection. Students are labelled "unverified" unless staff review their results.
- **No real university data yet.** The catalog needs real, sourced entries.
- **Chances stay off** until enough real merits are imported (about 30 programs with 3 years, or 15 programs with 4 years, including 10 with the latest year) and the model is trained.
- **The chatbot only looks things up.** It does not use an AI provider.
- **No live submission to PU.** This is by design: there is no permission. A mock adapter and a local mock portal exist for demo mode only (see `docs/known_limits.md`).
- **A guardian's CNIC is only checked for format.** It is not verified.
- Gazette parsing depends on a separate project for father's name and per-subject marks.
- **No key rotation tool.** Changing `FIELD_ENCRYPTION_KEY` would make stored CNICs, mobile numbers and result cards unreadable, and would make every stored application hash mismatch (all applications would look stale). A rotation needs a re-encryption and re-hash step that has not been built.

Details are in `docs/known_limits.md`.

## Decisions waiting on you

1. **Data-pack API changes:** a `format` option, a JSON response, and new error cases. These are already in the contract, so say if you want any changed.
2. **The new `reportlab` dependency**, used to make PDFs.
3. **"Required documents" field:** choose one of the three options in `docs/proposal_required_documents.md`.
4. **Which AI provider**, if any, to connect to the chatbot. The comparison is in `docs/chatbot_providers.md`.
5. **Commit trailers:** the nine feature commits carry a `Co-Authored-By: Claude` line and are already pushed. Removing it means rewriting history and a force-push, which I will only do if you ask.
6. **An unexplained commit,** "trigger reindex" (`fcb3be0`), appeared in the history. I did not make it, so please check where it came from.

## Next steps

1. Run `migrate` on your real database (back it up first; the newest migration removes the plain CNIC and mobile numbers from old applications).
2. Import real, sourced catalog data. A list of 33 University of the Punjab graduate programs has been collected; merit lists, fees, merit formulas and deadlines are still to be collected.
3. Once enough real merits are in, train the chance model and run the readiness check.
4. Decide the items above, then plan the pilot with real students.
