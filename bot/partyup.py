"""
bot/partyup.py

/partyup command — checks if a group of players can queue ranked together
based on Critical Ops Season 17 matchmaking search ranges.
"""

from __future__ import annotations

import random

import discord

from config.constants import EMBED_FOOTER
from bot.profile import _mmr_to_rank_tag


# ---------------------------------------------------------------------------
# Matchmaking search range per rank tier (MMR lower bound → search bounds)
# ---------------------------------------------------------------------------
# Based on official Season 17 Rating Search Range Table.
# Format: (tier_min_mmr, tier_max_mmr, search_floor, search_ceiling)
# search_ceiling=9999 means "up to Elite Ops" (no effective upper limit).

_SEARCH_RANGES: list[tuple[int, int, int, int]] = [
    # tier_min  tier_max   floor  ceiling
    (0,          1199,      0,     1399),  # Iron        → Iron I – Silver IV
    (1200,       1299,      0,     1399),  # Bronze      → Iron I – Silver IV
    (1300,       1399,      0,     1499),  # Silver      → Iron I – Gold IV
    (1400,       1499,   1300,     1599),  # Gold        → Silver I – Platinum IV
    (1500,       1599,   1400,     1699),  # Platinum    → Gold I – Diamond IV
    (1600,       1699,   1500,     1799),  # Diamond     → Platinum I – Master IV
    (1700,       1799,   1600,     9999),  # Master      → Diamond I – Elite Ops
    (1800,       1949,   1700,     9999),  # Spec Ops    → Master I – Elite Ops
    (1950,       9999,   1700,     9999),  # Elite Ops   → Master I – Elite Ops
]


def _search_range(mmr: int) -> tuple[int, int]:
    for tier_min, tier_max, floor_, ceil_ in _SEARCH_RANGES:
        if tier_min <= mmr <= tier_max:
            return floor_, ceil_
    return 0, 9999


def _rank_label(mmr: int, in_placements: bool) -> str:
    if in_placements:
        return f"Calibrating (~{mmr})"
    return f"{_mmr_to_rank_tag(mmr)} ({mmr})"


# ---------------------------------------------------------------------------
# Roast messages
# ---------------------------------------------------------------------------

_TOO_HIGH_ROASTS = [
    "{hi} is too goated to play with yall 💀",
    "{hi} said nah, I don't play with peasants 👑",
    "{hi} is built different, the rest are just NPCs fr",
    "bro {hi} left the lobby the moment they saw {lo}'s rank 😭",
    "{hi} is on a whole different server mentally and literally",
    "the game won't let {hi} carry that hard, matchmaking said no 🚫",
    "{hi} peaked so hard the game won't let them back down here",
    "tell {lo} to grind harder, {hi} ain't got all day 🗿",
    "{hi} can't be seen with {lo} — reputation on the line bro",
    "system said: {hi} is too elite for this friend group 😔",
]

_TOO_LOW_ROASTS = [
    "{lo} is cooked — way too bronze for this lobby 🍳",
    "bro {lo} is still in tutorial mode 💀",
    "{lo} would get erased before the first round ends, game said no",
    "the matchmaking system is protecting {lo}'s feelings 🛡️",
    "{lo} needs to touch grass and some ranked games first",
    "sorry {lo}, {hi} is playing chess and you're still on checkers",
    "queue with {lo}? {hi} said absolutely not 😭",
    "{lo} hasn't unlocked that rank tier yet, keep grinding king 👊",
    "the game took one look at {lo}'s MMR and said 'nope' 🚪",
    "{lo} is so low ranked even Iron players are offended",
]


def _roast_too_high(hi: str, lo: str) -> str:
    return random.choice(_TOO_HIGH_ROASTS).format(hi=f"**{hi}**", lo=f"**{lo}**")


def _roast_too_low(lo: str, hi: str) -> str:
    return random.choice(_TOO_LOW_ROASTS).format(lo=f"**{lo}**", hi=f"**{hi}**")


# ---------------------------------------------------------------------------
# Core check
# ---------------------------------------------------------------------------

def check_party(players: list[tuple[str, int, bool]]) -> dict:
    """
    Check whether a list of (name, mmr, in_placements) players can queue together.

    Returns a dict:
        ok      bool   — True if the entire party can queue
        reason  str    — human-readable explanation when ok=False
        rows    list[dict]  — per-player {name, mmr, rank, in_range}
    """
    if not players:
        return {"ok": False, "reason": "No players provided.", "rows": []}

    # Players still in placements are treated as calibrating; they can queue
    # with anyone (we skip range checks for them but still show them).
    ranked_players = [(n, m) for n, m, cal in players if not cal]

    ok = True
    reason = ""

    if len(ranked_players) >= 2:
        hi_mmr = max(m for _, m in ranked_players)
        lo_mmr = min(m for _, m in ranked_players)

        hi_floor, hi_ceil = _search_range(hi_mmr)
        lo_floor, lo_ceil = _search_range(lo_mmr)

        # The party is valid only if the two extremes are within each other's range.
        if lo_mmr < hi_floor:
            hi_name = next(n for n, m in ranked_players if m == hi_mmr)
            lo_name = next(n for n, m in ranked_players if m == lo_mmr)
            ok = False
            reason = _roast_too_low(lo_name, hi_name)
        elif hi_mmr > lo_ceil:
            hi_name = next(n for n, m in ranked_players if m == hi_mmr)
            lo_name = next(n for n, m in ranked_players if m == lo_mmr)
            ok = False
            reason = _roast_too_high(hi_name, lo_name)

    # Per-player in_range: anchor on the highest MMR player's search range.
    # Anyone whose MMR falls within [hi_floor, hi_ceil] gets ✅; outliers get ❌.
    rows = []
    if ranked_players:
        hi_mmr = max(m for _, m in ranked_players)
        hi_floor, hi_ceil = _search_range(hi_mmr)
    else:
        hi_floor, hi_ceil = 0, 9999

    for name, mmr, in_placements in players:
        in_range = in_placements or (hi_floor <= mmr <= hi_ceil)
        rows.append({
            "name":          name,
            "mmr":           mmr,
            "rank":          _rank_label(mmr, in_placements),
            "in_placements": in_placements,
            "in_range":      in_range,
        })

    return {"ok": ok, "reason": reason, "rows": rows}


# ---------------------------------------------------------------------------
# Copy view
# ---------------------------------------------------------------------------

class PartyUpCopyView(discord.ui.View):
    def __init__(self, igns: list[str]) -> None:
        super().__init__(timeout=120)
        self._command = f"/party players: {', '.join(igns)}"

    @discord.ui.button(label="📋 Copy Command", style=discord.ButtonStyle.secondary)
    async def copy_button(self, interaction: discord.Interaction, button: discord.ui.Button) -> None:
        await interaction.response.send_message(
            f"```\n{self._command}\n```",
            ephemeral=True,
        )


# ---------------------------------------------------------------------------
# Embed builder
# ---------------------------------------------------------------------------

def build_partyup_embed(party_result: dict) -> discord.Embed:
    ok = party_result["ok"]
    rows = party_result["rows"]
    reason = party_result.get("reason", "")

    color = discord.Color.green() if ok else discord.Color.red()
    verdict = "✅  PARTY READY" if ok else "❌  NOT HAPPENING"

    embed = discord.Embed(
        title="Party Check",
        color=color,
    )

    lines = []
    for r in rows:
        icon = "✅" if r["in_range"] else "❌"
        lines.append(f"{icon}  **{r['name']}** — {r['rank']}")

    embed.description = "\n".join(lines)

    if not ok and reason:
        embed.add_field(name="Reason", value=reason, inline=False)

    embed.add_field(name="Verdict", value=f"**{verdict}**", inline=False)
    embed.set_footer(text=EMBED_FOOTER)
    return embed
