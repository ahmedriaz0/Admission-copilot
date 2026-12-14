# Gazette parser output contract (D2.1 → D3 / Admission Copilot)

What the parser must write, exactly, so the app can (1) match a record to a student using **father's name** and (2) store
**subject-wise marks**. The app already reads `student_results`; the two additions below are backwards compatible: until they
exist the app compares only the student's name, and when `father_name` appears it starts comparing the father's name too
(`results/gazette.py` checks the table's columns on every lookup, so no app change or deploy is needed).

This is a proposal written from the app's side. Where the gazette PDFs print something different, tell us and we will change the
contract rather than have the parser guess. The check `results/contract.py: validate_record()` encodes every rule below and can
be run on parser output.

## 1. One record per candidate per exam

JSON shape (also the column names in the database):

```json
{
  "roll_number": 123456,
  "board": "BISE Lahore",
  "class_level": 11,
  "year": 2025,
  "name": "Ali Raza",
  "father_name": "Raza Ahmed",
  "group": "ICS",
  "result_status": "pass",
  "marks": 460,
  "marks_total": 550,
  "subjects": [
    {"subject": "English", "marks": 100, "marks_total": 150},
    {"subject": "Physics", "marks": 180, "marks_total": 200},
    {"subject": "Mathematics", "marks": 180, "marks_total": 200}
  ]
}
```

| Field | Type | Rule |
|---|---|---|
| `roll_number` | integer | The roll number printed in the gazette. A number, not text. |
| `board` | text | Exactly one of the board names the app offers (`BISE Lahore`, `BISE Faisalabad`, `BISE Multan`, `BISE Rawalpindi`, `BISE Gujranwala`, `BISE Sargodha`, `BISE Bahawalpur`, `BISE Sahiwal`, `BISE DG Khan`). Same spelling every time. |
| `class_level` | integer | `9`, `10`, `11` or `12` (Matric part 1/2, Intermediate part 1/2). Already in the table. |
| `year` | integer | Year of the exam, 2000 or later, not in the future. |
| `name` | text | Candidate's name as printed. Trimmed, single spaces, never empty. Upper or title case both fine; the app ignores case and punctuation when comparing. |
| `father_name` | text | **New.** Father's name as printed. Same rules as `name`. Required: if a gazette does not print it, do not write the record with an empty value; report it to us. |
| `group` | text | Class 11 and 12: exactly `Pre-Medical`, `Pre-Engineering`, `ICS`, `I.Com` or `FA`. Class 9 and 10: `Science`, `Arts` or `null`. |
| `result_status` | text | **New.** `pass`, `fail`, `absent` or `withheld`. |
| `marks` | integer or null | Total marks obtained, exactly as printed (the existing column is called `marks`). `null` for absent or withheld. |
| `marks_total` | integer | **New.** The total marks for that exam as printed (for example 1200 for Matric, 550 per Intermediate part). Today the app assumes these totals; once this column exists the app can stop assuming. |
| `subjects` | list | **New.** One entry per subject (below). An empty list is allowed only when the gazette prints no subject marks. |

### Subject entries

| Field | Type | Rule |
|---|---|---|
| `subject` | text | Subject name as printed, trimmed, single spaces. No two entries with the same name in one record. We will agree a fixed list of canonical names before the app uses them for gap-year planning (D4.3). |
| `marks` | integer or null | Marks obtained in that subject. `null` means absent in that subject. |
| `marks_total` | integer | Total for that subject, greater than 0. |

### Consistency rules the validator enforces

1. `marks` ≤ `marks_total`, and every subject's `marks` ≤ its `marks_total`.
2. If no subject is `null` and the record has `marks`, the subject marks must **add up to `marks`**. A mismatch means a misread digit or a missed subject; the parser should flag the record instead of writing it.
3. `group` must match the class level as in the table above.

## 2. Where it is stored (the parser's Supabase database)

Keep the existing table and add to it. The app reads these tables with a read-only database user and never writes to them.

```sql
-- existing: student_results(id, roll_number, name, marks, board, "group", "class", year, created_at)
ALTER TABLE student_results ADD COLUMN father_name text;
ALTER TABLE student_results ADD COLUMN result_status text;
ALTER TABLE student_results ADD COLUMN marks_total integer;

CREATE TABLE student_subject_marks (
  id              bigserial PRIMARY KEY,
  result_id       bigint NOT NULL REFERENCES student_results(id) ON DELETE CASCADE,
  subject         text   NOT NULL,
  marks           integer,            -- null = absent in this subject
  marks_total     integer NOT NULL,
  UNIQUE (result_id, subject)
);
```

`class` is the existing column name for `class_level` in the JSON. The read-only user the app connects with needs `SELECT` on
both tables.

## 3. How the app uses it

- **Matching (live as soon as `father_name` exists).** A record belongs to the student only if the student's name **and** father's name each match with at least 85% similarity after ignoring case, punctuation and extra spaces. A mismatch is never silently accepted: it goes to manual review.
- **Subject marks (not read yet).** The app has a place for them (`SubjectMark`), but nothing is read from `student_subject_marks` until the gap-year planner (D4.3) needs it.
- **Father's name for self-declared identities.** Students who declare their identity type their father's name themselves; matching still compares it with the gazette.

## 4. Checking parser output

```python
from results.contract import validate_record
problems = validate_record(record)   # [] means the record follows this contract
```
