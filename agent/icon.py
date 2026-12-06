"""Draws the Wisp icon with Pillow, so no image files need to ship with the app."""

from __future__ import annotations

import math

from PIL import Image, ImageDraw

BG = (27, 34, 51, 255)
INK = (138, 166, 255, 255)
DIM = (138, 166, 255, 150)
DOT_GREEN = (95, 211, 154, 255)


def make_icon(size: int = 256, status_dot: tuple | None = None) -> Image.Image:
    """Returns the icon as an RGBA image. status_dot adds a small colored badge."""
    scale = 4  # draw large, then downsample for smooth edges
    s = size * scale
    img = Image.new("RGBA", (s, s), (0, 0, 0, 0))
    d = ImageDraw.Draw(img)
    d.rounded_rectangle((0, 0, s - 1, s - 1), radius=s // 4, fill=BG)

    # A curl of smoke: a spiral whose stroke thins towards its tip.
    cx, cy = s * 0.56, s * 0.54
    turns = 1.35
    steps = 220
    pts = []
    for i in range(steps + 1):
        t = i / steps
        angle = math.pi * 1.05 + t * turns * 2 * math.pi
        radius = s * (0.36 - 0.27 * t)
        pts.append((cx + radius * math.cos(angle), cy + radius * math.sin(angle), t))
    for (x1, y1, t), (x2, y2, _) in zip(pts, pts[1:]):
        width = s * (0.095 - 0.055 * t)
        d.line((x1, y1, x2, y2), fill=INK, width=round(width))
        r = width / 2
        d.ellipse((x2 - r, y2 - r, x2 + r, y2 + r), fill=INK)
    x0, y0, _ = pts[0]
    r = s * 0.095 / 2
    d.ellipse((x0 - r, y0 - r, x0 + r, y0 + r), fill=INK)
    r = s * 0.045
    d.ellipse((s * 0.22 - r, s * 0.24 - r, s * 0.22 + r, s * 0.24 + r), fill=DIM)

    if status_dot:
        r = s * 0.17
        cx, cy = s - r - s * 0.03, s - r - s * 0.03
        d.ellipse((cx - r - s * 0.03, cy - r - s * 0.03, cx + r + s * 0.03, cy + r + s * 0.03), fill=BG)
        d.ellipse((cx - r, cy - r, cx + r, cy + r), fill=status_dot)

    return img.resize((size, size), Image.LANCZOS)


def save_ico(path: str) -> None:
    make_icon(256).save(path, sizes=[(16, 16), (24, 24), (32, 32), (48, 48), (64, 64), (128, 128), (256, 256)])


if __name__ == "__main__":
    import sys

    save_ico(sys.argv[1] if len(sys.argv) > 1 else "wisp.ico")
