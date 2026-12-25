"""What Neo remembers, as the agent uses it in a reply (2.2).

Built only when the reply comes from the model on this computer. Memories are
the user's own words (told to Neo, kept from a suggestion or added in
Settings), so they go in the system context; past conversations can quote
tool output, so they go in the untrusted envelope like any other content.
"""

from __future__ import annotations

import datetime as dt
import re
from dataclasses import dataclass, field
from typing import Any

ABOUT_ME = re.compile(
    r"\b(about me|know about me|remember about me|told you|my name|who am i)\b", re.IGNORECASE
)

MEMORY_INSTRUCTION = (
    "The memories list is what the user asked Neo to remember or approved. Use a memory "
    "only when it helps answer this request, and follow the user's stated preferences. Don't "
    "list or mention the memories unless the user asks what Neo remembers. If the user asks "
    "about an earlier conversation, answer from the past conversations block only, and say "
    "so if it doesn't cover the question."
)


def format_date(iso: str) -> str:
    """'2026-12-21T09:30:00+00:00' -> '21 Dec 2026'."""
    try:
        when = dt.datetime.fromisoformat(str(iso))
    except ValueError:
        return str(iso)[:10]
    return when.strftime("%d %b %Y").lstrip("0")


@dataclass
class MemoryContext:
    memories: list[dict[str, Any]] = field(default_factory=list)
    past: list[dict[str, Any]] = field(default_factory=list)


def past_conversations_text(past: list[dict[str, Any]]) -> str:
    lines: list[str] = []
    for entry in past:
        lines.append(f'Conversation "{entry["title"]}" ({format_date(entry["when"])}):')
        for excerpt in entry["excerpts"]:
            who = "You" if excerpt["role"] == "user" else "Neo"
            lines.append(f"  {who}: {excerpt['text']}")
    return "\n".join(lines)


def recall_answer(memory: MemoryContext | None) -> str:
    """The answer to "what do you know about me?" without a model."""
    if memory is None:
        return (
            "Memory is off, so Neo isn't using anything it remembers. You can turn it on in "
            "Settings, Memory."
        )
    parts: list[str] = []
    if memory.memories:
        parts.append("Here's what I remember:")
        parts.extend(f"- {m['content']}" for m in memory.memories)
    if memory.past:
        parts.append("")
        parts.append("This came up before in:")
        for entry in memory.past:
            parts.append(f'- "{entry["title"]}" ({format_date(entry["when"])})')
            first = entry["excerpts"][0]["text"] if entry["excerpts"] else ""
            if first:
                parts.append(f"  {first[:200]}")
    if not parts:
        return (
            "I don't have anything saved about that yet. Tell me what to remember, for example "
            '"remember that my manager is Priya", or see Settings, Memory.'
        )
    parts.append("")
    parts.append("You can change or delete any of this in Settings, Memory.")
    return "\n".join(parts).strip()
