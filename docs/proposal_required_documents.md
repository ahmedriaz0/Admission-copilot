# Proposal (not built): verified "required documents"

Goal: answer "what documents do I need for X?" from verified data, with a source link and a date, instead of refusing.

## Recommended design

A new table, one row per university or program and document list, **not** a text column on University/Program:

`RequiredDocuments` (a `Sourced` model, so it has its own `source_url` and `last_verified_date`)
- `university` (required) and `program` (optional). A program row overrides the university row for that program.
- `applies_to`: `all` (default), `matric_based`, `foreign_qualification`, `quota` ... Optional; start with `all` only.
- `documents`: an ordered list of short items, each `{"name": "...", "note": "..."}`, for example "CNIC or B-Form (photocopy)", "Matric certificate (attested)". Stored as JSON, validated: 1 to 30 items, name 3 to 120 characters, no links.
- `copies_note`: free text such as "two passport photos", optional.
- Constraint: one row per (university, program-or-null, applies_to).

Why its own table and not columns: documents come from a different official page than fees (the prospectus or admission notice), so they need their own source and date; lists need ordering and per-item notes; and a program can inherit its university's list.

## What changes

**Catalog (`catalog/models.py`)**: the new model, a migration, `clean()` rules (valid items; `check_source_url` and future-date check come from `Sourced`). `Program.visible`-style visibility: rows of demo universities stay hidden outside demo mode.

**Importer (`catalog/importer.py`)**: a fourth file `documents.csv`, imported after programs. Columns: `university, program (blank = whole university), applies_to, documents, copies_note, source_url, last_verified_date`. `documents` uses `;` between items and `|` between an item and its note, for example `CNIC (photocopy)|attested;Matric certificate`. Same rules as other files: every row needs source and date, all-or-nothing transaction, dry run, re-import updates instead of duplicating (key = university, program, applies_to). Needs `COLUMNS`, `REQUIRED` and `ORDER` entries.

**Templates and docs**: `csv_templates/documents.csv`, a section in `GUIDE.md`, and the template download link in the admin import page (the admin file-type dropdown picks it up from `ORDER`). Admin: a `RequiredDocumentsAdmin` and an inline on University.

**Chatbot (`api/chatbot.py`)**: a `documents` topic ("document", "certificate", "papers", "attested", "bring", "need to submit") and a fact per row, cited to that row. No new endpoint.

**API contract**: none. The chatbot response shape is unchanged. (A separate, optional step would be to show the list in the application data pack in Part C; that would add content to a PDF, not to the API.)

**Tests**: model validation, importer (valid, bad items, missing source, update-not-duplicate, program overrides university), chatbot answers and cites the documents row, and the refusal still happens when no row exists.

**Data work for you**: someone must read each university's admission notice and enter the list. The notice changes every cycle, so the verification date matters most here. Roughly one row per university to start.

Open choices for you: (1) university-level only for the pilot, or program-level overrides too; (2) whether `applies_to` is needed now (I suggest no); (3) whether the Part C data pack should print this list when a verified row exists.
