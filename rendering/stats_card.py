"""
rendering/stats_card.py

Generates a 1024×1024 player stats card image using Pillow.
Accepts only pre-parsed data — all calculations are in core/.

Themes
------
Pass  data["theme"] = "green" | "soft"  to select a color palette.
"green" is the default dark-green / orange scheme.
"soft"  is a light earthy scheme (#FCFAEE cream bg / #A5B68D sage panels / #DA8359 terracotta / #ECDFCC beige).

One static template is built and cached per theme at import time.
Glow composites are cached per (score, theme) via lru_cache.

Layout:
  Header  (y=24-148)  : identity left | clan info right
  Main    (y=164-836) : left col (performance + stats) | right col (graphs + smurf)
  Footer  (y=852-1000): KD · Performance Score · Ranked Games
"""

from __future__ import annotations

import logging
import os
import random
from functools import lru_cache

import numpy as np
from PIL import Image, ImageDraw, ImageFilter, ImageFont

from config.thresholds import RANK_TABLE, RankTier, SMURF_RENDER_HIGH, SMURF_RENDER_MID

_log = logging.getLogger(__name__)


def _trunc(text: str, max_chars: int) -> str:
    """Truncate text to max_chars, appending … if trimmed."""
    return text if len(text) <= max_chars else text[:max_chars - 1] + "…"

_FONT_BOLD  = "/usr/share/fonts/truetype/google-fonts/Poppins-Bold.ttf"
_FONT_MED   = "/usr/share/fonts/truetype/google-fonts/Poppins-Medium.ttf"
_FONT_LIGHT = "/usr/share/fonts/truetype/google-fonts/Poppins-Light.ttf"


# ── Card taglines (randomly chosen per render) ───────────────────────────────
_TAGLINES = [
    "Roasted by Syrnyk Stats",
    "Dissected by Syrnyk Stats",
    "Stalked by Syrnyk Stats",
    "Blessed by Syrnyk Stats",
    "Inspected by Syrnyk Stats",
    "Approved by Syrnyk Stats",
    "Measured by Syrnyk Stats",
    "Rated by Syrnyk Stats",
    "Decoded by Syrnyk Stats",
    "Forensic Analysis by Syrnyk Stats",
]


# ── Theme palettes ────────────────────────────────────────────────────────────
# Each theme is a complete color dict used throughout all drawing functions.
# Keys mirror the old module-level constants; GRAD_C1 is the gradient top color,
# GRID is the subtle background grid, BAR_BG is the smurf-bar track color.

_THEMES: dict[str, dict] = {
    "green": {
        "BG_DARK":     (4,    8,   6),    # darkened canvas
        "PANEL_BG":    (14,  22,  16),    # header + footer
        "PANEL_MID":   (20,  32,  23),    # middle content panels — lighter, recedes
        "PANEL_EDGE":  (28,  44,  32),
        "WEAPON_TINT":    ((255, 255, 255), 133),  # white — drawn before panels
        "WEAPON_OVERLAY": None,
        "ACCENT":      (220, 130,  45),
        "ACCENT_GLOW": (220, 130,  45),
        "TEXT_HI":     (232, 242, 234),
        "TEXT_MID":    (128, 158, 132),
        "TEXT_LOW":    (62,   90,  68),
        "GREEN":       (72,  172,  96),
        "RED_C":       (190,  68,  68),
        "GRAPH_GRN":   (55,  140,  75),
        "GRAPH_BG":    (11,   18,  13),
        "GRID":        (8,   13,  10),
        "GRAD_C1":     (18,   32,  20),
        "BAR_BG":      (18,   32,  20),
    },
    # Soft earthy theme — #FCFAEE cream / #A5B68D sage / #ECDFCC beige / #DA8359 terracotta
    #
    # Color-grading principle: #DA8359 (L=0.32) vs #A5B68D (L=0.43) = 1.3:1 — invisible as
    # text on sage. We split accent into two roles:
    #   ACCENT      — deep brick terracotta, L=0.05 → 4.9:1 on sage  (WCAG AA)
    #                 used for all highlighted TEXT (clan tag, KD values, playstyle)
    #   ACCENT_GLOW — #DA8359 exact, used ONLY for graphical elements
    #                 (performance arc, KD bar fills, max-KD reference line)
    "soft": {
        "BG_DARK":      (210, 206, 186),   # darkened warm canvas
        "PANEL_BG":    (165, 182, 141),   # #A5B68D sage green — header & footer
        "PANEL_MID":   (185, 200, 162),   # lighter sage — middle panels recede
        "PANEL_EDGE":  (136, 152, 108),   # deepened sage border
        "WEAPON_TINT":    (( 48,  60,  30), 95),  # drawn before panels — background texture
        "WEAPON_OVERLAY": None,
        "ACCENT":      (105,  45,  15),   # deep brick — 4.9:1 on sage  WCAG AA
        "ACCENT_GLOW": (218, 131,  89),   # #DA8359 — arcs, bars, decorations
        "TEXT_HI":     ( 34,  30,  22),   # warm near-black — 7.6:1 on sage  WCAG AAA
        "TEXT_MID":    ( 64,  55,  42),   # warm dark brown — 5.4:1 on sage  WCAG AA
        "TEXT_LOW":    ( 98,  86,  68),   # muted olive-brown — 3.3:1 on sage
        "GREEN":       ( 40,  78,  18),   # deep forest green — 4.4:1 on sage
        "RED_C":       (175,  55,  55),   # warm deep red
        "GRAPH_GRN":   ( 70, 125,  40),   # bright olive — 3.8:1 on beige (non-text)
        "GRAPH_BG":    (236, 223, 204),   # #ECDFCC warm beige — graph insets
        "GRID":        (200, 196, 176),   # subtle warm grid on darkened cream
        "GRAD_C1":     (236, 223, 204),   # #ECDFCC → fades into #FCFAEE cream
        "BAR_BG":      (216, 204, 180),   # warm beige smurf bar track
    },
}

SIZE = 1024
SCALE = SIZE / 512   # 2.0
FONT_SCALE = 1.0


def _fs(base: int, exp: float = 1.0) -> int:
    return round(base * FONT_SCALE * (SCALE ** exp))


_F_TITLE     = _fs(26)
_F_DISPLAY   = _fs(24)
_F_PERF_NUM  = _fs(22)
_F_BADGE     = _fs(14, 0.95)
_F_VAL_SM    = _fs(11, 0.92)
_F_META      = _fs(10, 0.90)
_F_HDR       = _fs( 9, 0.88)
_F_KEY       = _fs( 9, 0.88)
_F_BAR_PCT   = _fs(10, 0.90)
_F_GRAPH_LBL = _fs( 7, 0.80)
_F_WATER     = _fs( 7, 0.75)


@lru_cache(maxsize=None)
def _load_font(path: str, size: int) -> ImageFont.FreeTypeFont:
    return ImageFont.load_default(size=size)


_FONTS = {
    (p, s): _load_font(p, s)
    for p, s in [
        (_FONT_BOLD,  _F_TITLE),
        (_FONT_BOLD,  _F_DISPLAY),
        (_FONT_BOLD,  _F_PERF_NUM),
        (_FONT_BOLD,  _F_BADGE),
        (_FONT_BOLD,  _F_VAL_SM),
        (_FONT_BOLD,  _F_BAR_PCT),
        (_FONT_MED,   _F_BADGE),
        (_FONT_MED,   _F_META),
        (_FONT_MED,   _F_HDR),
        (_FONT_LIGHT, _F_KEY),
        (_FONT_LIGHT, _F_GRAPH_LBL),
        (_FONT_LIGHT, _F_WATER),
    ]
}


def FB(s: int) -> ImageFont.FreeTypeFont: return _FONTS[(_FONT_BOLD,  s)]
def FM(s: int) -> ImageFont.FreeTypeFont: return _FONTS[(_FONT_MED,   s)]
def FL(s: int) -> ImageFont.FreeTypeFont: return _FONTS[(_FONT_LIGHT, s)]


# ── Rank icons ────────────────────────────────────────────────────────────────

_ASSETS_RANKED  = os.path.join(os.path.dirname(__file__), "..", "assets", "Ranked icons")
_ASSETS_WEAPONS = os.path.join(os.path.dirname(__file__), "..", "assets", "c-ops_mediaKit_weaponSilhouettes")

def _mmr_to_rank_idx(mmr: int) -> int:
    return next(
        (int(tier) for tier in reversed(RankTier) if mmr >= RANK_TABLE[tier].mmr_floor),
        int(RankTier.IRON),
    )


@lru_cache(maxsize=None)
def _load_rank_icon(idx: int, size: int) -> Image.Image:
    path = os.path.join(_ASSETS_RANKED, RANK_TABLE[RankTier(idx)].icon_file)
    return Image.open(path).convert("RGBA").resize((size, size), Image.LANCZOS)


# ── Weapon silhouette scatter ─────────────────────────────────────────────────

@lru_cache(maxsize=1)
def _weapon_icons() -> tuple:
    files = sorted(f for f in os.listdir(_ASSETS_WEAPONS) if f.endswith(".png"))
    return tuple(Image.open(os.path.join(_ASSETS_WEAPONS, f)).convert("RGBA") for f in files)


def _scatter_weapons(img: Image.Image, tint_rgb: tuple, opacity: int) -> None:
    """Stamp weapon silhouettes as a subtle texture across the canvas background.

    Grid layout — 11×11 = 121 icons, outer ring bleeds off all four edges:
    - Grid origin shifted by -(cell_w // 2) so col/row 0 and 10 straddle the canvas edge
    - All icons scaled so longest side = MAX_DIM (60 px) → fits in 60×60 box
    - Rotated bounding box diagonal ≤ 60×√2 ≈ 85 px
    - Cell size = 102 px → 17 px minimum gap; ±8 px jitter stays within that margin
    """
    import random as _rnd
    rng     = _rnd.Random(42)
    icons   = _weapon_icons()
    layer   = Image.new("RGBA", (SIZE, SIZE), (0, 0, 0, 0))
    tr, tg, tb = tint_rgb
    MAX_DIM = 60

    cols, rows = 11, 11
    cell_w  = SIZE // 10    # 102 px — same spacing as before
    cell_h  = SIZE // 10
    origin  = -(cell_w // 2)   # −51 px: outer cells straddle the canvas edges
    jitter  = 8

    for row in range(rows):
        for col in range(cols):
            src = rng.choice(icons).copy()

            if src.width >= src.height:
                w = MAX_DIM
                h = max(1, round(src.height * MAX_DIM / src.width))
            else:
                h = MAX_DIM
                w = max(1, round(src.width  * MAX_DIM / src.height))
            src = src.resize((w, h), Image.LANCZOS)
            src = src.rotate(rng.uniform(-35, 35), expand=True, resample=Image.BICUBIC)

            arr              = np.array(src, dtype=np.uint8)
            colored          = np.zeros_like(arr)
            colored[:, :, 0] = tr
            colored[:, :, 1] = tg
            colored[:, :, 2] = tb
            colored[:, :, 3] = (arr[:, :, 3].astype(np.float32) / 255.0 * opacity).astype(np.uint8)
            tinted = Image.fromarray(colored, "RGBA")

            cx = origin + col * cell_w + cell_w // 2 + rng.randint(-jitter, jitter)
            cy = origin + row * cell_h + cell_h // 2 + rng.randint(-jitter, jitter)
            layer.paste(tinted, (cx - src.width // 2, cy - src.height // 2), tinted)

    img.paste(Image.alpha_composite(img.convert("RGBA"), layer).convert("RGB"), (0, 0))


# ── Text measurement cache ────────────────────────────────────────────────────

_SCRATCH_IMG  = Image.new("RGB", (1, 1))
_SCRATCH_DRAW = ImageDraw.Draw(_SCRATCH_IMG)


@lru_cache(maxsize=2048)
def _tw_c(text: str, fnt: ImageFont.FreeTypeFont) -> int:
    b = _SCRATCH_DRAW.textbbox((0, 0), text, font=fnt)
    return b[2] - b[0]


@lru_cache(maxsize=512)
def _th_c(text: str, fnt: ImageFont.FreeTypeFont) -> int:
    b = _SCRATCH_DRAW.textbbox((0, 0), text, font=fnt)
    return b[3] - b[1]


# ── Drawing primitives ────────────────────────────────────────────────────────

def _tw(draw: ImageDraw.ImageDraw, text: str, fnt: ImageFont.FreeTypeFont) -> int:
    return _tw_c(text, fnt)


def _th(draw: ImageDraw.ImageDraw, text: str, fnt: ImageFont.FreeTypeFont) -> int:
    return _th_c(text, fnt)


def _rr(
    draw: ImageDraw.ImageDraw,
    xy: tuple,
    radius: int,
    fill: tuple | None = None,
    outline: tuple | None = None,
    width: int = 1,
) -> None:
    draw.rounded_rectangle(xy, radius=radius, fill=fill, outline=outline, width=width)


def _cx_text(
    draw: ImageDraw.ImageDraw,
    cx: int, y: int,
    text: str,
    fnt: ImageFont.FreeTypeFont,
    fill: tuple,
) -> None:
    draw.text((cx - _tw_c(text, fnt) // 2, y), text, font=fnt, fill=fill)


def _progress_bar(
    draw: ImageDraw.ImageDraw,
    x: int, y: int, w: int, h: int,
    pct: float,
    color_fill: tuple,
    color_bg: tuple,
    radius: int = 6,
) -> None:
    _rr(draw, (x, y, x + w, y + h), radius, fill=color_bg)
    fill_w = max(int(w * min(pct, 1.0)), radius * 2 if pct > 0.02 else 0)
    if fill_w > 0:
        _rr(draw, (x, y, x + fill_w, y + h), radius, fill=color_fill)


# ── Background gradient ───────────────────────────────────────────────────────

def _background_gradient(img: Image.Image, c: dict) -> None:
    h   = SIZE // 3
    c1  = np.array(c["GRAD_C1"],  dtype=np.float32)
    c2  = np.array(c["BG_DARK"],  dtype=np.float32)

    v   = np.linspace(0.0, 1.0, h, dtype=np.float32)
    rgb = (1.0 - v)[:, None] * c1 + v[:, None] * c2
    rgb = np.tile(rgb[:, np.newaxis, :], (1, SIZE, 1))

    layer           = np.empty((h, SIZE, 4), dtype=np.uint8)
    layer[:, :, :3] = np.clip(rgb, 0, 255).astype(np.uint8)
    layer[:, :,  3] = 255

    grad = Image.fromarray(layer, "RGBA")
    base = img.crop((0, 0, SIZE, h)).convert("RGBA")
    img.paste(Image.alpha_composite(base, grad).convert("RGB"), (0, 0))


# ── Layout constants ──────────────────────────────────────────────────────────

_PERF_CX, _PERF_CY, _PERF_R = 112, 270, 64
_LEFT_RIGHT_X = 442
_R_X0 = 498
_R_X1 = 980
_G_W  = _R_X1 - _R_X0          # 482

_SMURF_COL_W = 156                               # width of each of the 3 smurf-panel columns
_SMURF_COL_G = 7                                 # gap between columns (3*156 + 2*7 = 482 = _G_W)
_SMURF_C1_X  = _R_X0                            # 498 — Smurf Chance column
_SMURF_C2_X  = _SMURF_C1_X + _SMURF_COL_W + _SMURF_COL_G  # 661 — Trust Factor column
_SMURF_C3_X  = _SMURF_C2_X + _SMURF_COL_W + _SMURF_COL_G  # 824 — Tags column
_SMURF_DIV1  = _SMURF_C1_X + _SMURF_COL_W + 3  # 657 — first divider x
_SMURF_DIV2  = _SMURF_C2_X + _SMURF_COL_W + 3  # 820 — second divider x

_STAT_KEYS = ("Kills / Deaths", "Assists", "KD Ratio", "W / L", "Win Rate", "Games", "Average Kills per Game")

# ── Glow composite cache ──────────────────────────────────────────────────────
# Cached per (score, theme). _STATIC_TEMPLATES is populated at module bottom
# before any render call — forward reference is safe.

_GLOW_MARGIN = _PERF_R + 60
_GLOW_X0  = max(_PERF_CX - _GLOW_MARGIN, 0)
_GLOW_Y0  = max(_PERF_CY - _GLOW_MARGIN, 0)
_GLOW_X1  = min(_PERF_CX + _GLOW_MARGIN, SIZE)
_GLOW_Y1  = min(_PERF_CY + _GLOW_MARGIN, SIZE)
_GLOW_CW  = _GLOW_X1 - _GLOW_X0
_GLOW_CH  = _GLOW_Y1 - _GLOW_Y0
_GLOW_LCX = _PERF_CX - _GLOW_X0
_GLOW_LCY = _PERF_CY - _GLOW_Y0


@lru_cache(maxsize=None)
def _get_glow_composite(score: int, theme: str) -> Image.Image | None:
    if score <= 0:
        return None
    c       = _THEMES[theme]
    arc_end = -90 + 360 * (score / 100)
    glow    = Image.new("RGBA", (_GLOW_CW, _GLOW_CH), (0, 0, 0, 0))
    gd      = ImageDraw.Draw(glow)
    for step in range(2, 0, -1):
        alpha = int(30 * (step / 2))
        rr    = _PERF_R + step * 3
        gd.arc((_GLOW_LCX - rr, _GLOW_LCY - rr, _GLOW_LCX + rr, _GLOW_LCY + rr),
               start=-90, end=arc_end, fill=(*c["ACCENT_GLOW"], alpha), width=step * 3)
    glow = glow.filter(ImageFilter.GaussianBlur(radius=4))
    base = _STATIC_TEMPLATES[theme].crop((_GLOW_X0, _GLOW_Y0, _GLOW_X1, _GLOW_Y1)).convert("RGBA")
    return Image.alpha_composite(base, glow).convert("RGB")


# ── Static template builder ───────────────────────────────────────────────────

def _build_static_template(c: dict) -> Image.Image:
    arr  = np.full((SIZE, SIZE, 3), c["BG_DARK"], dtype=np.uint8)
    grid = np.array(c["GRID"], dtype=np.uint8)
    for i in range(0, SIZE, 64):
        arr[i, :] = grid
        arr[:, i] = grid
    img = Image.fromarray(arr, "RGB")
    _background_gradient(img, c)
    if c.get("WEAPON_TINT"):
        _scatter_weapons(img, *c["WEAPON_TINT"])
    draw = ImageDraw.Draw(img, "RGBA")

    # ── Header ───────────────────────────────────────────────────
    _rr(draw, (24, 24, 1000, 148), 16, fill=c["PANEL_BG"], outline=c["PANEL_EDGE"], width=2)
    draw.line([(596, 40), (596, 132)], fill=c["PANEL_EDGE"], width=2)
    draw.line([(796, 40), (796, 132)], fill=c["PANEL_EDGE"], width=2)

    # ── Left: Performance panel ───────────────────────────────────
    _rr(draw, (24, 164, 462, 364), 16, fill=c["PANEL_MID"], outline=c["PANEL_EDGE"], width=2)
    draw.text((44, 176), "PERFORMANCE POINTS", font=FM(_F_HDR), fill=c["TEXT_LOW"])
    draw.ellipse(
        (_PERF_CX - _PERF_R, _PERF_CY - _PERF_R, _PERF_CX + _PERF_R, _PERF_CY + _PERF_R),
        outline=(c["PANEL_MID"][0] + 6, c["PANEL_MID"][1] + 12, c["PANEL_MID"][2] + 6), width=10,
    )

    # ── Left: Current Season panel ────────────────────────────────
    _rr(draw, (24, 380, 462, 598), 16, fill=c["PANEL_MID"], outline=c["PANEL_EDGE"], width=2)
    for i, key in enumerate(_STAT_KEYS):
        draw.text((44, 416 + i * 26), key, font=FL(_F_KEY), fill=c["TEXT_MID"])

    # ── Left: Overall Ranked panel ────────────────────────────────
    _rr(draw, (24, 614, 462, 836), 16, fill=c["PANEL_MID"], outline=c["PANEL_EDGE"], width=2)
    draw.text((44, 626), "OVERALL RANKED", font=FM(_F_HDR), fill=c["TEXT_LOW"])
    for i, key in enumerate(_STAT_KEYS):
        draw.text((44, 660 + i * 24), key, font=FL(_F_KEY), fill=c["TEXT_MID"])

    # ── Right: KD History panel ───────────────────────────────────
    _rr(draw, (478, 164, 1000, 372), 16, fill=c["PANEL_MID"], outline=c["PANEL_EDGE"], width=2)
    draw.text((498, 176), "KD HISTORY", font=FM(_F_HDR), fill=c["TEXT_LOW"])
    _rr(draw, (498, 196, 980, 352), 8, fill=c["GRAPH_BG"])

    # ── Right: Game History panel ─────────────────────────────────
    _rr(draw, (478, 388, 1000, 596), 16, fill=c["PANEL_MID"], outline=c["PANEL_EDGE"], width=2)
    draw.text((498, 400), "GAME HISTORY", font=FM(_F_HDR), fill=c["TEXT_LOW"])
    _rr(draw, (498, 420, 980, 576), 8, fill=c["GRAPH_BG"])

    # ── Right: Casual + Custom panel ──────────────────────────────
    _rr(draw, (478, 612, 1000, 720), 16, fill=c["PANEL_MID"], outline=c["PANEL_EDGE"], width=2)
    draw.text((498, 624), "CASUAL + CUSTOM",  font=FM(_F_HDR), fill=c["TEXT_LOW"])
    draw.text((498, 650), "Total Kills",      font=FL(_F_KEY), fill=c["TEXT_MID"])
    draw.text((498, 674), "Total Deaths",     font=FL(_F_KEY), fill=c["TEXT_MID"])
    draw.text((750, 650), "KD Ratio",         font=FL(_F_KEY), fill=c["TEXT_MID"])

    # ── Right: Smurf Chance panel ─────────────────────────────────
    _rr(draw, (478, 736, 1000, 836), 16, fill=c["PANEL_MID"], outline=c["PANEL_EDGE"], width=2)
    draw.text((_SMURF_C1_X, 748), "SMURF CHANCE",  font=FM(_F_HDR), fill=c["TEXT_LOW"])
    draw.line([(_SMURF_DIV1, 752), (_SMURF_DIV1, 828)], fill=c["PANEL_EDGE"], width=1)
    draw.text((_SMURF_C2_X, 748), "TRUST FACTOR",  font=FM(_F_HDR), fill=c["TEXT_LOW"])
    draw.line([(_SMURF_DIV2, 752), (_SMURF_DIV2, 828)], fill=c["PANEL_EDGE"], width=1)
    draw.text((_SMURF_C3_X, 748), "TAGS",           font=FM(_F_HDR), fill=c["TEXT_LOW"])

    # ── Footer ────────────────────────────────────────────────────
    _rr(draw, (24, 852, 1000, 1000), 16, fill=c["PANEL_BG"], outline=c["PANEL_EDGE"], width=2)
    draw.line([(326, 872), (326, 984)], fill=c["PANEL_EDGE"], width=2)
    draw.line([(698, 872), (698, 984)], fill=c["PANEL_EDGE"], width=2)
    draw.text((44,  874), "KD (ALL RANKED)",      font=FM(_F_HDR), fill=c["TEXT_LOW"])
    _cx_text(draw, 512, 874, "ESTIMATED PLAYTIME", FM(_F_HDR), c["TEXT_LOW"])
    draw.text((714, 874), "RANKED GAMES",          font=FM(_F_HDR), fill=c["TEXT_LOW"])

    # ── Weapon overlay (drawn after panels so icons show across full card) ────────
    if c.get("WEAPON_OVERLAY"):
        _scatter_weapons(img, *c["WEAPON_OVERLAY"])

    # ── Watermark ─────────────────────────────────────────────────
    wm = "cwazy stats bot"
    draw.text((SIZE - _tw_c(wm, FL(_F_WATER)) - 20, SIZE - 20), wm, font=FL(_F_WATER), fill=c["TEXT_LOW"])

    return img.copy()


# Build one static template per theme at import time (thread-safe — runs once).
_STATIC_TEMPLATES: dict[str, Image.Image] = {
    name: _build_static_template(_THEMES[name]) for name in _THEMES
}

# ── Precomputed metric constants ──────────────────────────────────────────────
_GRAPH_LBL_H  = _th_c("0",        FL(_F_GRAPH_LBL))
_STATUS_PFX_W = _tw_c("Status: ", FL(_F_KEY))


# ── Graph helpers ─────────────────────────────────────────────────────────────

def _draw_kd_graph(
    draw: ImageDraw.ImageDraw,
    seasonal_data: list[dict],
    gx: int, gy: int, gw: int, gh: int,
    c: dict,
    accounts_data: list[list[dict]] | None = None,
) -> None:
    if not seasonal_data:
        _cx_text(draw, gx + gw // 2, gy + gh // 2 - 8, "No data", FL(_F_GRAPH_LBL), c["TEXT_LOW"])
        return

    fnt_lbl = FL(_F_GRAPH_LBL)
    lbl_h   = _GRAPH_LBL_H
    y_mgn   = 28
    x_lbl_h = 16
    pad_r   = 4
    plot_x  = gx + y_mgn
    plot_y  = gy + 4
    plot_w  = gw - y_mgn - pad_r
    plot_h  = gh - x_lbl_h - 6
    bot     = plot_y + plot_h

    if accounts_data:
        # ── Multi-account: overlapping polylines ──────────────────────
        _ACC_COLORS = [c["ACCENT_GLOW"], c["GRAPH_GRN"]]
        all_seasons = sorted({e["season"] for acc in accounts_data for e in acc})
        n           = len(all_seasons)
        if n == 0:
            return
        max_kd_val = max(e["kd"] for acc in accounts_data for e in acc)
        max_kd     = max(max_kd_val * 1.15, 2.5)

        for mark in [m for m in [0.5, 1.0, 1.5, 2.0, 2.5, 3.0] if m <= max_kd * 0.97]:
            ry    = bot - int((mark / max_kd) * plot_h)
            alpha = 90 if mark == 1.0 else 35
            draw.line([(plot_x, ry), (plot_x + plot_w, ry)], fill=(*c["TEXT_LOW"], alpha), width=1)
            draw.text((gx, ry - lbl_h // 2), f"{mark:.1f}", font=fnt_lbl, fill=c["TEXT_LOW"])

        slot_w = max(1, plot_w // n)

        # Season labels (shared X axis)
        for s_idx, season in enumerate(all_seasons):
            cx = plot_x + s_idx * slot_w + slot_w // 2
            lbl = f"S{season}"
            draw.text((cx - _tw_c(lbl, fnt_lbl) // 2, bot + 2), lbl, font=fnt_lbl, fill=c["TEXT_LOW"])

        for acc_idx, acc in enumerate(accounts_data):
            if not acc:
                continue
            col    = _ACC_COLORS[acc_idx % len(_ACC_COLORS)]
            lookup = {e["season"]: e["kd"] for e in acc}
            pts    = []
            for s_idx, season in enumerate(all_seasons):
                if season not in lookup:
                    continue
                kd  = lookup[season]
                px  = plot_x + s_idx * slot_w + slot_w // 2
                py  = bot - int((kd / max_kd) * plot_h)
                pts.append((px, py))

            if len(pts) >= 2:
                draw.line(pts, fill=col, width=2)
            for px, py in pts:
                r = 3
                draw.ellipse((px - r, py - r, px + r, py + r), fill=col)

            # Per-account peak KD reference line — labels always on the right,
            # staggered vertically so they don't collide when peaks are close.
            peak_kd  = max(e["kd"] for e in acc)
            my       = bot - int((peak_kd / max_kd) * plot_h)
            draw.line([(plot_x, my), (plot_x + plot_w, my)], fill=(*col, 55), width=1)
            ml       = f"^ {peak_kd:.2f}"
            v_offset = acc_idx * (lbl_h + 2)
            draw.text((plot_x + plot_w - _tw_c(ml, fnt_lbl) - 2, my - lbl_h - 1 - v_offset),
                      ml, font=fnt_lbl, fill=col)

        draw.text((plot_x, plot_y), "KD Ratio", font=fnt_lbl, fill=c["TEXT_LOW"])
        return

    # ── Single-account: original bar chart ───────────────────────────
    data       = seasonal_data
    n          = len(data)
    max_kd_val = max(s["kd"] for s in data)
    max_kd     = max(max_kd_val * 1.15, 2.5)

    for mark in [m for m in [0.5, 1.0, 1.5, 2.0, 2.5, 3.0] if m <= max_kd * 0.97]:
        ry    = bot - int((mark / max_kd) * plot_h)
        alpha = 90 if mark == 1.0 else 35
        draw.line([(plot_x, ry), (plot_x + plot_w, ry)], fill=(*c["TEXT_LOW"], alpha), width=1)
        lbl = f"{mark:.1f}"
        draw.text((gx, ry - lbl_h // 2), lbl, font=fnt_lbl, fill=c["TEXT_LOW"])

    my = bot - int((max_kd_val / max_kd) * plot_h)
    draw.line([(plot_x, my), (plot_x + plot_w, my)], fill=(*c["ACCENT_GLOW"], 60), width=1)
    ml = f"^ {max_kd_val:.2f}"
    draw.text(
        (plot_x + plot_w - _tw_c(ml, fnt_lbl) - 2, my - lbl_h - 1),
        ml, font=fnt_lbl, fill=c["ACCENT"],
    )

    slot_w = max(1, plot_w // n)
    bar_w  = max(3, int(slot_w * 0.6))
    gap    = slot_w - bar_w
    x = plot_x + gap // 2
    for s in data:
        bh  = max(2, int((s["kd"] / max_kd) * plot_h))
        col = c["ACCENT_GLOW"] if s["kd"] >= 1.0 else c["RED_C"]
        _rr(draw, (x, bot - bh, x + bar_w, bot), 2, fill=col)
        lbl = f"S{s['season']}"
        draw.text((x + bar_w // 2 - _tw_c(lbl, fnt_lbl) // 2, bot + 2),
                  lbl, font=fnt_lbl, fill=c["TEXT_LOW"])
        x += slot_w

    draw.text((plot_x, plot_y), "KD Ratio", font=fnt_lbl, fill=c["TEXT_LOW"])


def _draw_games_graph(
    draw: ImageDraw.ImageDraw,
    seasonal_data: list[dict],
    gx: int, gy: int, gw: int, gh: int,
    c: dict,
    accounts_data: list[list[dict]] | None = None,
) -> None:
    if not seasonal_data:
        _cx_text(draw, gx + gw // 2, gy + gh // 2 - 8, "No data", FL(_F_GRAPH_LBL), c["TEXT_LOW"])
        return

    fnt_lbl = FL(_F_GRAPH_LBL)
    lbl_h   = _GRAPH_LBL_H
    y_mgn   = 28
    x_lbl_h = 16
    pad_r   = 4
    plot_x  = gx + y_mgn
    plot_y  = gy + 4
    plot_w  = gw - y_mgn - pad_r
    plot_h  = gh - x_lbl_h - 6
    bot     = plot_y + plot_h

    if accounts_data:
        # ── Multi-account: stacked bars ───────────────────────────────
        _ACC_COLORS  = [c["ACCENT_GLOW"], c["GRAPH_GRN"]]
        all_seasons  = sorted({e["season"] for acc in accounts_data for e in acc})
        n            = len(all_seasons)
        if n == 0:
            return
        by_season    = [{e["season"]: e["games"] for e in acc} for acc in accounts_data]
        max_g_val    = max(
            sum(by_season[i].get(s, 0) for i in range(len(accounts_data)))
            for s in all_seasons
        )
        max_g        = max_g_val * 1.1

        step = 5
        for cand in [5, 10, 20, 25, 50, 100, 200, 250, 500, 1000, 2000, 5000]:
            if max_g / cand <= 5:
                step = cand
                break
        for mark in [m for m in range(step, int(max_g) + step, step) if m <= max_g * 0.97]:
            ry = bot - int((mark / max_g) * plot_h)
            draw.line([(plot_x, ry), (plot_x + plot_w, ry)], fill=(*c["TEXT_LOW"], 35), width=1)
            draw.text((gx, ry - lbl_h // 2), str(mark), font=fnt_lbl, fill=c["TEXT_LOW"])

        my = bot - int((max_g_val / max_g) * plot_h)
        draw.line([(plot_x, my), (plot_x + plot_w, my)], fill=(*c["GRAPH_GRN"], 60), width=1)
        ml = f"^ {max_g_val}"
        draw.text((plot_x + plot_w - _tw_c(ml, fnt_lbl) - 2, my - lbl_h - 1),
                  ml, font=fnt_lbl, fill=c["GRAPH_GRN"])

        slot_w  = max(1, plot_w // n)
        bar_w   = max(3, int(slot_w * 0.6))
        bar_gap = slot_w - bar_w

        for s_idx, season in enumerate(all_seasons):
            x0         = plot_x + bar_gap // 2 + s_idx * slot_w
            x1         = x0 + bar_w
            current_y  = bot
            for acc_idx in range(len(accounts_data)):
                games = by_season[acc_idx].get(season, 0)
                if games == 0:
                    continue
                seg_h     = max(2, int((games / max_g) * plot_h))
                col       = _ACC_COLORS[acc_idx % len(_ACC_COLORS)]
                top_y     = current_y - seg_h
                _rr(draw, (x0, top_y, x1, current_y), 1, fill=col)
                current_y = top_y
            lbl = f"S{season}"
            draw.text((x0 + bar_w // 2 - _tw_c(lbl, fnt_lbl) // 2, bot + 2),
                      lbl, font=fnt_lbl, fill=c["TEXT_LOW"])

        draw.text((plot_x, plot_y), "Games Played", font=fnt_lbl, fill=c["TEXT_LOW"])
        return

    # ── Single-account: original bar chart ───────────────────────────
    data      = seasonal_data
    n         = len(data)
    max_g_val = max(s["games"] for s in data)
    max_g     = max_g_val * 1.1

    step = 5
    for cand in [5, 10, 20, 25, 50, 100, 200, 250, 500, 1000, 2000, 5000]:
        if max_g / cand <= 5:
            step = cand
            break

    for mark in [m for m in range(step, int(max_g) + step, step) if m <= max_g * 0.97]:
        ry  = bot - int((mark / max_g) * plot_h)
        draw.line([(plot_x, ry), (plot_x + plot_w, ry)], fill=(*c["TEXT_LOW"], 35), width=1)
        lbl = str(mark)
        draw.text((gx, ry - lbl_h // 2), lbl, font=fnt_lbl, fill=c["TEXT_LOW"])

    my = bot - int((max_g_val / max_g) * plot_h)
    draw.line([(plot_x, my), (plot_x + plot_w, my)], fill=(*c["GRAPH_GRN"], 60), width=1)
    ml = f"^ {max_g_val}"
    draw.text(
        (plot_x + plot_w - _tw_c(ml, fnt_lbl) - 2, my - lbl_h - 1),
        ml, font=fnt_lbl, fill=c["GRAPH_GRN"],
    )

    slot_w = max(1, plot_w // n)
    bar_w  = max(3, int(slot_w * 0.6))
    gap    = slot_w - bar_w
    x = plot_x + gap // 2
    for s in data:
        bh = max(2, int((s["games"] / max_g) * plot_h))
        _rr(draw, (x, bot - bh, x + bar_w, bot), 2, fill=c["GRAPH_GRN"])
        lbl = f"S{s['season']}"
        draw.text((x + bar_w // 2 - _tw_c(lbl, fnt_lbl) // 2, bot + 2),
                  lbl, font=fnt_lbl, fill=c["TEXT_LOW"])
        x += slot_w

    draw.text((plot_x, plot_y), "Games Played", font=fnt_lbl, fill=c["TEXT_LOW"])


# ── Rank badge helper ─────────────────────────────────────────────────────────

def _rank_color(rank: int) -> tuple:
    if rank == RankTier.IRON:
        return (45, 60, 48)
    if rank <= RankTier.GOLD:
        return (175, 145, 55)
    if rank <= RankTier.MASTER:
        return (140, 170, 185)
    return (110, 90, 55)


# ── Tag-pill helper ───────────────────────────────────────────────────────────

def _draw_tag_pills(
    draw: ImageDraw.ImageDraw,
    tags: list[str],
    x0: int, y0: int, max_w: int,
    fnt: ImageFont.FreeTypeFont,
    bg_color: tuple,
    text_color: tuple,
    outline_color: tuple,
    pad_x: int = 8, pad_y: int = 3, gap: int = 5,
    max_rows: int = 2,
) -> None:
    """Render tags as horizontal capsule badges, wrapping to a second row when needed."""
    fnt_h  = _th_c("Ag", fnt)
    pill_h = fnt_h + pad_y * 2
    x, y   = x0, y0
    row    = 0
    for tag in tags:
        tw = _tw_c(tag, fnt)
        pw = tw + pad_x * 2
        if x + pw > x0 + max_w:
            row += 1
            if row >= max_rows:
                break
            x = x0
            y = y0 + row * (pill_h + gap)
        _rr(draw, (x, y, x + pw, y + pill_h),
            radius=pill_h // 2,
            fill=bg_color, outline=outline_color, width=1)
        # Use textbbox to account for font ascent so text is truly vertically centred
        bb     = _SCRATCH_DRAW.textbbox((0, 0), tag, font=fnt)
        text_h = bb[3] - bb[1]
        text_y = y + (pill_h - text_h) // 2 - bb[1]
        draw.text((x + pad_x, text_y), tag, font=fnt, fill=text_color)
        x += pw + gap


# ── Public render function ────────────────────────────────────────────────────

def render_stats_card(data: dict) -> Image.Image:
    """
    Render a 1024×1024 stats card.
    Pass data["theme"] = "green" | "soft" to select a palette.
    """
    theme = data.get("theme", "green")
    if theme not in _THEMES:
        theme = "green"
    c = _THEMES[theme]

    img  = _STATIC_TEMPLATES[theme].copy()
    draw = ImageDraw.Draw(img, "RGBA")

    username       = _trunc(data["username"], 32)
    clan           = _trunc(data.get("clan", "Unknown"), 24)
    clan_tag       = _trunc(data.get("clan_tag", ""), 8)
    clan_role      = _trunc(data.get("clan_role", ""), 20)
    current_season = data["current_season"]
    is_developer   = data.get("is_developer", False)
    is_banned      = data.get("is_banned", False)
    player_id      = data.get("player_id", "")
    creation_year  = data.get("creation_year")
    perf_score     = data.get("performance_score", 0)
    perf_tier      = data.get("performance_tier", "Developing")
    player_role    = _trunc(data.get("player_role", "All-Rounder"), 20)
    seasonal_data          = data.get("seasonal_data", [])
    seasonal_data_accounts = data.get("seasonal_data_accounts")  # None for single-account
    playtime               = data.get("playtime", {})
    rank_val       = data.get("rank", 0)
    mmr            = data.get("mmr", 0)
    rank_idx       = _mmr_to_rank_idx(mmr)
    current        = data["current"]
    ranked         = data["ranked"]
    non_ranked     = data["non_ranked"]
    smurf_score    = data["smurf_score"]

    fnt_title  = FB(_F_TITLE)
    fnt_val_sm = FB(_F_VAL_SM)
    fnt_key    = FL(_F_KEY)
    fnt_meta   = FM(_F_META)
    fnt_lbl    = FL(_F_GRAPH_LBL)

    # ── Header: left — identity ───────────────────────────────────

    x_cur       = 44
    is_combined = data.get("_combined", False)

    if clan_tag:
        tag_txt = f"[{clan_tag}]"
        draw.text((x_cur, 32), tag_txt, font=fnt_title, fill=c["ACCENT"])
        x_after_tag = x_cur + _tw_c(tag_txt, fnt_title) + 10
    else:
        tag_txt     = ""
        x_after_tag = x_cur

    if is_combined and " + " in username:
        # Stack two IGNs to the right of the clan tag.
        # Each name's font size ≈ half the clan-tag text height so
        # both names together span the same vertical space as the tag.
        names       = username.split(" + ", 1)
        ref_h       = _th_c(tag_txt if tag_txt else "Ag", fnt_title)
        each_size   = max(ref_h // 2 - 2, 10)
        fnt_stacked = ImageFont.load_default(size=each_size)
        name_h      = _th_c(names[0], fnt_stacked)
        gap         = max((ref_h - 2 * name_h) // 3, 2)
        max_name_w  = 0
        for i, n in enumerate(names):
            draw.text((x_after_tag, 32 + i * (name_h + gap)), n, font=fnt_stacked, fill=c["TEXT_HI"])
            max_name_w = max(max_name_w, _tw_c(n, fnt_stacked))
        x_cur = x_after_tag + max_name_w + 12
    else:
        draw.text((x_after_tag, 32), username, font=fnt_title, fill=c["TEXT_HI"])
        x_cur = x_after_tag + _tw_c(username, fnt_title) + 12

    _ICON_INLINE = 40
    try:
        icon_inline = _load_rank_icon(rank_idx, _ICON_INLINE)
        name_bb     = _SCRATCH_DRAW.textbbox((0, 0), username, font=fnt_title)
        iy_inline   = 32 + name_bb[1] + (name_bb[3] - name_bb[1] - _ICON_INLINE) // 2
        img.paste(icon_inline, (x_cur, max(iy_inline, 28)), icon_inline)
        draw = ImageDraw.Draw(img, "RGBA")
    except Exception:
        _log.warning("Could not load inline rank icon idx=%d", rank_idx)

    meta_parts: list[str] = []
    if creation_year:
        meta_parts.append(f"Created on: {creation_year}")
    if player_id:
        meta_parts.append(f"ID: {player_id}")
    if meta_parts:
        draw.text((44, 94), "  ·  ".join(meta_parts), font=fnt_meta, fill=c["TEXT_MID"])

    role_txt = "Developer" if is_developer else "Player"
    draw.text((44, 118), role_txt, font=fnt_meta, fill=c["TEXT_LOW"])

    # ── Header: right — clan info ─────────────────────────────────

    if clan and clan != "Unknown":
        draw.text((616, 34), clan, font=FB(_F_BADGE), fill=c["TEXT_HI"])
        if clan_role:
            draw.text((616, 66), f"Role: {clan_role}", font=fnt_meta, fill=c["TEXT_MID"])
    else:
        draw.text((616, 48), "No clan", font=fnt_meta, fill=c["TEXT_LOW"])

    status_txt   = "Banned" if is_banned else "Clean"
    status_color = c["RED_C"] if is_banned else c["GREEN"]
    draw.text((616, 94), "Status: ",  font=fnt_key, fill=c["TEXT_MID"])
    draw.text((616 + _STATUS_PFX_W, 94), status_txt, font=fnt_key, fill=status_color)
    draw.text((616, 118), f"Season {current_season}", font=fnt_key, fill=c["TEXT_LOW"])

    # ── Header: far right — Level / EXP ──────────────────────────
    # Sub-column starts after second divider: x=808, available width ≈ 182 px

    _TR_X   = 808
    _TR_MAX = 182

    pl         = data.get("player_level") or {}
    pl_level   = pl.get("level", 0)
    pl_cur_xp  = pl.get("current_xp", 0)
    pl_next_xp = pl.get("next_level_xp", 0)
    pl_prog    = pl.get("xp_progress", 0.0)

    if pl_level > 0:
        y_cur = 36
        draw.text((_TR_X, y_cur), "LEVEL", font=FM(_F_HDR), fill=c["TEXT_LOW"])
        y_cur += _th_c("LEVEL", FM(_F_HDR)) + 4
        lvl_fnt = FB(_F_BADGE)
        draw.text((_TR_X, y_cur), str(pl_level), font=lvl_fnt, fill=c["ACCENT"])
        y_cur += _th_c(str(pl_level), lvl_fnt) + 10
        _progress_bar(draw, _TR_X, y_cur, _TR_MAX, 8, pl_prog, c["ACCENT_GLOW"], c["BAR_BG"], radius=3)
        y_cur += 8 + 5
        if pl_next_xp > 0:
            xp_txt = f"{pl_cur_xp:,} / {pl_next_xp:,} XP"
        else:
            xp_txt = f"{pl_cur_xp:,} XP"
        draw.text((_TR_X, y_cur), xp_txt, font=FL(_F_KEY), fill=c["TEXT_MID"])

    # ── Performance circle ────────────────────────────────────────

    tx = _PERF_CX + _PERF_R + 18

    if is_combined:
        _cx_text(draw, _PERF_CX, _PERF_CY, "N/A", FB(_F_BADGE), c["TEXT_LOW"])
        na_lines = [
            "Performance Points are not",
            "available for multi-IGN fellas.",
            "Switch to a single account",
            "to see Perfomance Points.",
        ]
        line_gap = _th_c("Ag", fnt_key) + 5
        total_h  = len(na_lines) * line_gap
        ty       = _PERF_CY - total_h // 2
        for i, ln in enumerate(na_lines):
            draw.text((tx, ty + i * line_gap), ln, font=fnt_key, fill=c["TEXT_MID"])
    else:
        if perf_score > 0:
            glow_composite = _get_glow_composite(perf_score, theme)
            if glow_composite:
                img.paste(glow_composite, (_GLOW_X0, _GLOW_Y0))
            draw = ImageDraw.Draw(img, "RGBA")
            arc_end  = -90 + 360 * (perf_score / 100)
            arc_bbox = (
                _PERF_CX - _PERF_R, _PERF_CY - _PERF_R,
                _PERF_CX + _PERF_R, _PERF_CY + _PERF_R,
            )
            draw.arc(arc_bbox, start=-90, end=arc_end, fill=c["ACCENT_GLOW"], width=10)

        fnt_perf_num = FB(_F_PERF_NUM)
        num_txt  = str(perf_score)
        num_bb   = _SCRATCH_DRAW.textbbox((0, 0), num_txt, font=fnt_perf_num)
        draw.text(
            (_PERF_CX - (num_bb[0] + num_bb[2]) // 2,
             _PERF_CY - (num_bb[1] + num_bb[3]) // 2),
            num_txt, font=fnt_perf_num, fill=c["TEXT_HI"],
        )

        line1     = f"{perf_score} points out of 100"
        l1_bb     = _SCRATCH_DRAW.textbbox((0, 0), line1, font=FM(_F_KEY))
        l1_h      = l1_bb[3] - l1_bb[1]
        l1_w      = l1_bb[2] - l1_bb[0]
        desc_lines = [
            "based on overall stats and",
            "seasonal performance trends.",
            "Higher the Better.",
        ]
        line_gap  = _th_c("Ag", fnt_key) + 5
        total_h   = l1_h + 8 + len(desc_lines) * line_gap + line_gap + 4
        ty        = _PERF_CY - total_h // 2
        draw.text((tx, ty), line1, font=FM(_F_KEY), fill=c["TEXT_HI"])
        draw.line([(tx, ty + l1_h + 1), (tx + l1_w, ty + l1_h + 1)], fill=c["TEXT_HI"], width=1)
        for i, dline in enumerate(desc_lines):
            draw.text((tx, ty + l1_h + 8 + i * line_gap), dline, font=fnt_key, fill=c["TEXT_MID"])
        role_y   = ty + l1_h + 8 + len(desc_lines) * line_gap + 4
        role_pre = "Playstyle: "
        draw.text((tx, role_y), role_pre, font=fnt_key, fill=c["TEXT_LOW"])
        draw.text((tx + _tw_c(role_pre, fnt_key), role_y), player_role, font=FM(_F_KEY), fill=c["ACCENT"])

    # ── Current Season ────────────────────────────────────────────

    cs_hdr = f"CURRENT SEASON (S{current_season})"
    draw.text((44, 392), cs_hdr, font=FM(_F_HDR), fill=c["TEXT_LOW"])

    kd_col_c = c["ACCENT"] if current["kd"] >= 1.0 else c["RED_C"]
    wr_col_c = c["GREEN"]  if current["winrate"] >= 50 else c["RED_C"]

    cur_rows = [
        (f"{current['kills']} / {current['deaths']}", c["TEXT_HI"]),
        (str(current.get("assists", "-")),             c["TEXT_MID"]),
        (str(current["kd"]),                           kd_col_c),
        (f"{current['wins']} / {current['losses']}",   c["TEXT_HI"]),
        (f"{current['winrate']}%",                     wr_col_c),
        (str(current["games"]),                        c["TEXT_MID"]),
        (str(current.get("avg_kpg", "-")),             c["TEXT_MID"]),
    ]
    for i, (val, col) in enumerate(cur_rows):
        draw.text((_LEFT_RIGHT_X - _tw_c(val, fnt_val_sm), 416 + i * 26 - 1),
                  val, font=fnt_val_sm, fill=col)

    # ── Overall Ranked ────────────────────────────────────────────

    kd_col_r = c["ACCENT"] if ranked["kd"] >= 1.0 else c["RED_C"]
    wr_col_r = c["GREEN"]  if ranked["winrate"] >= 50 else c["RED_C"]

    rnk_rows = [
        (f"{ranked['kills']} / {ranked['deaths']}", c["TEXT_HI"]),
        (str(ranked.get("assists", "-")),            c["TEXT_MID"]),
        (str(ranked["kd"]),                          kd_col_r),
        (f"{ranked['wins']} / {ranked['losses']}",   c["TEXT_HI"]),
        (f"{ranked['winrate']}%",                    wr_col_r),
        (str(ranked["total_games"]),                 c["TEXT_MID"]),
        (str(ranked.get("avg_kpg", "-")),            c["TEXT_MID"]),
    ]
    for i, (val, col) in enumerate(rnk_rows):
        draw.text((_LEFT_RIGHT_X - _tw_c(val, fnt_val_sm), 660 + i * 24 - 1),
                  val, font=fnt_val_sm, fill=col)

    # ── Graphs ────────────────────────────────────────────────────

    _draw_kd_graph(draw, seasonal_data, _R_X0, 196, _G_W, 156, c, accounts_data=seasonal_data_accounts)

    n_seasons  = len(seasonal_data)
    avg_kd_str = (
        str(round(sum(s["kd"] for s in seasonal_data) / n_seasons, 2))
        if n_seasons else "—"
    )
    draw.text((_R_X0, 358), f"Seasons: {n_seasons}", font=fnt_lbl, fill=c["TEXT_MID"])
    avg_txt = f"Avg KD: {avg_kd_str}"
    draw.text((_R_X1 - _tw_c(avg_txt, fnt_lbl), 358), avg_txt, font=fnt_lbl, fill=c["ACCENT"])

    _draw_games_graph(draw, seasonal_data, _R_X0, 420, _G_W, 156, c, accounts_data=seasonal_data_accounts)

    rg_txt = f"Ranked Games: {ranked['total_games']}"
    draw.text((_R_X0, 582), f"Seasons: {n_seasons}", font=fnt_lbl, fill=c["TEXT_MID"])
    draw.text((_R_X1 - _tw_c(rg_txt, fnt_lbl), 582), rg_txt, font=fnt_lbl, fill=c["TEXT_MID"])

    # ── Casual + Custom ───────────────────────────────────────────

    kills_txt  = str(non_ranked["kills"])
    deaths_txt = str(non_ranked.get("deaths", "-"))
    nr_kd_col  = c["ACCENT"] if non_ranked["kd"] >= 1.0 else c["RED_C"]
    nr_kd_txt  = str(non_ranked["kd"])

    draw.text((_R_X1 - _tw_c(kills_txt,  fnt_val_sm) - (980 - 700), 650),
              kills_txt,  font=fnt_val_sm, fill=c["TEXT_HI"])
    draw.text((_R_X1 - _tw_c(deaths_txt, fnt_val_sm) - (980 - 700), 674),
              deaths_txt, font=fnt_val_sm, fill=c["TEXT_HI"])
    draw.text((_R_X1 - _tw_c(nr_kd_txt,  fnt_val_sm), 660),
              nr_kd_txt, font=fnt_val_sm, fill=nr_kd_col)

    # ── Smurf Chance column ───────────────────────────────────────

    smurf_fill = c["RED_C"] if smurf_score >= SMURF_RENDER_HIGH else c["ACCENT"] if smurf_score >= SMURF_RENDER_MID else c["GREEN"]
    _progress_bar(draw, _SMURF_C1_X, 770, _SMURF_COL_W, 16, smurf_score / 100, smurf_fill, color_bg=c["BAR_BG"])
    pct_txt = f"{smurf_score}%"
    _cx_text(draw, _SMURF_C1_X + _SMURF_COL_W // 2, 792, pct_txt, FB(_F_BAR_PCT), smurf_fill)

    # ── Trust Factor column ───────────────────────────────────────

    trust_factor = data.get("trust_factor")
    _TF_LABEL = {
        "green":        ("GREEN",      "GREEN"),
        "orange":       ("ORANGE",     "ACCENT"),
        "red":          ("RED",        "RED_C"),
        "not_reported": ("NO REPORTS", "TEXT_LOW"),
    }
    tf_key = (trust_factor or "not_reported") if isinstance(trust_factor, str) else "not_reported"
    tf_label, tf_color_key = _TF_LABEL.get(tf_key, _TF_LABEL["not_reported"])

    tf_fnt = FB(_F_BADGE)
    if _tw_c(tf_label, tf_fnt) > _SMURF_COL_W:
        tf_fnt = FM(_F_META)
    draw.text((_SMURF_C2_X, 770), tf_label, font=tf_fnt, fill=c[tf_color_key])

    # ── Tags column ───────────────────────────────────────────────

    tags    = list(data.get("tags") or [])
    pill_bg = tuple(min(255, v + 24) for v in c["PANEL_MID"])
    if tags:
        _draw_tag_pills(
            draw, tags,
            x0=_SMURF_C3_X, y0=770,
            max_w=_SMURF_COL_W,
            fnt=FL(_F_KEY),
            bg_color=pill_bg,
            text_color=c["ACCENT"],
            outline_color=c["PANEL_EDGE"],
            max_rows=2,
        )
    else:
        draw.text((_SMURF_C3_X, 776), "—", font=FM(_F_META), fill=c["TEXT_LOW"])

    # ── Footer ────────────────────────────────────────────────────

    kd_col_f = c["ACCENT"] if ranked["kd"] >= 1.0 else c["RED_C"]
    draw.text((44,  908), str(ranked["kd"]),          font=FB(_F_DISPLAY), fill=kd_col_f)
    draw.text((714, 908), str(ranked["total_games"]), font=FB(_F_DISPLAY), fill=c["TEXT_HI"])

    if playtime and playtime.get("ranked_games", 0) > 0:
        total_str = f"~{playtime['total_hrs']:,} hrs"
        note      = "RANKED GAMES ONLY"
        fnt_num   = FB(_F_DISPLAY)
        fnt_note  = FL(_F_GRAPH_LBL)
        h_num     = _th_c(total_str, fnt_num)
        _cx_text(draw, 512, 908,              total_str, fnt_num,  c["TEXT_HI"])
        _cx_text(draw, 512, 908 + h_num + 29, note,      fnt_note, c["TEXT_LOW"])

    tagline = random.choice(_TAGLINES)
    draw.text((20, SIZE - 20), tagline, font=FL(_F_WATER), fill=c["TEXT_LOW"])

    return img
