"""The databases the user connected: settings, schema, queries and approved changes.

What this service guarantees, whatever asks it:

* passwords live in the SecretStore, never in Neo's database, logs or exports;
* reads run through :func:`~privia_security.sqlguard.check_sql` *and* in a
  session the database itself holds read-only;
* a change runs only on a connection the user switched to "Allow changes",
  only after the tool layer got the user's approval of the exact SQL, and it is
  rolled back if it would touch more rows than the preview showed;
* Neo's own data folder can never be connected as one of "your databases".
"""

from __future__ import annotations

import contextlib
import datetime as dt
import decimal
import re
import threading
import time
import uuid
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from pathlib import Path
from typing import TYPE_CHECKING, Any

from sqlalchemy import inspect, text
from sqlalchemy.engine import Engine
from sqlalchemy.exc import DBAPIError, SQLAlchemyError

from privia_security.secrets import SecretStore
from privia_shared.config import Settings
from privia_shared.errors import (
    BadRequestError,
    ConflictError,
    IntegrationUnavailableError,
    NotFoundError,
    PermissionDeniedError,
    ValidationError,
)
from privia_storage.repositories import DatabaseConnectionRepository

from .engines import (
    DEFAULT_PORTS,
    SSL_MODES,
    ConnectionSpec,
    Timeouts,
    build_engine,
    resolved_ssl_mode,
)

if TYPE_CHECKING:
    from privia_security.sqlguard import Dialect, SqlCheck

KINDS = ("postgres", "mysql", "sqlite")
NAME_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9 _.-]{0,39}$")
SCHEMA_TTL_SECONDS = 600
SQL_CACHE_TTL_SECONDS = 900
MAX_TABLES = 200
MAX_CELL_CHARS = 500
SCHEMA_TEXT_CHARS = 7000

#: Writes SQL from a question: (dialect label, schema text, question, mode) -> SQL.
SqlWriter = Callable[[str, str, str, str], Awaitable[str]]


def secret_key(connection_id: str) -> str:
    return f"db_password:{connection_id}"


@dataclass
class ColumnInfo:
    name: str
    type: str
    nullable: bool = True
    primary_key: bool = False
    references: str = ""


@dataclass
class TableInfo:
    name: str
    columns: list[ColumnInfo] = field(default_factory=list)
    comment: str = ""
    view: bool = False

    def describe(self) -> str:
        parts = []
        for column in self.columns:
            bits = [column.name, column.type.lower()]
            if column.primary_key:
                bits.append("pk")
            if column.references:
                bits.append(f"-> {column.references}")
            parts.append(" ".join(bits))
        kind = "view " if self.view else ""
        line = f"{kind}{self.name}({', '.join(parts)})"
        if self.comment:
            line += f"  -- {self.comment[:200]}"
        return line


@dataclass
class QueryResult:
    sql: str
    columns: list[str]
    rows: list[list[Any]]
    row_count: int
    truncated: bool
    duration_ms: int

    def as_dict(self) -> dict[str, Any]:
        return {
            "sql": self.sql,
            "columns": self.columns,
            "rows": self.rows,
            "row_count": self.row_count,
            "truncated": self.truncated,
            "duration_ms": self.duration_ms,
        }


@dataclass
class ChangePreview:
    connection_id: str
    sql: str
    statement: str
    table: str
    estimated_rows: int | None
    all_rows: bool

    def as_dict(self) -> dict[str, Any]:
        return {
            "sql": self.sql,
            "statement": self.statement,
            "table": self.table,
            "estimated_rows": self.estimated_rows,
            "all_rows": self.all_rows,
        }


class DatabaseService:
    """Facade over the user's connected databases."""

    def __init__(
        self,
        repository: DatabaseConnectionRepository,
        secrets: SecretStore,
        settings: Settings,
        *,
        sql_writer: SqlWriter | None = None,
    ) -> None:
        self.repository = repository
        self.secrets = secrets
        self.settings = settings
        self.sql_writer = sql_writer
        #: What the user said this database's words mean (Settings > Memory), if anything.
        self.notes_for: Callable[[str], list[str]] | None = None
        self._engines: dict[tuple[str, bool], Engine] = {}
        self._schemas: dict[str, tuple[float, list[TableInfo]]] = {}
        self._schema_failures: dict[str, float] = {}
        self._status: dict[str, dict[str, Any]] = {}
        self._sql_cache: dict[tuple[str, ...], tuple[float, str]] = {}
        self._previews: dict[tuple[str, str], ChangePreview] = {}
        self._lock = threading.RLock()

    # ------------------------------------------------------------------
    # Connections
    # ------------------------------------------------------------------

    @property
    def timeouts(self) -> Timeouts:
        return Timeouts(
            connect_seconds=self.settings.db_connect_timeout_seconds,
            statement_seconds=self.settings.db_statement_timeout_seconds,
        )

    def connections(self) -> list[ConnectionSpec]:
        return [ConnectionSpec.from_row(r) for r in self.repository.list()]

    def get(self, name_or_id: str) -> ConnectionSpec:
        key = (name_or_id or "").strip()
        row = self.repository.get(key) or self.repository.get_by_name(key)
        if row is None:
            names = ", ".join(c.name for c in self.connections())
            hint = f" Your databases: {names}." if names else " Add one in Settings › Databases."
            raise NotFoundError(
                f"No database called '{key}' is connected.{hint}", details={"database": key}
            )
        return ConnectionSpec.from_row(row)

    def public(self, spec: ConnectionSpec) -> dict[str, Any]:
        """What the UI shows. Never the password."""
        cached = self._schemas.get(spec.id)
        return {
            "id": spec.id,
            "name": spec.name,
            "kind": spec.kind,
            "label": spec.label,
            "host": spec.host,
            "port": spec.port,
            "database_name": spec.database_name,
            "username": spec.username,
            "path": spec.path,
            "ssl_mode": spec.ssl_mode,
            "ssl": resolved_ssl_mode(spec),
            "allow_writes": spec.allow_writes,
            "address": spec.address,
            "has_password": self.secrets.has(secret_key(spec.id)),
            "status": self._status.get(spec.id, {"state": "unknown"}),
            "tables": len(cached[1]) if cached else None,
        }

    def add(self, fields: dict[str, Any], password: str | None) -> ConnectionSpec:
        values = self._validate(fields, existing=None)
        if self.repository.get_by_name(values["name"]):
            raise ConflictError(f"You already have a database called '{values['name']}'.")
        probe = ConnectionSpec.from_row({**values, "id": "probe"})
        result = self.test(probe, password)
        if not result["ok"]:
            raise BadRequestError(result["detail"], details={"test": result})
        row = self.repository.create(values)
        spec = ConnectionSpec.from_row(row)
        if password:
            self.secrets.set(secret_key(spec.id), password)
        self._status[spec.id] = result
        with contextlib.suppress(IntegrationUnavailableError):
            self.schema(spec)  # warm the cache so the first question is fast
        return spec

    def update(
        self, connection_id: str, fields: dict[str, Any], password: str | None = None
    ) -> ConnectionSpec:
        current = self.get(connection_id)
        merged = {**self.repository.get(current.id), **fields}  # type: ignore[dict-item]
        values = self._validate(merged, existing=current)
        clash = self.repository.get_by_name(values["name"])
        if clash and clash["id"] != current.id:
            raise ConflictError(f"You already have a database called '{values['name']}'.")
        connection_fields = (
            "kind",
            "host",
            "port",
            "database_name",
            "username",
            "path",
            "ssl_mode",
        )
        reconnect = password is not None or any(
            values.get(k) != getattr(current, k) for k in connection_fields
        )
        if reconnect:
            probe = ConnectionSpec.from_row({**values, "id": current.id})
            secret = password if password is not None else self._password(current)
            result = self.test(probe, secret)
            if not result["ok"]:
                raise BadRequestError(result["detail"], details={"test": result})
            self._status[current.id] = result
        row = self.repository.update(current.id, values)
        if password is not None:
            if password:
                self.secrets.set(secret_key(current.id), password)
            else:
                self.secrets.delete(secret_key(current.id))
        self._forget(current.id, keep_status=reconnect)
        return ConnectionSpec.from_row(row)

    def remove(self, connection_id: str) -> ConnectionSpec:
        spec = self.get(connection_id)
        self.repository.delete(spec.id)
        self.secrets.delete(secret_key(spec.id))
        self._forget(spec.id)
        return spec

    def remove_all(self) -> int:
        specs = self.connections()
        for spec in specs:
            self.secrets.delete(secret_key(spec.id))
            self._forget(spec.id)
        self.repository.delete_all()
        return len(specs)

    def dispose(self) -> None:
        with self._lock:
            for engine in self._engines.values():
                engine.dispose()
            self._engines.clear()

    # ------------------------------------------------------------------
    # Checking a connection
    # ------------------------------------------------------------------

    def test(self, spec: ConnectionSpec, password: str | None) -> dict[str, Any]:
        """Connect read-only, read the server version and count the tables."""
        started = time.perf_counter()
        engine = build_engine(spec, password, writable=False, timeouts=self.timeouts)
        try:
            with engine.connect() as conn:
                version = _server_version(conn, spec.kind)
                read_only = _session_is_read_only(conn, spec.kind)
            tables = _load_schema(engine)
        except Exception as exc:  # any driver failure is reported, never raised
            return {
                "ok": False,
                "state": "error",
                "detail": friendly_error(exc, spec),
                "checked_at": time.time(),
            }
        finally:
            engine.dispose()
        if spec.id != "probe":
            self._schemas[spec.id] = (time.monotonic(), tables)
        return {
            "ok": True,
            "state": "connected",
            "server": spec.label,
            "version": version,
            "tables": len(tables),
            "read_only_session": read_only,
            "detail": f"Connected · {version} · {len(tables)} tables",
            "duration_ms": int((time.perf_counter() - started) * 1000),
            "checked_at": time.time(),
        }

    def refresh(self, connection_id: str) -> dict[str, Any]:
        spec = self.get(connection_id)
        self._forget(spec.id)
        result = self.test(spec, self._password(spec))
        self._status[spec.id] = result
        if result["ok"]:
            # test() used a throwaway engine; cache the schema under the real id.
            self.schema(spec)
        return result

    # ------------------------------------------------------------------
    # Schema
    # ------------------------------------------------------------------

    def schema(self, spec: ConnectionSpec, *, refresh: bool = False) -> list[TableInfo]:
        cached = self._schemas.get(spec.id)
        if cached and not refresh and time.monotonic() - cached[0] < SCHEMA_TTL_SECONDS:
            return cached[1]
        try:
            tables = _load_schema(self._engine(spec, writable=False))
        except (SQLAlchemyError, OSError) as exc:
            self._schema_failures[spec.id] = time.monotonic()
            self._status[spec.id] = {
                "ok": False,
                "state": "error",
                "detail": friendly_error(exc, spec),
                "checked_at": time.time(),
            }
            if cached:
                return cached[1]  # a stale schema beats none
            raise IntegrationUnavailableError(friendly_error(exc, spec)) from exc
        self._schemas[spec.id] = (time.monotonic(), tables)
        self._schema_failures.pop(spec.id, None)
        return tables

    def catalog(self) -> list[dict[str, Any]]:
        """Names and tables of every connection, for recognising database questions.

        Uses cached schemas and never waits on a server that failed in the
        last minute, so ordinary chat turns stay fast.
        """
        entries = []
        for spec in self.connections():
            tables: list[str] = []
            cached = self._schemas.get(spec.id)
            if cached:
                tables = [t.name for t in cached[1]]
            else:
                failed = self._schema_failures.get(spec.id)
                if failed is None or time.monotonic() - failed > 60:
                    try:
                        tables = [t.name for t in self.schema(spec)]
                    except IntegrationUnavailableError:
                        tables = []
            entries.append(
                {
                    "name": spec.name,
                    "kind": spec.kind,
                    "tables": tables,
                    "allow_writes": spec.allow_writes,
                }
            )
        return entries

    def schema_text(self, spec: ConnectionSpec, question: str = "") -> str:
        """The schema as compact text for the model, the most relevant tables first."""
        tables = self.schema(spec)
        words = {w for w in re.findall(r"[a-z0-9]+", question.lower()) if len(w) > 2}

        def relevance(table: TableInfo) -> int:
            names = {table.name.lower(), *(c.name.lower() for c in table.columns)}
            score = 0
            for word in words:
                stem = word.rstrip("s")
                if any(stem and stem in name for name in names):
                    score += 2 if stem in table.name.lower() else 1
            return score

        ordered = sorted(tables, key=lambda t: (-relevance(t), t.name))
        lines: list[str] = []
        size = 0
        for table in ordered:
            line = table.describe()
            if size + len(line) > SCHEMA_TEXT_CHARS:
                lines.append(f"... and {len(ordered) - len(lines)} more tables")
                break
            lines.append(line)
            size += len(line) + 1
        return "\n".join(lines)

    # ------------------------------------------------------------------
    # Reading
    # ------------------------------------------------------------------

    def check(self, spec: ConnectionSpec, sql: str) -> SqlCheck:
        # The SQL parser loads on first use, not while Neo is starting.
        from privia_security.sqlguard import check_sql

        return check_sql(sql, _dialect(spec))

    def run_read(self, spec: ConnectionSpec, sql: str) -> QueryResult:
        verdict = self.check(spec, sql)
        if not verdict.is_read:
            reason = verdict.reason or "That statement changes data, so it needs your approval."
            raise PermissionDeniedError(reason, details={"database": spec.name})
        limit = self.settings.db_max_rows
        started = time.perf_counter()
        try:
            with self._engine(spec, writable=False).connect() as conn:
                cursor = conn.execute(text(_escape_colons(verdict.sql)))
                columns = list(cursor.keys())
                fetched = cursor.fetchmany(limit + 1)
                truncated = len(fetched) > limit
                rows = [[_jsonable(v) for v in row] for row in fetched[:limit]]
                conn.rollback()
        except (SQLAlchemyError, OSError) as exc:
            raise IntegrationUnavailableError(
                friendly_error(exc, spec), details={"database": spec.name}
            ) from exc
        return QueryResult(
            sql=verdict.sql,
            columns=columns,
            rows=rows,
            row_count=len(rows),
            truncated=truncated,
            duration_ms=int((time.perf_counter() - started) * 1000),
        )

    # ------------------------------------------------------------------
    # Changing (only after the user approved the exact SQL)
    # ------------------------------------------------------------------

    def prepare_change(self, spec: ConnectionSpec, sql: str) -> ChangePreview:
        if not spec.allow_writes:
            raise PermissionDeniedError(
                f"{spec.name} is read only. Turn on Allow changes for it in Settings › "
                "Databases if you want Neo to change its data.",
                details={"database": spec.name},
            )
        verdict = self.check(spec, sql)
        if verdict.kind == "refused":
            raise PermissionDeniedError(verdict.reason, details={"database": spec.name})
        if verdict.is_read:
            raise BadRequestError("That statement only reads data; nothing would change.")
        from privia_security.sqlguard import count_affected_sql, inserted_rows

        estimate = inserted_rows(verdict.sql, _dialect(spec))
        counter = count_affected_sql(verdict.sql, _dialect(spec))
        if counter:
            try:
                with self._engine(spec, writable=False).connect() as conn:
                    estimate = int(conn.execute(text(_escape_colons(counter))).scalar() or 0)
                    conn.rollback()
            except (SQLAlchemyError, OSError) as exc:
                raise IntegrationUnavailableError(friendly_error(exc, spec)) from exc
        preview = ChangePreview(
            connection_id=spec.id,
            sql=verdict.sql,
            statement=verdict.statement,
            table=verdict.table,
            estimated_rows=estimate,
            all_rows=verdict.all_rows,
        )
        with self._lock:
            self._previews[(spec.id, verdict.sql)] = preview
        return preview

    def preview_for(self, spec: ConnectionSpec, sql: str) -> ChangePreview | None:
        verdict = self.check(spec, sql)
        return self._previews.get((spec.id, verdict.sql))

    def run_change(self, spec: ConnectionSpec, sql: str) -> dict[str, Any]:
        preview = self.preview_for(spec, sql) or self.prepare_change(spec, sql)
        started = time.perf_counter()
        try:
            with self._engine(spec, writable=True).connect() as conn:
                transaction = conn.begin()
                result = conn.execute(text(_escape_colons(preview.sql)))
                changed = result.rowcount if result.rowcount is not None else -1
                if preview.estimated_rows is not None and changed > preview.estimated_rows:
                    transaction.rollback()
                    raise ConflictError(
                        f"This would change {changed} rows, more than the {preview.estimated_rows} "
                        "you approved. Nothing was changed; ask again for a fresh preview.",
                        details={"database": spec.name},
                    )
                transaction.commit()
        except (SQLAlchemyError, OSError) as exc:
            raise IntegrationUnavailableError(
                friendly_error(exc, spec), details={"database": spec.name}
            ) from exc
        with self._lock:
            self._previews.pop((spec.id, preview.sql), None)
        return {
            "database": spec.name,
            "sql": preview.sql,
            "statement": preview.statement,
            "table": preview.table,
            "rows_affected": changed,
            "duration_ms": int((time.perf_counter() - started) * 1000),
        }

    # ------------------------------------------------------------------
    # Writing SQL from a question (local model only; see the container)
    # ------------------------------------------------------------------

    async def write_sql(
        self, spec: ConnectionSpec, question: str, *, mode: str, session_id: str
    ) -> str:
        """SQL for ``question``, written by the local model and cached per session.

        The cache keeps the SQL stable between the approval preview and the run
        that follows the user's approval, which re-plans the same request.
        """
        key = (session_id, spec.id, mode, " ".join(question.lower().split()))
        now = time.monotonic()
        with self._lock:
            cached = self._sql_cache.get(key)
            if cached and now - cached[0] < SQL_CACHE_TTL_SECONDS:
                return cached[1]
        if self.sql_writer is None:
            raise IntegrationUnavailableError(
                "Writing SQL from plain English needs the local model (Ollama or LM Studio). "
                "Start it, or type the SQL yourself, for example: "
                f'"run on {spec.name}: SELECT ..."'
            )
        schema = self.schema_text(spec, question)
        asked = question
        notes = self.notes_for(spec.name) if self.notes_for else []
        if notes:
            # The user's own notes, not database content, so outside the untrusted schema.
            asked = (
                question
                + "\n\nWhat the user told Neo about this database:\n"
                + "\n".join(f"- {note}" for note in notes)
            )
        sql = await self.sql_writer(spec.label, schema, asked, mode)
        sql = (sql or "").strip()
        if not sql:
            raise ValidationError(
                f"I couldn't work out a query for that from {spec.name}'s tables. Try naming "
                "the table or column you mean."
            )
        with self._lock:
            self._sql_cache[key] = (now, sql)
            if len(self._sql_cache) > 500:
                oldest = sorted(self._sql_cache.items(), key=lambda item: item[1][0])[:100]
                for stale, _value in oldest:
                    self._sql_cache.pop(stale, None)
        return sql

    # ------------------------------------------------------------------
    # Internals
    # ------------------------------------------------------------------

    def _password(self, spec: ConnectionSpec) -> str | None:
        return self.secrets.get(secret_key(spec.id))

    def _engine(self, spec: ConnectionSpec, *, writable: bool) -> Engine:
        key = (spec.id, writable)
        with self._lock:
            engine = self._engines.get(key)
            if engine is None:
                engine = build_engine(
                    spec, self._password(spec), writable=writable, timeouts=self.timeouts
                )
                self._engines[key] = engine
            return engine

    def _forget(self, connection_id: str, *, keep_status: bool = False) -> None:
        with self._lock:
            for writable in (False, True):
                engine = self._engines.pop((connection_id, writable), None)
                if engine is not None:
                    engine.dispose()
            self._schemas.pop(connection_id, None)
            self._schema_failures.pop(connection_id, None)
            if not keep_status:
                self._status.pop(connection_id, None)
            for preview_key in [k for k in self._previews if k[0] == connection_id]:
                self._previews.pop(preview_key, None)
            for sql_key in [k for k in self._sql_cache if k[1] == connection_id]:
                self._sql_cache.pop(sql_key, None)

    def _validate(
        self, fields: dict[str, Any], *, existing: ConnectionSpec | None
    ) -> dict[str, Any]:
        name = str(fields.get("name") or "").strip()
        if not NAME_RE.match(name):
            raise ValidationError(
                "Give the database a short name: letters, numbers, spaces, dots, dashes or "
                "underscores, up to 40 characters."
            )
        kind = str(fields.get("kind") or "").strip().lower()
        if kind not in KINDS:
            raise ValidationError("Choose PostgreSQL, MySQL or a SQLite file.")
        ssl_mode = str(fields.get("ssl_mode") or "auto").strip().lower()
        if ssl_mode not in SSL_MODES:
            raise ValidationError("Encryption must be auto, off, require or verify.")
        values: dict[str, Any] = {
            "name": name,
            "kind": kind,
            "ssl_mode": ssl_mode,
            "allow_writes": bool(fields.get("allow_writes")),
            "host": None,
            "port": None,
            "database_name": None,
            "username": None,
            "path": None,
        }
        if kind == "sqlite":
            raw = str(fields.get("path") or "").strip()
            if not raw:
                raise ValidationError("Choose the SQLite file.")
            path = Path(raw).expanduser()
            try:
                resolved = path.resolve(strict=True)
            except (OSError, RuntimeError) as exc:
                raise ValidationError(f"There is no file at {raw}.") from exc
            if not resolved.is_file():
                raise ValidationError(f"{raw} is a folder, not a SQLite file.")
            if _inside(resolved, self.settings.data_dir):
                raise PermissionDeniedError(
                    "That file is part of Neo's own data, which can't be connected as one of "
                    "your databases."
                )
            values["path"] = str(resolved)
            return values
        host = str(fields.get("host") or "").strip() or "localhost"
        if len(host) > 255 or any(c.isspace() for c in host) or "/" in host:
            raise ValidationError("The host should be a name or address, like localhost.")
        port = fields.get("port")
        try:
            port_number = int(str(port)) if port not in (None, "") else DEFAULT_PORTS[kind]
        except (TypeError, ValueError) as exc:
            raise ValidationError("The port must be a number.") from exc
        if not 1 <= port_number <= 65535:
            raise ValidationError("The port must be between 1 and 65535.")
        database = str(fields.get("database_name") or "").strip()
        if not database:
            raise ValidationError("Enter the database name.")
        username = str(fields.get("username") or "").strip()
        if not username:
            raise ValidationError("Enter the user name Neo should connect as.")
        values.update(
            {
                "host": host,
                "port": port_number,
                "database_name": database[:128],
                "username": username[:128],
            }
        )
        return values


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


def _dialect(spec: ConnectionSpec) -> Dialect:
    return spec.kind  # type: ignore[return-value]


def _inside(path: Path, root: Path) -> bool:
    try:
        path.relative_to(Path(root).expanduser().resolve(strict=False))
        return True
    except ValueError:
        return False


def _escape_colons(sql: str) -> str:
    """``text()`` treats ``:name`` as a bind parameter; SQL from a user or a
    model has none, so every colon is literal (``'10:30'``, ``::date`` casts)."""
    return sql.replace(":", "\\:")


def _server_version(conn: Any, kind: str) -> str:
    if kind == "postgres":
        raw = str(conn.execute(text("SHOW server_version")).scalar() or "")
        return f"PostgreSQL {raw.split()[0]}" if raw else "PostgreSQL"
    if kind == "mysql":
        raw = str(conn.execute(text("SELECT VERSION()")).scalar() or "")
        flavour = "MariaDB" if "mariadb" in raw.lower() else "MySQL"
        return f"{flavour} {raw.split('-')[0]}" if raw else flavour
    raw = str(conn.execute(text("SELECT sqlite_version()")).scalar() or "")
    return f"SQLite {raw}" if raw else "SQLite"


def _session_is_read_only(conn: Any, kind: str) -> bool:
    try:
        if kind == "postgres":
            return str(conn.execute(text("SHOW transaction_read_only")).scalar()) == "on"
        if kind == "mysql":
            # MySQL 8 calls it transaction_read_only; MariaDB still says tx_read_only.
            for variable in ("transaction_read_only", "tx_read_only"):
                try:
                    value = conn.execute(text(f"SELECT @@SESSION.{variable}")).scalar()
                except SQLAlchemyError:
                    continue
                return str(value) == "1"
            return False
        return int(conn.execute(text("PRAGMA query_only")).scalar() or 0) == 1
    except SQLAlchemyError:
        return False


def _load_schema(engine: Engine) -> list[TableInfo]:
    inspector = inspect(engine)
    tables: list[TableInfo] = []
    names = [(n, False) for n in inspector.get_table_names()]
    with contextlib.suppress(SQLAlchemyError, NotImplementedError):
        names += [(n, True) for n in inspector.get_view_names()]
    for name, is_view in names[:MAX_TABLES]:
        try:
            columns = inspector.get_columns(name)
            primary = set(inspector.get_pk_constraint(name).get("constrained_columns") or [])
            references: dict[str, str] = {}
            for fk in inspector.get_foreign_keys(name):
                target = fk.get("referred_table") or ""
                for local, remote in zip(
                    fk.get("constrained_columns") or [],
                    fk.get("referred_columns") or [],
                    strict=False,
                ):
                    references[local] = f"{target}.{remote}"
            try:
                comment = (inspector.get_table_comment(name) or {}).get("text") or ""
            except (SQLAlchemyError, NotImplementedError):
                comment = ""
        except SQLAlchemyError:
            continue
        tables.append(
            TableInfo(
                name=name,
                view=is_view,
                comment=str(comment),
                columns=[
                    ColumnInfo(
                        name=str(c["name"]),
                        type=str(c.get("type", "")),
                        nullable=bool(c.get("nullable", True)),
                        primary_key=str(c["name"]) in primary,
                        references=references.get(str(c["name"]), ""),
                    )
                    for c in columns
                ],
            )
        )
    return tables


def _jsonable(value: Any) -> Any:
    if value is None or isinstance(value, (bool, int)):
        return value
    if isinstance(value, float):
        return (
            value if value == value and value not in (float("inf"), float("-inf")) else str(value)
        )
    if isinstance(value, decimal.Decimal):
        # Keep exact money values exact; whole numbers become plain integers.
        if value == value.to_integral_value() and abs(value) < 2**53:
            return int(value)
        return str(value)
    if isinstance(value, (dt.datetime, dt.date, dt.time)):
        return value.isoformat()
    if isinstance(value, dt.timedelta):
        return str(value)
    if isinstance(value, (bytes, bytearray, memoryview)):
        return f"<{len(bytes(value))} bytes>"
    if isinstance(value, uuid.UUID):
        return str(value)
    if isinstance(value, (list, tuple)):
        return [_jsonable(v) for v in value][:50]
    if isinstance(value, dict):
        return {str(k): _jsonable(v) for k, v in list(value.items())[:50]}
    textual = str(value)
    return textual if len(textual) <= MAX_CELL_CHARS else textual[:MAX_CELL_CHARS] + "…"


def friendly_error(exc: BaseException, spec: ConnectionSpec) -> str:
    """A plain-language reason, never the password or a stack trace."""
    raw = str(getattr(exc, "orig", None) or exc)
    lowered = raw.lower()
    where = spec.name if spec.name and spec.name != "probe" else spec.label
    if "read-only" in lowered or "read only" in lowered or "readonly" in lowered:
        return f"{where} refused the change because Neo's session there is read-only."
    if "password authentication failed" in lowered or "access denied" in lowered:
        return f"{where} rejected the user name or password."
    if ("does not exist" in lowered and "database" in lowered) or "unknown database" in lowered:
        return f"{where}: there is no database called '{spec.database_name}' on that server."
    if (
        "statement timeout" in lowered
        or "max_statement_time" in lowered
        or "interrupted" in lowered
    ):
        return f"{where} took too long to answer, so the query was stopped."
    if "permission denied" in lowered or "command denied" in lowered:
        return f"{where} says this user may not read that table."
    if "unable to open database" in lowered or "no such file" in lowered:
        return f"Neo can't open the SQLite file {spec.path}."
    if "certificate" in lowered or "ssl" in lowered:
        return (
            f"{where}: the encrypted connection failed ({_first_line(raw)}). If the server uses "
            "a self-signed certificate, set encryption to 'require'."
        )
    if isinstance(exc, (OSError, TimeoutError)) or any(
        word in lowered
        for word in (
            "could not connect",
            "can't connect",
            "can't create a connection",
            "timed out",
            "connection refused",
            "name or service",
            "nodename",
        )
    ):
        return f"Neo can't reach {where} at {spec.address}. Check the host, port and that it is running."
    if isinstance(exc, DBAPIError):
        return f"{where} returned an error: {_first_line(raw)}"
    return f"{where}: {_first_line(raw)}"


def _first_line(raw: str) -> str:
    line = raw.strip().splitlines()[0] if raw.strip() else "unknown error"
    line = re.sub(r"\(Background on this error.*", "", line)
    return line[:240]
