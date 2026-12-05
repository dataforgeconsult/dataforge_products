"""Shared helpers: automated PII redaction, codes, hashing, small-number suppression."""
from __future__ import annotations

import hashlib
import re
import secrets
from typing import Any

# Patterns tuned for Nigerian and international public-sector text.
_PATTERNS: list[tuple[str, re.Pattern]] = [
    ("EMAIL", re.compile(r"\b[\w.+-]+@[\w-]+\.[\w.-]+\b")),
    ("PHONE", re.compile(r"(?<!\d)(?:\+?234[\s-]?|0)[789][01]\d[\s-]?\d{3}[\s-]?\d{4}(?!\d)")),
    ("BVN/NIN", re.compile(r"(?<!\d)\d{11}(?!\d)")),
    ("ACCOUNT", re.compile(r"(?<!\d)\d{10}(?!\d)")),
    ("CARD", re.compile(r"(?<!\d)(?:\d[ -]?){13,19}(?!\d)")),
    ("PLATE", re.compile(r"\b[A-Z]{3}[- ]?\d{3}[- ]?[A-Z]{2}\b")),
    ("NAME", re.compile(r"\b(?:Mr|Mrs|Ms|Miss|Dr|Chief|Alhaji|Alhaja|Hajia|Pastor|Barr|Engr|Prof|Hon|Sen|Mallam|Madam)\.?\s+(?:[A-Z][a-zA-Z'-]+\s?){1,3}")),
    ("ADDRESS", re.compile(r"\b(?:No\.?\s*)?\d{1,4},?\s+[A-Z][a-zA-Z]+(?:\s[A-Z][a-zA-Z]+)*\s(?:Street|St|Road|Rd|Avenue|Ave|Close|Crescent|Way|Lane)\b")),
]


def redact(text: str, extra_names: list[str] | None = None) -> tuple[str, int]:
    """Replace personal data with typed placeholders. Returns (redacted_text, count)."""
    out, n = text or "", 0
    for name in extra_names or []:
        if name and len(name) > 2:
            out, k = re.subn(re.escape(name), "[NAME]", out, flags=re.I)
            n += k
    for label, rx in _PATTERNS:
        out, k = rx.subn(f"[{label}]", out)
        n += k
    return out, n


def anonymise_parties(text: str) -> tuple[str, int]:
    """Court documents: 'A v B' party names become initials, then standard redaction."""
    n = 0

    def initials(m):
        nonlocal n
        n += 1
        words = re.findall(r"[A-Z][a-zA-Z'-]+", m.group(0))
        return ".".join(w[0] for w in words) + "."

    t = re.sub(r"\b(?:[A-Z][a-z]+\s){1,3}(?=v\.?\s)", initials, text)
    t = re.sub(r"(?<=v\.\s)(?:[A-Z][a-z]+\s?){1,3}|(?<=v\s)(?:[A-Z][a-z]+\s?){1,3}", initials, t)
    t, k = redact(t)
    return t, n + k


def code(prefix: str, n: int = 6) -> str:
    alphabet = "ABCDEFGHJKLMNPQRSTUVWXYZ23456789"
    return prefix + "-" + "".join(secrets.choice(alphabet) for _ in range(n))


def pin() -> str:
    return f"{secrets.randbelow(10**6):06d}"


def h(s: str | bytes) -> str:
    return hashlib.sha256(s.encode() if isinstance(s, str) else s).hexdigest()


def pin_hash(pin_: str, salt: str) -> str:
    return hashlib.pbkdf2_hmac("sha256", pin_.encode(), salt.encode(), 200_000).hex()


def suppress(n: int, min_n: int) -> bool:
    return n < min_n


def sentiment(text: str) -> str:
    t = (text or "").lower()
    pos = sum(w in t for w in ("support", "good bill", "welcome", "commend", "agree", "pass it", "yes", "beneficial", "long overdue"))
    neg = sum(w in t for w in ("oppose", "reject", "against", "bad", "disagree", "no to", "withdraw", "unconstitutional", "harmful", "scrap"))
    return "support" if pos > neg else "oppose" if neg > pos else "neutral"


def as_float(v: Any) -> float | None:
    if v in (None, ""):
        return None
    try:
        return float(str(v).replace(",", "").replace("₦", "").strip())
    except ValueError:
        return None
