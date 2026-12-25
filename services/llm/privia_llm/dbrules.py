"""Recognising a question about one of the user's own databases.

Deterministic on purpose: a database question is decided by the names the
user gave their databases, the tables in them, and a few words, never by a
model's guess. That keeps the decision fast, testable, and on this computer.

A match produces a plan:

``read``     ``db.query`` with the question (the local model writes the SQL) or
             with the SQL the user typed.
``change``   ``db.prepare_change`` writes and checks the statement, then
             ``db.change`` runs it, which always waits for the user's approval
             of the exact SQL.
"""

from __future__ import annotations

import re
from collections.abc import Sequence
from dataclasses import dataclass
from typing import Any

from privia_shared.agent import Classification, Entity, Plan, PlanStep
from privia_shared.enums import Intent

#: Intents that clearly belong to another feature. A bare table-name match never
#: overrides them; naming the database does.
_OTHER_FEATURES = frozenset(
    {
        Intent.FILE_SEARCH,
        Intent.FILE_READ,
        Intent.FILE_WRITE,
        Intent.FILE_DELETE,
        Intent.NOTE_CREATE,
        Intent.NOTE_SEARCH,
        Intent.NOTE_UPDATE,
        Intent.WEB_READ,
        Intent.TERMINAL_RUN,
        Intent.APP_OPEN,
        Intent.MEMORY_SAVE,
        Intent.MEMORY_FORGET,
        Intent.MEMORY_RECALL,
        Intent.PRIVACY_CONTROL,
        Intent.ACTIVITY_REVIEW,
    }
)

_DB_WORDS_RE = re.compile(r"\b(database|databases|db|sql|query|table|tables|rows?)\b", re.I)
_DATA_CUE_RE = re.compile(
    r"\b(how many|how much|top|total|sum|count|average|avg|mean|list|show|which|who|what|"
    r"find|latest|recent|most|least|highest|lowest|biggest|per|by|between|since|last|this|"
    r"today|yesterday|month|week|year|revenue|sales|spent|spend|stock|left|over|under|"
    r"more than|less than|compare|breakdown|trend)\b",
    re.I,
)
_CHANGE_RE = re.compile(
    r"^(?:please\s+|can you\s+|could you\s+|neo,?\s+)?"
    r"(add|insert|record|log|update|change|set|mark|rename|delete|remove|increase|decrease|"
    r"reduce|raise|lower|move|cancel|restock)\b",
    re.I,
)
_SQL_START_RE = re.compile(r"^\s*(select|with|insert\s+into|update|delete\s+from)\b", re.I)
_RUN_SQL_RE = re.compile(
    r"^(?:please\s+)?(?:run|execute|query)\b(?P<head>[^:`]*?)[:]\s*(?P<sql>.+)$", re.I | re.S
)
_BACKTICK_RE = re.compile(r"`{1,3}(?:sql)?\s*(.+?)\s*`{1,3}", re.I | re.S)
_WRITE_SQL_RE = re.compile(r"^\s*(insert|update|delete)\b", re.I)


@dataclass(frozen=True)
class DatabaseMatch:
    name: str
    change: bool
    sql: str | None
    reason: str
    confidence: float


def match_database(
    text: str, catalog: Sequence[dict[str, Any]], *, intent: Intent | None = None
) -> DatabaseMatch | None:
    """The database ``text`` is about, if any. ``catalog`` lists name, tables."""
    if not catalog or not text or not text.strip():
        return None
    cleaned = text.strip()
    lowered = cleaned.lower()

    sql = _typed_sql(cleaned)
    named = _named(lowered, catalog)
    tables = _table_hits(lowered, catalog)

    if sql is not None:
        target = named or _best_table_match(tables) or _only(catalog)
        if target is None:
            target = _table_in_sql(sql, catalog)
        if target is None:
            return None
        return DatabaseMatch(
            name=target,
            change=bool(_WRITE_SQL_RE.match(sql)),
            sql=sql,
            reason="You typed SQL.",
            confidence=0.95,
        )

    change = bool(_CHANGE_RE.match(lowered))
    if named:
        return DatabaseMatch(named, change, None, f"You named {named}.", 0.9)

    if intent in _OTHER_FEATURES:
        return None

    best = _best_table_match(tables)
    if best and (change or _DATA_CUE_RE.search(lowered) or cleaned.endswith("?")):
        table_list = ", ".join(sorted(tables[best]))
        return DatabaseMatch(best, change, None, f"It mentions {table_list} in {best}.", 0.75)

    if _DB_WORDS_RE.search(lowered):
        only = _only(catalog)
        if only:
            return DatabaseMatch(only, change, None, "It's about your database.", 0.7)
    return None


def database_classification(match: DatabaseMatch) -> Classification:
    return Classification(
        intent=Intent.DATABASE_CHANGE if match.change else Intent.DATABASE_QUERY,
        confidence=match.confidence,
        entities=(
            Entity(type="database", value=match.name, normalized=match.name, confidence=1.0),
        ),
        rationale=match.reason,
    )


def database_plan(text: str, match: DatabaseMatch) -> Plan:
    if match.change:
        request_args: dict[str, Any] = {"database": match.name}
        if match.sql:
            request_args["sql"] = match.sql
        else:
            request_args["request"] = text.strip()[:2000]
        return Plan(
            steps=(
                PlanStep(
                    index=0,
                    description=f"Write and check the change for {match.name}",
                    tool_name="db.prepare_change",
                    arguments=request_args,
                ),
                PlanStep(
                    index=1,
                    description=f"Run the change on {match.name} after you approve it",
                    tool_name="db.change",
                    arguments={"database": match.name, "sql": "${0.sql}"},
                    depends_on=(0,),
                ),
            ),
            summary=f"Change data in {match.name}, with your approval.",
        )
    arguments: dict[str, Any] = {"database": match.name}
    if match.sql:
        arguments["sql"] = match.sql
    else:
        arguments["question"] = text.strip()[:2000]
    return Plan(
        steps=(
            PlanStep(
                index=0,
                description=f"Look this up in {match.name}",
                tool_name="db.query",
                arguments=arguments,
            ),
        ),
        summary=f"Answer from {match.name}.",
    )


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


def _typed_sql(text: str) -> str | None:
    fenced = _BACKTICK_RE.search(text)
    if fenced and _SQL_START_RE.match(fenced.group(1)):
        return fenced.group(1).strip().rstrip(";")
    run = _RUN_SQL_RE.match(text)
    if run and _SQL_START_RE.match(run.group("sql")):
        return run.group("sql").strip().rstrip(";")
    if _SQL_START_RE.match(text) and re.search(r"\b(from|into|set)\b", text, re.I):
        return text.strip().rstrip(";")
    return None


def _variants(name: str) -> set[str]:
    base = name.lower().strip()
    return {base, base.replace("_", " "), base.replace("-", " "), base.replace(".", " ")}


def _named(lowered: str, catalog: Sequence[dict[str, Any]]) -> str | None:
    for entry in sorted(catalog, key=lambda e: -len(str(e.get("name", "")))):
        name = str(entry.get("name") or "")
        for variant in _variants(name):
            if variant and re.search(rf"(?<![\w]){re.escape(variant)}(?![\w])", lowered):
                return name
    return None


#: Everyday words for common table names ("what did I spend" -> expenses).
_SYNONYMS: dict[str, tuple[str, ...]] = {
    "expense": ("spend", "spent", "spending", "expenditure"),
    "order": ("ordered", "purchase", "purchases", "bought"),
    "customer": ("client", "clients", "buyer", "buyers"),
    "product": ("item", "items"),
    "sale": ("sold", "selling"),
    "employee": ("staff", "colleague", "colleagues"),
    "invoice": ("bill", "bills", "billed"),
    "payment": ("paid", "pay"),
    "stock": ("inventory", "in stock", "out of stock"),
    "transaction": ("transactions",),
}


def _table_forms(table: str) -> set[str]:
    base = table.lower()
    forms = {base, base.replace("_", " ")}
    for form in list(forms):
        if form.endswith("ies"):
            forms.add(form[:-3] + "y")
        elif form.endswith("s"):
            forms.add(form[:-1])
        else:
            forms.add(form + "s")
    for form in list(forms):
        forms.update(_SYNONYMS.get(form, ()))
    return {f for f in forms if len(f) >= 3}


def _table_hits(lowered: str, catalog: Sequence[dict[str, Any]]) -> dict[str, set[str]]:
    hits: dict[str, set[str]] = {}
    for entry in catalog:
        name = str(entry.get("name") or "")
        for table in entry.get("tables") or []:
            for form in _table_forms(str(table)):
                if re.search(rf"(?<![\w]){re.escape(form)}(?![\w])", lowered):
                    hits.setdefault(name, set()).add(str(table))
                    break
    return hits


def _best_table_match(hits: dict[str, set[str]]) -> str | None:
    if not hits:
        return None
    ranked = sorted(hits.items(), key=lambda item: (-len(item[1]), item[0].lower()))
    return ranked[0][0]


def _only(catalog: Sequence[dict[str, Any]]) -> str | None:
    return str(catalog[0].get("name")) if len(catalog) == 1 else None


def _table_in_sql(sql: str, catalog: Sequence[dict[str, Any]]) -> str | None:
    lowered = sql.lower()
    for entry in catalog:
        for table in entry.get("tables") or []:
            if re.search(rf"\b{re.escape(str(table).lower())}\b", lowered):
                return str(entry.get("name"))
    return None
