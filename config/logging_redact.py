"""Log formatter that masks personal data in everything it prints, including tracebacks. It is a safety net: the code
already avoids logging CNICs, phone numbers and marks; this catches anything that slips in (for example a database error
message that quotes a row)."""
import logging
import re

PATTERNS = [
    (re.compile(r"(?<!\d)\d{5}-\d{7}-\d(?!\d)"), "[cnic]"),
    (re.compile(r"(?<!\d)\d{13}(?!\d)"), "[cnic]"),
    (re.compile(r"(?<!\d)(?:\+92|0092|92|0)[\s\-]?3\d{2}[\s\-]?\d{7}(?!\d)"), "[phone]"),
    (re.compile(r"(?i)(code is |otp[^0-9]{0,12})\d{4,8}"), r"\1[otp]"),
    (re.compile(r"(?is)(DETAIL:\s*Failing row contains|Key \()[^\n]*"), r"\1 [redacted]"),
]


def redact(text):
    for rx, repl in PATTERNS:
        text = rx.sub(repl, text)
    return text


class RedactingFormatter(logging.Formatter):
    def format(self, record):
        return redact(super().format(record))
