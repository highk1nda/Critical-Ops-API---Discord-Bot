"""
rendering/boost_card.py

Static "Why boost the server?" promotional card — cached bytes.
"""
from __future__ import annotations

from functools import lru_cache
from io import BytesIO

import numpy as np
from PIL import Image, ImageDraw, ImageFont

from rendering.stats_card import _THEMES

W, H = 920, 520


def _rr(draw: ImageDraw.ImageDraw, xy, radius: int,
        fill=None, outline=None, width: int = 1) -> None:
    draw.rounded_rectangle(xy, radius=radius, fill=fill, outline=outline, width=width)


@lru_cache(maxsize=1)
def get_boost_card_bytes() -> bytes:
    c = _THEMES["green"]

    # ── Canvas + subtle grid ──────────────────────────────────────────────────
    arr  = np.full((H, W, 3), c["BG_DARK"], dtype=np.uint8)
    grid = np.array(c["GRID"], dtype=np.uint8)
    for i in range(0, W, 64):
        arr[:, i] = grid
    for i in range(0, H, 64):
        arr[i, :] = grid
    img  = Image.fromarray(arr, "RGB")
    draw = ImageDraw.Draw(img, "RGBA")

    fnt_title   = ImageFont.load_default(size=34)
    fnt_label   = ImageFont.load_default(size=13)
    fnt_benefit = ImageFont.load_default(size=21)
    fnt_sub     = ImageFont.load_default(size=14)
    fnt_footer  = ImageFont.load_default(size=12)

    # ── Header panel ──────────────────────────────────────────────────────────
    _rr(draw, (24, 20, W - 24, 106), 16,
        fill=c["PANEL_BG"], outline=c["PANEL_EDGE"], width=2)

    draw.text((46, 32), "BOOST", font=fnt_label, fill=c["TEXT_LOW"])
    draw.text((46, 50), "Why boost the server?", font=fnt_title, fill=c["ACCENT"])

    # ── Benefits panel ────────────────────────────────────────────────────────
    _rr(draw, (24, 122, W - 24, H - 24), 16,
        fill=c["PANEL_MID"], outline=c["PANEL_EDGE"], width=2)

    benefits = [
        ("Double crosshair slots",
         "from 8  →  16 saved codes — twice the storage"),
        ("Easy Syrnyk server setup",
         "get the bot running in your own server, stress-free"),
        ("Personal tag on your stats card",
         "custom label shown on /syr — yours to choose"),
        ("Sneak peeks",
         "early access to new features and YouTube videos"),
        ("Exclusive Booster role",
         "special recognition in the server, because you earned it"),
    ]

    y = 140
    for title, subtitle in benefits:
        # Accent left-border marker
        _rr(draw, (42, y + 2, 48, y + fnt_benefit.size + 2), 3, fill=c["ACCENT"])

        draw.text((62, y),      title,    font=fnt_benefit, fill=c["TEXT_HI"])
        draw.text((62, y + 26), subtitle, font=fnt_sub,     fill=c["TEXT_MID"])
        y += 68

    # ── Footer ────────────────────────────────────────────────────────────────
    footer = "syrnyk stats  ·  boost to unlock perks"
    bb     = draw.textbbox((0, 0), footer, font=fnt_footer)
    draw.text((W - (bb[2] - bb[0]) - 32, H - 34),
              footer, font=fnt_footer, fill=c["TEXT_LOW"])

    buf = BytesIO()
    img.save(buf, "PNG", optimize=True)
    return buf.getvalue()
