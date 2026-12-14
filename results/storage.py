"""Private, encrypted file storage for result cards. Files sit under PRIVATE_STORAGE_ROOT, which must not be served by the web
server or Django. Each file is AES-256-GCM encrypted and bound to its own name, so a file copied under another name will not open."""
import os
import re
import uuid
from pathlib import Path

from django.conf import settings

from accounts.crypto import decrypt_bytes, encrypt_bytes

NAME_RE = re.compile(r"^[0-9a-f]{32}$")


def _dir():
    d = Path(settings.PRIVATE_STORAGE_ROOT) / "result_cards"
    d.mkdir(parents=True, exist_ok=True)
    if os.name == "posix":
        os.chmod(d, 0o700)
    return d


def _path(name):
    if not NAME_RE.match(name):
        raise ValueError("bad storage name")
    return _dir() / name


def save(data: bytes) -> str:
    name = uuid.uuid4().hex
    tmp = _path(name).with_suffix(".tmp")
    tmp.write_bytes(encrypt_bytes(data, name.encode()))
    os.replace(tmp, _path(name))
    return name


def load(name: str) -> bytes:
    return decrypt_bytes(_path(name).read_bytes(), name.encode())


def remove(name: str):
    try:
        _path(name).unlink()
    except FileNotFoundError:
        pass
