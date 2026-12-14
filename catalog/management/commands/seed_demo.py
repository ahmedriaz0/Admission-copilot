"""Load DEMO data so the UI is explorable. Merits, fees and weights are illustrative placeholders, NOT official figures.

Real data comes from D3.1. On SQLite this also creates a stand-in for the parser's Supabase `student_results` table.
"""
from datetime import date

from django.conf import settings
from django.core.management.base import BaseCommand, CommandError
from django.db import connection

from catalog.models import Merit, Program, University

VERIFIED = date(2026, 12, 1)

# name, city, sector, hostel, url
UNIS = [
    ("University of the Punjab", "Lahore", "public", True, "https://pu.edu.pk"),
    ("UET Lahore", "Lahore", "public", True, "https://uet.edu.pk"),
    ("King Edward Medical University", "Lahore", "public", True, "https://kemu.edu.pk"),
    ("Government College University", "Lahore", "public", True, "https://gcu.edu.pk"),
    ("COMSATS University Lahore", "Lahore", "public", False, "https://lahore.comsats.edu.pk"),
    ("FAST-NUCES Lahore", "Lahore", "private", False, "https://lhr.nu.edu.pk"),
    ("Demo Institute of Technology", "Lahore", "private", False, "https://example.edu.pk"),
]

# uni index, name, field, body, status, groups, (w_matric, w_inter, w_test), test, seats, fees(adm, sem, hostel), deadline, merits 2023-25
PROGRAMS = [
    (0, "BS Computer Science", "computing_it", "NCEAC", "accredited", ["ICS", "Pre-Engineering"], (.10, .50, .40), "NAT", 120, (20000, 45000, 8000), date(2027, 1, 31), (82.5, 84.0, 85.6)),
    (0, "BS Information Technology", "computing_it", "NCEAC", "accredited", ["ICS", "Pre-Engineering"], (.10, .90, 0), "", 150, (20000, 40000, 8000), date(2027, 1, 31), (76.0, 77.5, 78.4)),
    (0, "BS Physics", "natural_sciences", "", "not_required", ["Pre-Engineering", "Pre-Medical", "ICS"], (.10, .90, 0), "", 80, (18000, 30000, 8000), date(2027, 1, 31), (68.0, 69.0, 69.5)),
    (1, "BSc Electrical Engineering", "engineering", "PEC", "accredited", ["Pre-Engineering"], (.17, .50, .33), "ECAT", 200, (25000, 60000, 9000), date(2027, 2, 15), (80.5, 82.0, 83.2)),
    (1, "BS Computer Science", "computing_it", "NCEAC", "accredited", ["ICS", "Pre-Engineering"], (.17, .50, .33), "ECAT", 100, (25000, 62000, 9000), date(2027, 2, 15), (84.5, 86.0, 87.1)),
    (2, "MBBS", "medical_allied", "PMDC", "accredited", ["Pre-Medical"], (.10, .40, .50), "MDCAT", 250, (30000, 70000, 9000), date(2027, 2, 28), (92.1, 93.4, 94.0)),
    (3, "BS Computer Science", "computing_it", "NCEAC", "accredited", ["ICS", "Pre-Engineering"], (.10, .90, 0), "", 120, (15000, 32000, 7000), date(2027, 1, 20), (70.0, 72.0, 73.0)),
    (3, "BS Business Administration", "business_commerce", "", "not_required", [], (.10, .90, 0), "", 150, (15000, 30000, 7000), date(2027, 1, 20), (65.0, 66.0, 67.0)),
    (4, "BS Software Engineering", "computing_it", "NCEAC", "accredited", ["ICS", "Pre-Engineering"], (.10, .90, 0), "", 100, (22000, 55000, 0), date(2027, 1, 25), (72.0, 73.5, 75.0)),
    (4, "BS Computer Science", "computing_it", "NCEAC", "accredited", ["ICS", "Pre-Engineering"], (.10, .90, 0), "", 120, (22000, 55000, 0), date(2027, 1, 25), (74.0, 76.0, 77.0)),
    (5, "BS Computer Science", "computing_it", "NCEAC", "accredited", ["ICS", "Pre-Engineering"], (.10, .40, .50), "NU-Test", 150, (40000, 150000, 0), date(2027, 2, 5), (80.0, 82.0, 84.0)),
    (5, "BS Data Science", "computing_it", "NCEAC", "accredited", ["ICS", "Pre-Engineering"], (.10, .40, .50), "NU-Test", 80, (40000, 150000, 0), date(2027, 2, 5), (79.0, 81.0, 82.5)),
    (6, "BS Engineering Technology", "engineering", "PEC", "not_accredited", ["Pre-Engineering"], (.10, .90, 0), "", 60, (20000, 50000, 0), date(2027, 1, 30), (60.0, 61.0, 62.0)),
]

# (roll, name, marks, board, group, class, year)
GAZETTE = [
    (123456, "Ali Raza", 1010, "BISE Lahore", None, 10, 2024), (654321, "Ali Raza", 460, "BISE Lahore", "ICS", 11, 2025), (765432, "Ali Raza", 470, "BISE Lahore", "ICS", 12, 2026),
    (223344, "Sara Khan", 1105, "BISE Lahore", None, 10, 2024), (334455, "Sara Khan", 500, "BISE Lahore", "Pre-Medical", 11, 2025),
    (888111, "Usman Tariq", 1120, "BISE Lahore", None, 10, 2024), (888222, "Usman Tariq", 500, "BISE Lahore", "Pre-Engineering", 11, 2025), (888333, "Usman Tariq", 510, "BISE Lahore", "Pre-Engineering", 12, 2026),
]


class Command(BaseCommand):
    def handle(self, *args, **opts):
        if not settings.DEMO_MODE:
            raise CommandError("seed_demo only runs with DEMO_MODE=1; it writes placeholder data.")
        unis = []
        for name, city, sector, hostel, url in UNIS:
            u, _ = University.objects.update_or_create(name=name, is_demo=True, defaults=dict(
                city=city, sector=sector, hostel_available=hostel, hec_recognised=True, source_url=url, last_verified_date=VERIFIED))
            unis.append(u)
        for ui, name, field, body, status, groups, w, test, seats, fees, deadline, merits in PROGRAMS:
            u = unis[ui]
            p, _ = Program.objects.update_or_create(university=u, name=name, defaults=dict(
                field=field, accreditation_body=body, accreditation_status=status, required_groups=groups,
                weight_matric=w[0], weight_inter=w[1], weight_test=w[2], required_test=test, seats=seats,
                fee_admission=fees[0], fee_per_semester=fees[1], fee_hostel=fees[2], deadline=deadline,
                source_url=u.source_url, last_verified_date=VERIFIED))
            for year, m in zip((2023, 2024, 2025), merits):
                Merit.objects.update_or_create(program=p, year=year, category="open", defaults=dict(
                    closing_merit=m, source_url=u.source_url, last_verified_date=VERIFIED))
        if connection.vendor == "sqlite":
            with connection.cursor() as c:
                c.execute("""CREATE TABLE IF NOT EXISTS student_results (id integer primary key autoincrement,
                    roll_number bigint, name text, marks integer, board text, "group" text, "class" integer, year integer, created_at datetime)""")
                c.execute("DELETE FROM student_results")
                c.executemany("""INSERT INTO student_results (roll_number, name, marks, board, "group", "class", year, created_at)
                    VALUES (%s,%s,%s,%s,%s,%s,%s,datetime('now'))""", [(r[0], r[1], r[2], r[3], r[4], r[5], r[6]) for r in GAZETTE])
        from catalog.management.commands.train_chance_model import train_and_store
        from catalog.models import ChanceModelFit
        ChanceModelFit.objects.filter(data_source="synthetic").delete()
        fit, _ = train_and_store("synthetic")  # demo-only model on made-up merits; never served outside DEMO_MODE
        if not fit.usable:
            raise CommandError("The demo chance model failed its calibration check; chances would be hidden. See train_chance_model.")
        self.stdout.write(f"Seeded {University.objects.filter(is_demo=True).count()} demo universities, {Program.objects.filter(university__is_demo=True).count()} demo programs.")
