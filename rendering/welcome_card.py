"""
rendering/welcome_card.py

900×340 welcome banner — stats-card background, Ubuntu font.
"""

from __future__ import annotations

import io
import random
from functools import lru_cache

import numpy as np
from PIL import Image, ImageDraw, ImageFont

from rendering.stats_card import (
    _THEMES, _scatter_weapons, _background_gradient, SIZE,
)

W, H = 900, 340
_C = _THEMES["green"]

_PAL_WORDS = [
    "bro",
    "homie",
    "champ",
    "legend",
    "king",
    "goat",
    "menace",
    "chief",
    "boss",
    "dawg",
    "blud",
    "broski",
    "mate",
    "lad",
    "dude",
    "fella"
]

_UBUNTU_BOLD   = "/usr/share/fonts/truetype/ubuntu/Ubuntu-B.ttf"
_UBUNTU_MEDIUM = "/usr/share/fonts/truetype/ubuntu/Ubuntu-M.ttf"
_UBUNTU_LIGHT  = "/usr/share/fonts/truetype/ubuntu/Ubuntu-L.ttf"


@lru_cache(maxsize=None)
def _font(path: str, size: int) -> ImageFont.FreeTypeFont:
    try:
        return ImageFont.truetype(path, size)
    except OSError:
        return ImageFont.load_default(size=size)


def _tw(text: str, fnt: ImageFont.FreeTypeFont) -> int:
    b = ImageDraw.Draw(Image.new("RGB", (1, 1))).textbbox((0, 0), text, font=fnt)
    return b[2] - b[0]


def _th(text: str, fnt: ImageFont.FreeTypeFont) -> int:
    b = ImageDraw.Draw(Image.new("RGB", (1, 1))).textbbox((0, 0), text, font=fnt)
    return b[3] - b[1]


def _circle_mask(size: int) -> Image.Image:
    mask = Image.new("L", (size, size), 0)
    ImageDraw.Draw(mask).ellipse((0, 0, size - 1, size - 1), fill=255)
    return mask


def _build_background() -> Image.Image:
    c    = _C
    arr  = np.full((SIZE, SIZE, 3), c["BG_DARK"], dtype=np.uint8)
    grid = np.array(c["GRID"], dtype=np.uint8)
    for i in range(0, SIZE, 64):
        arr[i, :] = grid
        arr[:, i] = grid
    img = Image.fromarray(arr, "RGB")
    _background_gradient(img, c)
    if c.get("WEAPON_TINT"):
        _scatter_weapons(img, *c["WEAPON_TINT"])
    x0 = (SIZE - W) // 2
    return img.crop((x0, 0, x0 + W, H))


def render_welcome_card(
    avatar_bytes: bytes,
    display_name: str,
    member_number: int,
) -> bytes:
    c   = _C
    img = _build_background()

    # ── Fonts ─────────────────────────────────────────────────────────────────
    fnt_welcome = _font(_UBUNTU_BOLD,   46)
    fnt_sub     = _font(_UBUNTU_MEDIUM, 18)
    fnt_badge   = _font(_UBUNTU_BOLD,   15)
    fnt_water   = _font(_UBUNTU_LIGHT,  12)

    draw = ImageDraw.Draw(img, "RGBA")

    # ── Avatar ────────────────────────────────────────────────────────────────
    AVATAR_D   = 120
    BORDER_GAP = 8
    BORDER_W   = 6
    outer_r    = AVATAR_D // 2 + BORDER_GAP + BORDER_W

    cx = W // 2
    cy = 108

    draw.ellipse(
        (cx - outer_r, cy - outer_r, cx + outer_r, cy + outer_r),
        fill=c["ACCENT"],
    )
    gap_r = AVATAR_D // 2 + BORDER_GAP
    draw.ellipse(
        (cx - gap_r, cy - gap_r, cx + gap_r, cy + gap_r),
        fill=c["PANEL_BG"],
    )

    raw = Image.open(io.BytesIO(avatar_bytes)).convert("RGBA")
    raw = raw.resize((AVATAR_D, AVATAR_D), Image.LANCZOS)
    raw.putalpha(_circle_mask(AVATAR_D))
    img.paste(raw, (cx - AVATAR_D // 2, cy - AVATAR_D // 2), raw)

    draw = ImageDraw.Draw(img)

    # ── Text block ────────────────────────────────────────────────────────────
    safe_name = display_name if len(display_name) <= 30 else display_name[:29] + "…"
    welcome = f"welcome @{safe_name}"
    sub_txt = f"to Syrnyk Stats, {random.choice(_PAL_WORDS)}"

    text_top = cy + outer_r + 14

    # Welcome line
    draw.text(
        (cx - _tw(welcome, fnt_welcome) // 2, text_top),
        welcome, font=fnt_welcome, fill=c["TEXT_HI"],
    )
    # Sub line
    draw.text(
        (cx - _tw(sub_txt, fnt_sub) // 2, text_top + _th(welcome, fnt_welcome) + 4),
        sub_txt, font=fnt_sub, fill=c["TEXT_MID"],
    )

    # ── Member counter badge ──────────────────────────────────────────────────
    badge_txt  = f"member #{member_number:,}"
    bpad_x, bpad_y = 12, 5
    bw = _tw(badge_txt, fnt_badge) + bpad_x * 2
    bh = _th(badge_txt, fnt_badge) + bpad_y * 2
    bx = 16
    by = H - 16 - bh

    draw.rounded_rectangle(
        (bx, by, bx + bw, by + bh), radius=6,
        fill=c["PANEL_MID"], outline=c["ACCENT"], width=1,
    )
    draw.text(
        (bx + bpad_x, by + bpad_y),
        badge_txt, font=fnt_badge, fill=c["ACCENT"],
    )

    # ── Watermark ─────────────────────────────────────────────────────────────
    wm = "cwazy stats bot"
    draw.text(
        (W - _tw(wm, fnt_water) - 12, H - 16),
        wm, font=fnt_water, fill=c["TEXT_LOW"],
    )

    buf = io.BytesIO()
    img.save(buf, "PNG", optimize=True)
    return buf.getvalue()
