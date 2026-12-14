# Catalog CSV guide (D3.1)

Fill three files, in this order: `universities.csv`, `programs.csv`, `merits.csv`. The files in this folder are templates:
each holds the header row plus one **EXAMPLE** row showing the format. Delete the example row before importing. The importer
rejects example rows on purpose (their link is `example.com`).

Use Excel, Google Sheets or any editor and save as CSV (UTF-8). Dates are always `YYYY-MM-DD`. Yes/no columns accept
`yes` or `no`. Leave an optional cell empty when you don't know the value. **Never guess**: an empty cell is correct, a
made-up number is not.

## The two rules every row must follow

1. **`source_url`**: the official page the figures came from (university site, prospectus, merit list notice).
   Placeholder links are rejected.
2. **`last_verified_date`**: the day you checked that page. It cannot be in the future. Re-check and update it each admission cycle.

## universities.csv

| Column | Required | Format and meaning |
|---|---|---|
| `name` | yes | Full official name. This is the key: programs and merits refer to it exactly. |
| `city` | yes | City of the main campus. |
| `sector` | yes | `public` or `private`. |
| `hec_recognised` | yes | `yes` or `no`. Programs of a university marked `no` are never recommended. Check HEC's recognised-universities list. |
| `hostel_available` | yes | `yes` or `no`. |
| `aliases` | no | Short names students use, separated by `;`, e.g. `PU;Punjab University`. Only used so the chatbot recognises the university. Leave blank for none. A blank cell on re-import clears them. Several universities may share an alias (for example `UET`); the chatbot then answers for each, citing each. |
| `source_url` | yes | Official page for the university's admission information. |
| `last_verified_date` | yes | Date you checked it. |

## programs.csv

| Column | Required | Format and meaning |
|---|---|---|
| `university` | yes | Must match a `name` in universities.csv (or one already in the catalog). |
| `name` | yes | Program name, e.g. `BS Computer Science`. With `university` it identifies the program. |
| `field` | yes | One of: `engineering`, `medical_allied`, `computing_it`, `business_commerce`, `natural_sciences`, `social_sciences`, `arts_humanities`, `law`, `agriculture`. |
| `accreditation_status` | yes | `accredited`, `not_accredited` or `not_required` (no council applies). `not_accredited` programs are shown with a warning and never recommended. |
| `accreditation_body` | when status is `accredited` | `PEC` (engineering), `PMDC` (medical and dental), `NCEAC` (computing), `PBC` (law). Leave empty when status is `not_required`. |
| `required_groups` | no | Inter groups allowed, separated by `;`: `Pre-Medical`, `Pre-Engineering`, `ICS`, `I.Com`, `FA`. Empty means any group. |
| `min_percentage` | no | Minimum Inter percentage the university requires, 0 to 100. |
| `weight_matric` | yes | Share of Matric % in the merit formula, as a fraction: `0.10` for 10%. |
| `weight_inter` | yes | Share of Inter %: `0.50`. |
| `weight_test` | yes | Share of the entry test %: `0.40`, or `0` if there is no test. The three weights **must add up to 1**. |
| `required_test` | if `weight_test` > 0 | Test name, e.g. `ECAT`, `MDCAT`, `NAT`. Must be empty when `weight_test` is 0. |
| `seats` | no | Total seats, whole number. |
| `fee_admission`, `fee_per_semester`, `fee_hostel` | no | Rupees, whole numbers, no commas. |
| `deadline` | no | Application closing date for the current cycle. |
| `source_url`, `last_verified_date` | yes | As above. Must be the page that states the formula, fees and deadline. |

## merits.csv

| Column | Required | Format and meaning |
|---|---|---|
| `university`, `program` | yes | Must match a program already in the catalog (or in programs.csv). |
| `year` | yes | Admission year of the merit list, 2000 or later, not in the future. |
| `category` | no | `open` (default) or a quota name, e.g. `rural`. One row per program, year and category. |
| `closing_merit` | yes | Closing aggregate percentage, 0 to 100, from the official merit list (last admitted candidate). |
| `seats` | no | Seats in that category. |
| `source_url`, `last_verified_date` | yes | The official merit list notice. |

For a good chance model, collect **3 to 5 years** of open-merit closing merits per program.

## Running it

Check first, write nothing:

    python manage.py import_catalog --dir path/to/folder --dry-run --report problems.csv

Then import. A single bad row cancels the whole import and lists what to fix:

    python manage.py import_catalog --dir path/to/folder

`--skip-bad-rows` imports the good rows and reports the rest. Re-running with corrected files is safe: rows are matched by
university name, program name and merit year/category, so existing rows are updated, not duplicated.

You can also upload a file in the Django admin (Universities, "Import from CSV"). Create an admin login with
`python manage.py createsuperuser`. Rows can be edited by hand in the admin too, with the same checks.

## What the report tells you

Each problem line gives the file line number, the row, the column and the reason, for example
`line 5 (EXAMPLE University / BS X): weight_matric: Matric, Inter and test weights must add up to 1 (they add up to 1.1).`
`--report problems.csv` writes the same list as a spreadsheet.
