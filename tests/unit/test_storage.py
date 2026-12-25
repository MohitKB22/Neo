"""Migrations and repositories."""

from __future__ import annotations

from pathlib import Path

import pytest

from privia_shared.domain import AuditEvent
from privia_shared.enums import MessageRole, PermissionGrantState, Scope
from privia_shared.errors import ConfigurationError, NotFoundError
from privia_shared.ids import audit_id, utcnow
from privia_shared.permissions import PermissionGrant
from privia_storage.engine import Database, json_dumps, json_loads
from privia_storage.migrator import current_version, discover, migrate, reset
from privia_storage.repositories import Repositories


def test_migrations_are_ordered_and_unique() -> None:
    migrations = discover()
    versions = [m.version for m in migrations]
    assert versions == sorted(versions)
    assert len(set(versions)) == len(versions)


def test_migrate_is_idempotent(tmp_path: Path) -> None:
    db = Database(f"sqlite:///{tmp_path}/m.db")
    first = migrate(db)
    assert first
    assert migrate(db) == []
    assert current_version(db) == len(first)
    db.dispose()


def test_every_required_table_exists(database: Database) -> None:
    tables = set(database.table_names())
    required = {
        "users",
        "sessions",
        "messages",
        "runs",
        "tool_calls",
        "tool_results",
        "permissions",
        "memories",
        "memory_vectors",
        "notes",
        "email_drafts",
        "integrations",
        "audit_events",
        "settings",
        "confirmations",
        "schema_migrations",
    }
    assert required <= tables


def test_editing_an_applied_migration_is_detected(tmp_path: Path) -> None:
    migrations_dir = tmp_path / "migrations"
    migrations_dir.mkdir()
    target = migrations_dir / "0001_initial.sql"
    target.write_text("CREATE TABLE t (id TEXT PRIMARY KEY);")
    db = Database(f"sqlite:///{tmp_path}/x.db")
    migrate(db, migrations_dir)
    target.write_text("CREATE TABLE t (id TEXT PRIMARY KEY, extra TEXT);")
    with pytest.raises(ConfigurationError, match="modified after it was applied"):
        migrate(db, migrations_dir)
    db.dispose()


# Every migration that has shipped, with the checksum installed databases have
# recorded for it. Editing a shipped file, even a comment, stops every existing
# installation from starting (Neo 2.1.0 did this). Add new migrations instead,
# and add each one here once it ships.
SHIPPED_MIGRATIONS = {
    1: "ae47ab75235319d36575c2d4d18e19b1783d69366d1569e56951affc0de75f16",
    2: "9e4a51f0227c8cfee8bfb05333c6e7bbf6ab173838252479eb2c996e0dabe1f5",
    3: "94a12fbb9b47f2881bdaa0b0b9e3d561b439a5b77d41b5d885ffc90d9fcdc685",
    4: "7e9ee11c22001636bebb948bc4224a773510a530c9d1922cced151f1f065242f",
    # Neo 2.2.0: your databases, files given to Neo, memory.
    5: "cd26d06811f9bb8e1407ed706b56c35ddf6a2fbf5195b6f042695cc9294634e7",
    6: "d58f9aaa1f429a41df060c376b5cd0e041cb836b4b268cbf7d84bdd21054c643",
    7: "1003c387df048ef14c8fcea4150aae3d45260a0bf9e6e4104a61af3e5bab489a",
}
NEO_2_1_0_INITIAL = "79d79e4c0de21c8234d9bc7928bf366a33f3b60617a0cf51090aadcbe510bede"


def test_shipped_migrations_are_unchanged() -> None:
    current = {m.version: m.checksum for m in discover()}
    for version, checksum in SHIPPED_MIGRATIONS.items():
        assert current.get(version) == checksum, (
            f"Migration {version:04d} differs from the file that shipped. Restore it and "
            "put the change in a new migration."
        )


def _record_checksum(db: Database, version: int, checksum: str) -> None:
    db.execute(
        "UPDATE schema_migrations SET checksum = :c WHERE version = :v",
        {"c": checksum, "v": version},
    )


def test_database_from_earlier_releases_still_opens(tmp_path: Path) -> None:
    """A database set up by PRIVIA 2.0.1 (the shipped checksums) migrates cleanly."""
    db = Database(f"sqlite:///{tmp_path}/old.db")
    migrate(db)
    for version, checksum in SHIPPED_MIGRATIONS.items():
        _record_checksum(db, version, checksum)
    assert migrate(db) == []
    db.dispose()


def test_database_set_up_by_neo_2_1_0_is_accepted_and_repaired(tmp_path: Path) -> None:
    db = Database(f"sqlite:///{tmp_path}/neo210.db")
    migrate(db)
    _record_checksum(db, 1, NEO_2_1_0_INITIAL)
    assert migrate(db) == []
    recorded = db.scalar("SELECT checksum FROM schema_migrations WHERE version = 1")
    assert recorded == SHIPPED_MIGRATIONS[1]
    db.dispose()


def test_equivalent_checksum_is_only_accepted_for_its_own_migration(tmp_path: Path) -> None:
    db = Database(f"sqlite:///{tmp_path}/other.db")
    migrate(db)
    _record_checksum(db, 2, NEO_2_1_0_INITIAL)
    with pytest.raises(ConfigurationError, match="0002_notes_fts_triggers was modified"):
        migrate(db)
    db.dispose()


def test_bad_migration_filename_is_rejected(tmp_path: Path) -> None:
    migrations_dir = tmp_path / "migrations"
    migrations_dir.mkdir()
    (migrations_dir / "oops.sql").write_text("SELECT 1;")
    with pytest.raises(ConfigurationError, match="NNNN_description"):
        discover(migrations_dir)


def test_trigger_bodies_survive_statement_splitting(database: Database) -> None:
    """FTS triggers contain semicolons; a naive split would corrupt them."""
    triggers = database.fetch_all(
        "SELECT name FROM sqlite_master WHERE type='trigger' ORDER BY name"
    )
    assert {t["name"] for t in triggers} == {
        "notes_ai",
        "notes_ad",
        "notes_au",
        "notebook_chunks_ai",
        "notebook_chunks_ad",
    }


def test_foreign_keys_are_enforced(database: Database) -> None:
    import sqlalchemy

    with pytest.raises(sqlalchemy.exc.IntegrityError):
        database.execute(
            "INSERT INTO messages (id, session_id, role, content, created_at) "
            "VALUES ('m1', 'nonexistent', 'user', 'x', '2026-01-01T00:00:00')"
        )


def test_reset_drops_everything(tmp_path: Path) -> None:
    db = Database(f"sqlite:///{tmp_path}/r.db")
    migrate(db)
    reset(db)
    assert db.table_names() == []
    db.dispose()


def test_session_and_message_round_trip(repositories: Repositories) -> None:
    session_id = repositories.sessions.create("Test conversation")
    repositories.messages.add(session_id, MessageRole.USER, "hello")
    repositories.messages.add(session_id, MessageRole.ASSISTANT, "hi")
    history = repositories.messages.history(session_id)
    assert [m["role"] for m in history] == ["user", "assistant"]
    assert repositories.messages.count(session_id) == 2
    repositories.sessions.rename(session_id, "Renamed")
    assert repositories.sessions.get(session_id)["title"] == "Renamed"


def test_message_history_is_chronological_within_the_same_timestamp(
    repositories: Repositories,
) -> None:
    session_id = repositories.sessions.create()
    for index in range(10):
        repositories.messages.add(session_id, MessageRole.USER, f"m{index}")
    contents = [m["content"] for m in repositories.messages.history(session_id)]
    assert contents == [f"m{i}" for i in range(10)]


def test_notes_full_text_search(repositories: Repositories) -> None:
    repositories.notes.create("Interview preparation", "STAR method and system design")
    repositories.notes.create("Grocery list", "milk, bread")
    assert [n.title for n in repositories.notes.search("interview")] == ["Interview preparation"]
    assert [n.title for n in repositories.notes.search("system design")] == [
        "Interview preparation"
    ]
    assert repositories.notes.search("nothingmatches") == []


def test_note_search_cannot_be_injected_with_fts_syntax(repositories: Repositories) -> None:
    repositories.notes.create("Safe", "content")
    for hostile in ['" OR NEAR(', "a*)(", '"" OR 1=1 --', "*"]:
        repositories.notes.search(hostile)


def test_note_update_and_delete(repositories: Repositories) -> None:
    note = repositories.notes.create("Title", "Body")
    updated = repositories.notes.update(note.id, title="New title", tags=["a"])
    assert updated.title == "New title"
    assert updated.tags == ("a",)
    assert repositories.notes.delete(note.id)
    assert not repositories.notes.delete(note.id)
    with pytest.raises(NotFoundError):
        repositories.notes.update(note.id, title="x")


def test_permission_upsert_is_idempotent(repositories: Repositories) -> None:
    for resources in (("/a",), ("/a", "/b")):
        repositories.permissions.upsert(
            PermissionGrant(
                scope=Scope.FILES_READ,
                state=PermissionGrantState.GRANTED,
                resources=resources,
                granted_at=utcnow(),
            )
        )
    grants = repositories.permissions.list()
    files_read = [g for g in grants if g.scope is Scope.FILES_READ]
    assert len(files_read) == 1
    assert files_read[0].resources == ("/a", "/b")


# --- data left by removed features (memory, email drafts, notebooks) --------

NOW = "2026-12-01T00:00:00+00:00"


def _seed_retired(database: Database) -> None:
    database.execute(
        "INSERT INTO memories (id, kind, content, created_at, updated_at) "
        "VALUES ('mem_1', 'fact', 'Likes espresso', :now, :now)",
        {"now": NOW},
    )
    database.execute(
        "INSERT INTO memory_vectors (memory_id, model, dim, vector_blob, created_at) "
        "VALUES ('mem_1', 'm', 1, :blob, :now)",
        {"blob": b"\x00\x00\x80?", "now": NOW},
    )
    database.execute(
        "INSERT INTO email_drafts (id, subject, body, created_at, updated_at) "
        "VALUES ('draft_1', 'Q3', 'Body', :now, :now)",
        {"now": NOW},
    )
    database.execute(
        "INSERT INTO notebooks (id, title, created_at, updated_at) "
        "VALUES ('nb_1', 'Research', :now, :now)",
        {"now": NOW},
    )


def test_retired_data_is_counted_only_when_present(
    repositories: Repositories, database: Database
) -> None:
    assert repositories.retired.counts() == {}
    _seed_retired(database)
    # Memory came back in 2.2, so its rows are no longer retired data.
    assert repositories.retired.counts() == {"email_drafts": 1, "notebooks": 1}


def test_retired_data_exports_without_vectors(
    repositories: Repositories, database: Database
) -> None:
    _seed_retired(database)
    exported = repositories.retired.export()
    assert "memories" not in exported
    assert exported["email_drafts"][0]["subject"] == "Q3"
    assert exported["notebooks"][0]["title"] == "Research"
    assert "memory_vectors" not in exported
    assert not any(
        isinstance(v, bytes) for rows in exported.values() for r in rows for v in r.values()
    )


def test_retired_data_purge_erases_everything(
    repositories: Repositories, database: Database
) -> None:
    _seed_retired(database)
    assert repositories.retired.purge() == {"email_drafts": 1, "notebooks": 1}
    assert repositories.retired.counts() == {}
    # Memories stay: they are live again and erased from Settings, Memory.
    assert database.scalar("SELECT COUNT(*) FROM memories") == 1
    assert repositories.memories.delete_all() == 1
    assert database.scalar("SELECT COUNT(*) FROM memory_vectors") == 0


def test_grants_for_removed_scopes_are_not_loaded(
    repositories: Repositories, database: Database
) -> None:
    database.execute(
        "INSERT INTO permissions (id, scope, state, created_at, updated_at) "
        "VALUES ('perm_old', 'email:send', 'granted', :now, :now)",
        {"now": NOW},
    )
    repositories.permissions.upsert(
        PermissionGrant(scope=Scope.NOTES_READ, state=PermissionGrantState.GRANTED)
    )
    assert [g.scope for g in repositories.permissions.list()] == [Scope.NOTES_READ]


def test_audit_query_filters(repositories: Repositories) -> None:
    for index in range(5):
        repositories.audit.append(
            AuditEvent(
                id=audit_id(),
                timestamp=utcnow(),
                action="tool.invoked" if index % 2 else "tool.failed",
                run_id="run_a" if index < 3 else "run_b",
            )
        )
    assert repositories.audit.count() == 5
    assert len(repositories.audit.query(action="tool.invoked")) == 2
    assert len(repositories.audit.query(run_id="run_a")) == 3
    assert len(repositories.audit.query(limit=2)) == 2


def test_settings_repository(repositories: Repositories) -> None:
    repositories.settings.set("flag", True)
    repositories.settings.set("count", 42)
    assert repositories.settings.get("flag") is True
    assert repositories.settings.get("missing", "default") == "default"
    assert repositories.settings.all()["count"] == 42
    repositories.settings.delete("flag")
    assert repositories.settings.get("flag") is None


def test_json_helpers_are_deterministic() -> None:
    assert json_dumps({"b": 1, "a": 2}) == '{"a":2,"b":1}'
    assert json_loads("not json", {"fallback": True}) == {"fallback": True}
    assert json_loads(None, []) == []


def test_cascade_delete_removes_messages(repositories: Repositories) -> None:
    session_id = repositories.sessions.create()
    repositories.messages.add(session_id, MessageRole.USER, "x")
    repositories.sessions.delete(session_id)
    assert repositories.messages.count(session_id) == 0
