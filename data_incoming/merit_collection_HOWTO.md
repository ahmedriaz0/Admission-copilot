# Filling in merit_collection_template.csv

One row per **program, year and category**. Columns must stay exactly as in the template (the importer rejects extra or renamed columns).

| Column | What to write |
|---|---|
| `university` | Exactly the name in universities.csv, e.g. `University of the Punjab` |
| `program` | Exactly the program name in programs.csv. Regular, Replica and Self-Supporting are **different programs**, so each gets its own rows. |
| `year` | The admission year of the merit list, e.g. `2025` |
| `category` | `open` for the open-merit list (the only one the chance model uses). Quota lists (rural, sports, ...) get their own name; collect them later. |
| `closing_merit` | The aggregate of the **last student admitted in the final published list** for that program and year, 0 to 100, as printed. If the university prints no closing figure for that program, leave the row out. Never estimate. |
| `seats` | Seats in that list, if printed. Optional. |
| `source_url` | The official page or notice of that merit list (one link per row; a link that opens that exact list). |
| `last_verified_date` | The day you checked it, `YYYY-MM-DD`. |

Collect **at least 3 years per program, 4 or more is better**: a chance model needs 30 past forecasts to train, and a program with N years gives N-2 of them.
Check before importing: `python manage.py import_catalog --dir <folder> --dry-run --report problems.csv`
