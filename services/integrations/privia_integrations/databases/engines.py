"""SQLAlchemy engines for the databases the user connected.

Every engine comes in two flavours:

``read``
    The database is told the whole session is read-only, so it refuses any
    change even if one slipped past :mod:`privia_security.sqlguard`. Queries
    also carry a statement timeout.
``write``
    Used only for a change the user approved, on a connection where they
    switched on "Allow changes".

The drivers are pure Python (pg8000 and PyMySQL) so the packaged app needs no
native client libraries on the user's computer.
"""

from __future__ import annotations

import contextlib
import sqlite3
import ssl
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any
from urllib.parse import quote

from sqlalchemy import create_engine, event
from sqlalchemy.engine import URL, Engine
from sqlalchemy.pool import NullPool

from privia_shared.tls import client_context

#: Host names that mean "this computer": names to compare against, not bind addresses.
LOCAL_HOSTS = frozenset(
    {
        "localhost",
        "127.0.0.1",
        "::1",
        "0.0.0.0",  # noqa: S104  # nosec B104
        "",
    }
)
DEFAULT_PORTS = {"postgres": 5432, "mysql": 3306}
SSL_MODES = ("auto", "off", "require", "verify")


@dataclass(frozen=True)
class ConnectionSpec:
    """One saved connection. The password is held separately, in the SecretStore."""

    id: str
    name: str
    kind: str
    host: str = ""
    port: int | None = None
    database_name: str = ""
    username: str = ""
    path: str = ""
    ssl_mode: str = "auto"
    allow_writes: bool = False

    @classmethod
    def from_row(cls, row: dict[str, Any]) -> ConnectionSpec:
        return cls(
            id=str(row.get("id") or ""),
            name=str(row.get("name") or ""),
            kind=str(row.get("kind") or ""),
            host=str(row.get("host") or ""),
            port=int(row["port"]) if row.get("port") else None,
            database_name=str(row.get("database_name") or ""),
            username=str(row.get("username") or ""),
            path=str(row.get("path") or ""),
            ssl_mode=str(row.get("ssl_mode") or "auto"),
            allow_writes=bool(row.get("allow_writes")),
        )

    @property
    def dialect(self) -> str:
        return self.kind

    @property
    def label(self) -> str:
        return {"postgres": "PostgreSQL", "mysql": "MySQL", "sqlite": "SQLite"}.get(
            self.kind, self.kind
        )

    @property
    def address(self) -> str:
        """Where it is, for display. Never includes the password."""
        if self.kind == "sqlite":
            return self.path
        scheme = "postgres" if self.kind == "postgres" else "mysql"
        user = f"{self.username}@" if self.username else ""
        port = self.port or DEFAULT_PORTS.get(self.kind) or ""
        return f"{scheme}://{user}{self.host or 'localhost'}:{port}/{self.database_name}"

    @property
    def is_local(self) -> bool:
        return self.kind == "sqlite" or self.host.strip().lower() in LOCAL_HOSTS


@dataclass(frozen=True)
class Timeouts:
    connect_seconds: float = 8.0
    statement_seconds: float = 20.0


def build_engine(
    spec: ConnectionSpec, password: str | None, *, writable: bool, timeouts: Timeouts
) -> Engine:
    if spec.kind == "postgres":
        return _postgres(spec, password, writable=writable, timeouts=timeouts)
    if spec.kind == "mysql":
        return _mysql(spec, password, writable=writable, timeouts=timeouts)
    if spec.kind == "sqlite":
        return _sqlite(spec, writable=writable, timeouts=timeouts)
    raise ValueError(f"Unsupported database kind: {spec.kind}")


# ---------------------------------------------------------------------------
# PostgreSQL (pg8000)
# ---------------------------------------------------------------------------


def _postgres(
    spec: ConnectionSpec, password: str | None, *, writable: bool, timeouts: Timeouts
) -> Engine:
    url = URL.create(
        "postgresql+pg8000",
        username=spec.username or None,
        password=password or None,
        host=spec.host or "127.0.0.1",
        port=spec.port or DEFAULT_PORTS["postgres"],
        database=spec.database_name or None,
    )
    connect_args: dict[str, Any] = {
        "timeout": max(1, round(timeouts.connect_seconds)),
        "application_name": "Neo",
    }
    context = ssl_context(spec)
    if context is not None:
        connect_args["ssl_context"] = context
    engine = create_engine(
        url,
        connect_args=connect_args,
        pool_size=2,
        max_overflow=2,
        pool_pre_ping=True,
        pool_recycle=300,
        pool_timeout=timeouts.connect_seconds,
    )
    statement_ms = int(timeouts.statement_seconds * 1000)

    @event.listens_for(engine, "connect")
    def _configure(dbapi_connection: Any, _record: Any) -> None:
        dbapi_connection.autocommit = True
        cursor = dbapi_connection.cursor()
        try:
            if not writable:
                cursor.execute("SET SESSION CHARACTERISTICS AS TRANSACTION READ ONLY")
            cursor.execute(f"SET statement_timeout = {statement_ms}")
        finally:
            cursor.close()
            dbapi_connection.autocommit = False

    return engine


# ---------------------------------------------------------------------------
# MySQL and MariaDB (PyMySQL)
# ---------------------------------------------------------------------------


def _mysql(
    spec: ConnectionSpec, password: str | None, *, writable: bool, timeouts: Timeouts
) -> Engine:
    url = URL.create(
        "mysql+pymysql",
        username=spec.username or None,
        password=password or None,
        host=spec.host or "127.0.0.1",
        port=spec.port or DEFAULT_PORTS["mysql"],
        database=spec.database_name or None,
        query={"charset": "utf8mb4"},
    )
    io_timeout = max(5, round(timeouts.statement_seconds + 10))
    connect_args: dict[str, Any] = {
        "connect_timeout": max(1, round(timeouts.connect_seconds)),
        "read_timeout": io_timeout,
        "write_timeout": io_timeout,
    }
    context = ssl_context(spec)
    if context is not None:
        connect_args["ssl"] = context
    engine = create_engine(
        url,
        connect_args=connect_args,
        pool_size=2,
        max_overflow=2,
        pool_pre_ping=True,
        pool_recycle=300,
        pool_timeout=timeouts.connect_seconds,
    )
    statement_ms = int(timeouts.statement_seconds * 1000)

    @event.listens_for(engine, "connect")
    def _configure(dbapi_connection: Any, _record: Any) -> None:
        dbapi_connection.autocommit(True)
        cursor = dbapi_connection.cursor()
        try:
            if not writable:
                cursor.execute("SET SESSION TRANSACTION READ ONLY")
            try:
                cursor.execute(f"SET SESSION MAX_EXECUTION_TIME = {statement_ms}")
            except Exception:
                # MariaDB names it differently and counts in seconds. If neither
                # exists the read-only lock above still holds.
                with contextlib.suppress(Exception):
                    cursor.execute(
                        f"SET SESSION max_statement_time = {timeouts.statement_seconds:.1f}"
                    )
        finally:
            cursor.close()
            dbapi_connection.autocommit(False)

    return engine


# ---------------------------------------------------------------------------
# SQLite (the standard library)
# ---------------------------------------------------------------------------


class _TimedConnection(sqlite3.Connection):
    """A SQLite connection that stops a statement when its deadline passes."""

    deadline: float | None = None


def _sqlite(spec: ConnectionSpec, *, writable: bool, timeouts: Timeouts) -> Engine:
    path = Path(spec.path).expanduser()
    uri = f"file:{quote(str(path))}?mode={'rw' if writable else 'ro'}"

    def creator() -> sqlite3.Connection:
        connection = sqlite3.connect(
            uri,
            uri=True,
            timeout=5,
            check_same_thread=False,
            factory=_TimedConnection,
        )
        if not writable:
            connection.execute("PRAGMA query_only = ON")

        def _check_deadline() -> int:
            deadline = getattr(connection, "deadline", None)
            return 1 if deadline is not None and time.monotonic() > deadline else 0

        connection.set_progress_handler(_check_deadline, 20_000)
        return connection

    engine = create_engine("sqlite://", creator=creator, poolclass=NullPool)

    @event.listens_for(engine, "before_cursor_execute")
    def _start_clock(conn: Any, *_args: Any) -> None:
        raw = conn.connection.dbapi_connection
        if isinstance(raw, _TimedConnection):
            raw.deadline = time.monotonic() + timeouts.statement_seconds

    return engine


# ---------------------------------------------------------------------------
# TLS
# ---------------------------------------------------------------------------


def resolved_ssl_mode(spec: ConnectionSpec) -> str:
    mode = spec.ssl_mode if spec.ssl_mode in SSL_MODES else "auto"
    if mode == "auto":
        return "off" if spec.is_local else "verify"
    return mode


def ssl_context(spec: ConnectionSpec) -> ssl.SSLContext | None:
    """``off``: plain connection. ``require``: encrypted, certificate not checked
    (servers with a self-signed certificate). ``verify``: encrypted and the
    certificate and host name are checked, the default for anything remote."""
    if spec.kind == "sqlite":
        return None
    mode = resolved_ssl_mode(spec)
    if mode == "off":
        return None
    if mode == "require":
        context = ssl.create_default_context()
        context.check_hostname = False
        context.verify_mode = ssl.CERT_NONE
        return context
    return client_context()
