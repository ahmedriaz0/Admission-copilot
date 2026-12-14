# Local development launcher: DEMO_MODE on (simulated identity, console SMS, on-screen OTP, demo data).
$env:DJANGO_DEBUG = "1"
.\.venv\Scripts\python.exe manage.py migrate
.\.venv\Scripts\python.exe manage.py seed_demo
.\.venv\Scripts\python.exe manage.py runserver 8000
