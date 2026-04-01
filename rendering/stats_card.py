"""
rendering/stats_card.py

Generates a 1024*1024 player stats card image using Pillow.
Accepts only pre-parsed data — all calculations are in core/.

Layout:
  Header  (y=24-148)  : identity left | clan info right
  Main    (y=164-836) : left col (performance + stats) | right col (graphs + smurf)
  Footer  (y=852-1000): KD · Performance Score · Ranked Games

Performance:
  _STATIC_TEMPLATE is built ONCE at import time.
  render_stats_card() copies it and draws only dynamic elements.
"""

from __future__ import annotations

import logging
import os
from functools import lru_cache

import numpy as np
from PIL import Image, ImageDraw, ImageFilter, ImageFont

_log = logging.getLogger(__name__)

_FONT_BOLD  = "/usr/share/fonts/truetype/google-fonts/Poppins-Bold.ttf"
_FONT_MED   = "/usr/share/fonts/truetype/google-fonts/Poppins-Medium.ttf"
_FONT_LIGHT = "/usr/share/fonts/truetype/google-fonts/Poppins-Light.ttf"

# ── Color palette — dark green / premium minimal ──────────────────────────────
BG_DARK    = (8,  14, 10)        # very dark near-black green
PANEL_BG   = (14, 22, 16)        # dark green panel
PANEL_EDGE = (28, 44, 32)        # muted green border
ACCENT     = (220, 130, 45)      # warm orange
TEXT_HI    = (232, 242, 234)     # off-white with subtle green tint
TEXT_MID   = (128, 158, 132)     # muted gray-green
TEXT_LOW   = (62,  90,  68)      # very low contrast
GREEN      = (72, 172,  96)      # positive / clean
RED_C      = (190,  68,  68)     # negative / bad
GRAPH_GRN  = (55, 140,  75)      # game-history bar fill
GRAPH_BG   = (11,  18, 13)       # graph inner area bg

SIZE = 1024
SCALE = SIZE / 512   # 2.0
FONT_SCALE = 1.0


def _fs(base: int, exp: float = 1.0) -> int:
    return round(base * FONT_SCALE * (SCALE ** exp))


_F_TITLE     = _fs(26)           # ~52  username headline
_F_DISPLAY   = _fs(24)           # ~48  footer big numbers
_F_PERF_NUM  = _fs(22)           # ~44  performance circle number
_F_BADGE     = _fs(14, 0.95)     # ~27  clan tag / badge text
_F_VAL_SM    = _fs(11, 0.92)     # ~21  stat row values
_F_META      = _fs(10, 0.90)     # ~19  header meta (ID, year, role)
_F_HDR       = _fs( 9, 0.88)     # ~17  section headers
_F_KEY       = _fs( 9, 0.88)     # ~17  stat row key labels
_F_BAR_PCT   = _fs(10, 0.90)     # ~19  smurf bar percentage
_F_GRAPH_LBL = _fs( 7, 0.80)     # ~13  graph axis labels
_F_WATER     = _fs( 7, 0.75)     # ~12  watermark


@lru_cache(maxsize=None)
def _load_font(path: str, size: int) -> ImageFont.FreeTypeFont:
    # try:
    #     return ImageFont.truetype(path, size)
    # except Exception:
    #     if not os.path.exists(path):
    #         _log.warning("Font not found: %s — using default", path)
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

_ASSETS_RANKED = os.path.join(os.path.dirname(__file__), "..", "assets", "Ranked icons")

_RANK_ICON_FILES = {
    0: "c-ops_mediaKit_rank_0_unranked.png",
    1: "c-ops_mediaKit_rank_1_bronze.png",
    2: "c-ops_mediaKit_rank_2_silver.png",
    3: "c-ops_mediaKit_rank_3_gold.png",
    4: "c-ops_mediaKit_rank_4_platinum.png",
    5: "c-ops_mediaKit_rank_5_diamond.png",
    6: "c-ops_mediaKit_rank_6_master.png",
    7: "c-ops_mediaKit_rank_7_specOps.png",
    8: "c-ops_mediaKit_rank_8_elite.png",
}

_RANK_NAMES = {
    0: "IRON",
    1: "BRONZE",
    2: "SILVER",
    3: "GOLD",
    4: "PLATINUM",
    5: "DIAMOND",
    6: "MASTER",
    7: "SPEC OPS",
    8: "ELITE OPS",
}


def _mmr_to_rank_idx(mmr: int) -> int:
    if mmr >= 2100: return 8
    if mmr >= 1900: return 7
    if mmr >= 1700: return 6
    if mmr >= 1600: return 5
    if mmr >= 1500: return 4
    if mmr >= 1400: return 3
    if mmr >= 1300: return 2
    if mmr >= 1200: return 1
    return 0


@lru_cache(maxsize=None)
def _load_rank_icon(idx: int, size: int) -> Image.Image:
    path = os.path.join(_ASSETS_RANKED, _RANK_ICON_FILES[idx])
    return Image.open(path).convert("RGBA").resize((size, size), Image.LANCZOS)


# ── Drawing primitives ────────────────────────────────────────────────────────

def _tw(draw: ImageDraw.ImageDraw, text: str, fnt: ImageFont.FreeTypeFont) -> int:
    b = draw.textbbox((0, 0), text, font=fnt)
    return b[2] - b[0]


def _th(draw: ImageDraw.ImageDraw, text: str, fnt: ImageFont.FreeTypeFont) -> int:
    b = draw.textbbox((0, 0), text, font=fnt)
    return b[3] - b[1]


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
    draw.text((cx - _tw(draw, text, fnt) // 2, y), text, font=fnt, fill=fill)


def _progress_bar(
    draw: ImageDraw.ImageDraw,
    x: int, y: int, w: int, h: int,
    pct: float,
    color_fill: tuple,
    color_bg: tuple = (18, 32, 20),
    radius: int = 6,
) -> None:
    _rr(draw, (x, y, x + w, y + h), radius, fill=color_bg)
    fill_w = max(int(w * min(pct, 1.0)), radius * 2 if pct > 0.02 else 0)
    if fill_w > 0:
        _rr(draw, (x, y, x + fill_w, y + h), radius, fill=color_fill)


def _arc_glow(img: Image.Image, cx: int, cy: int, r: int, score: int, color: tuple) -> None:
    """Draw glow only along the filled arc portion (0..score/100 of the circle)."""
    if score <= 0:
        return
    arc_end = -90 + 360 * (score / 100)
    margin = r + 60
    x0, y0 = max(cx - margin, 0), max(cy - margin, 0)
    x1, y1 = min(cx + margin, SIZE), min(cy + margin, SIZE)
    cw, ch = x1 - x0, y1 - y0

    glow = Image.new("RGBA", (cw, ch), (0, 0, 0, 0))
    gd   = ImageDraw.Draw(glow)
    lcx, lcy = cx - x0, cy - y0
    # Tight glow: two passes close to the arc edge
    for step in range(2, 0, -1):
        alpha = int(30 * (step / 2))
        rr = r + step * 3
        gd.arc((lcx - rr, lcy - rr, lcx + rr, lcy + rr),
               start=-90, end=arc_end, fill=(*color, alpha), width=step * 3)
    glow = glow.filter(ImageFilter.GaussianBlur(radius=4))
    base = img.crop((x0, y0, x1, y1)).convert("RGBA")
    img.paste(Image.alpha_composite(base, glow).convert("RGB"), (x0, y0))


# ── Background gradient ───────────────────────────────────────────────────────

def _background_gradient(img: Image.Image) -> None:
    h = SIZE // 3
    c1 = np.array([18, 32, 20], dtype=np.float32)
    c2 = np.array(BG_DARK,      dtype=np.float32)

    v   = np.linspace(0.0, 1.0, h, dtype=np.float32)
    rgb = (1.0 - v)[:, None] * c1 + v[:, None] * c2
    rgb = np.tile(rgb[:, np.newaxis, :], (1, SIZE, 1))

    layer          = np.empty((h, SIZE, 4), dtype=np.uint8)
    layer[:, :, :3] = np.clip(rgb, 0, 255).astype(np.uint8)
    layer[:, :,  3] = 255

    grad = Image.fromarray(layer, "RGBA")
    base = img.crop((0, 0, SIZE, h)).convert("RGBA")
    img.paste(Image.alpha_composite(base, grad).convert("RGB"), (0, 0))


# ── Layout constants ──────────────────────────────────────────────────────────
#
# Header  : (24,  24, 1000,  148)  h=124
# Main    : (24, 164, 1000,  836)  h=672
#   Left  : (24, 164,  462,  836)  w=438
#     Perf     : (24, 164, 462, 364)  h=200
#     CurSzn   : (24, 380, 462, 598)  h=218
#     Overall  : (24, 614, 462, 836)  h=222
#   Right : (478, 164, 1000, 836)  w=522
#     KD graph : (478, 164, 1000, 372) h=208
#     Gm graph : (478, 388, 1000, 596) h=208
#     Casual   : (478, 612, 1000, 720) h=108
#     Smurf    : (478, 736, 1000, 836) h=100
# Footer  : (24, 852, 1000, 1000) h=148

_PERF_CX, _PERF_CY, _PERF_R = 112, 270, 64

# Right edge for value text in left column panels (panel right 462 - 20px pad)
_LEFT_RIGHT_X = 442

# Left edge for right column content
_R_X0 = 498
# Right edge for right column content
_R_X1 = 980
# Graph inner area width
_G_W  = _R_X1 - _R_X0   # 482

# Stat row keys for static template
_STAT_KEYS = ("Kills / Deaths", "Assists", "KD Ratio", "W / L", "Win Rate", "Games", "Average Kills per Game")


# ── Static template ───────────────────────────────────────────────────────────

def _build_static_template() -> Image.Image:
    arr = np.full((SIZE, SIZE, 3), BG_DARK, dtype=np.uint8)
    grid = np.array([10, 17, 12], dtype=np.uint8)
    for i in range(0, SIZE, 64):
        arr[i, :] = grid
        arr[:, i] = grid
    img = Image.fromarray(arr, "RGB")
    _background_gradient(img)
    draw = ImageDraw.Draw(img, "RGBA")

    # ── Header ───────────────────────────────────────────────────
    _rr(draw, (24, 24, 1000, 148), 16, fill=PANEL_BG, outline=PANEL_EDGE, width=2)
    draw.line([(596, 40), (596, 132)], fill=PANEL_EDGE, width=2)

    # ── Left: Performance panel ───────────────────────────────────
    _rr(draw, (24, 164, 462, 364), 16, fill=PANEL_BG, outline=PANEL_EDGE, width=2)
    draw.text((44, 176), "PERFORMANCE POINTS", font=FM(_F_HDR), fill=TEXT_LOW)
    # Track ring drawn once; arc + glow are drawn dynamically
    draw.ellipse(
        (_PERF_CX - _PERF_R, _PERF_CY - _PERF_R, _PERF_CX + _PERF_R, _PERF_CY + _PERF_R),
        outline=(20, 34, 22), width=10,
    )

    # ── Left: Current Season panel ────────────────────────────────
    _rr(draw, (24, 380, 462, 598), 16, fill=PANEL_BG, outline=PANEL_EDGE, width=2)
    for i, key in enumerate(_STAT_KEYS):
        draw.text((44, 416 + i * 26), key, font=FL(_F_KEY), fill=TEXT_MID)

    # ── Left: Overall Ranked panel ────────────────────────────────
    _rr(draw, (24, 614, 462, 836), 16, fill=PANEL_BG, outline=PANEL_EDGE, width=2)
    draw.text((44, 626), "OVERALL RANKED", font=FM(_F_HDR), fill=TEXT_LOW)
    for i, key in enumerate(_STAT_KEYS):
        draw.text((44, 660 + i * 24), key, font=FL(_F_KEY), fill=TEXT_MID)

    # ── Right: KD History panel ───────────────────────────────────
    _rr(draw, (478, 164, 1000, 372), 16, fill=PANEL_BG, outline=PANEL_EDGE, width=2)
    draw.text((498, 176), "KD HISTORY", font=FM(_F_HDR), fill=TEXT_LOW)
    _rr(draw, (498, 196, 980, 352), 8, fill=GRAPH_BG)

    # ── Right: Game History panel ─────────────────────────────────
    _rr(draw, (478, 388, 1000, 596), 16, fill=PANEL_BG, outline=PANEL_EDGE, width=2)
    draw.text((498, 400), "GAME HISTORY", font=FM(_F_HDR), fill=TEXT_LOW)
    _rr(draw, (498, 420, 980, 576), 8, fill=GRAPH_BG)

    # ── Right: Casual + Custom panel ──────────────────────────────
    _rr(draw, (478, 612, 1000, 720), 16, fill=PANEL_BG, outline=PANEL_EDGE, width=2)
    draw.text((498, 624), "CASUAL + CUSTOM", font=FM(_F_HDR), fill=TEXT_LOW)
    draw.text((498, 650), "Total Kills",    font=FL(_F_KEY), fill=TEXT_MID)
    draw.text((498, 674), "Total Deaths",   font=FL(_F_KEY), fill=TEXT_MID)
    draw.text((750, 650), "KD Ratio",       font=FL(_F_KEY), fill=TEXT_MID)

    # ── Right: Smurf Chance panel ─────────────────────────────────
    _rr(draw, (478, 736, 1000, 836), 16, fill=PANEL_BG, outline=PANEL_EDGE, width=2)
    draw.text((498, 748), "SMURF CHANCE", font=FM(_F_HDR), fill=TEXT_LOW)

    # ── Footer ────────────────────────────────────────────────────
    _rr(draw, (24, 852, 1000, 1000), 16, fill=PANEL_BG, outline=PANEL_EDGE, width=2)
    draw.line([(357, 872), (357, 984)], fill=PANEL_EDGE, width=2)
    draw.line([(667, 872), (667, 984)], fill=PANEL_EDGE, width=2)
    draw.text((44,  874), "KD (ALL RANKED)",   font=FM(_F_HDR), fill=TEXT_LOW)
    _cx_text(draw, 512, 874, "PERFORMANCE SCORE", FM(_F_HDR), TEXT_LOW)
    draw.text((687, 874), "RANKED GAMES",       font=FM(_F_HDR), fill=TEXT_LOW)

    # ── Watermark ─────────────────────────────────────────────────
    wm = "cwazy stats bot"
    draw.text((SIZE - _tw(draw, wm, FL(_F_WATER)) - 20, SIZE - 20), wm, font=FL(_F_WATER), fill=TEXT_LOW)

    return img.copy()


_STATIC_TEMPLATE: Image.Image = _build_static_template()


# ── Graph helpers ─────────────────────────────────────────────────────────────

def _draw_kd_graph(
    draw: ImageDraw.ImageDraw,
    seasonal_data: list[dict],
    gx: int, gy: int, gw: int, gh: int,
) -> None:
    """Bar chart of per-season KD — all seasons, with Y-axis markers and reference lines."""
    if not seasonal_data:
        _cx_text(draw, gx + gw // 2, gy + gh // 2 - 8, "No data", FL(_F_GRAPH_LBL), TEXT_LOW)
        return

    data    = seasonal_data          # all seasons — no cap
    n       = len(data)
    max_kd  = max(max(s["kd"] for s in data) * 1.15, 2.5)
    y_mgn   = 28                     # left margin for Y-axis number labels
    x_lbl_h = 16                     # bottom margin for season labels
    pad_r   = 4
    plot_x  = gx + y_mgn
    plot_y  = gy + 4
    plot_w  = gw - y_mgn - pad_r
    plot_h  = gh - x_lbl_h - 6
    bot     = plot_y + plot_h

    # Y-axis reference lines + number labels
    for mark in [m for m in [0.5, 1.0, 1.5, 2.0, 2.5, 3.0] if m <= max_kd * 0.97]:
        ry    = bot - int((mark / max_kd) * plot_h)
        alpha = 90 if mark == 1.0 else 35
        draw.line([(plot_x, ry), (plot_x + plot_w, ry)], fill=(*TEXT_LOW, alpha), width=1)
        lbl = f"{mark:.1f}"
        draw.text((gx, ry - _th(draw, lbl, FL(_F_GRAPH_LBL)) // 2),
                  lbl, font=FL(_F_GRAPH_LBL), fill=TEXT_LOW)

    # Max KD accent line + value label
    max_kd_val = max(s["kd"] for s in data)
    my = bot - int((max_kd_val / max_kd) * plot_h)
    draw.line([(plot_x, my), (plot_x + plot_w, my)], fill=(*ACCENT, 60), width=1)
    ml = f"\u2191 {max_kd_val:.2f}"
    draw.text(
        (plot_x + plot_w - _tw(draw, ml, FL(_F_GRAPH_LBL)) - 2,
         my - _th(draw, ml, FL(_F_GRAPH_LBL)) - 1),
        ml, font=FL(_F_GRAPH_LBL), fill=ACCENT,
    )

    # Bars
    slot_w = max(1, plot_w // n)
    bar_w  = max(3, int(slot_w * 0.6))
    gap    = slot_w - bar_w
    x = plot_x + gap // 2
    for s in data:
        bh  = max(2, int((s["kd"] / max_kd) * plot_h))
        col = ACCENT if s["kd"] >= 1.0 else RED_C
        _rr(draw, (x, bot - bh, x + bar_w, bot), 2, fill=col)
        lbl = f"S{s['season']}"
        draw.text((x + bar_w // 2 - _tw(draw, lbl, FL(_F_GRAPH_LBL)) // 2, bot + 2),
                  lbl, font=FL(_F_GRAPH_LBL), fill=TEXT_LOW)
        x += slot_w

    # Y-axis title
    draw.text((plot_x, plot_y), "KD Ratio", font=FL(_F_GRAPH_LBL), fill=TEXT_LOW)


def _draw_games_graph(
    draw: ImageDraw.ImageDraw,
    seasonal_data: list[dict],
    gx: int, gy: int, gw: int, gh: int,
) -> None:
    """Bar chart of per-season ranked games — all seasons, with Y-axis markers."""
    if not seasonal_data:
        _cx_text(draw, gx + gw // 2, gy + gh // 2 - 8, "No data", FL(_F_GRAPH_LBL), TEXT_LOW)
        return

    data    = seasonal_data          # all seasons — no cap
    n       = len(data)
    max_g   = max(s["games"] for s in data) * 1.1
    y_mgn   = 28
    x_lbl_h = 16
    pad_r   = 4
    plot_x  = gx + y_mgn
    plot_y  = gy + 4
    plot_w  = gw - y_mgn - pad_r
    plot_h  = gh - x_lbl_h - 6
    bot     = plot_y + plot_h

    # Compute a round step so we get at most 5 ticks
    step = 5
    for cand in [5, 10, 20, 25, 50, 100, 200, 250, 500, 1000, 2000, 5000]:
        if max_g / cand <= 5:
            step = cand
            break

    # Y-axis reference lines + number labels
    g_marks = [m for m in range(step, int(max_g) + step, step) if m <= max_g * 0.97]
    for mark in g_marks:
        ry = bot - int((mark / max_g) * plot_h)
        draw.line([(plot_x, ry), (plot_x + plot_w, ry)], fill=(*TEXT_LOW, 35), width=1)
        lbl = str(mark)
        draw.text((gx, ry - _th(draw, lbl, FL(_F_GRAPH_LBL)) // 2),
                  lbl, font=FL(_F_GRAPH_LBL), fill=TEXT_LOW)

    # Max games accent line + value label
    max_g_val = max(s["games"] for s in data)
    my = bot - int((max_g_val / max_g) * plot_h)
    draw.line([(plot_x, my), (plot_x + plot_w, my)], fill=(*GRAPH_GRN, 60), width=1)
    ml = f"\u2191 {max_g_val}"
    draw.text(
        (plot_x + plot_w - _tw(draw, ml, FL(_F_GRAPH_LBL)) - 2,
         my - _th(draw, ml, FL(_F_GRAPH_LBL)) - 1),
        ml, font=FL(_F_GRAPH_LBL), fill=GRAPH_GRN,
    )

    # Bars
    slot_w = max(1, plot_w // n)
    bar_w  = max(3, int(slot_w * 0.6))
    gap    = slot_w - bar_w
    x = plot_x + gap // 2
    for s in data:
        bh = max(2, int((s["games"] / max_g) * plot_h))
        _rr(draw, (x, bot - bh, x + bar_w, bot), 2, fill=GRAPH_GRN)
        lbl = f"S{s['season']}"
        draw.text((x + bar_w // 2 - _tw(draw, lbl, FL(_F_GRAPH_LBL)) // 2, bot + 2),
                  lbl, font=FL(_F_GRAPH_LBL), fill=TEXT_LOW)
        x += slot_w

    # Y-axis title
    draw.text((plot_x, plot_y), "Games Played", font=FL(_F_GRAPH_LBL), fill=TEXT_LOW)


# ── Rank badge helper ─────────────────────────────────────────────────────────

def _rank_color(rank: int) -> tuple:
    if rank == 0:
        return (45, 60, 48)
    if rank <= 3:
        return (175, 145, 55)
    if rank <= 6:
        return (140, 170, 185)
    return (110, 90, 55)


# ── Public render function ────────────────────────────────────────────────────

def render_stats_card(data: dict) -> Image.Image:
    """
    Render a 1024×1024 stats card from a pre-parsed metrics dict.

    Required keys: username, clan, current_season, current, ranked, non_ranked,
    smurf_score.

    Optional (from to_metrics_dict): clan_tag, clan_role, player_id, is_developer,
    is_banned, rank, creation_year, performance_score, seasonal_data.
    """
    img  = _STATIC_TEMPLATE.copy()
    draw = ImageDraw.Draw(img, "RGBA")

    username       = data["username"]
    clan           = data.get("clan", "Unknown")
    clan_tag       = data.get("clan_tag", "")
    clan_role      = data.get("clan_role", "")
    current_season = data["current_season"]
    is_developer   = data.get("is_developer", False)
    is_banned      = data.get("is_banned", False)
    player_id      = data.get("player_id", "")
    creation_year  = data.get("creation_year")
    perf_score     = data.get("performance_score", 0)
    perf_tier      = data.get("performance_tier", "Developing")
    player_role    = data.get("player_role", "All-Rounder")
    seasonal_data  = data.get("seasonal_data", [])
    rank_val       = data.get("rank", 0)
    mmr            = data.get("mmr", 0)
    rank_idx       = _mmr_to_rank_idx(mmr)
    current        = data["current"]
    ranked         = data["ranked"]
    non_ranked     = data["non_ranked"]
    smurf_score    = data["smurf_score"]

    # ── Header: left — identity ───────────────────────────────────

    # [CLAN TAG] Username [Rank Icon] — all on one baseline
    x_cur = 44
    if clan_tag:
        tag_txt = f"[{clan_tag}]"
        draw.text((x_cur, 32), tag_txt, font=FB(_F_TITLE), fill=ACCENT)
        x_cur += _tw(draw, tag_txt, FB(_F_TITLE)) + 10
    draw.text((x_cur, 32), username, font=FB(_F_TITLE), fill=TEXT_HI)
    x_cur += _tw(draw, username, FB(_F_TITLE)) + 12

    # Rank icon inline with name — vertically centered with the title text
    _ICON_INLINE = 40
    try:
        icon_inline = _load_rank_icon(rank_idx, _ICON_INLINE)
        name_bb  = draw.textbbox((0, 0), username, font=FB(_F_TITLE))
        iy_inline = 32 + name_bb[1] + (name_bb[3] - name_bb[1] - _ICON_INLINE) // 2
        img.paste(icon_inline, (x_cur, max(iy_inline, 28)), icon_inline)
        draw = ImageDraw.Draw(img, "RGBA")
    except Exception:
        _log.warning("Could not load inline rank icon idx=%d", rank_idx)

    # Created on: YYYY  ·  ID: XXXXX
    meta_parts: list[str] = []
    if creation_year:
        meta_parts.append(f"Created on: {creation_year}")
    if player_id:
        meta_parts.append(f"ID: {player_id}")
    if meta_parts:
        draw.text((44, 94), "  ·  ".join(meta_parts), font=FM(_F_META), fill=TEXT_MID)

    # Role
    role_txt = "Developer" if is_developer else "Player"
    draw.text((44, 118), role_txt, font=FM(_F_META), fill=TEXT_LOW)

    # ── Header: right — clan info ─────────────────────────────────

    if clan and clan != "Unknown":
        draw.text((616, 34), clan, font=FB(_F_BADGE), fill=TEXT_HI)
        if clan_role:
            draw.text((616, 66), f"Role: {clan_role}", font=FM(_F_META), fill=TEXT_MID)
    else:
        draw.text((616, 48), "No clan", font=FM(_F_META), fill=TEXT_LOW)

    status_txt   = "Banned" if is_banned else "Clean"
    status_color = RED_C if is_banned else GREEN
    sx = 616 + _tw(draw, "Status: ", FL(_F_KEY))
    draw.text((616, 94), "Status: ", font=FL(_F_KEY), fill=TEXT_MID)
    draw.text((sx,  94), status_txt, font=FL(_F_KEY), fill=status_color)
    draw.text((616, 118), f"Season {current_season}", font=FL(_F_KEY), fill=TEXT_LOW)

    # ── Performance circle ────────────────────────────────────────

    if perf_score > 0:
        _arc_glow(img, _PERF_CX, _PERF_CY, _PERF_R, perf_score, ACCENT)
        draw = ImageDraw.Draw(img, "RGBA")
        arc_end = -90 + 360 * (perf_score / 100)
        arc_bbox = (
            _PERF_CX - _PERF_R, _PERF_CY - _PERF_R,
            _PERF_CX + _PERF_R, _PERF_CY + _PERF_R,
        )
        draw.arc(arc_bbox, start=-90, end=arc_end, fill=ACCENT, width=10)

    # Properly center number using full bbox (accounts for font ascent/descent offset)
    num_txt  = str(perf_score)
    num_bb   = draw.textbbox((0, 0), num_txt, font=FB(_F_PERF_NUM))
    draw.text(
        (_PERF_CX - (num_bb[0] + num_bb[2]) // 2,
         _PERF_CY - (num_bb[1] + num_bb[3]) // 2),
        num_txt, font=FB(_F_PERF_NUM), fill=TEXT_HI,
    )

    # Description text — right of the circle
    tx = _PERF_CX + _PERF_R + 18
    line1     = f"{perf_score} points out of 100"
    l1_bb     = draw.textbbox((0, 0), line1, font=FM(_F_KEY))
    l1_h      = l1_bb[3] - l1_bb[1]
    l1_w      = l1_bb[2] - l1_bb[0]
    desc_lines = [
        "based on overall stats and",
        "seasonal performance trends.",
        "Higher the Better.",
    ]
    line_gap  = _th(draw, "Ag", FL(_F_KEY)) + 5
    total_h   = l1_h + 8 + len(desc_lines) * line_gap + line_gap + 4
    ty        = _PERF_CY - total_h // 2
    draw.text((tx, ty), line1, font=FM(_F_KEY), fill=TEXT_HI)
    draw.line([(tx, ty + l1_h + 1), (tx + l1_w, ty + l1_h + 1)], fill=TEXT_HI, width=1)
    for i, dline in enumerate(desc_lines):
        draw.text((tx, ty + l1_h + 8 + i * line_gap), dline, font=FL(_F_KEY), fill=TEXT_MID)
    # Playstyle role
    role_y   = ty + l1_h + 8 + len(desc_lines) * line_gap + 4
    role_pre = "Playstyle: "
    draw.text((tx, role_y), role_pre, font=FL(_F_KEY), fill=TEXT_LOW)
    draw.text((tx + _tw(draw, role_pre, FL(_F_KEY)), role_y), player_role, font=FM(_F_KEY), fill=ACCENT)

    # ── Current Season: header + values ──────────────────────────

    cs_hdr = f"CURRENT SEASON (S{current_season})"
    draw.text((44, 392), cs_hdr, font=FM(_F_HDR), fill=TEXT_LOW)

    kd_col_c = ACCENT if current["kd"] >= 1.0 else RED_C
    wr_col_c = GREEN  if current["winrate"] >= 50 else RED_C

    cur_rows = [
        (f"{current['kills']} / {current['deaths']}", TEXT_HI),
        (str(current.get("assists", "-")),            TEXT_MID),
        (str(current["kd"]),                          kd_col_c),
        (f"{current['wins']} / {current['losses']}",  TEXT_HI),
        (f"{current['winrate']}%",                    wr_col_c),
        (str(current["games"]),                       TEXT_MID),
        (str(current.get("avg_kpg", "-")),            TEXT_MID),
    ]
    for i, (val, col) in enumerate(cur_rows):
        vw = _tw(draw, val, FB(_F_VAL_SM))
        draw.text((_LEFT_RIGHT_X - vw, 416 + i * 26 - 1), val, font=FB(_F_VAL_SM), fill=col)

    # ── Overall Ranked: values ────────────────────────────────────

    kd_col_r = ACCENT if ranked["kd"] >= 1.0 else RED_C
    wr_col_r = GREEN  if ranked["winrate"] >= 50 else RED_C

    rnk_rows = [
        (f"{ranked['kills']} / {ranked['deaths']}", TEXT_HI),
        (str(ranked.get("assists", "-")),           TEXT_MID),
        (str(ranked["kd"]),                         kd_col_r),
        (f"{ranked['wins']} / {ranked['losses']}",  TEXT_HI),
        (f"{ranked['winrate']}%",                   wr_col_r),
        (str(ranked["total_games"]),                TEXT_MID),
        (str(ranked.get("avg_kpg", "-")),           TEXT_MID),
    ]
    for i, (val, col) in enumerate(rnk_rows):
        vw = _tw(draw, val, FB(_F_VAL_SM))
        draw.text((_LEFT_RIGHT_X - vw, 660 + i * 24 - 1), val, font=FB(_F_VAL_SM), fill=col)

    # ── KD History graph ──────────────────────────────────────────

    _draw_kd_graph(draw, seasonal_data, _R_X0, 196, _G_W, 156)

    n_seasons  = len(seasonal_data)
    avg_kd_str = (
        str(round(sum(s["kd"] for s in seasonal_data) / n_seasons, 2))
        if n_seasons else "—"
    )
    draw.text((_R_X0, 358), f"Seasons: {n_seasons}", font=FL(_F_GRAPH_LBL), fill=TEXT_MID)
    avg_txt = f"Avg KD: {avg_kd_str}"
    draw.text((_R_X1 - _tw(draw, avg_txt, FL(_F_GRAPH_LBL)), 358),
              avg_txt, font=FL(_F_GRAPH_LBL), fill=ACCENT)

    # ── Game History graph ────────────────────────────────────────

    _draw_games_graph(draw, seasonal_data, _R_X0, 420, _G_W, 156)

    rg_txt = f"Ranked Games: {ranked['total_games']}"
    draw.text((_R_X0, 582), f"Seasons: {n_seasons}", font=FL(_F_GRAPH_LBL), fill=TEXT_MID)
    draw.text((_R_X1 - _tw(draw, rg_txt, FL(_F_GRAPH_LBL)), 582),
              rg_txt, font=FL(_F_GRAPH_LBL), fill=TEXT_MID)

    # ── Casual + Custom ───────────────────────────────────────────

    kills_txt  = str(non_ranked["kills"])
    deaths_txt = str(non_ranked.get("deaths", "-"))
    nr_kd_col  = ACCENT if non_ranked["kd"] >= 1.0 else RED_C
    nr_kd_txt  = str(non_ranked["kd"])

    draw.text((_R_X1 - _tw(draw, kills_txt,  FB(_F_VAL_SM)) - (980 - 700), 650),
              kills_txt,  font=FB(_F_VAL_SM), fill=TEXT_HI)
    draw.text((_R_X1 - _tw(draw, deaths_txt, FB(_F_VAL_SM)) - (980 - 700), 674),
              deaths_txt, font=FB(_F_VAL_SM), fill=TEXT_HI)
    draw.text((_R_X1 - _tw(draw, nr_kd_txt, FB(_F_VAL_SM)), 660),
              nr_kd_txt, font=FB(_F_VAL_SM), fill=nr_kd_col)

    # ── Smurf bar ─────────────────────────────────────────────────

    smurf_fill = RED_C if smurf_score >= 65 else ACCENT if smurf_score >= 35 else GREEN
    _progress_bar(draw, _R_X0, 772, _G_W, 18, smurf_score / 100, smurf_fill)
    pct_txt = f"{smurf_score}%"
    _cx_text(draw, _R_X0 + _G_W // 2, 798, pct_txt, FB(_F_BAR_PCT), smurf_fill)

    # ── Footer ────────────────────────────────────────────────────

    kd_col_f = ACCENT if ranked["kd"] >= 1.0 else RED_C
    draw.text((44,  908), str(ranked["kd"]),          font=FB(_F_DISPLAY), fill=kd_col_f)
    draw.text((687, 908), str(ranked["total_games"]), font=FB(_F_DISPLAY), fill=TEXT_HI)

    # ── Performance center column ─────────────────────────────────
    # Left half  (x≈375): score number / role underneath
    # Right half (x≈520): tier label / vertical legend reference

    _TIER_DATA = [
        ("75 <-> 100", "Elite",      GREEN,    75),
        ("50 <-> 75",  "Strong",     ACCENT,   50),
        ("25 <-> 50",  "Developing", TEXT_MID, 25),
        ("0 <-> 25",   "Could do better :)",       RED_C,     0),
    ]
    _active    = next(i for i, (*_, mn) in enumerate(_TIER_DATA) if perf_score >= mn)
    _tier_col  = _TIER_DATA[_active][2]

    # Score — left-aligned, same y as the outer column values
    draw.text((375, 908), str(perf_score), font=FB(_F_DISPLAY), fill=ACCENT)

    # Role — below the score
    draw.text((375, 958), player_role, font=FM(_F_META), fill=TEXT_MID)

    # Tier label — right half, top-aligned with score
    draw.text((520, 908), perf_tier, font=FM(_F_HDR), fill=_tier_col)

    # Vertical legend — right half, active tier full-bright, others dim
    _LFNT = FL(_F_WATER)
    for i, (rng, lbl, col, _) in enumerate(_TIER_DATA):
        leg_y    = 938 + i * 14
        is_act   = (i == _active)
        rng_fill = TEXT_MID if is_act else TEXT_LOW
        lbl_fill = col      if is_act else TEXT_LOW
        pre = f"{rng}: "
        draw.text((520, leg_y), pre, font=_LFNT, fill=rng_fill)
        draw.text((520 + _tw(draw, pre, _LFNT), leg_y), lbl, font=_LFNT, fill=lbl_fill)

    return img
