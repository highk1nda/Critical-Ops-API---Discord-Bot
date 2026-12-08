"""
rendering/help_card.py

Two help card images sent together by /help:
  Card 1 — General (unlinked): header + general commands + footer
  Card 2 — Linked:             header + linked features + crosshair commands + footer
"""

from __future__ import annotations

import io
import random
import re

import numpy as np
from PIL import Image, ImageDraw, ImageFont

from rendering.stats_card import (
    _THEMES,
    _scatter_weapons,
    _background_gradient,
    FB, FM, FL,
    _tw_c, _th_c,
    SIZE,
    _F_TITLE, _F_BADGE,
    _F_VAL_SM, _F_KEY,
    _F_HDR, _F_WATER,
    _TAGLINES,
)

W      = 1200
_MAX_H = 3000
_C     = _THEMES["green"]

_EMOJI_RE = re.compile(
    "[\U0001F000-\U0001FAFF☀-➿⬀-⯿︀-️]+",
    flags=re.UNICODE,
)


def _draw_emoji_text(img: Image.Image, draw: ImageDraw.ImageDraw,
                     xy: tuple, text: str, font: ImageFont.FreeTypeFont,
                     fill: tuple) -> None:
    """Draw text using pilmoji when emoji are present, plain draw.text otherwise."""
    if not _EMOJI_RE.search(text):
        draw.text(xy, text, font=font, fill=fill)
        return
    from pilmoji import Pilmoji
    with Pilmoji(img) as pj:
        pj.text(xy, text, fill=fill, font=font, emoji_position_offset=(0, 4))


# ── Help content ──────────────────────────────────────────────────────────────

_GENERAL_CMDS: list[tuple[str, str]] = [
    ("/syr <IGN or @mention>",
     "Stalk... I mean, check a player's C-Ops stats."),
    ("/syrid <ID>",
     "Same as /syr but by numeric player ID."),
    ("/party <IGNs>",
     "Check if a squad can queue ranked together. Separate IGNs with commas."),
    ("/report",
     "Open a private report ticket. Admins review and file via the ticket channel."),
    ("/boost",
     "See why you should boost the server. Free perks, no downsides."),
]

_LINKED_HIGHLIGHT_A = "/mystats"
_LINKED_HIGHLIGHT_B = "/mycrosshair"

_LINKED_CMDS: list[tuple[str, str]] = [
    ("/mystats",
     "Your stats card, all your stats, and none of the shame"),
    ("/mycrosshair",
     "Your saved crosshairs, and the one you claim is 'best'"),
    ("/account add <IGN>",
     "Link an extra C-Ops account,  same 20 second emblem verification"),
    ("/account label <IGN> [name]",
     "Give your linked accounts custom display labels (Main, Smurf, Ranked…)"),
    ("/account unlink",
     "Remove all your linked accounts, crosshairs are kept (unless you request deletion)"),
]

_CROSSHAIR_LEFT: list[tuple[str, str]] = [
    ("/crosshair add <code> [label]",
     "Save your crosshair code (max 8 slots)\nRequires a linked account because chaos is expensive"),
    ("/crosshair list [IGN]",
     "See your crosshairs or snoop on someone else's"),
    ("/crosshair best <slot>",
     'Choose your best crosshair\nYes, the one you swear gives "better aim" ⭐ (marked by a star)'),
    ("/crosshair switch <from> <to>",
     "Swap two slots or move to an empty one"),
]

_CROSSHAIR_RIGHT: list[tuple[str, str]] = [
    ("/crosshair remove <slot>",
     'Delete the crosshair\nFor when "this one felt cursed"'),
    ("/crosshair players",
     "Pulls the whole database of all players and amount of crosshairs saved"),
    ("/crosshair rename <slot> [label]",
     "Give a crosshair a new name\nLeave label empty to clear it entirely"),
    ("/crosshair copy <IGN> <slot>",
     "Copy (steal) someone else's crosshair into your collection"),
]

_FOOTER_UNLINKED = (
    "Start with /account link <IGN> to unlock /mystats, /mycrosshair, themes and more"
    "takes 5 seconds, reading this footer probably took longer"
)
_FOOTER_LINKED = (
    "All features on this card require a linked account -> /account link <IGN> if you haven't yet"
)


# ── Drawing helpers ───────────────────────────────────────────────────────────

def _rr(draw: ImageDraw.ImageDraw, xy: tuple, radius: int = 16,
        fill=None, outline=None, width: int = 2) -> None:
    draw.rounded_rectangle(xy, radius=radius, fill=fill, outline=outline, width=width)


def _cx(draw: ImageDraw.ImageDraw, cx: int, y: int,
        text: str, fnt, fill: tuple) -> None:
    draw.text((cx - _tw_c(text, fnt) // 2, y), text, font=fnt, fill=fill)


def _wrap(text: str, fnt, max_w: int) -> list[str]:
    words, lines, cur = text.split(), [], ""
    for w in words:
        test = (cur + " " + w).strip()
        if _tw_c(test, fnt) <= max_w:
            cur = test
        else:
            if cur:
                lines.append(cur)
            cur = w
    if cur:
        lines.append(cur)
    return lines


# ── Core renderer ─────────────────────────────────────────────────────────────

def _render(card: str) -> Image.Image:
    """card = 'unlinked' | 'linked'"""
    c = _C
    H = _MAX_H

    arr  = np.full((H, W, 3), c["BG_DARK"], dtype=np.uint8)
    grid = np.array(c["GRID"], dtype=np.uint8)
    for i in range(0, H, 64):
        arr[i, :] = grid
    for i in range(0, W, 64):
        arr[:, i] = grid
    img = Image.fromarray(arr, "RGB")
    _background_gradient(img, c)
    # Gradient is SIZE-wide; stretch it to full card width
    h_grad = SIZE // 3
    grad = img.crop((0, 0, SIZE, h_grad)).resize((W, h_grad), Image.NEAREST)
    img.paste(grad, (0, 0))

    if c.get("WEAPON_TINT"):
        top = img.crop((0, 0, SIZE, SIZE))
        _scatter_weapons(top, *c["WEAPON_TINT"])
        img.paste(top, (0, 0))
        # Weapon texture is SIZE-wide; tile left portion to fill the remainder
        right_w = W - SIZE
        img.paste(img.crop((0, 0, right_w, SIZE)), (SIZE, 0))

    draw = ImageDraw.Draw(img, "RGBA")

    PAD  = 24
    IPAD = 28
    PGAP = 20
    EGAP = 18
    CGAP = 16

    X0   = PAD
    X1   = W - PAD
    CX0  = X0 + IPAD
    CX1  = X1 - IPAD
    CW   = CX1 - CX0
    COLW = (CW - CGAP) // 2

    fnt_title = FB(_F_TITLE)
    fnt_hdr   = FM(_F_HDR)
    fnt_cmd   = FB(_F_VAL_SM)
    fnt_desc  = FL(_F_KEY)
    fnt_badge = FB(_F_BADGE)
    fnt_water = FL(_F_WATER)

    line_h = _th_c("Xg", fnt_desc)
    cmd_h  = _th_c("/cmd", fnt_cmd)
    pill_h = cmd_h + 16

    def _desc_lines(desc: str, col_w: int) -> list[str]:
        result = []
        for segment in desc.split("\n"):
            result.extend(_wrap(segment, fnt_desc, col_w) or [segment])
        return result

    def _entry_h(desc: str, col_w: int) -> int:
        lines = _desc_lines(desc, col_w)
        return pill_h + 8 + len(lines) * line_h + (len(lines) - 1) * 4

    def _col_h(cmds: list, col_w: int) -> int:
        return sum(_entry_h(d, col_w) for _, d in cmds) + EGAP * (len(cmds) - 1)

    _ACCENT_CMDS = {
        _LINKED_HIGHLIGHT_A,
        _LINKED_HIGHLIGHT_B,
        "/syr <IGN or @mention>",
        "/syrid <ID>",
        "/report",
        "/crosshair list [IGN]",
        "/crosshair players",
    }

    def _draw_entries(cmds: list, x0: int, x1: int, y: int) -> None:
        mx    = (x0 + x1) // 2
        col_w = x1 - x0 - 16
        for i, (cmd_txt, desc) in enumerate(cmds):
            is_accent    = cmd_txt in _ACCENT_CMDS
            pill_fill    = c["PANEL_BG"] if not is_accent else (
                c["PANEL_BG"][0] + 18, c["PANEL_BG"][1] + 8, c["PANEL_BG"][2] + 0
            )
            pill_outline = c["PANEL_EDGE"] if not is_accent else (
                c["ACCENT"][0] // 2, c["ACCENT"][1] // 2, c["ACCENT"][2] // 2
            )
            txt_color = c["ACCENT"] if is_accent else c["TEXT_HI"]
            _rr(draw, (x0, y, x1, y + pill_h), 8,
                fill=pill_fill, outline=pill_outline)
            _cx(draw, mx, y + (pill_h - cmd_h) // 2, cmd_txt, fnt_cmd, txt_color)
            y += pill_h + 8
            for line in _desc_lines(desc, col_w):
                _draw_emoji_text(img, draw, (x0 + 8, y), line, fnt_desc, c["TEXT_MID"])
                y += line_h + 4
            if i < len(cmds) - 1:
                y += EGAP

    def _section_panel(label: str, x0: int, x1: int, y: int,
                       content_h: int, label_color=None) -> tuple[int, int]:
        sec_h    = _th_c(label, fnt_hdr)
        panel_h  = IPAD + sec_h + 10 + 2 + 14 + content_h + IPAD
        panel_y1 = y + panel_h
        _rr(draw, (x0, y, x1, panel_y1), 16,
            fill=c["PANEL_MID"], outline=c["PANEL_EDGE"])
        draw.rectangle(
            (CX0, y + IPAD - 1, CX0 + 3, y + IPAD + sec_h + 1),
            fill=c["ACCENT"],
        )
        draw.text((CX0 + 10, y + IPAD), label, font=fnt_hdr,
                  fill=label_color or c["TEXT_LOW"])
        sep_y = y + IPAD + sec_h + 10
        draw.line([(CX0, sep_y), (CX1, sep_y)], fill=c["PANEL_EDGE"], width=2)
        return sep_y, panel_y1

    # ── Header ────────────────────────────────────────────────────────────────
    title_h   = _th_c("Hg", fnt_title)
    DIVIDER_X = W // 2 + 80
    LEFT_W    = DIVIDER_X - CX0 - 8
    sub_lines = _wrap(
        "cwazy stats bot. Fetching stats, and pretending your K/D isn't emotional damage.",
        fnt_hdr, LEFT_W,
    )[:2]
    sub_h    = len(sub_lines) * (line_h + 6)
    header_h = IPAD + title_h + 10 + 2 + 12 + sub_h + IPAD
    header_y1 = PAD + header_h

    _rr(draw, (X0, PAD, X1, header_y1), 16,
        fill=c["PANEL_BG"], outline=c["PANEL_EDGE"])
    draw.line([(DIVIDER_X, PAD + 16), (DIVIDER_X, header_y1 - 16)],
              fill=c["PANEL_EDGE"], width=2)

    badge_txt = "General Commands" if card == "unlinked" else "Linked Features"
    bw  = _tw_c(badge_txt, fnt_badge) + 26
    bh  = _th_c(badge_txt, fnt_badge) + 14
    bx  = CX1 - bw
    by  = PAD + IPAD
    _rr(draw, (bx, by, bx + bw, by + bh), 8,
        fill=c["PANEL_MID"], outline=c["PANEL_EDGE"])
    draw.text((bx + 13, by + 7), badge_txt, font=fnt_badge, fill=c["ACCENT"])

    draw.text((CX0, PAD + IPAD), "Commands", font=fnt_title, fill=c["TEXT_HI"])
    ul_y = PAD + IPAD + title_h + 10
    draw.line([(CX0, ul_y), (CX0 + _tw_c("Commands", fnt_title), ul_y)],
              fill=c["ACCENT"], width=2)
    sy = ul_y + 14
    for line in sub_lines:
        draw.text((CX0, sy), line, font=fnt_hdr, fill=c["TEXT_MID"])
        sy += line_h + 6

    # ── Content sections ──────────────────────────────────────────────────────
    if card == "unlinked":
        gc_sep, last_y = _section_panel(
            "GENERAL COMMANDS", X0, X1,
            y=header_y1 + PGAP,
            content_h=_col_h(_GENERAL_CMDS, CW - 16),
        )
        _draw_entries(_GENERAL_CMDS, CX0, CX1, gc_sep + 14)
        footer_note = _FOOTER_UNLINKED

    else:
        lf_sep, lf_y1 = _section_panel(
            "LINKED FEATURES  ·  REQUIRES /account link",
            X0, X1, y=header_y1 + PGAP,
            content_h=_col_h(_LINKED_CMDS, CW - 16),
            label_color=c["GREEN"],
        )
        _draw_entries(_LINKED_CMDS, CX0, CX1, lf_sep + 14)

        ch_body_h = max(_col_h(_CROSSHAIR_LEFT, COLW - 16), _col_h(_CROSSHAIR_RIGHT, COLW - 16))
        ch_sep, last_y = _section_panel(
            "CROSSHAIR COMMANDS  ·  REQUIRES /account link", X0, X1,
            y=lf_y1 + PGAP,
            content_h=ch_body_h,
            label_color=c["GREEN"],
        )
        lx1  = CX0 + COLW
        rx0  = lx1 + CGAP
        midx = lx1 + CGAP // 2
        draw.line([(midx, ch_sep + 14), (midx, ch_sep + 14 + ch_body_h)],
                  fill=c["PANEL_EDGE"], width=1)
        _draw_entries(_CROSSHAIR_LEFT,  CX0, lx1, ch_sep + 14)
        _draw_entries(_CROSSHAIR_RIGHT, rx0, CX1, ch_sep + 14)
        footer_note = _FOOTER_LINKED

    # ── Footer ────────────────────────────────────────────────────────────────
    note_lines = _wrap(footer_note, fnt_hdr, CW)
    note_h     = len(note_lines) * (line_h + 6)
    footer_h   = IPAD + note_h + IPAD
    fy0        = last_y + PGAP
    fy1        = fy0 + footer_h
    FINAL_H    = fy1 + PAD

    _rr(draw, (X0, fy0, X1, fy1), 16,
        fill=c["PANEL_BG"], outline=c["PANEL_EDGE"])
    _HIGHLIGHT = "/account link <IGN>"
    mid_x = (X0 + X1) // 2
    ny = fy0 + IPAD
    for line in note_lines:
        if _HIGHLIGHT in line:
            before, after = line.split(_HIGHLIGHT, 1)
            total_w = _tw_c(line, fnt_hdr)
            lx = mid_x - total_w // 2
            draw.text((lx, ny), before, font=fnt_hdr, fill=c["TEXT_LOW"])
            lx += _tw_c(before, fnt_hdr)
            draw.text((lx, ny), _HIGHLIGHT, font=fnt_hdr, fill=c["ACCENT"])
            lx += _tw_c(_HIGHLIGHT, fnt_hdr)
            draw.text((lx, ny), after, font=fnt_hdr, fill=c["TEXT_LOW"])
        else:
            _cx(draw, mid_x, ny, line, fnt_hdr, c["TEXT_LOW"])
        ny += line_h + 6

    # ── Watermark + tagline ───────────────────────────────────────────────────
    wm = "cwazy stats bot"
    draw.text((W - _tw_c(wm, fnt_water) - 20, FINAL_H - 20), wm, font=fnt_water, fill=c["TEXT_LOW"])
    draw.text((20, FINAL_H - 20), random.choice(_TAGLINES), font=fnt_water, fill=c["TEXT_LOW"])

    return img.crop((0, 0, W, FINAL_H))


def render_help_card_unlinked() -> Image.Image:
    return _render("unlinked")


def render_help_card_linked() -> Image.Image:
    return _render("linked")


# ── In-memory cache ───────────────────────────────────────────────────────────

_CACHE: dict[str, bytes] = {}


def get_help_card_unlinked_bytes() -> bytes:
    if "unlinked" not in _CACHE:
        buf = io.BytesIO()
        render_help_card_unlinked().save(buf, "PNG", optimize=True)
        _CACHE["unlinked"] = buf.getvalue()
    return _CACHE["unlinked"]


def get_help_card_linked_bytes() -> bytes:
    if "linked" not in _CACHE:
        buf = io.BytesIO()
        render_help_card_linked().save(buf, "PNG", optimize=True)
        _CACHE["linked"] = buf.getvalue()
    return _CACHE["linked"]
