"""News feeds, opening apps and documents, and system performance."""

from __future__ import annotations

from pathlib import Path

import pytest

from privia_integrations.desktop import DesktopLauncher, InstalledApp, RecordingLauncher
from privia_integrations.news import DEFAULT_FEEDS, merge_items, parse_feed
from privia_integrations.news.feeds import FeedError
from privia_security.policy import PermissionEngine
from privia_shared.enums import Scope
from privia_shared.errors import ToolError
from privia_shared.tools import ToolCall
from privia_tools.context import ToolContext
from privia_tools.runtime import ToolRuntime
from privia_tools.tools import news as news_tools
from privia_tools.tools.desktop import performance_snapshot

RSS = """<?xml version="1.0"?>
<rss version="2.0"><channel><title>World</title>
<item><title>Older &amp; calmer</title><link>https://example.com/a</link>
<pubDate>Tue, 15 Dec 2026 09:00:00 +0000</pubDate>
<description>&lt;p&gt;Some &lt;b&gt;bold&lt;/b&gt; text&lt;/p&gt;</description></item>
<item><title>Newest story</title><link>https://example.com/b?utm=1</link>
<pubDate>Wed, 16 Dec 2026 10:30:00 +0000</pubDate></item>
<item><title>Script link</title><link>javascript:alert(1)</link></item>
<item><title></title><link>https://example.com/empty</link></item>
</channel></rss>"""

ATOM = """<?xml version="1.0" encoding="utf-8"?>
<feed xmlns="http://www.w3.org/2005/Atom"><title>Tech</title>
<entry><title>An Atom entry</title>
<link rel="alternate" href="https://tech.example.org/post"/>
<updated>2026-12-16T11:00:00Z</updated><summary>Short summary</summary></entry>
</feed>"""

ENTITY_BOMB = """<?xml version="1.0"?>
<!DOCTYPE lolz [<!ENTITY lol "lol"><!ENTITY lol2 "&lol;&lol;&lol;&lol;">]>
<rss><channel><item><title>&lol2;</title><link>https://x.example</link></item></channel></rss>"""

EXTERNAL_ENTITY = """<?xml version="1.0"?>
<!DOCTYPE r [<!ENTITY xxe SYSTEM "file:///etc/passwd">]>
<rss><channel><item><title>&xxe;</title><link>https://x.example</link></item></channel></rss>"""


# -- feed parsing -------------------------------------------------------------------


def test_rss_items_are_cleaned_and_unsafe_links_dropped() -> None:
    items = parse_feed(RSS, source="Example", topic="world")
    assert [i.title for i in items] == ["Older & calmer", "Newest story"]
    assert items[0].summary == "Some bold text"
    assert items[0].published is not None and items[0].published.tzinfo is not None
    assert all(i.url.startswith("https://") for i in items)


def test_atom_entries_are_read() -> None:
    [item] = parse_feed(ATOM, source="Tech", topic="technology")
    assert item.url == "https://tech.example.org/post"
    assert item.published is not None and item.published.hour == 11


@pytest.mark.parametrize("document", [ENTITY_BOMB, EXTERNAL_ENTITY, "<html>not a feed</html>", "{"])
def test_hostile_or_foreign_documents_are_refused(document: str) -> None:
    with pytest.raises(FeedError):
        parse_feed(document, source="Bad")


def test_merged_headlines_are_newest_first_without_duplicates() -> None:
    first = parse_feed(RSS, source="A")
    second = parse_feed(RSS.replace("Older", "Copy of older"), source="B")
    merged = merge_items([first, second], limit=10)
    assert merged[0].title == "Newest story"
    assert len([i for i in merged if i.url.startswith("https://example.com/b")]) == 1


def test_default_feeds_are_https_and_cover_every_topic() -> None:
    assert all(f.url.startswith("https://") for f in DEFAULT_FEEDS)
    assert {f.topic for f in DEFAULT_FEEDS} == {"world", "technology", "india"}


# -- the news tool ------------------------------------------------------------------


@pytest.fixture(autouse=True)
def _fresh_news_cache():
    news_tools.clear_cache()
    yield
    news_tools.clear_cache()


async def test_headlines_need_web_permission(
    runtime: ToolRuntime, context: ToolContext, permissions: PermissionEngine
) -> None:
    result = await runtime.execute(ToolCall(tool_name="news.headlines"), context)
    assert not result.success
    assert result.error_code == "TOOL_PERMISSION_DENIED"


async def test_headlines_merge_feeds_and_report_missing_ones(
    runtime: ToolRuntime, context: ToolContext, permissions: PermissionEngine
) -> None:
    permissions.grant(Scope.BROWSER_READ)
    world = next(f for f in DEFAULT_FEEDS if f.topic == "world")
    context.providers.browser.feeds = {world.url: RSS}  # type: ignore[attr-defined]
    result = await runtime.execute(
        ToolCall(tool_name="news.headlines", arguments={"topic": "all", "limit": 5}), context
    )
    assert result.success, result.error
    data = result.data
    assert data["headlines"][0]["title"] == "Newest story"
    assert data["headlines"][0]["source"] == world.name
    assert world.name not in data["unavailable_sources"]
    assert len(data["unavailable_sources"]) == len(DEFAULT_FEEDS) - 1
    assert data["untrusted"] is True


async def test_headlines_fail_clearly_when_no_feed_is_reachable(
    runtime: ToolRuntime, context: ToolContext, permissions: PermissionEngine
) -> None:
    permissions.grant(Scope.BROWSER_READ)
    result = await runtime.execute(ToolCall(tool_name="news.headlines"), context)
    assert not result.success
    assert "internet" in (result.error or "")


async def test_headlines_respect_a_domain_narrowed_web_grant(
    runtime: ToolRuntime, context: ToolContext, permissions: PermissionEngine
) -> None:
    permissions.grant(Scope.BROWSER_READ, resources=["example.com"])
    result = await runtime.execute(ToolCall(tool_name="news.headlines"), context)
    assert not result.success
    assert result.error_code == "TOOL_PERMISSION_DENIED"


# -- opening apps and documents ---------------------------------------------------------


def _launcher(context: ToolContext) -> RecordingLauncher:
    launcher = context.providers.desktop
    assert isinstance(launcher, RecordingLauncher)
    launcher.apps = [
        InstalledApp("Calculator", "/Applications/Calculator.app"),
        InstalledApp("Calendar", "/Applications/Calendar.app"),
        InstalledApp("Visual Studio Code", "/Applications/Visual Studio Code.app"),
    ]
    return launcher


async def test_opening_an_app_needs_its_own_permission(
    runtime: ToolRuntime, context: ToolContext
) -> None:
    _launcher(context)
    result = await runtime.execute(
        ToolCall(tool_name="apps.open", arguments={"name": "Calculator"}), context
    )
    assert result.error_code == "TOOL_PERMISSION_DENIED"
    assert context.providers.desktop.opened == []  # type: ignore[attr-defined]


async def test_an_installed_app_opens_by_name(
    runtime: ToolRuntime, context: ToolContext, permissions: PermissionEngine
) -> None:
    launcher = _launcher(context)
    permissions.grant(Scope.DESKTOP_OPEN)
    result = await runtime.execute(
        ToolCall(tool_name="apps.open", arguments={"name": "visual studio"}), context
    )
    assert result.success, result.error
    assert launcher.opened == ["app:Visual Studio Code"]


async def test_an_ambiguous_or_unknown_app_is_not_guessed(
    runtime: ToolRuntime, context: ToolContext, permissions: PermissionEngine
) -> None:
    launcher = _launcher(context)
    permissions.grant(Scope.DESKTOP_OPEN)
    result = await runtime.execute(
        ToolCall(tool_name="apps.open", arguments={"name": "Cal"}), context
    )
    assert not result.success
    assert result.metadata["suggestions"] == ["Calculator", "Calendar"]
    result = await runtime.execute(
        ToolCall(tool_name="apps.open", arguments={"name": "/bin/sh -c rm"}), context
    )
    assert not result.success
    assert launcher.opened == []


async def test_documents_open_only_inside_allowed_folders(
    runtime: ToolRuntime,
    context: ToolContext,
    permissions: PermissionEngine,
    workspace: Path,
    outside_dir: Path,
) -> None:
    launcher = _launcher(context)
    permissions.grant(Scope.DESKTOP_OPEN)
    permissions.grant(Scope.FILES_READ, resources=[str(workspace)])
    inside = workspace / "project_report.md"
    result = await runtime.execute(
        ToolCall(tool_name="files.open", arguments={"path": str(inside)}), context
    )
    assert result.success, result.error
    assert launcher.opened == [f"document:{inside.resolve()}"]

    result = await runtime.execute(
        ToolCall(tool_name="files.open", arguments={"path": str(outside_dir / "secret.txt")}),
        context,
    )
    assert not result.success
    assert len(launcher.opened) == 1


async def test_scripts_are_never_opened(
    runtime: ToolRuntime, context: ToolContext, permissions: PermissionEngine, workspace: Path
) -> None:
    launcher = _launcher(context)
    permissions.grant(Scope.DESKTOP_OPEN)
    permissions.grant(Scope.FILES_READ, resources=[str(workspace)])
    script = workspace / "projects" / "analytics" / "main.py"
    result = await runtime.execute(
        ToolCall(tool_name="files.open", arguments={"path": str(script)}), context
    )
    assert not result.success
    assert launcher.opened == []


def test_mac_apps_are_found_and_opened_without_a_shell(tmp_path: Path) -> None:
    apps = tmp_path / "Applications"
    (apps / "Notes.app").mkdir(parents=True)
    (apps / "Safari.app").mkdir()
    (apps / "readme.txt").write_text("x")
    calls: list[list[str]] = []
    launcher = DesktopLauncher(
        platform="darwin",
        app_dirs=[apps],
        loose_app_dirs=[],
        spawn=lambda argv: calls.append(list(argv)),
        which=lambda name: f"/usr/bin/{name}",
    )
    assert [a.name for a in launcher.installed_apps()] == ["Notes", "Safari"]
    app, _ = launcher.find_app("notes")
    assert app is not None
    launcher.open_app(app)
    assert calls == [["/usr/bin/open", "-a", str(apps / "Notes.app")]]


def _mac_launcher(tmp_path: Path, calls: list[list[str]]) -> tuple[DesktopLauncher, Path, Path]:
    apps = tmp_path / "Applications"
    downloads = tmp_path / "Downloads"
    desktop = tmp_path / "Desktop"
    for folder in (apps, downloads, desktop):
        folder.mkdir()
    launcher = DesktopLauncher(
        platform="darwin",
        app_dirs=[apps],
        loose_app_dirs=[downloads, desktop],
        spawn=lambda argv: calls.append(list(argv)),
        which=lambda name: f"/usr/bin/{name}",
    )
    return launcher, apps, downloads


def test_a_mac_app_left_in_downloads_still_opens(tmp_path: Path) -> None:
    calls: list[list[str]] = []
    launcher, _apps, downloads = _mac_launcher(tmp_path, calls)
    code = downloads / "Visual Studio Code.app"
    code.mkdir()
    (downloads / "notes.txt").write_text("x")
    for short in ("vs code", "VS Code", "vscode", "Visual Studio Code"):
        app, _ = launcher.find_app(short)
        assert app is not None and app.target == str(code), short
    launcher.open_app(app)
    assert calls == [["/usr/bin/open", "-a", str(code)]]


def test_an_unzipped_download_one_folder_down_is_found(tmp_path: Path) -> None:
    launcher, _apps, downloads = _mac_launcher(tmp_path, [])
    unzipped = downloads / "VSCode-darwin-arm64" / "Visual Studio Code.app"
    unzipped.mkdir(parents=True)
    (downloads / "VSCode-darwin-arm64" / "deeper" / "Hidden.app").mkdir(parents=True)
    app, _ = launcher.find_app("vs code")
    assert app is not None and app.target == str(unzipped)
    assert launcher.find_app("hidden")[0] is None


def test_an_installed_copy_wins_and_downloads_are_not_read_for_it(tmp_path: Path) -> None:
    launcher, apps, downloads = _mac_launcher(tmp_path, [])
    (apps / "Visual Studio Code.app").mkdir()
    (downloads / "Visual Studio Code.app").mkdir()
    loose_reads: list[Path] = []
    original = launcher._scan_loose

    def counting(directory: Path):  # type: ignore[no-untyped-def]
        loose_reads.append(directory)
        return original(directory)

    launcher._scan_loose = counting  # type: ignore[method-assign]
    app, _ = launcher.find_app("vs code")
    assert app is not None and app.target == str(apps / "Visual Studio Code.app")
    # Reading Downloads can make macOS ask for permission, so it is left alone.
    assert loose_reads == []


def test_linux_desktop_entries_skip_hidden_ones(tmp_path: Path) -> None:
    folder = tmp_path / "applications"
    folder.mkdir()
    (folder / "gedit.desktop").write_text("[Desktop Entry]\nType=Application\nName=Text Editor\n")
    (folder / "hidden.desktop").write_text(
        "[Desktop Entry]\nType=Application\nName=Hidden\nNoDisplay=true\n"
    )
    (folder / "link.desktop").write_text("[Desktop Entry]\nType=Link\nName=A link\n")
    calls: list[list[str]] = []
    launcher = DesktopLauncher(
        platform="linux",
        app_dirs=[folder],
        spawn=lambda argv: calls.append(list(argv)),
        which=lambda name: f"/usr/bin/{name}" if name == "gio" else None,
    )
    assert [a.name for a in launcher.installed_apps()] == ["Text Editor"]
    app, _ = launcher.find_app("text editor")
    assert app is not None
    launcher.open_app(app)
    assert calls == [["/usr/bin/gio", "launch", str(folder / "gedit.desktop")]]


def test_document_types_exclude_anything_executable(tmp_path: Path) -> None:
    for name in ("run.sh", "setup.exe", "page.html", "shortcut.lnk", "disk.dmg"):
        path = tmp_path / name
        path.write_text("x")
        with pytest.raises(ToolError):
            DesktopLauncher.check_document(path)


def test_performance_snapshot_is_plain_numbers(tmp_path: Path) -> None:
    snapshot = performance_snapshot(tmp_path)
    assert 0 <= snapshot["cpu_percent"] <= 100
    assert 0 < snapshot["memory_percent"] <= 100
    assert snapshot["storage"]["percent"] is None or 0 <= snapshot["storage"]["percent"] <= 100
    assert isinstance(snapshot["network_connected"], bool)
