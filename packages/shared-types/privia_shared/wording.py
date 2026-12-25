"""Small wording helpers shared by the chat rules and memory (2.2)."""

from __future__ import annotations

import re

_PERSON = [
    (r"\bi am\b", "you are"),
    (r"\bi'm\b", "you're"),
    (r"\bi've\b", "you've"),
    (r"\bi'll\b", "you'll"),
    (r"\bi\b", "you"),
    (r"\bmyself\b", "yourself"),
    (r"\bmy\b", "your"),
    (r"\bmine\b", "yours"),
    (r"\bme\b", "you"),
]


def second_person(text: str) -> str:
    """'my manager is Priya' -> 'Your manager is Priya.'"""
    out = text.strip().rstrip(".!")
    for pattern, replacement in _PERSON:
        out = re.sub(pattern, replacement, out, flags=re.IGNORECASE)
    out = out[:1].upper() + out[1:]
    return out + "." if out and out[-1] not in ".!?" else out


__all__ = ["second_person"]
