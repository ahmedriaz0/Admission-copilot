# PU draft files: what is filled, what is blank, what is waiting on a decision

Files: `universities.csv` (1 row), `programs.csv` (26 rows). Not imported, not committed. The dry run rejects every row only because of the blanks below.

## Bundled names NOT in programs.csv (7 rows, waiting for your decision)
| Source row | Name as on your sheet | Question |
|---|---|---|
| 2 | B.Sc. (Hons.) Agriculture (Agronomy) (Morning / Replica) | one program or two (Regular + Replica)? |
| 3 | B.Sc. (Hons.) Agriculture (Entomology) (Morning / Replica) | same |
| 6 | B.Sc. (Hons.) Agriculture (Horticulture) (Morning / Replica) | same |
| 8 | B.Sc. (Hons.) Agriculture (Plant Pathology) (Morning / Replica) | same |
| 13 | BS Physical Education (4 Years) (Morning / Afternoon) | two shifts, not seat types: one program? |
| 20 | BS Gender and Climate Change (Morning & Self-Supporting) | Regular + Self-Supporting, two programs? |
| 28 | BS (4-years.) in Applied Psychology (Replica / Self-Supporting) | one seat type or two? |

## Name changes made (source row -> cleaned name)
Removed: "(Hons.)", "(Hons)", "(4 Years)", "(4-Years)", "(4-years.)", "1st Semester", the shift words, and the hyphen in "BS-Agribusiness". The degree prefix (B.Sc. or BS) is kept as on the sheet.
Assumption to confirm: where a "(Morning)" or "(Regular/Morning)" row sits next to a Self-Supporting or Replica row of the same program, I wrote it as **(Regular)**. A program listed once with "(Morning)" only (Archaeology, History) has no seat-type suffix.

| Row | Cleaned name |
|---|---|
| 4, 5 | B.Sc. Food Science and Technology (Self-Supporting) / (Regular) |
| 7 | BS Agribusiness |
| 9 | BS Archaeology |
| 10 | BS French |
| 11 | BS History |
| 12 | BS Philosophy (Self-Supporting) |
| 14, 15 | BS English Literature (Self-Supporting) / (Regular) |
| 16, 17 | BS Clinical Psychology (Regular) / (Self-Supporting) |
| 18, 19 | BS Gender Studies (Regular) / (Replica) |
| 21 | BS Political Science |
| 22 | BS International Relations (Self-Supporting) |
| 23, 24 | BS Social Work (Self-Supporting) / (Regular) |
| 25, 26 | BS Social Entrepreneurship (Regular) / (Self-Supporting) |
| 27 | BS Applied Psychology (Regular) |
| 29, 30 | BS Sociology (Regular) / (Replica) |
| 31, 32 | BS Criminology (Regular) / (Replica) |
| 33, 34 | BS Demography (Replica) / (Regular) |

## universities.csv: filled from general knowledge, please confirm
`name`, `city` (Lahore), `sector` (public), `aliases` (PU;Punjab University).

## Blank cells you need to fill
| Cell | Where to look |
|---|---|
| universities: `hec_recognised` | HEC's list of recognised universities (hec.gov.pk) |
| universities: `hostel_available` | PU's website (hostels / admissions pages) |
| universities: `source_url`, `last_verified_date` | the official PU admission or university page you used, and the day you checked it |
| programs: `field` (one of engineering, medical_allied, computing_it, business_commerce, natural_sciences, social_sciences, arts_humanities, law, agriculture) | your decision per program; the department pages can help (the importer has no other choices) |
| programs: `accreditation_status` (accredited / not_accredited / not_required) | PU program page or prospectus; PEC, PMDC, NCEAC or PBC lists if a council applies |
| programs: `weight_matric`, `weight_inter`, `weight_test` (fractions, sum to 1; `weight_test` 0 if no test) | PU's merit formula for each program and seat type: admission prospectus or admission notice |
| programs: `source_url`, `last_verified_date` | the page that states the formula (and fees and deadline), and the day you checked it |
| programs (optional, may stay blank): `required_groups`, `min_percentage`, `required_test`, `seats`, fees, `deadline` | the same prospectus. Leave blank rather than guess. `required_test` is needed if `weight_test` is above 0 |
