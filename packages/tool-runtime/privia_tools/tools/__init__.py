"""Built-in tool set."""

from __future__ import annotations

from typing import Any

from ..registry import ToolRegistry
from .browser import BROWSER_TOOLS
from .databases import DB_TOOLS
from .desktop import DESKTOP_TOOLS
from .files import FILE_TOOLS
from .memory import MEMORY_TOOLS
from .news import NEWS_TOOLS
from .notes import NOTE_TOOLS
from .system import SYSTEM_TOOLS
from .terminal import TERMINAL_TOOLS

ALL_TOOLS: list[Any] = [
    *FILE_TOOLS,
    *NOTE_TOOLS,
    *BROWSER_TOOLS,
    *NEWS_TOOLS,
    *TERMINAL_TOOLS,
    *SYSTEM_TOOLS,
    *DESKTOP_TOOLS,
    *DB_TOOLS,
    *MEMORY_TOOLS,
]


def build_registry(extra: list[Any] | None = None) -> ToolRegistry:
    """Create a registry containing every built-in tool."""
    registry = ToolRegistry()
    registry.register_all([*ALL_TOOLS, *(extra or [])])
    return registry


__all__ = [
    "ALL_TOOLS",
    "BROWSER_TOOLS",
    "DB_TOOLS",
    "DESKTOP_TOOLS",
    "FILE_TOOLS",
    "MEMORY_TOOLS",
    "NEWS_TOOLS",
    "NOTE_TOOLS",
    "SYSTEM_TOOLS",
    "TERMINAL_TOOLS",
    "build_registry",
]
