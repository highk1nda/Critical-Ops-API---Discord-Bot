"""
bot/leaderboard.py

Handlers for leaderboard slash commands:
  /clans   [page] [search]
  /clan    tag    [action]

All functions are designed to be called from app.py after the interaction
has already been deferred.
"""

from __future__ import annotations

import io
import random
import logging
from datetime import datetime, timezone

import discord

from db.store import (
    get_clan_by_tag,
    get_clan_snapshots,
    get_clan_rank_change,
)
from rendering.leaderboard_graph import (
    render_rank_chart,
    render_value_chart,
    chart_to_bytes,
)

log = logging.getLogger(__name__)

_PER_PAGE  = 15
_GREEN_HEX = 0x48AC60   # matches GREEN  (72, 172, 96)


# ── Shared formatters ─────────────────────────────────────────────────────────

def _rank_change_str(rc: tuple[int, int, int] | None) -> str:
    if rc is None:
        return "N/A (first snapshot)"
    current, prev, change = rc
    if change > 0:
        return f"▲{change} (was #{prev})"
    if change < 0:
        return f"▼{abs(change)} (was #{prev})"
    return f"= (was #{prev})"


def _fmt_dt(iso: str | None) -> str:
    if not iso:
        return "Unknown"
    try:
        dt = datetime.fromisoformat(iso).astimezone(timezone.utc)
        return dt.strftime("%b %d, %Y")
    except Exception:
        return str(iso)


def _fmt_float(v: float | None, decimals: int = 2) -> str:
    if v is None:
        return "N/A"
    return f"{v:.{decimals}f}"


# ── /clans ────────────────────────────────────────────────────────────────────

_CROWD_WORDS = ("ppl", "dudes", "pals", "fellas", "guys")

def _build_clans_lines(rows: list[dict]) -> str:
    lines = []
    for i, row in enumerate(rows):
        if i > 0 and i % 5 == 0:
            lines.append("")
        kdr_str = _fmt_float(row.get("kdr"), 2)
        wlr_str = _fmt_float(row.get("wlr"), 2)
        players = row.get("players") or row.get("player_count") or "?"
        tag     = row.get("tag") or row.get("clan_tag") or "?"
        name    = row.get("name") or row.get("clan_name") or "?"
        crowd   = random.choice(_CROWD_WORDS)
        lines.append(
            f"`#{row['rank']:>3}` **[{tag}]** {name} **{row['rating']}**\n"
            f"      👥{players} {crowd},  {kdr_str} - K/D,  {wlr_str} - W/L%"
        )
    return "\n".join(lines)


class SearchModal(discord.ui.Modal, title="Search Clan"):
    query = discord.ui.TextInput(
        label="Clan name or tag",
        placeholder="e.g. ukry or 5i",
        max_length=30,
    )

    def __init__(self, entries: list[dict]) -> None:
        super().__init__()
        self._all_entries = entries

    async def on_submit(self, interaction: discord.Interaction) -> None:
        q = self.query.value.strip().lower()
        matches = [
            e for e in self._all_entries
            if q in (e.get("name") or "").lower()
            or q in (e.get("tag") or "").lower()
        ]
        if not matches:
            await interaction.response.send_message(
                f"No clans matching **{self.query.value}**.", ephemeral=True
            )
            return
        view  = ClansPageView(matches, highlight=q, all_entries=self._all_entries)
        embed = view._build_embed()
        await interaction.response.send_message(embed=embed, view=view, ephemeral=True)


class ClansPageView(discord.ui.View):
    """In-memory pagination — all entries are fetched once and sliced per page."""

    def __init__(
        self,
        entries: list[dict],
        page: int = 1,
        highlight: str = "",
        all_entries: list[dict] | None = None,
    ) -> None:
        super().__init__(timeout=120)
        self.entries     = entries
        self._all_entries = all_entries if all_entries is not None else entries
        self.page        = page
        self.highlight   = highlight
        self.total_pages = max(1, (len(entries) + _PER_PAGE - 1) // _PER_PAGE)
        self._sync_buttons()

    def _sync_buttons(self) -> None:
        self.prev_btn.disabled = self.page <= 1
        self.next_btn.disabled = self.page >= self.total_pages

    def _current_rows(self) -> list[dict]:
        start = (self.page - 1) * _PER_PAGE
        return self.entries[start : start + _PER_PAGE]

    def _build_embed(self) -> discord.Embed:
        title = (
            f'Search results for "{self.highlight}"'
            if self.highlight
            else "Clan Leaderboard — Top 100"
        )
        embed = discord.Embed(
            title=title,
            description=_build_clans_lines(self._current_rows()),
            color=_GREEN_HEX,
        )
        embed.set_footer(
            text=f"Page {self.page}/{self.total_pages}  ·  {len(self.entries)} clans  ·  cwazy stats bot"
        )
        return embed

    @discord.ui.button(label="◀ Prev", style=discord.ButtonStyle.secondary, row=0)
    async def prev_btn(self, interaction: discord.Interaction, _btn: discord.ui.Button) -> None:
        self.page -= 1
        self._sync_buttons()
        await interaction.response.edit_message(embed=self._build_embed(), view=self)

    @discord.ui.button(label="▶ Next", style=discord.ButtonStyle.secondary, row=0)
    async def next_btn(self, interaction: discord.Interaction, _btn: discord.ui.Button) -> None:
        self.page += 1
        self._sync_buttons()
        await interaction.response.edit_message(embed=self._build_embed(), view=self)

    @discord.ui.button(label="🔍 Search", style=discord.ButtonStyle.primary, row=0)
    async def search_btn(self, interaction: discord.Interaction, _btn: discord.ui.Button) -> None:
        await interaction.response.send_modal(SearchModal(self._all_entries))


async def handle_clans(interaction: discord.Interaction, api_client=None) -> None:
    data = await api_client.fetch_clan_leaderboard()
    if not data:
        await interaction.followup.send(
            "Couldn't reach the clan leaderboard API — try again in a moment.", ephemeral=True
        )
        return

    data.sort(key=lambda x: x.get("rank", 999))
    view  = ClansPageView(data)
    embed = view._build_embed()
    await interaction.followup.send(embed=embed, view=view)


# ── /clan ─────────────────────────────────────────────────────────────────────

async def handle_clan(
    interaction: discord.Interaction,
    tag: str,
    executor=None,
    loop=None,
    api_client=None,
) -> None:
    row = await loop.run_in_executor(executor, get_clan_by_tag, tag)

    if not row and api_client:
        data = await api_client.fetch_clan_leaderboard()
        if data:
            match = next(
                (e for e in data if e.get("tag", "").upper() == tag.upper()),
                None,
            )
            if match:
                row = {
                    "clan_tag":          match["tag"],
                    "clan_name":         match["name"],
                    "current_rank":      match["rank"],
                    "peak_rank":         match["rank"],
                    "current_rating":    match["rating"],
                    "highest_rating":    match["rating"],
                    "total_appearances": 0,
                    "first_seen":        None,
                    "last_seen":         None,
                    "_live_snapshot": {
                        "player_count": match.get("players"),
                        "avg_rating":   match.get("average_rating"),
                        "kills":        match.get("kills"),
                        "deaths":       match.get("deaths"),
                        "kdr":          match.get("kdr"),
                        "assists":      match.get("assists"),
                        "wins":         match.get("wins"),
                        "losses":       match.get("losses"),
                        "wlr":          match.get("wlr"),
                    },
                }

    if not row:
        await interaction.followup.send(
            f"**[{tag.upper()}]** was not found on the clan leaderboard.",
            ephemeral=True,
        )
        return

    await _clan_overview(interaction, row, executor, loop)


async def _clan_overview(interaction, row: dict, executor, loop) -> None:
    clan_tag  = row["clan_tag"]
    clan_name = row["clan_name"]
    rc = await loop.run_in_executor(executor, get_clan_rank_change, clan_tag)

    snaps = await loop.run_in_executor(executor, get_clan_snapshots, clan_tag, 1)
    latest = snaps[-1] if snaps else row.get("_live_snapshot", {})

    embed = discord.Embed(
        title=f"[{clan_tag}] {clan_name}",
        color=_GREEN_HEX,
    )
    embed.add_field(name="Current Rank",    value=f"#{row['current_rank']}", inline=True)
    embed.add_field(name="Peak Rank",       value=f"#{row['peak_rank']}",    inline=True)
    embed.add_field(name="Rank Change",     value=_rank_change_str(rc),      inline=True)
    embed.add_field(name="Current Rating",  value=str(row["current_rating"]), inline=True)
    embed.add_field(name="Highest Rating",  value=str(row["highest_rating"]), inline=True)
    embed.add_field(name="Players",         value=str(latest.get("player_count") or "N/A"), inline=True)
    embed.add_field(name="Avg Rating",      value=_fmt_float(latest.get("avg_rating"), 1), inline=True)
    embed.add_field(name="KDR",             value=_fmt_float(latest.get("kdr")),            inline=True)
    embed.add_field(name="WLR",             value=_fmt_float(latest.get("wlr")),            inline=True)
    embed.add_field(name="Kills",           value=str(latest.get("kills") or "N/A"),        inline=True)
    embed.add_field(name="Deaths",          value=str(latest.get("deaths") or "N/A"),       inline=True)
    embed.add_field(name="Assists",         value=str(latest.get("assists") or "N/A"),      inline=True)
    embed.add_field(name="Wins",            value=str(latest.get("wins") or "N/A"),         inline=True)
    embed.add_field(name="Losses",          value=str(latest.get("losses") or "N/A"),       inline=True)
    embed.add_field(name="​",          value="​",                                  inline=True)
    embed.add_field(name="Top 100 Appearances", value=str(row["total_appearances"]),         inline=True)
    embed.add_field(name="First Seen",          value=_fmt_dt(row["first_seen"]),            inline=True)
    embed.add_field(name="Last Seen",           value=_fmt_dt(row["last_seen"]),             inline=True)

    is_live = bool(row.get("_live_snapshot") is not None and row.get("total_appearances") == 0)
    footer = "Live data (not yet in snapshot history)  ·  cwazy stats bot" if is_live else "cwazy stats bot  ·  actions: history | rating | members"
    embed.set_footer(text=footer)
    await interaction.followup.send(embed=embed)


async def _clan_history(interaction, row: dict, executor, loop) -> None:
    clan_tag  = row["clan_tag"]
    clan_name = row["clan_name"]
    snaps     = await loop.run_in_executor(executor, get_clan_snapshots, clan_tag, 60)

    best_rank  = min(s["rank"] for s in snaps) if snaps else row["peak_rank"]
    worst_rank = max(s["rank"] for s in snaps) if snaps else row["current_rank"]

    embed = discord.Embed(
        title=f"[{clan_tag}] {clan_name} — Rank History",
        color=_GREEN_HEX,
    )
    embed.add_field(name="Best Rank",       value=f"#{best_rank}",           inline=True)
    embed.add_field(name="Worst Rank",      value=f"#{worst_rank}",          inline=True)
    embed.add_field(name="Current Rank",    value=f"#{row['current_rank']}", inline=True)
    embed.add_field(name="Appearances",     value=str(row["total_appearances"]), inline=True)
    embed.add_field(name="First Seen",      value=_fmt_dt(row["first_seen"]),    inline=True)
    embed.add_field(name="Last Seen",       value=_fmt_dt(row["last_seen"]),     inline=True)

    points = [{"snapshot_at": s["snapshot_at"], "value": s["rank"]} for s in snaps]

    if len(points) < 2:
        embed.set_footer(text="Not enough snapshots for a graph yet  ·  cwazy stats bot")
        await interaction.followup.send(embed=embed)
        return

    subject = f"[{clan_tag}] {clan_name}"
    img_bytes = await loop.run_in_executor(
        executor,
        lambda: chart_to_bytes(render_rank_chart(points, "Rank History", subject)),
    )
    file = discord.File(io.BytesIO(img_bytes), filename="rank_history.png")
    embed.set_image(url="attachment://rank_history.png")
    embed.set_footer(text="Lower = better  ·  cwazy stats bot")
    await interaction.followup.send(embed=embed, file=file)


async def _clan_rating(interaction, row: dict, executor, loop) -> None:
    clan_tag  = row["clan_tag"]
    clan_name = row["clan_name"]
    snaps     = await loop.run_in_executor(executor, get_clan_snapshots, clan_tag, 60)

    ratings = [s["rating"] for s in snaps] if snaps else [row["current_rating"]]
    lo = min(ratings)

    embed = discord.Embed(
        title=f"[{clan_tag}] {clan_name} — Rating History",
        color=_GREEN_HEX,
    )
    embed.add_field(name="Current Rating",  value=str(row["current_rating"]), inline=True)
    embed.add_field(name="Highest Rating",  value=str(row["highest_rating"]), inline=True)
    embed.add_field(name="Lowest Recorded", value=str(lo),                    inline=True)

    points = [{"snapshot_at": s["snapshot_at"], "value": s["rating"]} for s in snaps]

    if len(points) < 2:
        embed.set_footer(text="Not enough snapshots for a graph yet  ·  cwazy stats bot")
        await interaction.followup.send(embed=embed)
        return

    subject = f"[{clan_tag}] {clan_name}"
    img_bytes = await loop.run_in_executor(
        executor,
        lambda: chart_to_bytes(render_value_chart(points, "Rating History", subject, y_label="Rating")),
    )
    file = discord.File(io.BytesIO(img_bytes), filename="rating_history.png")
    embed.set_image(url="attachment://rating_history.png")
    embed.set_footer(text="Higher = better  ·  cwazy stats bot")
    await interaction.followup.send(embed=embed, file=file)


async def _clan_members(interaction, row: dict, executor, loop) -> None:
    clan_tag  = row["clan_tag"]
    clan_name = row["clan_name"]
    snaps     = await loop.run_in_executor(executor, get_clan_snapshots, clan_tag, 60)

    counts = [s["player_count"] for s in snaps if s.get("player_count") is not None]
    hi_count = max(counts) if counts else None
    lo_count = min(counts) if counts else None
    cur_count = counts[-1] if counts else None

    embed = discord.Embed(
        title=f"[{clan_tag}] {clan_name} — Member Count History",
        color=_GREEN_HEX,
    )
    embed.add_field(name="Current Count",  value=str(cur_count or "N/A"), inline=True)
    embed.add_field(name="Peak Count",     value=str(hi_count or "N/A"),  inline=True)
    embed.add_field(name="Lowest Count",   value=str(lo_count or "N/A"),  inline=True)

    points = [
        {"snapshot_at": s["snapshot_at"], "value": s["player_count"]}
        for s in snaps if s.get("player_count") is not None
    ]

    if len(points) < 2:
        embed.set_footer(text="Not enough snapshots for a graph yet  ·  cwazy stats bot")
        await interaction.followup.send(embed=embed)
        return

    subject = f"[{clan_tag}] {clan_name}"
    img_bytes = await loop.run_in_executor(
        executor,
        lambda: chart_to_bytes(render_value_chart(points, "Member Count History", subject, y_label="Players")),
    )
    file = discord.File(io.BytesIO(img_bytes), filename="members_history.png")
    embed.set_image(url="attachment://members_history.png")
    embed.set_footer(text="cwazy stats bot")
    await interaction.followup.send(embed=embed, file=file)
