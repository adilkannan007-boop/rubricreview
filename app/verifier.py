"""Verbatim quote verification against essay text."""

from __future__ import annotations

import re

_QUOTE_TRANSLATION = str.maketrans({
    "\u2018": "'",
    "\u2019": "'",
    "\u201a": "'",
    "\u201b": "'",
    "\u2032": "'",
    "\u201c": '"',
    "\u201d": '"',
    "\u201e": '"',
    "\u201f": '"',
    "\u2033": '"',
})


def normalize_for_verification(text: str) -> str:
    """Collapse whitespace runs to a single space and normalize curly quotes."""
    if not text:
        return ""
    translated = text.translate(_QUOTE_TRANSLATION)
    return re.sub(r"\s+", " ", translated).strip()


def verify_quote(essay_text: str, quote: str) -> bool:
    """Return True if quote appears verbatim in essay_text after normalization."""
    if not essay_text or not quote:
        return False
    norm_quote = normalize_for_verification(quote)
    if not norm_quote:
        return False
    norm_essay = normalize_for_verification(essay_text)
    return norm_quote in norm_essay
