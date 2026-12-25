"""Recognising questions about the user's own databases."""

from __future__ import annotations

import pytest

from privia_llm.dbrules import database_plan, match_database
from privia_llm.rules import classify

CATALOG = [
    {"name": "shop_db", "tables": ["customers", "orders", "refunds"]},
    {"name": "inventory", "tables": ["products", "stock"]},
    {"name": "expenses", "tables": ["expenses"]},
]


def match(text: str, catalog=CATALOG):
    return match_database(text, catalog, intent=classify(text).intent)


@pytest.mark.parametrize(
    ("text", "database", "change"),
    [
        ("Who were my top 5 customers by revenue last month?", "shop_db", False),
        ("Which products are low on stock?", "inventory", False),
        ("how much did I spend on food this month", "expenses", False),
        ("which clients bought the most?", "shop_db", False),
        ("show orders over 10000", "shop_db", False),
        ("Add today's 450 lunch to my expenses", "expenses", True),
        ("remove the coffee expense from yesterday", "expenses", True),
        ("Mark order 1042 as shipped in shop db", "shop_db", True),
        ("what's in inventory?", "inventory", False),
    ],
)
def test_database_questions(text: str, database: str, change: bool) -> None:
    found = match(text)
    assert found is not None
    assert found.name == database
    assert found.change is change
    assert found.sql is None


@pytest.mark.parametrize(
    ("text", "database", "sql", "change"),
    [
        (
            "run on shop_db: SELECT count(*) FROM orders",
            "shop_db",
            "SELECT count(*) FROM orders",
            False,
        ),
        ("SELECT * FROM products LIMIT 5", "inventory", "SELECT * FROM products LIMIT 5", False),
        (
            "`delete from expenses where id = 3`",
            "expenses",
            "delete from expenses where id = 3",
            True,
        ),
    ],
)
def test_typed_sql(text: str, database: str, sql: str, change: bool) -> None:
    found = match(text)
    assert found is not None
    assert (found.name, found.sql, found.change) == (database, sql, change)


@pytest.mark.parametrize(
    "text",
    [
        "Tell me a joke",
        "What's the weather in Pune?",
        "who is the CEO of Infosys?",
        "what are the latest headlines",
        "search my notes for orders",
        "delete the file ~/Documents/orders.csv",
        "summarize the refunds policy at ~/Documents/refunds.md",
        "Write a note about customers",
    ],
)
def test_other_requests_are_left_alone(text: str) -> None:
    assert match(text) is None


def test_no_databases_no_match() -> None:
    assert match_database("top customers", [], intent=None) is None


def test_the_only_database_answers_database_words() -> None:
    only = [{"name": "shop_db", "tables": ["customers"]}]
    assert match("how many rows are in the database?", only).name == "shop_db"
    assert match("Tell me a joke", only) is None


def test_plans() -> None:
    read = database_plan("top customers", match("top customers by revenue?"))
    assert [s.tool_name for s in read.steps] == ["db.query"]
    assert read.steps[0].arguments == {"database": "shop_db", "question": "top customers"}

    change = database_plan("add lunch to my expenses", match("add lunch to my expenses"))
    assert [s.tool_name for s in change.steps] == ["db.prepare_change", "db.change"]
    assert change.steps[1].arguments == {"database": "expenses", "sql": "${0.sql}"}
    assert change.steps[1].depends_on == (0,)
