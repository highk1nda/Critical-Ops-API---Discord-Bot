"""
bot/profile.py

Discord embed builder and interactive stats view — combined in one module.
"""

from __future__ import annotations

import io

import discord

from config.constants import EMBED_FOOTER, VIEW_TIMEOUT
from core.profile import Profile, BanType, BanReason, MemberRank
from rendering.stats_card import render_stats_card
from utils.executor import render_image_async


# ── Helpers ───────────────────────────────────────────────────────────────────

def _format_duration(seconds: int) -> str:
    """Convert a seconds value into a human-readable duration string."""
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


_BAN_TYPE_LABEL = {
    BanType.UNKNOWN: "Standard",
}

_BAN_REASON_LABEL = {
    BanReason.UNKNOWN: "Unknown / Unspecified",
}


# ── Embed builders ────────────────────────────────────────────────────────────

def build_minimal_embed(username: str, profile: Profile) -> discord.Embed:
    """Initial embed — title, creation year, and image only."""
    yi = profile.basicInfo.year_info
    year_str = yi["range"]
    conf_note = "" if yi["confidence"] in ("exact", "high") else f" (estimated, confidence: {yi['confidence']})"

    embed = discord.Embed(
        title=f"📊 Profile Stats — {username}",
        color=discord.Color.orange(),
    )
    embed.add_field(name="Account Created", value=f"{year_str}{conf_note}", inline=False)
    embed.set_footer(text=EMBED_FOOTER)
    embed.set_image(url="attachment://stats.png")
    return embed


def build_profile_embed(username: str, metrics: dict, smurf_score: float) -> discord.Embed:
    """Build the standard stats embed from a metrics dict and a smurf score."""
    current    = metrics["current"]
    ranked     = metrics["ranked"]
    non_ranked = metrics["non_ranked"]
    most_played = metrics.get("most_played_season")

    embed = discord.Embed(
        title=f"📊 Profile Stats — {username}",
        color=discord.Color.orange(),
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
    """Build the full 'Complete data' embed, including clan, ban, and account info."""
    current    = metrics["current"]
    ranked     = metrics["ranked"]
    non_ranked = metrics["non_ranked"]
    most_played = metrics.get("most_played_season")

    embed = discord.Embed(
        title=f"📋 Complete Data — {username}",
        color=discord.Color.blurple(),
    )

    # ── Account info ──────────────────────────────────────────────
    yi = profile.basicInfo.year_info
    year_str = yi["range"]  # e.g. "2019" or "2018–2019" for ambiguous IDs
    confidence = yi["confidence"]   # exact / high / medium / low / unknown
    conf_note = "" if confidence in ("exact", "high") else f" (estimated, confidence: {confidence})"
    embed.add_field(
        name="Account",
        value=f"Created: {year_str}{conf_note}",
        inline=False,
    )

    # ── Clan info ─────────────────────────────────────────────────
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

    # ── Ban info ──────────────────────────────────────────────────
    if profile.ban:
        b = profile.ban
        ban_type   = _BAN_TYPE_LABEL.get(b.Type,   f"Type {b.Type}")
        ban_reason = _BAN_REASON_LABEL.get(b.Reason, f"Reason {b.Reason}")
        time_left  = _format_duration(b.SecondsLeft)
        embed.add_field(
            name="⛔ Ban",
            value=(
                f"Type: {ban_type}\n"
                f"Reason: {ban_reason}\n"
                f"Time remaining: {time_left}"
            ),
            inline=False,
        )
    else:
        embed.add_field(name="Ban", value="Not banned", inline=False)

    # ── Smurf score ───────────────────────────────────────────────
    embed.add_field(name="Smurf Detection %", value=f"{smurf_score}%", inline=False)

    # ── Current season stats ──────────────────────────────────────
    embed.add_field(
        name=f"Current Ranked Stats (S{metrics['current_season']})",
        value=(
            f"K: {current['kills']} | W: {current['wins']}\n"
            f"D: {current['deaths']} | L: {current['losses']}\n"
            f"KD: {current['kd']} | WinRate: {current['winrate']}%\n"
            f"Played Games: {current['games']}"
        ),
        inline=False,
    )

    # ── Overall ranked ────────────────────────────────────────────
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

    # ── Most played season ────────────────────────────────────────
    if most_played:
        embed.add_field(
            name="Most Played Season",
            value=f"Season {most_played['season']}, {most_played['percentage']}%",
            inline=False,
        )

    # ── Casual + custom ───────────────────────────────────────────
    embed.add_field(
        name="Casual + Custom Combined",
        value=f"Total Kills: {non_ranked['kills']} | K/D: {non_ranked['kd']}",
        inline=False,
    )

    embed.set_footer(text=EMBED_FOOTER)
    embed.set_image(url="attachment://stats.png")

    return embed


# ── View ──────────────────────────────────────────────────────────────────────

class ProfileStatsView(discord.ui.View):

    def __init__(
        self,
        username: str,
        metrics: dict,
        profile: Profile,
        smurf_score: float,
    ) -> None:
        super().__init__(timeout=VIEW_TIMEOUT)
        self.username    = username
        self.metrics     = metrics
        self.profile     = profile
        self.smurf_score = smurf_score

    async def on_timeout(self) -> None:
        self.stop()

    @discord.ui.button(label="Complete data", style=discord.ButtonStyle.secondary)
    async def complete_data(self, interaction: discord.Interaction, button: discord.ui.Button) -> None:
        render_data = {**self.metrics, "smurf_score": self.smurf_score, "username": self.username}
        image = await render_image_async(render_stats_card, render_data)

        buf = io.BytesIO()
        image.save(buf, "PNG", optimize=True)
        buf.seek(0)
        file = discord.File(buf, filename="stats.png")

        embed = build_complete_embed(self.username, self.profile, self.metrics, self.smurf_score)
        await interaction.response.edit_message(embed=embed, attachments=[file], view=self)
