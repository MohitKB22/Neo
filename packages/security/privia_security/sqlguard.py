"""What SQL Neo may run against a database the user connected.

Two independent locks protect the user's data, and this module is the first:

1. **This guard** parses the statement and sorts it into ``read``, ``write`` or
   ``refused`` before anything reaches the database. It accepts exactly one
   statement, refuses anything that changes structure or settings (DDL, GRANT,
   COPY, SET, ATTACH, PRAGMA ...), and refuses functions that read files,
   sleep, or reach other servers.
2. **The database itself**: read queries run in a session the database marks
   read-only, so even a statement this guard misjudged cannot change data.

Writes are allowed only for connections the user switched to "Allow changes",
and every write waits for the user's approval of the exact SQL shown here.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass
from typing import Literal

import sqlglot
from sqlglot import exp
from sqlglot.errors import ParseError, TokenError

# sqlglot warns on the log when it falls back to a generic command; the guard
# refuses those statements anyway, so the warning is noise.
logging.getLogger("sqlglot").setLevel(logging.ERROR)

SqlKind = Literal["read", "write", "refused"]
Dialect = Literal["postgres", "mysql", "sqlite"]

MAX_SQL_CHARS = 20_000

#: Functions that read the server's files, sleep, change settings, take locks,
#: advance sequences or reach other servers. Refused in reads and writes alike.
REFUSED_FUNCTIONS = frozenset(
    {
        # PostgreSQL
        "pg_sleep",
        "pg_sleep_for",
        "pg_sleep_until",
        "pg_read_file",
        "pg_read_binary_file",
        "pg_ls_dir",
        "pg_stat_file",
        "lo_import",
        "lo_export",
        "lo_get",
        "lo_put",
        "dblink",
        "dblink_exec",
        "dblink_connect",
        "pg_terminate_backend",
        "pg_cancel_backend",
        "pg_reload_conf",
        "pg_rotate_logfile",
        "set_config",
        "nextval",
        "setval",
        "pg_advisory_lock",
        "pg_advisory_xact_lock",
        "pg_try_advisory_lock",
        "query_to_xml",
        "pg_file_write",
        # MySQL / MariaDB
        "sleep",
        "benchmark",
        "load_file",
        "get_lock",
        "release_lock",
        "sys_exec",
        "sys_eval",
        # SQLite
        "load_extension",
        "readfile",
        "writefile",
        "fts3_tokenizer",
        "edit",
    }
)

_READ_TYPES = (exp.Select, exp.Union, exp.Intersect, exp.Except)
_WRITE_TYPES = (exp.Insert, exp.Update, exp.Delete)


@dataclass(frozen=True)
class SqlCheck:
    """The verdict on one statement."""

    kind: SqlKind
    sql: str
    #: SELECT, INSERT, UPDATE or DELETE; empty when refused.
    statement: str = ""
    #: The table a write changes; empty for reads.
    table: str = ""
    #: Why a statement was refused, in plain words.
    reason: str = ""
    #: An UPDATE or DELETE with no WHERE clause changes every row.
    all_rows: bool = False

    @property
    def is_read(self) -> bool:
        return self.kind == "read"

    @property
    def is_write(self) -> bool:
        return self.kind == "write"


def check_sql(sql: str, dialect: Dialect) -> SqlCheck:
    """Classify ``sql`` for ``dialect``. Never raises for bad input."""
    cleaned = _clean(sql)
    if not cleaned:
        return SqlCheck("refused", "", reason="There is no SQL to run.")
    if len(cleaned) > MAX_SQL_CHARS:
        return SqlCheck("refused", cleaned, reason="That SQL is too long to run safely.")

    try:
        statements = [s for s in sqlglot.parse(cleaned, read=dialect) if s is not None]
    except (ParseError, TokenError):
        return SqlCheck("refused", cleaned, reason="Neo could not read that SQL.")
    if len(statements) != 1:
        return SqlCheck(
            "refused", cleaned, reason="Neo runs one statement at a time. Send them one by one."
        )
    tree = statements[0]

    if isinstance(tree, exp.Command):
        word = cleaned.split(None, 1)[0].upper()
        return SqlCheck(
            "refused",
            cleaned,
            reason=f"{word} statements are not allowed. Neo only reads and changes rows.",
        )

    function = _refused_function(tree)
    if function:
        return SqlCheck(
            "refused",
            cleaned,
            reason=f"The function {function}() is not allowed: it can reach outside the data.",
        )

    if isinstance(tree, _READ_TYPES):
        return _check_read(tree, cleaned)
    if isinstance(tree, _WRITE_TYPES):
        return _check_write(tree, cleaned)

    word = cleaned.split(None, 1)[0].upper()
    return SqlCheck(
        "refused",
        cleaned,
        reason=f"{word} statements are not allowed. Neo only reads and changes rows.",
    )


def _check_read(tree: exp.Expression, sql: str) -> SqlCheck:
    for select in tree.find_all(exp.Select):
        if select.args.get("into"):
            return SqlCheck(
                "refused", sql, reason="SELECT ... INTO creates a table, which is not allowed."
            )
        if select.args.get("locks"):
            return SqlCheck("refused", sql, reason="Locking reads (FOR UPDATE) are not allowed.")
    # A data-modifying CTE (WITH x AS (DELETE ...) SELECT ...) is a write in disguise.
    if any(isinstance(node, _WRITE_TYPES) for node in tree.walk()):
        return SqlCheck(
            "refused", sql, reason="That query hides a change inside it, which is not allowed."
        )
    return SqlCheck("read", sql, statement="SELECT")


def _check_write(tree: exp.Expression, sql: str) -> SqlCheck:
    statement = type(tree).__name__.upper()
    target = tree.this
    if isinstance(target, exp.Schema):
        target = target.this
    table = (
        ".".join(part for part in (target.db, target.name) if part)
        if isinstance(target, exp.Table)
        else ""
    )
    if not table:
        return SqlCheck("refused", sql, reason="Neo could not tell which table this changes.")
    all_rows = isinstance(tree, (exp.Update, exp.Delete)) and tree.args.get("where") is None
    return SqlCheck("write", sql, statement=statement, table=table, all_rows=all_rows)


def _refused_function(tree: exp.Expression) -> str | None:
    for node in tree.walk():
        if isinstance(node, exp.Anonymous):
            name = str(node.name).lower()
        elif isinstance(node, exp.Func):
            name = (node.sql_name() or "").lower()
        else:
            continue
        if name in REFUSED_FUNCTIONS:
            return name
    return None


def count_affected_sql(sql: str, dialect: Dialect) -> str | None:
    """A read-only ``SELECT COUNT(*)`` covering the rows an UPDATE or DELETE would touch.

    Used for the approval preview ("Changes 12 rows"). Returns ``None`` for
    anything else, including INSERT, whose row count is in the statement.
    """
    try:
        tree = sqlglot.parse_one(_clean(sql), read=dialect)
    except (ParseError, TokenError):
        return None
    if not isinstance(tree, (exp.Update, exp.Delete)):
        return None
    if tree.args.get("from") or tree.args.get("from_") or tree.args.get("using"):
        # UPDATE ... FROM and DELETE ... USING join other tables; counting them
        # faithfully would mean rewriting the join, so the preview says so instead.
        return None
    target = tree.this
    if not isinstance(target, exp.Table):
        return None
    query = exp.select(exp.Count(this=exp.Star())).from_(target.copy())
    where = tree.args.get("where")
    if where is not None:
        query = query.where(where.this.copy())
    return query.sql(dialect=dialect)


def inserted_rows(sql: str, dialect: Dialect) -> int | None:
    """How many rows an ``INSERT ... VALUES`` adds, when that is in the statement."""
    try:
        tree = sqlglot.parse_one(_clean(sql), read=dialect)
    except (ParseError, TokenError):
        return None
    if not isinstance(tree, exp.Insert):
        return None
    values = tree.expression
    if isinstance(values, exp.Values):
        return len(values.expressions)
    return None


def _clean(sql: str) -> str:
    text = (sql or "").strip()
    if text.startswith("```"):
        text = text.strip("`")
        if text.lower().startswith("sql"):
            text = text[3:]
    text = text.strip().rstrip(";").strip()
    return text
