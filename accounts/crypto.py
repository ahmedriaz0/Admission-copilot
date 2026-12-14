"""AES-256-GCM field encryption and keyed lookup hashes for personal identifiers (D8.1 builds on this)."""
import base64
import hashlib
import hmac
import os

from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from django.conf import settings
from django.db import models


def encrypt(plaintext: str) -> str:
    nonce = os.urandom(12)
    ct = AESGCM(settings.FIELD_ENCRYPTION_KEY).encrypt(nonce, plaintext.encode(), None)
    return base64.b64encode(nonce + ct).decode()


def decrypt(token: str) -> str:
    raw = base64.b64decode(token)
    return AESGCM(settings.FIELD_ENCRYPTION_KEY).decrypt(raw[:12], raw[12:], None).decode()


def _file_key() -> bytes:
    """Separate sub-key for stored files, derived from the field key, so one backed-up secret covers everything."""
    return hmac.new(settings.FIELD_ENCRYPTION_KEY, b"result-card-files", hashlib.sha256).digest()


def encrypt_bytes(data: bytes, aad: bytes) -> bytes:
    nonce = os.urandom(12)
    return nonce + AESGCM(_file_key()).encrypt(nonce, data, aad)


def decrypt_bytes(blob: bytes, aad: bytes) -> bytes:
    return AESGCM(_file_key()).decrypt(blob[:12], blob[12:], aad)


def lookup_hash(value: str) -> str:
    """Deterministic keyed hash so an encrypted value can still be searched/uniqueness-checked."""
    return hmac.new(settings.FIELD_ENCRYPTION_KEY, value.encode(), hashlib.sha256).hexdigest()


class EncryptedTextField(models.TextField):
    """Stored as base64(nonce+ciphertext); Python side sees plaintext. Not queryable: pair with a *_hash column."""

    def from_db_value(self, value, expression, connection):
        return None if value is None else decrypt(value)

    def get_prep_value(self, value):
        return None if value is None else encrypt(value)
