"""
rendering/accounts_graph.py

Bar chart showing approximate C-Ops account registrations by year,
derived from sequential user ID floor boundaries.
"""

from __future__ import annotations

import io

import numpy as np
from PIL import Image, ImageDraw

from rendering.stats_card import (
    _THEMES, _background_gradient, _scatter_weapons,
    FB, FM, FL,
    _tw_c, _th_c,
    SIZE,
    _F_TITLE, _F_BADGE, _F_VAL_SM, _F_KEY, _F_HDR, _F_WATER,
)

W     = 1200
_MAX_H = 800
_C    = _THEMES["green"]

# (year, approx_new_registrations, is_provisional)
# Values = next_floor − this_floor from account_year.py seed thresholds.
_YEAR_COUNTS: list[tuple[int, int, bool]] = [
    (2016, 22_109_347  -   870_351,  False),   # ~21.2M
    (2017, 76_853_304  - 22_109_347, False),   # ~54.7M
    (2018, 144_770_418 - 76_853_304, False),   # ~67.9M  ← widest gap, weakest boundary
    (2019, 160_390_089 - 144_770_418, False),  # ~15.6M
    (2020, 185_559_179 - 160_390_089, False),  # ~25.2M
    (2021, 215_234_432 - 185_559_179, False),  # ~29.7M
    (2022, 218_291_751 - 215_234_432, False),  # ~3.1M
    (2023, 241_175_941 - 218_291_751, False),  # ~22.9M
    (2024, 250_811_230 - 241_175_941, True),   # ~9.6M  — provisional 2025 boundary
    (2025,   4_011_611,               True),   # ~4.0M  — provisional (2026 ongoing)
]

_Y_MAX_M   = 80   # Y-axis ceiling in millions
_Y_TICKS_M = [0, 20, 40, 60, 80]


def _rr(draw: ImageDraw.ImageDraw, xy: tuple, radius: int = 16,
        fill=None, outline=None, width: int = 2) -> None:
    draw.rounded_rectangle(xy, radius=radius, fill=fill, outline=outline, width=width)


def _cx(draw: ImageDraw.ImageDraw, cx: int, y: int,
        text: str, fnt, fill: tuple) -> None:
    draw.text((cx - _tw_c(text, fnt) // 2, y), text, font=fnt, fill=fill)


def render_accounts_graph() -> Image.Image:
    c    = _C
    PAD  = 24
    IPAD = 28
    PGAP = 16

    # ── Background ────────────────────────────────────────────────────────────
    arr  = np.full((_MAX_H, W, 3), c["BG_DARK"], dtype=np.uint8)
    grid = np.array(c["GRID"], dtype=np.uint8)
    for i in range(0, _MAX_H, 64):
        arr[i, :] = grid
    for i in range(0, W, 64):
        arr[:, i] = grid
    img = Image.fromarray(arr, "RGB")
    _background_gradient(img, c)
    h_grad = SIZE // 3
    grad   = img.crop((0, 0, SIZE, h_grad)).resize((W, h_grad), Image.NEAREST)
    img.paste(grad, (0, 0))
    if c.get("WEAPON_TINT"):
        top = img.crop((0, 0, SIZE, SIZE))
        _scatter_weapons(top, *c["WEAPON_TINT"])
        img.paste(top, (0, 0))
        right_w = W - SIZE
        img.paste(img.crop((0, 0, right_w, SIZE)), (SIZE, 0))

    draw = ImageDraw.Draw(img, "RGBA")

    X0  = PAD
    X1  = W - PAD
    CX0 = X0 + IPAD
    CX1 = X1 - IPAD
    CW  = CX1 - CX0

    fnt_title = FB(_F_TITLE)
    fnt_hdr   = FM(_F_HDR)
    fnt_val   = FB(_F_VAL_SM)
    fnt_lbl   = FL(_F_KEY)
    fnt_badge = FB(_F_BADGE)
    fnt_water = FL(_F_WATER)

    line_h  = _th_c("Xg", fnt_lbl)
    title_h = _th_c("Hg", fnt_title)
    hdr_h   = _th_c("Hg", fnt_hdr)

    # ── Header panel ──────────────────────────────────────────────────────────
    sub_text = "C-Ops account registrations, estimated from user IDs"
    header_h = IPAD + title_h + 10 + 2 + 12 + line_h + IPAD
    hdr_y1   = PAD + header_h

    _rr(draw, (X0, PAD, X1, hdr_y1), 16, fill=c["PANEL_BG"], outline=c["PANEL_EDGE"])

    badge_txt = "Syrnyk Data"
    bw  = _tw_c(badge_txt, fnt_badge) + 26
    bh  = _th_c(badge_txt, fnt_badge) + 14
    bx  = CX1 - bw
    by  = PAD + IPAD
    _rr(draw, (bx, by, bx + bw, by + bh), 8, fill=c["PANEL_MID"], outline=c["PANEL_EDGE"])
    draw.text((bx + 13, by + 7), badge_txt, font=fnt_badge, fill=c["ACCENT"])

    title_str = "New Accounts Created by Year"
    draw.text((CX0, PAD + IPAD), title_str, font=fnt_title, fill=c["TEXT_HI"])
    ul_y = PAD + IPAD + title_h + 10
    draw.line([(CX0, ul_y), (CX0 + _tw_c(title_str, fnt_title), ul_y)],
              fill=c["ACCENT"], width=2)
    draw.text((CX0, ul_y + 14), sub_text, font=fnt_hdr, fill=c["TEXT_MID"])

    # ── Graph panel ───────────────────────────────────────────────────────────
    sec_label = "REGISTRATIONS BY YEAR"
    sec_h     = hdr_h
    panel_y0  = hdr_y1 + PGAP

    YLBL_W  = 52   # width reserved for Y-axis labels on the left
    BAR_GAP = 10   # gap between bars
    OUTER   = 20   # outer margin inside chart area (left + right of bar group)

    chart_x0 = CX0 + YLBL_W
    chart_x1 = CX1
    chart_w  = chart_x1 - chart_x0 - OUTER * 2

    n_bars   = len(_YEAR_COUNTS)
    bar_w    = max(20, (chart_w - BAR_GAP * (n_bars - 1)) // n_bars)

    val_h    = _th_c("88M", fnt_val)
    lbl_h    = line_h
    CHART_H  = 240   # pixel height of the bar area

    # total content height inside panel
    content_h = CHART_H + 6 + lbl_h   # bars + year labels

    panel_h  = IPAD + sec_h + 10 + 2 + 14 + content_h + IPAD + 4
    panel_y1 = panel_y0 + panel_h

    _rr(draw, (X0, panel_y0, X1, panel_y1), 16, fill=c["PANEL_MID"], outline=c["PANEL_EDGE"])

    # Section label stripe
    draw.rectangle((CX0, panel_y0 + IPAD - 1, CX0 + 3, panel_y0 + IPAD + sec_h + 1),
                   fill=c["ACCENT"])
    draw.text((CX0 + 10, panel_y0 + IPAD), sec_label, font=fnt_hdr, fill=c["TEXT_LOW"])
    sep_y = panel_y0 + IPAD + sec_h + 10
    draw.line([(CX0, sep_y), (CX1, sep_y)], fill=c["PANEL_EDGE"], width=2)

    # Chart coordinate system
    chart_top    = sep_y + 14 + val_h + 6   # room above bars for value labels
    chart_bottom = chart_top + CHART_H
    bar_area_x0  = chart_x0 + OUTER

    # ── Y-axis grid lines + labels ────────────────────────────────────────────
    for tick_m in _Y_TICKS_M:
        gy = chart_bottom - int(tick_m / _Y_MAX_M * CHART_H)
        draw.line([(chart_x0, gy), (chart_x1, gy)],
                  fill=c["PANEL_EDGE"] if tick_m > 0 else c["PANEL_EDGE"], width=1)
        lbl = f"{tick_m}M" if tick_m > 0 else "0"
        lx  = chart_x0 - _tw_c(lbl, fnt_lbl) - 6
        draw.text((lx, gy - line_h // 2), lbl, font=fnt_lbl, fill=c["TEXT_LOW"])

    # ── Bars ──────────────────────────────────────────────────────────────────
    ACCENT_DIM = tuple(max(0, v - 55) for v in c["ACCENT"])   # dimmed orange for provisional

    for i, (year, count, provisional) in enumerate(_YEAR_COUNTS):
        bx0 = bar_area_x0 + i * (bar_w + BAR_GAP)
        bx1 = bx0 + bar_w
        bcx = (bx0 + bx1) // 2

        frac   = min(count / (_Y_MAX_M * 1_000_000), 1.0)
        bar_h  = max(4, int(frac * CHART_H))
        by0    = chart_bottom - bar_h
        by1    = chart_bottom

        bar_fill    = ACCENT_DIM if provisional else c["ACCENT"]
        bar_outline = tuple(max(0, v - 20) for v in bar_fill)

        # Rounded top only: draw full rounded rect then fill bottom corners square
        _rr(draw, (bx0, by0, bx1, by1), 6, fill=bar_fill, outline=None)
        # Square off bottom corners
        corner_h = min(10, bar_h)
        draw.rectangle((bx0, by1 - corner_h, bx1, by1), fill=bar_fill)

        # Value label above bar
        val_m   = count / 1_000_000
        val_str = f"~{val_m:.1f}M" if provisional else f"{val_m:.1f}M"
        vx      = bcx - _tw_c(val_str, fnt_val) // 2
        vy      = by0 - val_h - 4
        draw.text((vx, vy), val_str, font=fnt_val,
                  fill=c["TEXT_MID"] if provisional else c["TEXT_HI"])

        # Year label below chart
        yr_str = str(year)
        yx     = bcx - _tw_c(yr_str, fnt_lbl) // 2
        draw.text((yx, chart_bottom + 6), yr_str, font=fnt_lbl,
                  fill=c["TEXT_LOW"] if provisional else c["TEXT_MID"])

    # Baseline
    draw.line([(chart_x0, chart_bottom), (chart_x1, chart_bottom)],
              fill=c["PANEL_EDGE"], width=2)

    # ── Footer panel ─────────────────────────────────────────────────────────
    note    = "~sus territory, 2026 is literally right now, so not counted"
    note_w  = _tw_c(note, fnt_hdr)
    foot_y0 = panel_y1 + PGAP
    foot_h  = IPAD + line_h + IPAD - 8
    foot_y1 = foot_y0 + foot_h
    FINAL_H = foot_y1 + PAD

    _rr(draw, (X0, foot_y0, X1, foot_y1), 16, fill=c["PANEL_BG"], outline=c["PANEL_EDGE"])
    mid_x = (X0 + X1) // 2
    draw.text((mid_x - note_w // 2, foot_y0 + IPAD - 8), note,
              font=fnt_hdr, fill=c["TEXT_LOW"])

    # Watermark
    wm = "cwazy stats bot"
    draw.text((W - _tw_c(wm, fnt_water) - 20, FINAL_H - 18),
              wm, font=fnt_water, fill=c["TEXT_LOW"])

    return img.crop((0, 0, W, FINAL_H))


# ── Cache ─────────────────────────────────────────────────────────────────────

_CACHE: bytes | None = None  # busted on module reload


def get_accounts_graph_bytes() -> bytes:
    global _CACHE
    if _CACHE is None:
        buf = io.BytesIO()
        render_accounts_graph().save(buf, "PNG", optimize=True)
        _CACHE = buf.getvalue()
    return _CACHE
