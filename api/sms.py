"""SMS delivery. SMS_BACKEND: console (dev log only) | twilio | none (not configured, sending fails)."""
import base64
import json
import logging
import urllib.error
import urllib.parse
import urllib.request

from django.conf import settings

log = logging.getLogger(__name__)


class SmsUnavailable(Exception):
    pass


def _e164(mobile):
    """03001234567 -> +923001234567"""
    return "+92" + mobile[1:] if mobile.startswith("0") else mobile


def send_sms(mobile, text):
    backend = settings.SMS_BACKEND
    if backend == "console":
        log.info("SMS to %s: %s", mobile, text)
        return
    if backend != "twilio":
        raise SmsUnavailable("No SMS provider is configured.")
    sid, token, sender = settings.TWILIO_ACCOUNT_SID, settings.TWILIO_AUTH_TOKEN, settings.TWILIO_FROM
    if not (sid and token and sender):
        raise SmsUnavailable("Twilio credentials are incomplete.")
    key = "MessagingServiceSid" if sender.startswith("MG") else "From"
    req = urllib.request.Request(
        f"https://api.twilio.com/2010-04-01/Accounts/{sid}/Messages.json",
        data=urllib.parse.urlencode({"To": _e164(mobile), key: sender, "Body": text}).encode(),
        headers={"Authorization": "Basic " + base64.b64encode(f"{sid}:{token}".encode()).decode()},
    )
    try:
        with urllib.request.urlopen(req, timeout=10) as r:
            json.load(r)
    except (urllib.error.URLError, TimeoutError, ValueError) as e:
        log.error("Twilio send failed: %s", e)  # never log the message body: it holds the OTP
        raise SmsUnavailable("SMS provider error.") from e
