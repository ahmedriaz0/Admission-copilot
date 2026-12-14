"""Identity verification adapter (D2.3). Add a real NADRA client class and select it with IDENTITY_BACKEND."""
from dataclasses import dataclass
from datetime import date

from django.conf import settings


class IdentityUnavailable(Exception):
    """No identity service is configured or it is down (flow exception E4)."""


@dataclass
class Identity:
    name: str
    father_name: str
    date_of_birth: str  # ISO date
    verified: bool  # False = typed in by the student, not confirmed by NADRA


class MockNadra:
    """Simulated NADRA for DEMO_MODE only: three demo people. Nothing leaves this machine."""

    PEOPLE = {
        "3520212345671": Identity("Ali Raza", "Raza Ahmed", "2008-03-14", True),
        "3520298765431": Identity("Sara Khan", "Imran Khan", "2008-09-02", True),
        "3520255555551": Identity("Usman Tariq", "Tariq Mehmood", "2008-01-20", True),
    }

    def lookup(self, cnic):
        return self.PEOPLE.get(cnic)


class NotConfigured:
    def lookup(self, cnic):
        raise IdentityUnavailable("No identity verification service is configured.")


def get_verifier():
    return MockNadra() if settings.IDENTITY_BACKEND == "mock" else NotConfigured()


def self_declared(name, father_name, dob):
    """Demo-mode fallback: identity typed by the student. Returns None if any part is unusable."""
    name, father_name = (name or "").strip(), (father_name or "").strip()
    try:
        d = date.fromisoformat(str(dob))
    except ValueError:
        return None
    if len(name) < 3 or len(father_name) < 3 or not date(1980, 1, 1) <= d <= date.today():
        return None
    return Identity(name, father_name, d.isoformat(), False)
