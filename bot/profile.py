"""
bot/profile.py

Discord embed builder and interactive stats view — combined in one module.
"""

from __future__ import annotations

import asyncio
import io
import random as _random

import pathlib

import discord

from config.constants import EMBED_FOOTER, VIEW_TIMEOUT
from core.playtime import playtime_embed_fields
from core.profile import Profile, BanType, BanReason, MemberRank, parse_profile
from core.smurf import calculate_smurf_score
from db.store import (
    get_search_count, get_linked_account, get_user_theme, set_user_theme,
    get_peak_concurrent, get_player_trust_factor, get_player_tags,
)
from rendering.stats_card import render_stats_card
from utils.executor import render_image_async

_ASSETS = pathlib.Path(__file__).parent.parent / "assets"


# ── Help card file factory ────────────────────────────────────────────────────

def _ensure_help_asset(asset: pathlib.Path, page: str) -> bytes:
    if not asset.exists():
        from rendering.help_card import render_help_card_unlinked, render_help_card_linked
        img = render_help_card_unlinked() if page == "general" else render_help_card_linked()
        asset.parent.mkdir(parents=True, exist_ok=True)
        img.save(asset, "PNG", optimize=True)
    return asset.read_bytes()


async def get_help_file(page: str = "general") -> discord.File:
    asset = _ASSETS / ("help_card_unlinked.png" if page == "general" else "help_card_linked.png")
    fname = "help_unlinked.png"              if page == "general" else "help_linked.png"
    loop  = asyncio.get_running_loop()
    data  = await loop.run_in_executor(None, _ensure_help_asset, asset, page)
    return discord.File(io.BytesIO(data), filename=fname)


async def get_accounts_graph_file() -> discord.File:
    from rendering.accounts_graph import get_accounts_graph_bytes
    loop = asyncio.get_running_loop()
    data = await loop.run_in_executor(None, get_accounts_graph_bytes)
    return discord.File(io.BytesIO(data), filename="accounts_graph.png")


def build_help_embed(page: str = "general") -> discord.Embed:
    clr   = discord.Color.from_rgb(48, 160, 80)
    fname = "help_unlinked.png" if page == "general" else "help_linked.png"
    return discord.Embed(color=clr).set_image(url=f"attachment://{fname}")


# ── Helpers ───────────────────────────────────────────────────────────────────

def _format_duration(seconds: int) -> str:
    if seconds <= 0:
        return "Permanent"
    intervals = [
        (365 * 24 * 3600, "year"),
        (30  * 24 * 3600, "month"),
        (24  * 3600,      "day"),
        (3600,            "hour"),
        (60,              "minute"),
    ]
    parts = []
    remaining = seconds
    for unit_secs, unit_name in intervals:
        count = remaining // unit_secs
        if count > 0:
            parts.append(f"{count} {unit_name}{'s' if count > 1 else ''}")
            remaining -= count * unit_secs
    return ", ".join(parts) if parts else "< 1 minute"


_ROMAN = {1: "I", 2: "II", 3: "III", 4: "IV"}

def _mmr_to_rank_tag(mmr: int) -> str:
    if mmr >= 1950:
        return "Elite Ops"
    if mmr >= 1800:
        return "Spec Ops"
    tiered = [
        (1700, 25, "Master"),
        (1600, 25, "Diamond"),
        (1500, 25, "Platinum"),
        (1400, 25, "Gold"),
        (1300, 25, "Silver"),
        (1200, 25, "Bronze"),
    ]
    for base, step, name in tiered:
        if mmr >= base:
            div = min((mmr - base) // step + 1, 4)
            return f"{name} {_ROMAN[div]}"
    if mmr >= 1175: return "Iron IV"
    if mmr >= 1150: return "Iron III"
    if mmr >= 1125: return "Iron II"
    return "Iron I"


_BAN_TYPE_LABEL   = {BanType.UNKNOWN:   "Standard"}
_BAN_REASON_LABEL = {BanReason.UNKNOWN: "Unknown / Unspecified"}


# ── Combined stats helper ─────────────────────────────────────────────────────

def _combine_metrics(metrics_list: list[dict]) -> dict:
    """Aggregate stats across all accounts. Every field is explicitly merged — nothing inherits silently."""
    def _kd(k: int, d: int) -> float:
        return round(k / d, 2) if d > 0 else float(k)
    def _wr(w: int, t: int) -> float:
        return round(w / t * 100, 2) if t > 0 else 0.0

    # Ranked totals
    rk = sum(m["ranked"]["kills"]          for m in metrics_list)
    rd = sum(m["ranked"]["deaths"]         for m in metrics_list)
    ra = sum(m["ranked"].get("assists", 0) for m in metrics_list)
    rw = sum(m["ranked"]["wins"]           for m in metrics_list)
    rl = sum(m["ranked"]["losses"]         for m in metrics_list)
    rt = rw + rl

    # Casual totals
    cas_k = sum(m.get("casual", {}).get("kills",   0) for m in metrics_list)
    cas_d = sum(m.get("casual", {}).get("deaths",  0) for m in metrics_list)
    cas_a = sum(m.get("casual", {}).get("assists", 0) for m in metrics_list)
    cas_w = sum(m.get("casual", {}).get("wins",    0) for m in metrics_list)
    cas_l = sum(m.get("casual", {}).get("losses",  0) for m in metrics_list)

    # Custom totals
    cus_k = sum(m.get("custom", {}).get("kills",   0) for m in metrics_list)
    cus_d = sum(m.get("custom", {}).get("deaths",  0) for m in metrics_list)
    cus_a = sum(m.get("custom", {}).get("assists", 0) for m in metrics_list)

    # Non-ranked (casual + custom combined)
    nrk = cas_k + cus_k
    nrd = cas_d + cus_d

    # Current season: sum across all accounts (each may be in a different season)
    cur_k = sum(m.get("current", {}).get("kills",   0) for m in metrics_list)
    cur_d = sum(m.get("current", {}).get("deaths",  0) for m in metrics_list)
    cur_a = sum(m.get("current", {}).get("assists", 0) for m in metrics_list)
    cur_w = sum(m.get("current", {}).get("wins",    0) for m in metrics_list)
    cur_l = sum(m.get("current", {}).get("losses",  0) for m in metrics_list)
    cur_t = cur_w + cur_l

    # Playtime: sum per-account estimates so each account's own winrate is preserved
    pts = [m.get("playtime", {}) for m in metrics_list]
    combined_playtime = {
        "ranked_hrs":     round(sum(p.get("ranked_hrs",     0.0) for p in pts), 1),
        "total_hrs":      round(sum(p.get("total_hrs",      0.0) for p in pts), 1),
        "total_low_hrs":  round(sum(p.get("total_low_hrs",  0.0) for p in pts), 1),
        "total_high_hrs": round(sum(p.get("total_high_hrs", 0.0) for p in pts), 1),
        "ranked_games":   rt,
        "ranked_avg_min": round(
            sum(p.get("ranked_avg_min", 0.0) * p.get("ranked_games", 0) for p in pts) / rt, 2
        ) if rt > 0 else 0.0,
        "avg_rounds": round(
            sum(p.get("avg_rounds", 0.0) * p.get("ranked_games", 0) for p in pts) / rt, 1
        ) if rt > 0 else 0.0,
    }

    # Leaderboard: best (lowest non-zero) position across accounts
    lb_positions = [m.get("leaderboard_position", 0) for m in metrics_list if m.get("leaderboard_position", 0) > 0]
    best_lb = min(lb_positions) if lb_positions else 0

    return {
        "clan":          metrics_list[0].get("clan", "Unknown"),
        "clan_tag":      metrics_list[0].get("clan_tag", ""),
        "clan_role":     metrics_list[0].get("clan_role", ""),
        "player_id":     metrics_list[0].get("player_id"),
        "is_developer":  any(m.get("is_developer", False) for m in metrics_list),
        "is_banned":     any(m.get("is_banned", False)    for m in metrics_list),
        "rank":          max(m.get("rank", 0) for m in metrics_list),
        "current_season": max(
            (m.get("current_season") for m in metrics_list if isinstance(m.get("current_season"), int)),
            default="-",
        ),
        "creation_year": metrics_list[0].get("creation_year"),
        "ranked": {
            "kills":       rk,
            "deaths":      rd,
            "assists":     ra,
            "wins":        rw,
            "losses":      rl,
            "kd":          _kd(rk, rd),
            "winrate":     _wr(rw, rt),
            "total_games": rt,
            "avg_kpg":     round(rk / rt, 2) if rt > 0 else 0.0,
        },
        "non_ranked": {"kills": nrk, "deaths": nrd, "kd": _kd(nrk, nrd)},
        "casual": {
            "kills":   cas_k, "deaths": cas_d, "assists": cas_a,
            "wins":    cas_w, "losses": cas_l, "kd": _kd(cas_k, cas_d),
        },
        "custom": {
            "kills":   cus_k, "deaths": cus_d, "assists": cus_a,
            "kd": _kd(cus_k, cus_d),
        },
        "current": {
            "kills":   cur_k, "deaths": cur_d, "assists": cur_a,
            "wins":    cur_w, "losses": cur_l,
            "kd":      _kd(cur_k, cur_d),
            "winrate": _wr(cur_w, cur_t),
            "games":   cur_t,
            "avg_kpg": round(cur_k / cur_t, 2) if cur_t > 0 else 0.0,
        },
        "playtime":              combined_playtime,
        "most_played_season":    None,
        "leaderboard_position":  best_lb,
        "mmr":                   max(m["mmr"] for m in metrics_list),
        "performance_score":     0,
        "performance_tier":      "N/A",
        "performance_reasoning": "",
        "player_role":           "N/A",
        "seasonal_data":         _merge_seasonal([m.get("seasonal_data", []) for m in metrics_list]),
        "seasonal_data_accounts": [m.get("seasonal_data", []) for m in metrics_list],
        "_combined":             True,
    }


def _merge_seasonal(accounts: list[list[dict]]) -> list[dict]:
    """Build a single merged seasonal_data: union of seasons, summed games, weighted-avg KD."""
    all_seasons = sorted({e["season"] for acc in accounts for e in acc})
    by_season   = [{e["season"]: e for e in acc} for acc in accounts]
    merged = []
    for s in all_seasons:
        games = sum(by_season[i].get(s, {}).get("games", 0) for i in range(len(accounts)))
        wkd   = sum(
            by_season[i].get(s, {}).get("kd", 0) * by_season[i].get(s, {}).get("games", 0)
            for i in range(len(accounts))
        )
        merged.append({"season": s, "kd": round(wkd / games, 2) if games else 0.0, "games": games})
    return merged


# ── Embed builders ────────────────────────────────────────────────────────────

def build_minimal_embed(username: str, profile: Profile, metrics: dict,
                        highest_elo: int | None = None) -> discord.Embed:
    embed = discord.Embed(
        title=f"📊 Profile Stats — {username}",
        color=discord.Color.from_rgb(72, 172, 96),
    )
    mmr = metrics["mmr"]
    elo_value = f"{mmr} — {_mmr_to_rank_tag(mmr)}"
    if highest_elo and highest_elo > mmr:
        elo_value += f"\nHighest recorded ELO by Syrnyk — **{highest_elo}** ({_mmr_to_rank_tag(highest_elo)})"
    embed.add_field(name="Current ELO", value=elo_value, inline=False)

    embed.set_footer(text=EMBED_FOOTER)
    embed.set_image(url="attachment://stats.png")
    return embed


def build_combined_embed(display_name: str, combined: dict) -> discord.Embed:
    ranked = combined["ranked"]
    embed = discord.Embed(
        title=f"📊 Combined Stats — {display_name}",
        color=discord.Color.from_rgb(72, 172, 96),
    )
    embed.add_field(
        name="Combined Ranked (all accounts)",
        value=(
            f"K: {ranked['kills']} | W: {ranked['wins']}\n"
            f"D: {ranked['deaths']} | L: {ranked['losses']}\n"
            f"KD: {ranked['kd']} | WinRate: {ranked['winrate']}%\n"
            f"Games: {ranked['total_games']}"
        ),
        inline=False,
    )
    casual = combined.get("casual", {})
    if casual.get("kills", 0) > 0 or casual.get("wins", 0) > 0:
        embed.add_field(
            name="Combined Casual",
            value=(
                f"K: {casual['kills']} | W: {casual.get('wins', '-')}\n"
                f"D: {casual['deaths']} | L: {casual.get('losses', '-')}\n"
                f"KD: {casual['kd']}"
            ),
            inline=True,
        )
    custom = combined.get("custom", {})
    if custom.get("kills", 0) > 0:
        embed.add_field(
            name="Combined Custom",
            value=f"K: {custom['kills']}\nD: {custom['deaths']}\nKD: {custom['kd']}",
            inline=True,
        )
    pt = combined.get("playtime", {})
    if pt and pt.get("ranked_games", 0) > 0:
        total_hrs = pt.get("total_hrs", 0)
        embed.add_field(name="Playtime", value=f"**Total: ~{total_hrs:,} hrs** *(±10%)*", inline=False)
    embed.add_field(
        name="Note",
        value="-# Performance points are per-account only.",
        inline=False,
    )
    embed.set_footer(text=EMBED_FOOTER)
    embed.set_image(url="attachment://stats.png")
    return embed


def build_profile_embed(username: str, metrics: dict, smurf_score: float) -> discord.Embed:
    current    = metrics["current"]
    ranked     = metrics["ranked"]
    non_ranked = metrics["non_ranked"]
    most_played = metrics.get("most_played_season")

    embed = discord.Embed(
        title=f"📊 Profile Stats — {username}",
        color=discord.Color.from_rgb(72, 172, 96),
    )
    embed.add_field(name="Clan",              value=metrics["clan"], inline=False)
    embed.add_field(name="Smurf Detection %", value=f"{smurf_score}%", inline=False)
    embed.add_field(
        name="Current Ranked Stats",
        value=(
            f"K: {current['kills']} | W: {current['wins']}\n"
            f"D: {current['deaths']} | L: {current['losses']}\n"
            f"KD: {current['kd']} | WinRate: {current['winrate']}%\n"
            f"Played Games: {current['games']}"
        ),
        inline=False,
    )
    embed.add_field(
        name="Overall Ranked",
        value=(
            f"K: {ranked['kills']} | W: {ranked['wins']}\n"
            f"D: {ranked['deaths']} | L: {ranked['losses']}\n"
            f"KD: {ranked['kd']} | WinRate: {ranked['winrate']}%\n"
            f"Played Games: {ranked['total_games']}"
        ),
        inline=False,
    )
    if most_played:
        embed.add_field(
            name="Most Played Season",
            value=f"Season {most_played['season']}, {most_played['percentage']}%",
            inline=False,
        )
    embed.add_field(
        name="Casual + Custom Combined",
        value=f"Total Kills: {non_ranked['kills']} | K/D: {non_ranked['kd']}",
        inline=False,
    )
    embed.set_footer(text=EMBED_FOOTER)
    embed.set_image(url="attachment://stats.png")
    return embed


def build_complete_embed(username: str, profile: Profile, metrics: dict, smurf_score: float) -> discord.Embed:
    ranked      = metrics["ranked"]
    casual      = metrics.get("casual", {})
    custom      = metrics.get("custom", {})
    most_played = metrics.get("most_played_season")

    embed = discord.Embed(
        title=f"📋 Complete Data — {username}",
        color=discord.Color.from_rgb(72, 172, 96),
    )

    yi = profile.basicInfo.year_info
    year_str  = str(yi["definite"]) if yi["definite"] else "Unknown"
    conf_note = " (estimated)" if yi["confidence"] in ("medium", "low") else ""
    embed.add_field(name="Account", value=f"Created: {year_str}{conf_note}", inline=False)

    if profile.clan:
        c = profile.clan
        embed.add_field(
            name="Clan",
            value=(
                f"Name: {c.basicInfo.name}\n"
                f"Tag: [{c.basicInfo.tag}]\n"
                f"Role: {c.role}\n"
                f"Clan ID: {c.id}"
            ),
            inline=False,
        )
    else:
        embed.add_field(name="Clan", value="Not in a clan", inline=False)

    if profile.ban:
        b = profile.ban
        ban_type   = _BAN_TYPE_LABEL.get(b.Type,   f"Type {b.Type}")
        ban_reason = _BAN_REASON_LABEL.get(b.Reason, f"Reason {b.Reason}")
        time_left  = _format_duration(b.SecondsLeft)
        embed.add_field(
            name="⛔ Ban",
            value=f"Type: {ban_type}\nReason: {ban_reason}\nTime remaining: {time_left}",
            inline=False,
        )
    else:
        embed.add_field(name="Ban", value="Not banned", inline=False)

    embed.add_field(
        name="Smurf Detection %",
        value=(
            f"{smurf_score}%\n"
            "-# Based on k/d, win rate and casual stats. "
            "Higher % = more suspicious. 0 to 30% is typical."
        ),
        inline=False,
    )

    reasoning = metrics.get("performance_reasoning", "")
    if reasoning:
        embed.add_field(
            name="Performance Score",
            value=f"{metrics['performance_score']}/100 — {reasoning}",
            inline=False,
        )

    lb_pos = metrics.get("leaderboard_position") or 0
    if lb_pos > 0:
        embed.add_field(name="Global Leaderboard", value=f"#{lb_pos:,}", inline=False)

    if most_played:
        embed.add_field(
            name="Most Played Season",
            value=f"Season {most_played['season']}, {most_played['percentage']}%",
            inline=False,
        )

    if casual:
        embed.add_field(
            name="Casual",
            value=(
                f"K: {casual['kills']} | W: {casual.get('wins', '-')}\n"
                f"D: {casual['deaths']} | L: {casual.get('losses', '-')}\n"
                f"KD: {casual['kd']}"
            ),
            inline=True,
        )

    if custom:
        embed.add_field(
            name="Custom",
            value=f"K: {custom['kills']}\nD: {custom['deaths']}\nKD: {custom['kd']}",
            inline=True,
        )

    pt = metrics.get("playtime", {})
    if pt and pt.get("ranked_games", 0) > 0:
        for name, value in playtime_embed_fields(
            result         = pt,
            ranked_winrate = ranked["winrate"] / 100,
        ):
            embed.add_field(name=name, value=value, inline=False)

    embed.set_footer(text=EMBED_FOOTER)
    embed.set_image(url="attachment://stats.png")
    return embed




def build_about_embed(search_count: int = 0, server_count: int = 0,
                      peak_concurrent: int = 0) -> discord.Embed:
    embed = discord.Embed(title="Who's Syrnyk?", color=discord.Color.from_rgb(72, 172, 96))
    embed.add_field(
        name="​",
        value=(
            "A fella who's gonna fetch and analyze C-Ops stats, "
            "made by @itsmynoi (mynoi / noi). Always there for ya."
        ),
        inline=False,
    )
    embed.add_field(name="Searches", value=f"**{search_count:,}** profiles looked up so far.", inline=True)
    embed.add_field(name="Servers",  value=f"Active in **{server_count}** server{'s' if server_count != 1 else ''}.", inline=True)
    if peak_concurrent > 0:
        embed.add_field(name="Peak Concurrent Users", value=f"all time peak: **{peak_concurrent}**", inline=False)
    embed.add_field(
        name="Want to add Syrnyk to your Discord server?",
        value="Awesome — hit me up (@itsmynoi) and we'll set it up.",
        inline=False,
    )
    embed.set_footer(text=EMBED_FOOTER)
    embed.set_image(url="attachment://accounts_graph.png")
    return embed


# ── Not-linked messages for theme buttons ─────────────────────────────────────

_NOT_LINKED_MSGS = [
    "bro who even are you 💀 link your account first → /link",
    "can't save settings for a ghost 👻 do /link first",
    "you're not real to me yet, link yourself → /link",
    "identity crisis detected 🫠 try /link before changing themes",
]


# ── Account label helper ──────────────────────────────────────────────────────

def _account_label(idx: int) -> str:
    return {0: "Main", 1: "2nd", 2: "3rd"}.get(idx, f"{idx + 1}th")


# ── Main stats view ───────────────────────────────────────────────────────────

class ProfileStatsView(discord.ui.View):

    def __init__(
        self,
        username: str,
        metrics: dict,
        profile: Profile,
        smurf_score: float,
        theme: str = "green",
        highest_elo: int | None = None,
        server_count: int = 0,
        all_accounts: list[tuple[str, str | None]] | None = None,
        api_client=None,
        trust_factor: str = "not_reported",
        tags: list[str] | None = None,
    ) -> None:
        super().__init__(timeout=VIEW_TIMEOUT)
        self.username     = username
        self.server_count = server_count
        self.metrics      = metrics
        self.profile      = profile
        self.smurf_score  = smurf_score
        self.theme        = theme
        self.highest_elo  = highest_elo
        self.trust_factor = trust_factor
        self.tags         = tags or []
        self._page        = "stats"

        # Multi-account state: list of (ign, custom_label_or_None)
        self.all_accounts      = all_accounts or []
        self.api_client        = api_client
        self._active_acc_idx   = 0
        self._is_combined      = False
        self._combined_metrics: dict | None = None
        self._combined_name:    str         = ""
        # Profile+metrics cache: ign.lower() → (profile, metrics)
        self._acc_cache: dict[str, tuple[Profile, dict]] = {
            username.lower(): (profile, metrics)
        }
        # Render cache: "ign:theme" or "_combined:theme" → PNG bytes
        self._render_cache: dict[str, bytes] = {}

        self._refresh_theme_buttons()
        self._refresh_page_buttons()

        if len(self.all_accounts) > 1:
            self._add_account_buttons()

    _PAGE_LABELS = {"stats": "Stats", "complete": "Complete data", "help": "Help", "about": "Who's Syrnyk"}

    def _refresh_page_buttons(self) -> None:
        active = self._PAGE_LABELS[self._page]
        for item in self.children:
            if isinstance(item, discord.ui.Button) and item.label in self._PAGE_LABELS.values():
                item.style = discord.ButtonStyle.primary if item.label == active else discord.ButtonStyle.secondary

    def _refresh_theme_buttons(self) -> None:
        for item in self.children:
            if not isinstance(item, discord.ui.Button):
                continue
            if item.label == "🌑 Dark Theme":
                item.style = discord.ButtonStyle.primary if self.theme == "green" else discord.ButtonStyle.secondary
            elif item.label == "☀️ Light Theme":
                item.style = discord.ButtonStyle.primary if self.theme == "soft" else discord.ButtonStyle.secondary

    def _btn_label(self, idx: int) -> str:
        """Return the display label for an account button — custom label or default."""
        _, custom = self.all_accounts[idx]
        return custom if custom else _account_label(idx)

    def _refresh_account_buttons(self) -> None:
        for item in self.children:
            if not isinstance(item, discord.ui.Button) or item.row != 2:
                continue
            if item.label == "Combined":
                item.style = discord.ButtonStyle.primary if self._is_combined else discord.ButtonStyle.secondary
            else:
                for idx in range(len(self.all_accounts[:4])):
                    if item.label == self._btn_label(idx):
                        item.style = (
                            discord.ButtonStyle.primary
                            if (not self._is_combined and idx == self._active_acc_idx)
                            else discord.ButtonStyle.secondary
                        )

    def _add_account_buttons(self) -> None:
        for idx, (ign, _) in enumerate(self.all_accounts[:4]):
            btn = discord.ui.Button(
                label=self._btn_label(idx),
                style=discord.ButtonStyle.primary if idx == 0 else discord.ButtonStyle.secondary,
                row=2,
            )
            btn.callback = self._make_account_cb(idx, ign)
            self.add_item(btn)

        combined_btn = discord.ui.Button(label="Combined", style=discord.ButtonStyle.secondary, row=2)
        combined_btn.callback = self._combined_cb
        self.add_item(combined_btn)

    def _make_account_cb(self, idx: int, ign: str):
        async def callback(interaction: discord.Interaction) -> None:
            await interaction.response.defer()
            key = ign.lower()
            if key not in self._acc_cache:
                if self.api_client is None:
                    await interaction.followup.send("API client not available.", ephemeral=True)
                    return
                raw = await self.api_client.fetch_profile(ign)
                if not raw:
                    await interaction.followup.send(f"Profile for **{ign}** not found.", ephemeral=True)
                    return
                p = parse_profile(raw)
                m = p.to_metrics_dict()
                self._acc_cache[key] = (p, m)

            p, m          = self._acc_cache[key]
            self.username = ign
            self.metrics  = m
            self.profile  = p
            _r = m["ranked"]
            _nr = m["non_ranked"]
            self.smurf_score = calculate_smurf_score(
                ranked_k         = _r["kills"],
                ranked_d         = _r["deaths"],
                ranked_w         = _r["wins"],
                ranked_l         = _r["losses"],
                non_ranked_kills = _nr["kills"],
            )
            # Fetch trust factor + tags for the switched-to account
            loop = asyncio.get_event_loop()
            self.trust_factor = await loop.run_in_executor(None, get_player_trust_factor, p.basicInfo.userID)
            self.tags         = await loop.run_in_executor(None, get_player_tags,          p.basicInfo.userID)
            self._render_cache.pop(f"{ign.lower()}:{self.theme}", None)
            self._active_acc_idx = idx
            self._is_combined    = False
            self._page           = "stats"
            self._refresh_page_buttons()
            self._refresh_account_buttons()

            file  = await self._render_card()
            embed = build_minimal_embed(ign, p, m, highest_elo=self.highest_elo)
            await interaction.edit_original_response(embed=embed, attachments=[file], view=self)

        return callback

    async def _combined_cb(self, interaction: discord.Interaction) -> None:
        await interaction.response.defer()

        # Fetch any missing accounts
        for ign, _ in self.all_accounts:
            key = ign.lower()
            if key not in self._acc_cache:
                if self.api_client is None:
                    await interaction.followup.send("API client not available.", ephemeral=True)
                    return
                raw = await self.api_client.fetch_profile(ign)
                if raw:
                    p = parse_profile(raw)
                    self._acc_cache[key] = (p, p.to_metrics_dict())

        all_metrics = [
            self._acc_cache[ign.lower()][1]
            for ign, _ in self.all_accounts
            if ign.lower() in self._acc_cache
        ]
        if len(all_metrics) < 2:
            await interaction.followup.send("Could not load all accounts for combined view.", ephemeral=True)
            return

        self._combined_metrics = _combine_metrics(all_metrics)
        self._combined_name    = " + ".join(ign for ign, _ in self.all_accounts)
        self._is_combined      = True
        self._page             = "stats"
        # Invalidate stale combined render (data may have refreshed)
        self._render_cache.pop(f"_combined:{self.theme}", None)
        self._refresh_page_buttons()
        self._refresh_account_buttons()

        file  = await self._render_card()
        embed = build_combined_embed(self._combined_name, self._combined_metrics)
        await interaction.edit_original_response(embed=embed, attachments=[file], view=self)

    async def on_timeout(self) -> None:
        self._render_cache.clear()
        self._acc_cache.clear()
        self.stop()

    def _render_data(self) -> dict:
        if self._is_combined and self._combined_metrics is not None:
            return {
                **self._combined_metrics,
                "smurf_score":  0,
                "username":     self._combined_name,
                "theme":        self.theme,
                "trust_factor": "not_reported",
                "tags":         [],
                "player_level": {"level": 0, "current_xp": 0, "next_level_xp": 0, "xp_progress": 0.0},
            }
        pl = self.profile.basicInfo.playerLevel
        return {
            **self.metrics,
            "smurf_score":  self.smurf_score,
            "username":     self.username,
            "theme":        self.theme,
            "trust_factor": self.trust_factor,
            "tags":         self.tags,
            "player_level": {
                "level":         pl.level,
                "current_xp":    pl.current_xp,
                "next_level_xp": pl.next_level_xp,
                "xp_progress":   pl.xp_progress,
            },
        }

    async def _render_card(self) -> discord.File:
        key = f"_combined:{self.theme}" if self._is_combined else f"{self.username.lower()}:{self.theme}"
        if key not in self._render_cache:
            image = await render_image_async(render_stats_card, self._render_data())
            buf   = io.BytesIO()
            image.save(buf, "PNG", optimize=True)
            self._render_cache[key] = buf.getvalue()
        return discord.File(io.BytesIO(self._render_cache[key]), filename="stats.png")

    @discord.ui.button(label="Stats", style=discord.ButtonStyle.secondary, row=0)
    async def stats_page(self, interaction: discord.Interaction, _button: discord.ui.Button) -> None:
        self._page = "stats"
        self._refresh_page_buttons()
        file = await self._render_card()
        if self._is_combined and self._combined_metrics is not None:
            embed = build_combined_embed(self._combined_name, self._combined_metrics)
        else:
            embed = build_minimal_embed(self.username, self.profile, self.metrics, highest_elo=self.highest_elo)
        await interaction.response.edit_message(embed=embed, attachments=[file], view=self)

    @discord.ui.button(label="Complete data", style=discord.ButtonStyle.secondary, row=0)
    async def complete_data(self, interaction: discord.Interaction, _button: discord.ui.Button) -> None:
        self._page = "complete"
        self._refresh_page_buttons()
        file = await self._render_card()
        if self._is_combined and self._combined_metrics is not None:
            embed = build_combined_embed(self._combined_name, self._combined_metrics)
        else:
            embed = build_complete_embed(self.username, self.profile, self.metrics, self.smurf_score)
        await interaction.response.edit_message(embed=embed, attachments=[file], view=self)

    @discord.ui.button(label="Help", style=discord.ButtonStyle.secondary, row=0)
    async def help_page(self, interaction: discord.Interaction, _button: discord.ui.Button) -> None:
        self._page = "help"
        self._refresh_page_buttons()
        await interaction.response.defer()
        f = await get_help_file("general")
        await interaction.edit_original_response(embed=build_help_embed("general"), attachments=[f], view=self)

    @discord.ui.button(label="Who's Syrnyk", style=discord.ButtonStyle.secondary, row=0)
    async def about_page(self, interaction: discord.Interaction, _button: discord.ui.Button) -> None:
        self._page = "about"
        self._refresh_page_buttons()
        loop  = asyncio.get_event_loop()
        count = await loop.run_in_executor(None, get_search_count)
        db_peak = await loop.run_in_executor(None, get_peak_concurrent)
        peak  = db_peak
        graph = await get_accounts_graph_file()
        await interaction.response.edit_message(
            embed=build_about_embed(count, self.server_count, peak_concurrent=peak),
            attachments=[graph],
            view=self,
        )

    @discord.ui.button(label="📋 Copy ID", style=discord.ButtonStyle.secondary, row=1)
    async def copy_id(self, interaction: discord.Interaction, _button: discord.ui.Button) -> None:
        if self._is_combined:
            await interaction.response.send_message("Combined view — no single player ID.", ephemeral=True)
            return
        player_id = self.metrics.get("player_id", "")
        await interaction.response.send_message(str(player_id), ephemeral=True)

    @discord.ui.button(label="🌑 Dark Theme", style=discord.ButtonStyle.secondary, row=1)
    async def theme_green(self, interaction: discord.Interaction, _button: discord.ui.Button) -> None:
        await self._apply_theme(interaction, "green")

    @discord.ui.button(label="☀️ Light Theme", style=discord.ButtonStyle.secondary, row=1)
    async def theme_soft(self, interaction: discord.Interaction, _button: discord.ui.Button) -> None:
        await self._apply_theme(interaction, "soft")

    async def _apply_theme(self, interaction: discord.Interaction, theme: str) -> None:
        await interaction.response.defer()
        loop   = asyncio.get_event_loop()
        linked = await loop.run_in_executor(None, get_linked_account, interaction.user.id)
        if not linked:
            await interaction.followup.send(_random.choice(_NOT_LINKED_MSGS), ephemeral=True)
            return
        await loop.run_in_executor(None, set_user_theme, interaction.user.id, theme)
        self.theme = theme
        self._render_cache.clear()  # theme change invalidates all cached renders
        self._refresh_theme_buttons()
        file = await self._render_card()
        if self._is_combined and self._combined_metrics is not None:
            embed = build_combined_embed(self._combined_name, self._combined_metrics)
        else:
            embed = build_minimal_embed(self.username, self.profile, self.metrics, highest_elo=self.highest_elo)
        await interaction.edit_original_response(embed=embed, attachments=[file], view=self)


# ── Standalone help/about view (used by /help slash command) ──────────────────

class HelpView(discord.ui.View):
    """Always shows both toggle buttons; active one is highlighted green."""

    def __init__(self, server_count: int = 0, page: str = "general") -> None:
        super().__init__(timeout=VIEW_TIMEOUT)
        self.server_count = server_count
        self._page = page
        self._refresh_buttons()

    def _refresh_buttons(self) -> None:
        for item in self.children:
            if not isinstance(item, discord.ui.Button):
                continue
            if item.label == "Open to All":
                item.style = discord.ButtonStyle.success if self._page == "general" else discord.ButtonStyle.secondary
            elif item.label == "Requires /link":
                item.style = discord.ButtonStyle.success if self._page == "linked" else discord.ButtonStyle.secondary

    @discord.ui.button(label="Open to All", style=discord.ButtonStyle.success)
    async def unlinked(self, interaction: discord.Interaction, _button: discord.ui.Button) -> None:
        self._page = "general"
        self._refresh_buttons()
        await interaction.response.defer()
        f = await get_help_file("general")
        await interaction.edit_original_response(
            embed=build_help_embed("general"), attachments=[f], view=self
        )

    @discord.ui.button(label="Requires /link", style=discord.ButtonStyle.secondary)
    async def linked(self, interaction: discord.Interaction, _button: discord.ui.Button) -> None:
        self._page = "linked"
        self._refresh_buttons()
        await interaction.response.defer()
        f = await get_help_file("advanced")
        await interaction.edit_original_response(
            embed=build_help_embed("advanced"), attachments=[f], view=self
        )

    @discord.ui.button(label="Who's Syrnyk", style=discord.ButtonStyle.secondary)
    async def about(self, interaction: discord.Interaction, _button: discord.ui.Button) -> None:
        loop    = asyncio.get_event_loop()
        count   = await loop.run_in_executor(None, get_search_count)
        db_peak = await loop.run_in_executor(None, get_peak_concurrent)
        graph   = await get_accounts_graph_file()
        await interaction.response.edit_message(
            embed=build_about_embed(count, self.server_count, peak_concurrent=db_peak),
            attachments=[graph],
            view=AboutView(self.server_count),
        )


class AboutView(discord.ui.View):

    def __init__(self, server_count: int = 0) -> None:
        super().__init__(timeout=VIEW_TIMEOUT)
        self.server_count = server_count

    @discord.ui.button(label="Help", style=discord.ButtonStyle.secondary)
    async def help_page(self, interaction: discord.Interaction, _button: discord.ui.Button) -> None:
        await interaction.response.defer()
        f = await get_help_file("general")
        await interaction.edit_original_response(
            embed=build_help_embed("general"), attachments=[f], view=HelpView(self.server_count)
        )
