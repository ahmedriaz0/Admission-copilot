# Project rules (Admission Copilot)

## Scope: University of the Punjab (PU) only

This project is for the University of the Punjab and nothing else.

- Do not build, plan or collect data for any other university.
- Documentation (README, docs/, the D1 report and every later deliverable) covers PU only. Do not name other universities, not even under future work.
- Existing general code (importer, models, admin) stays, so that removing it cannot break things. Rows of other universities must never reach students: the API, the UI, recommendations and the chatbot filter to `settings.PLATFORM_UNIVERSITY`.
- Demo and sample data contain PU only, and every demo row is labelled as demo.

## PU submission

- We have no permission from PU for automated submission. Never log in to, scrape or submit to PU's live portal.
- The PU adapter talks only to the local mock portal, with test data, and only when `DEMO_MODE=1`. There is no live code path.
- Real students use guided mode: a checked, pre-filled data pack with steps to submit on PU's official portal.
- The mock portal's field list is generic and is NOT PU's real form. Say so wherever it appears. Replace it when PU's real list is available (`applications/pu/requirements.py`).
- A mock submission must always be shown as "Mock submission: nothing was sent to PU".

## Documentation convention

Keep three things apart in every document: what is **built** (and tested), what is **mocked** (works only against test data or a stand-in), and what is **planned** (not started).
Never present demo or synthetic results, merits or accuracy as real PU figures.
