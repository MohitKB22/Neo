#!/usr/bin/env python3
"""Render the PRIVIA app icon and the menu-bar icons.

The repository ships no binary assets, so icons are drawn from code at build
time. The mark is a "P" built from a stem and a ring, with a small blue core:
your space, with the intelligence inside it.

Usage:
    python scripts/make_icons.py

Writes ``apps/desktop/assets/``: ``icon.png`` (1024 px, which electron-builder
turns into .icns and .ico), ``trayTemplate.png`` and ``trayTemplate@2x.png``
(the macOS menu bar, drawn in black so macOS can tint it), and ``tray.png``
(Windows and Linux). Requires Pillow (``pip install pillow``).
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

from PIL import Image, ImageDraw

ROOT = Path(__file__).resolve().parents[1]
DESKTOP = ROOT / "apps" / "desktop"
ASSETS = DESKTOP / "assets"
SOURCE = ASSETS / "icon.png"

SIZE = 1024
SCALE = 4  # draw large, then downsample for clean anti-aliased edges

SURFACE = (13, 14, 16, 255)  # #0D0E10
BORDER = (48, 48, 52, 255)  # #303034
INK = (244, 244, 245, 255)  # #F4F4F5
CORE = (46, 98, 186, 255)  # #2E62BA, the theme's brand blue


def render() -> Image.Image:
    s = SCALE
    canvas = Image.new("RGBA", (SIZE * s, SIZE * s), (0, 0, 0, 0))
    draw = ImageDraw.Draw(canvas)

    # Rounded square on the macOS icon grid (824px content in a 1024px canvas).
    inset, radius = 100 * s, 186 * s
    box = (inset, inset, SIZE * s - inset, SIZE * s - inset)
    draw.rounded_rectangle(box, radius=radius, fill=SURFACE, outline=BORDER, width=6 * s)

    # The bowl of the P: a ring.
    cx, cy, outer, stroke = 528 * s, 420 * s, 190 * s, 64 * s
    draw.ellipse((cx - outer, cy - outer, cx + outer, cy + outer), outline=INK, width=stroke)

    # The stem overlaps the ring's left band so the two read as one stroke.
    left = cx - outer
    draw.rounded_rectangle(
        (left, cy - outer + stroke // 2, left + stroke, 800 * s), radius=stroke // 2, fill=INK
    )

    # The core.
    core = 62 * s
    draw.ellipse((cx - core, cy - core, cx + core, cy + core), fill=CORE)

    return canvas.resize((SIZE, SIZE), Image.Resampling.LANCZOS)


def tray(size: int, ink: tuple[int, int, int, int], core: bool) -> Image.Image:
    """The mark alone, no tile, for the menu bar and the system tray."""
    s = SCALE
    canvas = Image.new("RGBA", (size * s, size * s), (0, 0, 0, 0))
    draw = ImageDraw.Draw(canvas)
    unit = size * s / 1024
    cx, cy, outer, stroke = 560 * unit, 390 * unit, 300 * unit, 110 * unit
    draw.ellipse((cx - outer, cy - outer, cx + outer, cy + outer), outline=ink, width=int(stroke))
    left = cx - outer
    draw.rounded_rectangle(
        (left, cy - outer + stroke / 2, left + stroke, 980 * unit),
        radius=int(stroke / 2),
        fill=ink,
    )
    dot = 95 * unit
    draw.ellipse((cx - dot, cy - dot, cx + dot, cy + dot), fill=CORE if core else ink)
    return canvas.resize((size, size), Image.Resampling.LANCZOS)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.parse_args(argv)

    ASSETS.mkdir(parents=True, exist_ok=True)
    render().save(SOURCE)
    black = (0, 0, 0, 255)
    tray(16, black, core=False).save(ASSETS / "trayTemplate.png")
    tray(32, black, core=False).save(ASSETS / "trayTemplate@2x.png")
    tray(32, INK, core=True).save(ASSETS / "tray.png")
    for name in ("icon.png", "trayTemplate.png", "trayTemplate@2x.png", "tray.png"):
        print(f"wrote {(ASSETS / name).relative_to(ROOT)}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
