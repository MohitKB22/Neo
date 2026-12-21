"""PRIVIA integration adapters.

Every external system is reached through an adapter that implements a small,
provider-neutral interface. Swapping a provider (a live web reader for a mock
one, say) never changes a line of tool or agent code.
"""

from __future__ import annotations

from .base import (
    BrowserProvider,
    FilesystemProvider,
    NotesProvider,
    Provider,
    TerminalProvider,
)
from .browser.extract import extract_text
from .browser.http import HttpBrowserProvider, MockBrowserProvider
from .files.local import LocalFilesystemProvider, summarize_text
from .notes.local import LocalNotesProvider
from .registry import ProviderSet, build_providers
from .terminal.local import LocalTerminalProvider

__all__ = [
    "BrowserProvider",
    "FilesystemProvider",
    "HttpBrowserProvider",
    "LocalFilesystemProvider",
    "LocalNotesProvider",
    "LocalTerminalProvider",
    "MockBrowserProvider",
    "NotesProvider",
    "Provider",
    "ProviderSet",
    "TerminalProvider",
    "build_providers",
    "extract_text",
    "summarize_text",
]
