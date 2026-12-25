#!/usr/bin/env python3
"""Render the Neo app icon and the menu-bar icons.

The repository ships no binary assets, so icons are drawn from code at build
time. The mark is an "N" drawn in one glowing line, with the core where the
strokes cross and an orbit around it, the same shapes as the app's NeoMark
component (apps/desktop/src/components/NeoMark.tsx) on a 1024-unit grid.

Usage:
    python scripts/make_icons.py

Writes ``apps/desktop/assets/``: ``icon.png`` (1024 px, which electron-builder
turns into .icns and .ico), ``trayTemplate.png`` and ``trayTemplate@2x.png``
(the macOS menu bar, drawn in black so macOS can tint it), and ``tray.png``
(Windows and Linux). Requires Pillow (``pip install pillow``).
"""

from __future__ import annotations

import argparse
import math
import sys
from pathlib import Path

from PIL import Image, ImageChops, ImageDraw, ImageFilter

ROOT = Path(__file__).resolve().parents[1]
DESKTOP = ROOT / "apps" / "desktop"
ASSETS = DESKTOP / "assets"
SOURCE = ASSETS / "icon.png"

SIZE = 1024
SCALE = 4  # draw large, then downsample for clean anti-aliased edges

TILE_TOP = (13, 23, 38)  # #0D1726
TILE_BOTTOM = (3, 6, 11)  # #03060B
ACCENT = (47, 134, 255)  # the theme's --c-accent
HI = (110, 176, 255)  # --c-accent-hi
PALE = (205, 227, 255)  # --c-accent-pale
INK = (244, 244, 245, 255)  # #F4F4F5

#: The N, the orbit (centre, radii, tilt) and the core, in 1024-unit coordinates.
N_POINTS = [(347, 710), (347, 314), (677, 710), (677, 314)]
ORBIT = (512, 512, 354, 115, math.radians(-20))
CORE_RADIUS = 62


def _ellipse(start: float, end: float, unit: float, steps: int = 240) -> list[tuple[float, float]]:
    """Points on the tilted orbit from angle ``start`` to ``end`` (radians)."""
    cx, cy, rx, ry, tilt = ORBIT
    points = []
    for i in range(steps + 1):
        a = start + (end - start) * i / steps
        x, y = rx * math.cos(a), ry * math.sin(a)
        points.append(
            (
                (cx + x * math.cos(tilt) - y * math.sin(tilt)) * unit,
                (cy + x * math.sin(tilt) + y * math.cos(tilt)) * unit,
            )
        )
    return points


def _stroke(
    draw: ImageDraw.ImageDraw,
    points: list[tuple[float, float]],
    width: float,
    fill: tuple[int, int, int, int],
) -> None:
    """A polyline with round joins and round caps."""
    draw.line(points, fill=fill, width=max(1, round(width)), joint="curve")
    r = width / 2
    for x, y in (points[0], points[-1]):
        draw.ellipse((x - r, y - r, x + r, y + r), fill=fill)


def _glow(layer: Image.Image, radius: float) -> Image.Image:
    """The layer over a blurred copy of itself."""
    return Image.alpha_composite(layer.filter(ImageFilter.GaussianBlur(radius)), layer)


def _radial(size: int, inner: tuple[int, int, int], outer: tuple[int, int, int]) -> Image.Image:
    """A disc fading from ``inner`` at the centre to ``outer`` at the edge."""
    ramp = Image.radial_gradient("L").resize((size, size), Image.Resampling.BILINEAR)
    disc = Image.composite(
        Image.new("RGB", (size, size), outer), Image.new("RGB", (size, size), inner), ramp
    )
    mask = Image.new("L", (size, size), 0)
    ImageDraw.Draw(mask).ellipse((0, 0, size - 1, size - 1), fill=255)
    disc.putalpha(mask)
    return disc


def render() -> Image.Image:
    s = SCALE
    full = SIZE * s
    canvas = Image.new("RGBA", (full, full), (0, 0, 0, 0))

    # The tile, on the macOS icon grid (824 px of content in a 1024 px canvas).
    inset, radius = 100 * s, 186 * s
    mask = Image.new("L", (full, full), 0)
    ImageDraw.Draw(mask).rounded_rectangle(
        (inset, inset, full - inset, full - inset), radius=radius, fill=255
    )
    gradient = Image.linear_gradient("L").resize((full, full))
    tile = Image.composite(
        Image.new("RGB", (full, full), TILE_BOTTOM),
        Image.new("RGB", (full, full), TILE_TOP),
        gradient,
    )
    canvas.paste(tile, (0, 0), mask)

    # A soft halo of the theme colour behind the mark.
    halo_size = int(824 * 1.24 * s)
    halo_alpha = ImageChops.invert(Image.radial_gradient("L")).resize((halo_size, halo_size))
    halo_alpha = halo_alpha.point(lambda v: int(v * 0.32))
    halo = Image.new("RGBA", (halo_size, halo_size), (*ACCENT, 0))
    halo.putalpha(halo_alpha)
    halo_layer = Image.new("RGBA", (full, full), (0, 0, 0, 0))
    offset = (full - halo_size) // 2
    halo_layer.paste(halo, (offset, offset), halo)
    halo_layer.putalpha(ImageChops.multiply(halo_layer.getchannel("A"), mask))
    canvas = Image.alpha_composite(canvas, halo_layer)

    # The back of the orbit, dim, behind the N.
    back = Image.new("RGBA", (full, full), (0, 0, 0, 0))
    _stroke(ImageDraw.Draw(back), _ellipse(math.pi, 2 * math.pi, s), 16 * s, (*HI, 102))
    canvas = Image.alpha_composite(canvas, back)

    # The N, glowing.
    n_layer = Image.new("RGBA", (full, full), (0, 0, 0, 0))
    _stroke(ImageDraw.Draw(n_layer), [(x * s, y * s) for x, y in N_POINTS], 56 * s, (*PALE, 255))
    canvas = Image.alpha_composite(canvas, _glow(n_layer, 14 * s))

    # The core: white at the centre, the accent at its edge.
    core_size = 2 * CORE_RADIUS * s
    core = _radial(core_size, (255, 255, 255), ACCENT)
    core_layer = Image.new("RGBA", (full, full), (0, 0, 0, 0))
    corner = 512 * s - core_size // 2
    core_layer.paste(core, (corner, corner), core)
    canvas = Image.alpha_composite(canvas, _glow(core_layer, 14 * s))

    # The front of the orbit, bright, over the N.
    front = Image.new("RGBA", (full, full), (0, 0, 0, 0))
    _stroke(ImageDraw.Draw(front), _ellipse(0, math.pi, s), 22 * s, (*HI, 255))
    canvas = Image.alpha_composite(canvas, _glow(front, 12 * s))

    # A hairline edge so the tile holds its shape on light backgrounds.
    edge = Image.new("RGBA", (full, full), (0, 0, 0, 0))
    ImageDraw.Draw(edge).rounded_rectangle(
        (103 * s, 103 * s, full - 103 * s, full - 103 * s),
        radius=183 * s,
        outline=(*HI, 46),
        width=6 * s,
    )
    canvas = Image.alpha_composite(canvas, edge)

    return canvas.resize((SIZE, SIZE), Image.Resampling.LANCZOS)


def tray(size: int, ink: tuple[int, int, int, int], core: bool) -> Image.Image:
    """The mark alone, no tile, for the menu bar and the system tray.

    Strokes are heavier than on the tile so the N reads at 16 px, and the orbit
    cuts a small gap where it passes in front of the N.
    """
    s = SCALE
    canvas = Image.new("RGBA", (size * s, size * s), (0, 0, 0, 0))
    draw = ImageDraw.Draw(canvas)
    # The tile-less mark spans 150..874 units; map that onto the whole icon.
    unit = size * s / 724

    def place(points: list[tuple[float, float]]) -> list[tuple[float, float]]:
        return [((x / s - 150) * unit, (y / s - 150) * unit) for x, y in points]

    n_points = place([(x * s, y * s) for x, y in N_POINTS])
    _stroke(draw, n_points, 76 * unit, ink)
    if core:
        # In colour the core reads as a dot; in a one-colour template it would blot the N.
        dot = 70 * unit
        centre = (512 - 150) * unit
        draw.ellipse((centre - dot, centre - dot, centre + dot, centre + dot), fill=(*ACCENT, 255))
    front = place(_ellipse(0.12, math.pi - 0.12, s))
    _stroke(draw, front, 100 * unit, (0, 0, 0, 0))  # the gap: ImageDraw writes, it does not blend
    _stroke(draw, front, 42 * unit, ink)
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
