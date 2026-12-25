"""Files given to Neo: Neo's own copies, readable by tools, deletable by the user."""

from __future__ import annotations

import os
import stat
from pathlib import Path
from typing import Any

import pytest

from privia_integrations.desktop import RecordingLauncher
from privia_security.paths import PathGuard
from privia_shared.enums import MessageRole
from privia_shared.errors import PathNotAllowedError
from privia_shared.ids import new_id
from privia_shared.tools import ToolCall, ToolResult


def _upload(client: Any, *files: tuple[str, bytes, str]) -> list[dict[str, Any]]:
    response = client.post(
        "/api/v1/uploads",
        files=[("files", (name, data, kind)) for name, data, kind in files],
    )
    assert response.status_code == 200, response.text
    return response.json()["uploads"]


# -- the path guard ------------------------------------------------------------


def test_a_read_only_root_can_be_read_but_never_written(tmp_path: Path) -> None:
    uploads = tmp_path / "uploads"
    (uploads / "upl_1").mkdir(parents=True)
    copy = uploads / "upl_1" / "report.txt"
    copy.write_text("hi")
    guard = PathGuard([], read_only_roots=[uploads])

    assert guard.check(copy).allowed  # even with no allowed folders at all
    refused = guard.check(copy, write=True)
    assert not refused.allowed
    assert "can only be read" in refused.reason
    with pytest.raises(PathNotAllowedError):
        guard.resolve(uploads / "upl_1" / "new.txt", write=True)
    # Not an allowed folder: it is never listed as one.
    assert guard.roots == ()
    assert not guard.check(tmp_path / "elsewhere.txt").allowed


def test_allowed_folders_still_allow_writes(tmp_path: Path, workspace: Path) -> None:
    guard = PathGuard([workspace], read_only_roots=[tmp_path / "uploads"])
    assert guard.check(workspace / "a.txt", write=True).allowed


# -- the API -------------------------------------------------------------------


def test_upload_list_open_and_delete(api_client: Any, settings: Any) -> None:
    added = _upload(
        api_client,
        ("Q3 report.pdf", b"%PDF-1.4 fake", "application/pdf"),
        ("notes.txt", b"remember the milk", "text/plain"),
    )
    assert [a["name"] for a in added] == ["Q3 report.pdf", "notes.txt"]
    uploads_dir = settings.data_dir / "uploads"
    for item in added:
        path = Path(item["path"])
        assert path.parent.parent == uploads_dir
        assert path.read_bytes() in (b"%PDF-1.4 fake", b"remember the milk")
        if os.name != "nt":  # Windows has no owner-only permission bits.
            assert stat.S_IMODE(path.stat().st_mode) == 0o600

    listing = api_client.get("/api/v1/uploads").json()
    assert {u["name"] for u in listing["uploads"]} == {"Q3 report.pdf", "notes.txt"}
    assert listing["total_bytes"] == len(b"%PDF-1.4 fake") + len(b"remember the milk")
    assert all(u["conversations"] == 0 and not u["missing"] for u in listing["uploads"])

    pdf = next(a for a in added if a["name"].endswith(".pdf"))
    opened = api_client.post(f"/api/v1/uploads/{pdf['id']}/open")
    assert opened.status_code == 200, opened.text
    launcher = api_client.container.providers.desktop
    assert isinstance(launcher, RecordingLauncher)
    assert launcher.opened == [f"document:{pdf['path']}"]

    deleted = api_client.delete(f"/api/v1/uploads/{pdf['id']}")
    assert deleted.status_code == 200, deleted.text
    assert not Path(pdf["path"]).exists()
    assert not Path(pdf["path"]).parent.exists()
    assert [u["name"] for u in api_client.get("/api/v1/uploads").json()["uploads"]] == ["notes.txt"]
    assert api_client.delete(f"/api/v1/uploads/{pdf['id']}").status_code == 404

    actions = [e["action"] for e in api_client.get("/api/v1/audit?limit=50").json()["events"]]
    assert "upload.added" in actions and "upload.deleted" in actions


def test_names_cannot_escape_the_uploads_folder(api_client: Any, settings: Any) -> None:
    (item,) = _upload(api_client, ("../../../etc/evil.txt", b"x", "text/plain"))
    path = Path(item["path"])
    assert path.name == "evil.txt"
    assert path.parent.parent == settings.data_dir / "uploads"


def test_files_above_the_limit_are_refused(api_client: Any) -> None:
    store = api_client.container.providers.uploads
    store.max_bytes = 10
    response = api_client.post(
        "/api/v1/uploads", files=[("files", ("big.bin", b"x" * 11, "application/octet-stream"))]
    )
    assert response.status_code == 413
    assert api_client.get("/api/v1/uploads").json()["uploads"] == []


def test_deleting_forgets_what_tools_read_but_keeps_the_conversation(api_client: Any) -> None:
    (item,) = _upload(api_client, ("salary.txt", b"secret numbers", "text/plain"))
    repos = api_client.container.repositories
    session_id = repos.sessions.create(title="Read my file")
    repos.messages.add(
        session_id, MessageRole.USER, f"Summarise this\n\nAttached file: {item['path']}"
    )
    run_id = new_id("run")
    repos.db.execute(
        "INSERT INTO runs (id, session_id, request_id, input_text, created_at) "
        "VALUES (:id, :sid, 'req', 'Summarise this', '2026-12-25T00:00:00+00:00')",
        {"id": run_id, "sid": session_id},
    )
    call = ToolCall(tool_name="files.read", arguments={"path": item["path"]})
    repos.tool_calls.record_call(run_id, session_id, call)
    repos.tool_calls.record_result(
        run_id,
        ToolResult(call_id=call.id, tool_name="files.read", success=True, data={"text": "secret"}),
    )
    assert api_client.get("/api/v1/uploads").json()["uploads"][0]["conversations"] == 1

    result = api_client.delete(f"/api/v1/uploads/{item['id']}").json()["deleted"]
    assert result["conversations"] == 1
    assert result["reads_forgotten"] == 1
    stored = repos.db.fetch_one(
        "SELECT data_json FROM tool_results WHERE call_id = :c", {"c": call.id}
    )
    assert stored is not None and stored["data_json"] is None
    messages = repos.messages.history(session_id)
    assert any("Attached file:" in m["content"] for m in messages)


def test_delete_all_needs_confirmation_and_purge_covers_uploads(api_client: Any) -> None:
    _upload(api_client, ("a.txt", b"a", "text/plain"), ("b.txt", b"b", "text/plain"))
    assert api_client.delete("/api/v1/uploads").status_code == 400
    assert len(api_client.get("/api/v1/uploads").json()["uploads"]) == 2
    assert api_client.delete("/api/v1/uploads?confirm=all").json() == {"deleted": 2}
    assert api_client.get("/api/v1/uploads").json()["uploads"] == []

    _upload(api_client, ("c.txt", b"c", "text/plain"))
    kept = api_client.post("/api/v1/privacy/purge?conversations=true").json()
    assert "uploads" not in kept["deleted"]
    assert len(api_client.get("/api/v1/uploads").json()["uploads"]) == 1
    purged = api_client.post("/api/v1/privacy/purge?uploads=true").json()
    assert purged["deleted"]["uploads"] == 1
    assert api_client.get("/api/v1/uploads").json()["uploads"] == []


def test_export_lists_uploads_without_contents(api_client: Any) -> None:
    _upload(api_client, ("diary.txt", b"dear diary", "text/plain"))
    export = api_client.get("/api/v1/privacy/export").json()
    assert export["uploads"][0]["name"] == "diary.txt"
    assert "dear diary" not in str(export)


# -- the tools -----------------------------------------------------------------


async def test_tools_read_a_given_file_but_cannot_delete_it(api_client: Any) -> None:
    (item,) = _upload(api_client, ("todo.txt", b"buy milk", "text/plain"))
    files = api_client.container.providers.files
    read = await files.read(Path(item["path"]))
    assert "buy milk" in read.text
    with pytest.raises(PathNotAllowedError):
        await files.delete(Path(item["path"]))
    assert api_client.get("/api/v1/uploads").json()["uploads"][0]["missing"] is False


def test_replies_and_titles_name_the_file_not_neos_copy(api_client: Any) -> None:
    from privia_llm.providers.heuristic import _shown

    copy = "/Users/me/.privia/uploads/upl_01ABC/Q3 notes.txt"
    assert _shown(copy, "the document") == "Q3 notes.txt"
    assert _shown("/Users/me/Documents/plan.txt", "x") == "/Users/me/Documents/plan.txt"

    (item,) = _upload(api_client, ("plan.txt", b"Ship on Friday.", "text/plain"))
    response = api_client.post(
        "/api/v1/chat", json={"message": f"Summarise this\n\nAttached file: {item['path']}"}
    )
    assert response.status_code == 200, response.text
    sessions = api_client.get("/api/v1/sessions").json()["sessions"]
    assert sessions[0]["title"] == "Summarise this"
