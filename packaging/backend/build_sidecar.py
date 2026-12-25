#!/usr/bin/env python3
"""Build the backend for the desktop app.

The Electron shell starts
``apps/desktop/resources/backend/privia-backend/privia-backend[.exe]``
(packaged into the app's resources by electron-builder). This script freezes the
backend with PyInstaller for the machine it runs on and copies the result there.

It is a folder (``--onedir``), not one file. A one-file build unpacks Python and
every library into a new temporary folder on each launch, and macOS checks each
of those freshly written libraries again before loading it: seconds on every
start. The folder build loads them in place, so Neo opens quickly.

Usage (from the repository root, inside the project's virtualenv):

    pip install -e ".[keychain]" pyinstaller
    python packaging/backend/build_sidecar.py
"""

from __future__ import annotations

import argparse
import shutil
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
ENTRY = Path(__file__).with_name("privia_backend.py")
BINARIES = ROOT / "apps" / "desktop" / "resources" / "backend"
WORK = ROOT / "build" / "sidecar"

# Source roots of the monorepo packages (mirrors [tool.pytest.ini_options]
# pythonpath). Passing them explicitly means the build does not depend on how,
# or whether, the project was pip-installed: editable installs use an import
# hook that PyInstaller's analysis cannot follow.
SOURCE_ROOTS = [
    "packages/shared-types",
    "packages/security",
    "packages/storage",
    "packages/observability",
    "packages/tool-runtime",
    "packages/agent-core",
    "services/llm",
    "services/speech",
    "services/integrations",
    "apps/api",
]

# Imported dynamically, so PyInstaller cannot see them by analysis alone.
COLLECT_SUBMODULES = [
    "uvicorn",
    "privia_api",
    "privia_tools",
    "privia_integrations",
    "privia_llm",
    "privia_speech",
    "keyring",
    # uvicorn picks its WebSocket implementation at run time, and the voice
    # agent's Gemini Live client imports websockets.asyncio lazily.
    "websockets",
    # Feed parsing (news headlines).
    "defusedxml",
    # Your databases: SQLAlchemy loads the drivers by name, and sqlglot loads
    # each SQL dialect on first use.
    "pg8000",
    "scramp",
    "pymysql",
    "sqlglot",
]
# The SQL migrations, and certifi's CA bundle (privia_shared.tls).
COLLECT_DATA = ["privia_storage", "certifi"]
# Heavy optional extras that the desktop build does not ship.
EXCLUDE = ["faster_whisper", "ctranslate2", "torch", "chromadb", "tkinter", "pytest"]


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Build the Neo backend executable")
    parser.parse_args(argv)
    suffix = ".exe" if sys.platform == "win32" else ""

    command = [
        sys.executable,
        "-m",
        "PyInstaller",
        "--noconfirm",
        "--clean",
        "--onedir",
        "--name",
        "privia-backend",
        "--distpath",
        str(WORK / "dist"),
        "--workpath",
        str(WORK / "work"),
        "--specpath",
        str(WORK),
    ]
    for root in SOURCE_ROOTS:
        command += ["--paths", str(ROOT / root)]
    for module in COLLECT_SUBMODULES:
        command += ["--collect-submodules", module]
    for package in COLLECT_DATA:
        command += ["--collect-data", package]
    for module in EXCLUDE:
        command += ["--exclude-module", module]
    command.append(str(ENTRY))

    print("building the backend for", sys.platform)
    subprocess.run(command, check=True, cwd=ROOT)

    built = WORK / "dist" / "privia-backend"
    BINARIES.mkdir(parents=True, exist_ok=True)
    folder = BINARIES / "privia-backend"
    # Clear the previous build, including a one-file executable of that name.
    for old in (folder, BINARIES / f"privia-backend{suffix}"):
        if old.is_dir() and not old.is_symlink():
            shutil.rmtree(old)
        elif old.exists() or old.is_symlink():
            old.unlink()
    # Keep PyInstaller's symlinks as links: copying them as files breaks the
    # macOS code signature of the bundled Python.
    shutil.copytree(built, folder, symlinks=True)
    executable = folder / f"privia-backend{suffix}"
    size = sum(f.stat().st_size for f in folder.rglob("*") if f.is_file() and not f.is_symlink())
    print(f"backend ready: {executable.relative_to(ROOT)} (folder {size:,} bytes)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
