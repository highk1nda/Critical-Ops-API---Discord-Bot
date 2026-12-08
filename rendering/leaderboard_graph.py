"""
rendering/leaderboard_graph.py

Renders compact line-chart images for leaderboard history (rank, rating, player count).
Returns a PIL Image; caller saves to PNG bytes as needed.

Supported chart types
─────────────────────
  render_rank_chart(points, title, subject)
      Y axis: rank number — inverted so rank #1 is at the top.
  render_value_chart(points, title, subject, y_label)
      Y axis: any numeric value where higher is better (rating, player count, etc.).

points format: list of {"snapshot_at": ISO-timestamp-str, "value": int/float}
"""

from __future__ import annotations

import io
from datetime import datetime, timezone
from typing import Sequence

import numpy as np
from PIL import Image, ImageDraw

from rendering.stats_card import (
    _THEMES,
    FB, FM, FL,
    _tw_c, _th_c,
    _F_TITLE, _F_HDR, _F_KEY, _F_WATER,
)

_W   = 900
_H   = 380
_PAD = 20          # outer canvas padding
_YLBL_W = 54       # reserved width for Y-axis labels
_XLBL_H = 22       # reserved height for X-axis labels
_IPAD = 16         # inner panel padding


# ── helpers ───────────────────────────────────────────────────────────────────

def _rr(draw: ImageDraw.ImageDraw, xy: tuple, radius: int = 10,
        fill=None, outline=None, width: int = 1) -> None:
    draw.rounded_rectangle(xy, radius=radius, fill=fill, outline=outline, width=width)


def _parse_ts(ts: str) -> datetime:
    try:
        return datetime.fromisoformat(ts).astimezone(timezone.utc)
    except Exception:
        return datetime.now(timezone.utc)


def _fmt_date(dt: datetime, span_days: float) -> str:
    if span_days <= 7:
        return dt.strftime("%b %d")
    if span_days <= 90:
        return dt.strftime("%b %d")
    return dt.strftime("%b '%y")


def _nice_ticks(lo: float, hi: float, n: int = 5) -> list[float]:
    """Generate ~n evenly spaced, human-readable tick values between lo and hi."""
    if hi == lo:
        return [lo]
    raw_step = (hi - lo) / max(n - 1, 1)
    magnitude = 10 ** (len(str(int(raw_step))) - 1) if raw_step >= 1 else 1
    steps = [1, 2, 5, 10, 20, 25, 50, 100, 200, 250, 500, 1000, 2000, 5000]
    step = next((s * magnitude for s in steps if s * magnitude >= raw_step), raw_step)
    start = int(lo / step) * step
    ticks = []
    v = start
    while v <= hi + step * 0.01:
        ticks.append(v)
        v += step
    return [t for t in ticks if lo - step * 0.1 <= t <= hi + step * 0.1]


# ── core renderer ─────────────────────────────────────────────────────────────

def _render_chart(
    points: Sequence[dict],
    title: str,
    subject: str,
    y_label: str,
    invert_y: bool,
) -> Image.Image:
    """
    Internal renderer shared by rank and value charts.

    points: list of {"snapshot_at": str, "value": number}
    invert_y: True for rank charts (lower rank number = better = top of graph).
    """
    c = _THEMES["green"]

    # ── Canvas ────────────────────────────────────────────────────────────────
    arr = np.full((_H, _W, 3), c["BG_DARK"], dtype=np.uint8)
    grid_col = np.array(c["GRID"], dtype=np.uint8)
    for i in range(0, _H, 48):
        arr[i, :] = grid_col
    for i in range(0, _W, 48):
        arr[:, i] = grid_col
    img  = Image.fromarray(arr, "RGB")
    draw = ImageDraw.Draw(img, "RGBA")

    fnt_title = FB(_F_TITLE)
    fnt_hdr   = FM(_F_HDR)
    fnt_key   = FL(_F_KEY)
    fnt_water = FL(_F_WATER)

    title_h = _th_c("Xg", fnt_title)
    hdr_h   = _th_c("Xg", fnt_hdr)
    key_h   = _th_c("Xg", fnt_key)

    # ── Header panel ──────────────────────────────────────────────────────────
    hdr_panel_h = _IPAD + title_h + 6 + hdr_h + _IPAD
    hdr_y0 = _PAD
    hdr_y1 = hdr_y0 + hdr_panel_h
    _rr(draw, (_PAD, hdr_y0, _W - _PAD, hdr_y1), 10,
        fill=c["PANEL_BG"], outline=c["PANEL_EDGE"])

    draw.text((_PAD + _IPAD, hdr_y0 + _IPAD), title,
              font=fnt_title, fill=c["TEXT_HI"])
    draw.text((_PAD + _IPAD, hdr_y0 + _IPAD + title_h + 6), subject,
              font=fnt_hdr, fill=c["TEXT_MID"])

    # ── Chart panel ───────────────────────────────────────────────────────────
    chart_y0 = hdr_y1 + 8
    chart_y1 = _H - _PAD
    _rr(draw, (_PAD, chart_y0, _W - _PAD, chart_y1), 10,
        fill=c["PANEL_MID"], outline=c["PANEL_EDGE"])

    # Plot area inside chart panel
    px0 = _PAD + _IPAD + _YLBL_W
    px1 = _W - _PAD - _IPAD
    py0 = chart_y0 + _IPAD
    py1 = chart_y1 - _IPAD - _XLBL_H
    pw  = px1 - px0
    ph  = py1 - py0

    # ── Data ──────────────────────────────────────────────────────────────────
    if not points:
        msg = "No historical data yet."
        draw.text(
            (px0 + pw // 2 - _tw_c(msg, fnt_hdr) // 2, py0 + ph // 2),
            msg, font=fnt_hdr, fill=c["TEXT_LOW"],
        )
        _watermark(draw, fnt_water, c)
        return img

    values = [float(p["value"]) for p in points]
    dates  = [_parse_ts(p["snapshot_at"]) for p in points]

    val_min = min(values)
    val_max = max(values)
    if val_min == val_max:
        val_min -= 1
        val_max += 1

    span_days = (dates[-1] - dates[0]).total_seconds() / 86400 if len(dates) > 1 else 1

    # Y ticks
    y_ticks = _nice_ticks(val_min, val_max, 5)
    tick_lo  = y_ticks[0]
    tick_hi  = y_ticks[-1]

    def _to_py(v: float) -> int:
        frac = (v - tick_lo) / (tick_hi - tick_lo) if tick_hi != tick_lo else 0.5
        if invert_y:
            return py0 + int(frac * ph)
        else:
            return py1 - int(frac * ph)

    # Y grid lines + labels
    lbl_x0 = _PAD + _IPAD
    for tick in y_ticks:
        gy = _to_py(tick)
        if py0 <= gy <= py1:
            draw.line([(px0, gy), (px1, gy)], fill=c["PANEL_EDGE"], width=1)
            lbl = f"#{int(tick)}" if invert_y else str(int(tick))
            lw  = _tw_c(lbl, fnt_key)
            draw.text((lbl_x0 + _YLBL_W - lw - 4, gy - key_h // 2),
                      lbl, font=fnt_key, fill=c["TEXT_LOW"])

    # Y axis label (rotated text not trivial in Pillow — use abbreviated in-chart instead)
    draw.text((lbl_x0, py0), y_label, font=fnt_key, fill=c["TEXT_LOW"])

    # X axis ticks — pick up to 6 evenly spaced labels
    n_pts = len(dates)
    max_xlabels = 6
    step  = max(1, n_pts // max_xlabels)
    label_idxs = list(range(0, n_pts, step))
    if label_idxs[-1] != n_pts - 1:
        label_idxs.append(n_pts - 1)

    ts_lo = dates[0].timestamp()
    ts_hi = dates[-1].timestamp()
    ts_span = ts_hi - ts_lo or 1

    def _to_px(dt: datetime) -> int:
        frac = (dt.timestamp() - ts_lo) / ts_span
        return px0 + int(frac * pw)

    for idx in label_idxs:
        lx  = _to_px(dates[idx])
        lbl = _fmt_date(dates[idx], span_days)
        lw  = _tw_c(lbl, fnt_key)
        draw.text((lx - lw // 2, py1 + 4), lbl, font=fnt_key, fill=c["TEXT_LOW"])
        draw.line([(lx, py1), (lx, py1 + 3)], fill=c["PANEL_EDGE"], width=1)

    # Baseline
    draw.line([(px0, py1), (px1, py1)], fill=c["PANEL_EDGE"], width=2)

    # ── Line + dots ───────────────────────────────────────────────────────────
    coords = [(_to_px(d), _to_py(v)) for d, v in zip(dates, values)]

    # Filled area under the line
    if len(coords) >= 2:
        poly = list(coords) + [(coords[-1][0], py1), (coords[0][0], py1)]
        fill_col = (*c["ACCENT"], 30)
        draw.polygon(poly, fill=fill_col)

    # Line segments
    accent = c["ACCENT"]
    for i in range(len(coords) - 1):
        draw.line([coords[i], coords[i + 1]], fill=accent, width=3)

    # Dots
    DOT_R = 4
    for (x, y), v in zip(coords, values):
        draw.ellipse((x - DOT_R, y - DOT_R, x + DOT_R, y + DOT_R),
                     fill=accent, outline=c["TEXT_HI"], width=1)

    # Highlight best point
    if invert_y:
        best_v   = min(values)
        best_lbl = f"#{int(best_v)}"
    else:
        best_v   = max(values)
        best_lbl = str(int(best_v))

    best_idx = values.index(best_v)
    bx, by   = coords[best_idx]
    draw.ellipse((bx - DOT_R - 2, by - DOT_R - 2, bx + DOT_R + 2, by + DOT_R + 2),
                 fill=c["TEXT_HI"], outline=accent, width=2)
    lw = _tw_c(best_lbl, fnt_key)
    draw.text((bx - lw // 2, by - key_h - DOT_R - 3), best_lbl, font=fnt_key, fill=c["TEXT_HI"])

    _watermark(draw, fnt_water, c)
    return img


def _watermark(draw: ImageDraw.ImageDraw, fnt, c: dict) -> None:
    wm = "cwazy stats bot"
    draw.text((_W - _tw_c(wm, fnt) - _PAD, _H - _th_c(wm, fnt) - 4),
              wm, font=fnt, fill=c["TEXT_LOW"])


# ── Public API ────────────────────────────────────────────────────────────────

def render_rank_chart(
    points: Sequence[dict],
    title: str,
    subject: str = "",
) -> Image.Image:
    """
    Render a rank history line chart (rank 1 at top).

    points: [{"snapshot_at": "2026-01-01T00:00:00+00:00", "value": 5}, ...]
    """
    return _render_chart(points, title, subject, y_label="Rank", invert_y=True)


def render_value_chart(
    points: Sequence[dict],
    title: str,
    subject: str = "",
    y_label: str = "Value",
) -> Image.Image:
    """
    Render a generic value history line chart (higher = better, at top).

    points: [{"snapshot_at": "2026-01-01T00:00:00+00:00", "value": 2100}, ...]
    """
    return _render_chart(points, title, subject, y_label=y_label, invert_y=False)


def chart_to_bytes(img: Image.Image) -> bytes:
    buf = io.BytesIO()
    img.save(buf, "PNG", optimize=True)
    return buf.getvalue()
