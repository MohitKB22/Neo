"""Open installed apps and documents on the person's computer.

This is deliberately narrow. PRIVIA can start an app that is *installed* (found
in the system's own application folders, never an arbitrary executable path)
and open a *document* in the app the system already uses for it. It never runs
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

#: Documents PRIVIA may open. Anything that can run code is absent on purpose.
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


@dataclass(frozen=True)
class InstalledApp:
    name: str
    #: The .app bundle, Start-menu shortcut or .desktop file the system provides.
    target: str


Spawner = Callable[[Sequence[str]], None]


def _spawn(argv: Sequence[str]) -> None:
    """Start a fixed program with fixed arguments, detached, without a shell."""
    # argv[0] is an absolute path from shutil.which; the rest are fixed flags and
    # a path PRIVIA validated. There is no shell to interpret anything.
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
        spawn: Spawner = _spawn,
        which: Callable[[str], str | None] = shutil.which,
    ) -> None:
        self.platform = platform
        self.home = home or Path.home()
        self.app_dirs = list(app_dirs) if app_dirs is not None else _app_dirs(platform, self.home)
        self._spawn = spawn
        self._which = which

    # -- discovery -----------------------------------------------------------------

    def installed_apps(self) -> list[InstalledApp]:
        found: dict[str, InstalledApp] = {}
        for directory in self.app_dirs:
            if not directory.is_dir():
                continue
            for app in self._scan(directory):
                found.setdefault(app.name.casefold(), app)
                if len(found) >= MAX_APPS:
                    break
        return sorted(found.values(), key=lambda a: a.name.casefold())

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
        """The best match for ``name``, or None and a few close names."""
        wanted = " ".join(name.casefold().split())
        apps = self.installed_apps()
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
                f"'{name}' is not available on this computer, so PRIVIA cannot open things here."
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
                f"PRIVIA only opens documents, images and media, not '{path.suffix or 'this'}' "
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
        super().__init__(platform="test", app_dirs=[], spawn=self._record, which=lambda n: n)
        self.apps = list(apps)
        self.opened: list[str] = []

    def _record(self, argv: Sequence[str]) -> None:
        self.opened.append(" ".join(argv))

    def installed_apps(self) -> list[InstalledApp]:
        return sorted(self.apps, key=lambda a: a.name.casefold())

    def open_app(self, app: InstalledApp) -> None:
        self.opened.append(f"app:{app.name}")

    def open_document(self, path: Path) -> None:
        self.check_document(path)
        self.opened.append(f"document:{path}")
