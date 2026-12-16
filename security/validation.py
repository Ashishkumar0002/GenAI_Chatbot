"""Checks for untrusted input and output."""
from urllib.parse import urlparse

MAX_CHARS = 8000


def clean_message(text: str) -> str:
    text = text.strip()
    if not text or len(text) > MAX_CHARS:
        raise ValueError(f"Enter between 1 and {MAX_CHARS} characters.")
    return text


def valid_url(url: str) -> bool:
    parts = urlparse(url)
    return parts.scheme in ("http", "https") and bool(parts.netloc)


def safe_markdown(text: str) -> str:
    # Turn images into links: an auto-loaded image URL could leak chat data.
    return text.replace("![", "[")
