"""Provider adapter interfaces.

Each tool family talks to an *adapter*, never to a vendor SDK. Every adapter
implements :class:`Provider`, which guarantees four things the UI depends on:

* ``name`` and ``family`` for display,
* ``capabilities()`` so the UI can hide what is not supported,
* ``health_check()`` that never raises, so a broken integration degrades to a
  clear message instead of a stack trace,
* ``authenticated`` so the UI can prompt for credentials.

Adapters map their own errors onto :class:`~privia_shared.errors.PriviaError`
subclasses; nothing vendor-specific escapes this layer.
"""

from __future__ import annotations

import abc
from typing import Any

from privia_shared.domain import (
    IntegrationInfo,
    PageContent,
    SearchResult,
)
from privia_shared.enums import IntegrationStatus
from privia_shared.errors import IntegrationUnavailableError
from privia_shared.ids import utcnow


class Provider(abc.ABC):
    """Base class for every integration adapter."""

    family: str = "generic"
    name: str = "provider"
    #: Human-readable, shown in the Privacy Center.
    display_name: str = "Provider"
    requires_network: bool = False

    @property
    def authenticated(self) -> bool:
        return True

    def capabilities(self) -> tuple[str, ...]:
        return ()

    @abc.abstractmethod
    async def health_check(self) -> IntegrationInfo:
        """Report status. Must never raise."""

    def _info(
        self,
        status: IntegrationStatus,
        detail: str = "",
        **extra: Any,
    ) -> IntegrationInfo:
        return IntegrationInfo(
            name=f"{self.family}.{self.name}",
            family=self.family,
            provider=self.name,
            status=status,
            capabilities=self.capabilities(),
            detail=detail,
            authenticated=self.authenticated,
            checked_at=utcnow(),
            **extra,
        )

    def ok(self, detail: str = "") -> IntegrationInfo:
        return self._info(IntegrationStatus.READY, detail)

    def not_configured(self, detail: str) -> IntegrationInfo:
        return self._info(IntegrationStatus.NOT_CONFIGURED, detail)

    def unavailable(self, detail: str) -> IntegrationInfo:
        return self._info(IntegrationStatus.UNAVAILABLE, detail)

    def auth_required(self, detail: str) -> IntegrationInfo:
        return self._info(IntegrationStatus.AUTH_REQUIRED, detail)

    def errored(self, detail: str) -> IntegrationInfo:
        return self._info(IntegrationStatus.ERROR, detail)


class FilesystemProvider(Provider):
    family = "files"


class NotesProvider(Provider):
    family = "notes"


class BrowserProvider(Provider):
    """Read-only web access. There is deliberately no method that submits a form."""

    family = "browser"
    requires_network = True

    @abc.abstractmethod
    async def open_url(self, url: str, *, max_chars: int = 20_000) -> PageContent: ...

    @abc.abstractmethod
    async def search(self, query: str, *, limit: int = 8) -> list[SearchResult]: ...

    async def fetch_feed(self, url: str) -> str:
        """Fetch an RSS or Atom document as text. Providers without a network refuse."""
        raise IntegrationUnavailableError(
            "This web reader cannot fetch news feeds.", details={"url": url}
        )


class TerminalProvider(Provider):
    family = "terminal"
