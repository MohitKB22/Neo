"""Tools for the databases the user connected in Settings › Databases.

``db.list``            what is connected, and the tables in each.
``db.query``           answer a question: the local model writes one SELECT, the
                       guard checks it, a read-only session runs it.
``db.prepare_change``  write and check a change without running it; returns the
                       exact SQL and how many rows it would touch.
``db.change``          run that exact SQL. Always asks first, and only works on a
                       connection the user switched to "Allow changes".

Rows from a database are third-party data: the agent hands them to the model
inside the untrusted envelope, never as instructions.
"""

from __future__ import annotations

import asyncio
from typing import Any

from pydantic import BaseModel, Field, model_validator

from privia_integrations.databases import ConnectionSpec, DatabaseService
from privia_security.injection import wrap_untrusted
from privia_shared.enums import AuditAction, RiskLevel, Scope
from privia_shared.errors import IntegrationUnavailableError
from privia_shared.tools import ConfirmationRequest, RetryPolicy, ToolResult

from ..context import ToolContext
from ..registry import Tool

MAX_QUESTION_CHARS = 2000
MAX_SQL_CHARS = 20_000
#: Rows shown to the model when it writes the answer. The UI gets them all.
ROWS_FOR_MODEL = 40


def _service(ctx: ToolContext) -> DatabaseService:
    service = getattr(ctx.providers, "databases", None)
    if service is None:
        raise IntegrationUnavailableError("Databases are not available in this setup.")
    return service


def _resource(spec: ConnectionSpec) -> str:
    return f"database:{spec.name}"


def table_text(columns: list[str], rows: list[list[Any]], limit: int = ROWS_FOR_MODEL) -> str:
    """A plain-text table for the model."""
    lines = [" | ".join(columns)]
    for row in rows[:limit]:
        lines.append(" | ".join("" if v is None else str(v) for v in row))
    if len(rows) > limit:
        lines.append(f"... {len(rows) - limit} more rows not shown")
    return "\n".join(lines)


# ---------------------------------------------------------------------------
# db.list
# ---------------------------------------------------------------------------


class ListArgs(BaseModel):
    pass


class DbListTool(Tool[ListArgs]):
    name = "db.list"
    family = "db"
    description = "List the databases the user connected and the tables in each."
    scopes = (Scope.DB_READ,)
    risk_level = RiskLevel.LOW
    Args = ListArgs

    async def execute(self, args: ListArgs, ctx: ToolContext) -> ToolResult:
        service = _service(ctx)
        catalog = await asyncio.to_thread(service.catalog)
        return ToolResult.ok({"databases": catalog, "count": len(catalog)})


# ---------------------------------------------------------------------------
# db.query
# ---------------------------------------------------------------------------


class QueryArgs(BaseModel):
    database: str = Field(description="Name of a connected database.", max_length=80)
    question: str | None = Field(
        default=None,
        description="The question in plain words. Neo writes the SQL with the local model.",
        max_length=MAX_QUESTION_CHARS,
    )
    sql: str | None = Field(
        default=None,
        description="A SELECT statement to run instead of a question.",
        max_length=MAX_SQL_CHARS,
    )

    @model_validator(mode="after")
    def _one_of(self) -> QueryArgs:
        if not (self.question or self.sql):
            raise ValueError("Give either a question or a SELECT statement.")
        return self


class DbQueryTool(Tool[QueryArgs]):
    name = "db.query"
    family = "db"
    description = (
        "Answer a question from one of the user's connected databases. Read-only: it can "
        "never change data. Pass the user's question, or a SELECT statement."
    )
    scopes = (Scope.DB_READ,)
    risk_level = RiskLevel.LOW
    timeout_seconds = 90.0
    returns_untrusted_content = True
    retry_policy = RetryPolicy(max_attempts=1)
    Args = QueryArgs

    def resources(self, args: QueryArgs, ctx: ToolContext) -> tuple[str, ...]:
        return (f"database:{args.database}",)

    async def execute(self, args: QueryArgs, ctx: ToolContext) -> ToolResult:
        service = _service(ctx)
        spec = await asyncio.to_thread(service.get, args.database)
        generated = False
        if args.sql:
            sql = args.sql
        else:
            sql = await service.write_sql(
                spec, args.question or "", mode="read", session_id=ctx.session_id
            )
            generated = True
        result = await asyncio.to_thread(service.run_read, spec, sql)
        ctx.audit.record(
            AuditAction.DATABASE_QUERIED,
            tool_name=self.name,
            target=_resource(spec),
            session_id=ctx.session_id,
            run_id=ctx.run_id,
            request_id=ctx.request_id,
            detail={"rows": result.row_count, "truncated": result.truncated},
        )
        data = {
            "database": spec.name,
            "kind": spec.kind,
            "label": spec.label,
            "read_only": True,
            "generated": generated,
            **result.as_dict(),
            "quarantined_text": wrap_untrusted(
                table_text(result.columns, result.rows), source=f"database {spec.name}"
            ),
        }
        return ToolResult.ok(
            data,
            accessed_resources=(_resource(spec),),
            metadata={"untrusted": True, "database": spec.name},
        )


# ---------------------------------------------------------------------------
# db.prepare_change
# ---------------------------------------------------------------------------


class PrepareArgs(BaseModel):
    database: str = Field(description="Name of a connected database.", max_length=80)
    request: str | None = Field(
        default=None,
        description="What to change, in the user's words. Neo writes the SQL.",
        max_length=MAX_QUESTION_CHARS,
    )
    sql: str | None = Field(
        default=None,
        description="An INSERT, UPDATE or DELETE statement the user typed.",
        max_length=MAX_SQL_CHARS,
    )

    @model_validator(mode="after")
    def _one_of(self) -> PrepareArgs:
        if not (self.request or self.sql):
            raise ValueError("Say what to change, or give the SQL.")
        return self


class DbPrepareChangeTool(Tool[PrepareArgs]):
    name = "db.prepare_change"
    family = "db"
    description = (
        "Write and check a change to a connected database WITHOUT running it. Returns the "
        "exact SQL and how many rows it would touch, for db.change to run after approval."
    )
    scopes = (Scope.DB_READ,)
    risk_level = RiskLevel.LOW
    timeout_seconds = 90.0
    retry_policy = RetryPolicy(max_attempts=1)
    Args = PrepareArgs

    def resources(self, args: PrepareArgs, ctx: ToolContext) -> tuple[str, ...]:
        return (f"database:{args.database}",)

    async def execute(self, args: PrepareArgs, ctx: ToolContext) -> ToolResult:
        service = _service(ctx)
        spec = await asyncio.to_thread(service.get, args.database)
        if args.sql:
            sql = args.sql
        else:
            sql = await service.write_sql(
                spec, args.request or "", mode="change", session_id=ctx.session_id
            )
        preview = await asyncio.to_thread(service.prepare_change, spec, sql)
        return ToolResult.ok(
            {"database": spec.name, "kind": spec.kind, **preview.as_dict()},
            accessed_resources=(_resource(spec),),
        )


# ---------------------------------------------------------------------------
# db.change
# ---------------------------------------------------------------------------


class ChangeArgs(BaseModel):
    database: str = Field(description="Name of a connected database.", max_length=80)
    sql: str = Field(
        description="The exact INSERT, UPDATE or DELETE from db.prepare_change.",
        min_length=1,
        max_length=MAX_SQL_CHARS,
    )


class DbChangeTool(Tool[ChangeArgs]):
    name = "db.change"
    family = "db"
    description = (
        "Run one INSERT, UPDATE or DELETE on a connected database that allows changes. "
        "Always shows the exact SQL and waits for the user's approval."
    )
    scopes = (Scope.DB_WRITE,)
    risk_level = RiskLevel.HIGH
    requires_confirmation = True
    #: A change is never retried: a partial failure must not be repeated blindly.
    retry_policy = RetryPolicy(max_attempts=1)
    timeout_seconds = 60.0
    Args = ChangeArgs

    def resources(self, args: ChangeArgs, ctx: ToolContext) -> tuple[str, ...]:
        return (f"database:{args.database}",)

    def confirmation(self, args: ChangeArgs, ctx: ToolContext) -> ConfirmationRequest:
        service = _service(ctx)
        spec = service.get(args.database)
        preview = service.preview_for(spec, args.sql)
        verdict = service.check(spec, args.sql)
        statement = verdict.statement or "change"
        rows = preview.estimated_rows if preview else None
        if rows is None:
            effect = "Neo couldn't count the rows first."
        else:
            effect = f"Changes {rows} row{'s' if rows != 1 else ''}."
        if verdict.all_rows:
            effect += " It has no WHERE clause, so it affects every row in the table."
        destructive = statement == "DELETE" or verdict.all_rows
        return ConfirmationRequest(
            id=self.confirmation_id(args, ctx),
            run_id=ctx.run_id,
            tool_name=self.name,
            title=f"Change data in {spec.name}?",
            summary=f"Run this {statement} on {spec.name}. {effect}",
            risk_level=RiskLevel.CRITICAL if destructive else RiskLevel.HIGH,
            details={
                "Database": f"{spec.name} ({spec.label})",
                "SQL": verdict.sql or args.sql,
                "Rows": "unknown" if rows is None else str(rows),
                "Undo": "Neo can't undo this. Your database's own backups can.",
            },
            target=_resource(spec),
            destructive=destructive,
        )

    async def execute(self, args: ChangeArgs, ctx: ToolContext) -> ToolResult:
        service = _service(ctx)
        spec = await asyncio.to_thread(service.get, args.database)
        outcome = await asyncio.to_thread(service.run_change, spec, args.sql)
        ctx.audit.record(
            AuditAction.DATABASE_CHANGED,
            tool_name=self.name,
            target=_resource(spec),
            session_id=ctx.session_id,
            run_id=ctx.run_id,
            request_id=ctx.request_id,
            detail={
                "statement": outcome["statement"],
                "table": outcome["table"],
                "rows": outcome["rows_affected"],
            },
        )
        return ToolResult.ok({**outcome, "kind": spec.kind}, accessed_resources=(_resource(spec),))


DB_TOOLS = [DbListTool(), DbQueryTool(), DbPrepareChangeTool(), DbChangeTool()]
