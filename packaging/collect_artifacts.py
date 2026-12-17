#!/usr/bin/env python3
"""Copy the installers electron-builder produced into ``release/`` under stable names.

    python packaging/collect_artifacts.py --label macos-arm64

Names follow ``PRIVIA-<version>-<label>.<ext>``, for example
``PRIVIA-2.0.0-windows-x64-setup.exe``. Stable names let the website and the
README link to a file without knowing electron-builder's internal naming.
"""

from __future__ import annotations

import argparse
import json
import shutil
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
DESKTOP = ROOT / "apps" / "desktop"
BUILT = DESKTOP / "release-build"
OUT = ROOT / "release"

# kind -> (glob in release-build, suffix in the published name)
KINDS = {
    "dmg": ("*.dmg", ".dmg"),
    "deb": ("*.deb", ".deb"),
    "rpm": ("*.rpm", ".rpm"),
    "appimage": ("*.AppImage", ".AppImage"),
    "msi": ("*.msi", ".msi"),
    "nsis": ("*Setup*.exe", "-setup.exe"),
}


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--label", required=True, help="e.g. macos-arm64, linux-x64, windows-x64")
    parser.add_argument("--from", dest="source", type=Path, default=BUILT)
    args = parser.parse_args(argv)

    version = json.loads((DESKTOP / "package.json").read_text(encoding="utf-8"))["version"]
    OUT.mkdir(exist_ok=True)
    copied = 0
    for pattern, suffix in KINDS.values():
        matches = sorted(args.source.glob(pattern))
        if matches:
            destination = OUT / f"PRIVIA-{version}-{args.label}{suffix}"
            shutil.copy2(matches[-1], destination)
            print(f"{destination.name}  ({destination.stat().st_size / 1_048_576:.1f} MB)")
            copied += 1
    if not copied:
        print("No installers were found. Did electron-builder succeed?", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
