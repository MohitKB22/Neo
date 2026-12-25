"""Builds the concrete provider set from settings.

This is the only place that reads configuration to decide *which* adapter is
used. Everything downstream depends on the interfaces in :mod:`.base`.
"""

from __future__ import annotations

import asyncio
from dataclasses import dataclass
from pathlib import Path

from privia_security.commands import CommandGuard
from privia_security.paths import PathGuard
from privia_security.secrets import SecretStore
from privia_security.urls import UrlGuard
from privia_shared.config import Settings
from privia_shared.domain import IntegrationInfo
from privia_storage.repositories import Repositories

from .base import (
    BrowserProvider,
    Provider,
)
from .browser.http import HttpBrowserProvider, MockBrowserProvider
from .databases import DatabaseService
from .desktop import DesktopLauncher, RecordingLauncher
from .files.local import LocalFilesystemProvider
from .memory import MemoryService
from .notes.local import LocalNotesProvider
from .terminal.local import LocalTerminalProvider
from .uploads import UploadStore


@dataclass
class ProviderSet:
    """Every adapter the tool layer can reach, plus the guards they share."""

    files: LocalFilesystemProvider
    notes: LocalNotesProvider
    terminal: LocalTerminalProvider
    browser: BrowserProvider
    path_guard: PathGuard
    command_guard: CommandGuard
    url_guard: UrlGuard
    secrets: SecretStore
    #: Opens installed apps and documents. Not an integration: it has no account.
    desktop: DesktopLauncher
    #: The databases the user connected in Settings › Databases (2.2).
    databases: DatabaseService | None = None
    #: Files the user gave Neo, kept in <data dir>/uploads (2.2).
    uploads: UploadStore | None = None
    #: What Neo remembers, managed in Settings > Memory (2.2).
    memory: MemoryService | None = None

    def all(self) -> tuple[Provider, ...]:
        return (self.files, self.notes, self.terminal, self.browser)

    async def health(self) -> list[IntegrationInfo]:
        results = await asyncio.gather(
            *(provider.health_check() for provider in self.all()), return_exceptions=True
        )
        infos: list[IntegrationInfo] = []
        for provider, result in zip(self.all(), results, strict=True):
            if isinstance(result, IntegrationInfo):
                infos.append(result)
            else:
                infos.append(provider.errored(f"Health check raised {type(result).__name__}"))
        return infos

    def update_allowed_directories(self, directories: list[Path]) -> None:
        """Re-point every guard when the user grants or revokes a folder."""
        self.path_guard.set_roots(directories)
        self.command_guard.workspace_roots = tuple(
            Path(d).expanduser().resolve(strict=False) for d in directories
        )


def build_providers(
    settings: Settings,
    repositories: Repositories,
    *,
    offline: bool = False,
) -> ProviderSet:
    uploads = UploadStore(
        repositories.uploads,
        settings.data_dir / "uploads",
        max_bytes=settings.max_upload_bytes,
    )
    path_guard = PathGuard(
        settings.allowed_directory_list,
        follow_symlinks=False,
        max_file_bytes=settings.max_file_read_bytes,
        # Neo's copies of files the user gave it: readable by the tools, never written.
        read_only_roots=[uploads.directory],
    )
    command_guard = CommandGuard(workspace_roots=settings.terminal_root_list)
    url_guard = UrlGuard(
        allowed_domains=settings.browser_allowed_domain_list,
        blocked_domains=settings.browser_blocked_domain_list,
    )
    secrets = SecretStore(settings.data_dir, preferred=settings.secrets_backend)

    files = LocalFilesystemProvider(path_guard)
    notes = LocalNotesProvider(repositories.notes)
    terminal = LocalTerminalProvider(
        command_guard,
        timeout_seconds=settings.command_timeout_seconds,
        max_output_bytes=settings.max_tool_output_bytes,
    )

    browser: BrowserProvider
    if offline:
        browser = MockBrowserProvider()
    else:
        browser = HttpBrowserProvider(
            url_guard,
            timeout_seconds=settings.http_timeout_seconds,
            max_bytes=settings.max_page_bytes,
        )

    desktop: DesktopLauncher = RecordingLauncher() if offline else DesktopLauncher()
    memory = MemoryService(repositories)
    databases = DatabaseService(repositories.databases, secrets, settings)
    databases.notes_for = memory.notes_for

    return ProviderSet(
        files=files,
        notes=notes,
        terminal=terminal,
        browser=browser,
        path_guard=path_guard,
        command_guard=command_guard,
        url_guard=url_guard,
        secrets=secrets,
        desktop=desktop,
        databases=databases,
        uploads=uploads,
        memory=memory,
    )
