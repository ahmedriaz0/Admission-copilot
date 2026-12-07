"""Identity verification adapter (D2.3). Swap MockNadra for a real client once NADRA access exists."""
from dataclasses import dataclass
from datetime import date


@dataclass
class Identity:
    name: str
    father_name: str
    date_of_birth: str  # ISO date
    verified: bool  # False = typed in by the student, not confirmed by NADRA


class MockNadra:
    """Simulated NADRA: three demo people. Nothing leaves this machine."""

    PEOPLE = {
        "3520212345671": Identity("Ali Raza", "Raza Ahmed", "2008-03-14", True),
        "3520298765431": Identity("Sara Khan", "Imran Khan", "2008-09-02", True),
        "3520255555551": Identity("Usman Tariq", "Tariq Mehmood", "2008-01-20", True),
    }

    def lookup(self, cnic):
        return self.PEOPLE.get(cnic)


def self_declared(name, father_name, dob):
    """Fallback for demo mode: identity typed by the student. Returns None if any part is unusable."""
    name, father_name = (name or "").strip(), (father_name or "").strip()
    try:
        d = date.fromisoformat(str(dob))
    except ValueError:
        return None
    if len(name) < 3 or len(father_name) < 3 or not date(1980, 1, 1) <= d <= date.today():
        return None
    return Identity(name, father_name, d.isoformat(), False)


verifier = MockNadra()
