"""Open installed apps and documents on the person's computer.

This is deliberately narrow. Neo can start an app that is *installed* (found
in the system's own application folders, never an arbitrary executable path)
and open a *document* in the app the system already uses for it. On a Mac an
app bundle someone downloaded and never moved to Applications counts too: Neo
also looks for ``.app`` bundles in Downloads and on the Desktop. It never runs
a command line, never passes arguments to an app, and never opens a file whose
type could execute code (scripts, installers, shortcuts, disk images, web
pages). Programs start from argument lists, never through a shell.
"""

from __future__ import annotations

import os
import shutil
import subprocess  # nosec B404
import sys
from collections.abc import Callable, Iterable, Sequence
from dataclasses import dataclass
from pathlib import Path

from privia_shared.errors import IntegrationUnavailableError, ToolError

#: Documents Neo may open. Anything that can run code is absent on purpose.
DOCUMENT_TYPES = frozenset(
    {
        ".pdf",
        ".txt",
        ".md",
        ".rtf",
        ".doc",
        ".docx",
        ".odt",
        ".pages",
        ".xls",
        ".xlsx",
        ".ods",
        ".csv",
        ".numbers",
        ".ppt",
        ".pptx",
        ".odp",
        ".key",
        ".png",
        ".jpg",
        ".jpeg",
        ".gif",
        ".webp",
        ".heic",
        ".bmp",
        ".tif",
        ".tiff",
        ".mp3",
        ".m4a",
        ".wav",
        ".flac",
        ".mp4",
        ".mov",
        ".mkv",
        ".epub",
    }
)

MAX_APPS = 2000

#: Short names people use for apps whose real name is longer.
APP_ALIASES = {
    "vs code": "visual studio code",
    "vscode": "visual studio code",
    "vs-code": "visual studio code",
}


@dataclass(frozen=True)
class InstalledApp:
    name: str
    #: The .app bundle, Start-menu shortcut or .desktop file the system provides.
    target: str


Spawner = Callable[[Sequence[str]], None]


def _spawn(argv: Sequence[str]) -> None:
    """Start a fixed program with fixed arguments, detached, without a shell."""
    # argv[0] is an absolute path from shutil.which; the rest are fixed flags and
    # a path Neo validated. There is no shell to interpret anything.
    subprocess.Popen(  # noqa: S603  # nosec B603
        list(argv),
        stdin=subprocess.DEVNULL,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        close_fds=True,
        start_new_session=True,
    )


def _app_dirs(platform: str, home: Path) -> list[Path]:
    if platform == "darwin":
        return [
            Path("/Applications"),
            Path("/Applications/Utilities"),
            Path("/System/Applications"),
            Path("/System/Applications/Utilities"),
            home / "Applications",
        ]
    if platform == "win32":
        dirs = []
        for variable in ("ProgramData", "APPDATA"):
            base = os.environ.get(variable)
            if base:
                dirs.append(Path(base) / "Microsoft" / "Windows" / "Start Menu" / "Programs")
        return dirs
    data_home = Path(os.environ.get("XDG_DATA_HOME") or home / ".local" / "share")
    return [
        data_home / "applications",
        Path("/usr/share/applications"),
        Path("/usr/local/share/applications"),
        Path("/var/lib/flatpak/exports/share/applications"),
        Path("/var/lib/snapd/desktop/applications"),
    ]


def _loose_app_dirs(platform: str, home: Path) -> list[Path]:
    """Folders where a Mac app often stays after it is downloaded."""
    if platform == "darwin":
        return [home / "Downloads", home / "Desktop"]
    return []


def _desktop_entry_name(path: Path) -> str | None:
    """The Name= of a .desktop file, or None if it should not be offered."""
    try:
        text = path.read_text(encoding="utf-8", errors="replace")[:20_000]
    except OSError:
        return None
    name: str | None = None
    in_entry = False
    for line in text.splitlines():
        line = line.strip()
        if line.startswith("["):
            in_entry = line == "[Desktop Entry]"
            continue
        if not in_entry or "=" not in line:
            continue
        key, value = line.split("=", 1)
        key, value = key.strip(), value.strip()
        if key in ("NoDisplay", "Hidden") and value.lower() == "true":
            return None
        if key == "Type" and value != "Application":
            return None
        if key == "Name" and name is None:
            name = value
    return name


class DesktopLauncher:
    """Finds installed apps and opens apps and documents through the OS."""

    def __init__(
        self,
        *,
        platform: str = sys.platform,
        home: Path | None = None,
        app_dirs: Iterable[Path] | None = None,
        loose_app_dirs: Iterable[Path] | None = None,
        spawn: Spawner = _spawn,
        which: Callable[[str], str | None] = shutil.which,
    ) -> None:
        self.platform = platform
        self.home = home or Path.home()
        self.app_dirs = list(app_dirs) if app_dirs is not None else _app_dirs(platform, self.home)
        #: Searched after the application folders, and one folder deep, so a proper
        #: install always wins over a copy left in Downloads.
        self.loose_app_dirs = (
            list(loose_app_dirs)
            if loose_app_dirs is not None
            else _loose_app_dirs(platform, self.home)
        )
        self._spawn = spawn
        self._which = which

    # -- discovery -----------------------------------------------------------------

    def installed_apps(self, *, loose: bool = True) -> list[InstalledApp]:
        """Apps in the application folders, then (``loose``) ones left in Downloads."""
        found: dict[str, InstalledApp] = {}
        scans = [(d, False) for d in self.app_dirs]
        if loose:
            scans += [(d, True) for d in self.loose_app_dirs]
        for directory, loose in scans:
            if not directory.is_dir():
                continue
            apps = self._scan_loose(directory) if loose else self._scan(directory)
            for app in apps:
                found.setdefault(app.name.casefold(), app)
                if len(found) >= MAX_APPS:
                    break
        return sorted(found.values(), key=lambda a: a.name.casefold())

    def _scan_loose(self, directory: Path) -> Iterable[InstalledApp]:
        """``.app`` bundles in a folder or one folder below it (an unzipped download)."""
        if self.platform != "darwin":
            return
        try:
            for path in directory.iterdir():
                if path.name.startswith(".") or not path.is_dir():
                    continue
                if path.suffix == ".app":
                    yield InstalledApp(path.stem, str(path))
                    continue
                try:
                    for inner in path.iterdir():
                        if inner.suffix == ".app" and inner.is_dir():
                            yield InstalledApp(inner.stem, str(inner))
                except OSError:
                    continue
        except OSError:
            return

    def _scan(self, directory: Path) -> Iterable[InstalledApp]:
        try:
            if self.platform == "darwin":
                for path in directory.iterdir():
                    if path.suffix == ".app" and path.is_dir():
                        yield InstalledApp(path.stem, str(path))
            elif self.platform == "win32":
                for path in directory.rglob("*.lnk"):
                    if len(path.relative_to(directory).parts) <= 3:
                        lowered = path.stem.lower()
                        if "uninstall" not in lowered:
                            yield InstalledApp(path.stem, str(path))
            else:
                for path in directory.glob("*.desktop"):
                    name = _desktop_entry_name(path)
                    if name:
                        yield InstalledApp(name, str(path))
        except OSError:
            return

    def find_app(self, name: str) -> tuple[InstalledApp | None, list[str]]:
        """The best match for ``name``, or None and a few close names.

        Downloads and the Desktop are only searched when the application folders
        have no match, because reading them can make macOS ask for permission.
        """
        wanted = " ".join(name.casefold().split())
        wanted = APP_ALIASES.get(wanted, wanted)
        app, close = self._match(wanted, self.installed_apps(loose=False))
        if app is None and self.loose_app_dirs:
            app, loose_close = self._match(wanted, self.installed_apps())
            close = loose_close or close
        return app, close

    @staticmethod
    def _match(wanted: str, apps: list[InstalledApp]) -> tuple[InstalledApp | None, list[str]]:
        exact = [a for a in apps if a.name.casefold() == wanted]
        if exact:
            return exact[0], []
        starts = [a for a in apps if a.name.casefold().startswith(wanted)]
        if len(starts) == 1:
            return starts[0], []
        contains = [a for a in apps if wanted in a.name.casefold()]
        if len(contains) == 1 and not starts:
            return contains[0], []
        candidates = (starts or contains)[:8]
        return None, [a.name for a in candidates]

    # -- opening -------------------------------------------------------------------

    def _tool(self, name: str) -> str:
        found = self._which(name)
        if not found:
            raise IntegrationUnavailableError(
                f"'{name}' is not available on this computer, so Neo cannot open things here."
            )
        return found

    def open_app(self, app: InstalledApp) -> None:
        if self.platform == "darwin":
            self._spawn([self._tool("open"), "-a", app.target])
        elif self.platform == "win32":
            os.startfile(app.target)  # type: ignore[attr-defined]  # noqa: S606  # nosec B606
        else:
            if self._which("gio"):
                self._spawn([self._tool("gio"), "launch", app.target])
            else:
                self._spawn([self._tool("gtk-launch"), Path(app.target).name])

    @staticmethod
    def check_document(path: Path) -> None:
        """Refuse anything that is not an existing document, image or media file."""
        if path.suffix.lower() not in DOCUMENT_TYPES:
            raise ToolError(
                f"Neo only opens documents, images and media, not '{path.suffix or 'this'}' "
                "files.",
                details={"path": str(path)},
            )
        if not path.is_file():
            raise ToolError("That is not a file.", details={"path": str(path)})

    def open_document(self, path: Path) -> None:
        self.check_document(path)
        if self.platform == "darwin":
            self._spawn([self._tool("open"), "--", str(path)])
        elif self.platform == "win32":
            os.startfile(str(path))  # type: ignore[attr-defined]  # noqa: S606  # nosec B606
        else:
            self._spawn([self._tool("xdg-open"), str(path)])


class RecordingLauncher(DesktopLauncher):
    """Offline and test double: remembers what it would have opened."""

    def __init__(self, apps: Iterable[InstalledApp] = ()) -> None:
        super().__init__(
            platform="test", app_dirs=[], loose_app_dirs=[], spawn=self._record, which=lambda n: n
        )
        self.apps = list(apps)
        self.opened: list[str] = []

    def _record(self, argv: Sequence[str]) -> None:
        self.opened.append(" ".join(argv))

    def installed_apps(self, *, loose: bool = True) -> list[InstalledApp]:
        return sorted(self.apps, key=lambda a: a.name.casefold())

    def open_app(self, app: InstalledApp) -> None:
        self.opened.append(f"app:{app.name}")

    def open_document(self, path: Path) -> None:
        self.check_document(path)
        self.opened.append(f"document:{path}")
