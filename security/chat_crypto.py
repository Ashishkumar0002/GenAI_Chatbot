"""Authenticated application-level encryption; the operator owns the key."""
import base64
import os

from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives.ciphers.aead import AESGCM

PREFIX = "enc:v1:"
CHECK = b"genai-history-key-check-v1"


class HistoryLocked(ValueError):
    """No secret values are exposed in exceptions."""


def key_from_environment():
    return cipher_from_key(os.environ.get("GENAI_HISTORY_KEY"))


def cipher_from_key(value):
    """Validate a privately supplied key without reading environment files."""
    if not value:
        raise HistoryLocked("Saved history is locked. Ask the operator to configure its encryption key.")
    try:
        key = base64.b64decode(value, altchars=b"-_", validate=True)
        if len(key) != 32:
            raise ValueError()
        return AESGCM(key)
    except (TypeError, ValueError):
        raise HistoryLocked("Saved history encryption key is invalid.") from None


def aad(owner, chat, field):
    return f"GenAI-history-v1:{owner}:{chat}:{field}".encode("utf-8")


def seal(cipher, text, associated_data):
    nonce = os.urandom(12)
    token = nonce + cipher.encrypt(nonce, text.encode("utf-8"), associated_data)
    return PREFIX + base64.urlsafe_b64encode(token).decode("ascii")


def open_sealed(cipher, token, associated_data):
    if not token.startswith(PREFIX):
        raise HistoryLocked("Encrypted saved history is damaged or unavailable.")
    try:
        raw = base64.b64decode(token[len(PREFIX):], altchars=b"-_", validate=True)
        if len(raw) < 28:
            raise ValueError()
        return cipher.decrypt(raw[:12], raw[12:], associated_data).decode("utf-8")
    except (ValueError, InvalidTag):
        raise HistoryLocked("Saved history is locked or its integrity check failed.") from None
