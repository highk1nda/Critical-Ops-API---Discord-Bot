"""
bot/report.py

/report slash command — creates a private ticket channel in the home guild.

Persistent view (TicketView) is registered once at startup and handles all
ticket channels via interaction.channel_id, so no per-channel state is needed.
"""

from __future__ import annotations

import asyncio
import re

import discord

from utils.executor import _DB_EXECUTOR

_HOME_GUILD_ID         = 1490341628274147460
_CO_OWNER_IDS          = {497455034670383119, 1138551138317258813, 1323593332181696522}
_REPORT_ADMIN_ROLE_ID  = 1510714096251568419   # Admin role in Syrnyk Stats server

_TRUST_DISPLAY = {
    "green":        "🟢 Green",
    "orange":       "🟠 Orange",
    "red":          "🔴 Red",
    "not_reported": "⚪ Not yet reported",
}
_TRUST_COLOR = {
    "green":        discord.Color.green(),
    "orange":       discord.Color.orange(),
    "red":          discord.Color.red(),
    "not_reported": discord.Color.light_grey(),
}


# ── Admin check ───────────────────────────────────────────────────────────────

def _is_admin(member: discord.Member) -> bool:
    if member.id in _CO_OWNER_IDS:
        return True
    return any(r.id == _REPORT_ADMIN_ROLE_ID for r in member.roles)


# ── File Report Modal ─────────────────────────────────────────────────────────

class FileReportModal(discord.ui.Modal, title="File Report"):
    ign_field = discord.ui.TextInput(
        label="C-Ops IGN",
        placeholder="Exact in-game name of the player to report",
        style=discord.TextStyle.short,
        required=True,
    )
    trust = discord.ui.TextInput(
        label="Trust Factor",
        placeholder="green  /  orange  /  red   (leave blank = not yet reported)",
        style=discord.TextStyle.short,
        required=False,
    )
    tags = discord.ui.TextInput(
        label="Tags",
        placeholder="AIMBOT, RADAR, GOAT  — comma-separated (leave blank for none)",
        style=discord.TextStyle.short,
        required=False,
    )

    def __init__(self, api_client) -> None:
        super().__init__()
        self.api_client = api_client

    async def on_submit(self, interaction: discord.Interaction) -> None:
        ign          = self.ign_field.value.strip()
        raw_trust    = (self.trust.value or "").strip().lower()
        trust_factor = raw_trust if raw_trust in {"green", "orange", "red"} else "not_reported"
        raw_tags     = [t.strip().upper() for t in (self.tags.value or "").split(",") if t.strip()]

        await interaction.response.defer(ephemeral=True)

        # Validate: confirm the C-Ops account exists via API
        raw = await self.api_client.fetch_profile(ign)
        if not raw:
            await interaction.followup.send(
                f"C-Ops profile **{ign}** not found. Check the spelling and try again.",
                ephemeral=True,
            )
            return

        player_id   = raw["basicInfo"]["userID"]
        exact_ign   = raw["basicInfo"]["name"]
        reported    = [{"player_id": player_id, "ign": exact_ign}]

        loop = asyncio.get_event_loop()
        from db.store import file_report_ticket, upsert_player_trust_factor
        await loop.run_in_executor(
            _DB_EXECUTOR, file_report_ticket,
            interaction.channel_id, interaction.user.id, reported, trust_factor,
        )
        await loop.run_in_executor(
            _DB_EXECUTOR, upsert_player_trust_factor,
            player_id, exact_ign, trust_factor, raw_tags if raw_tags else None,
        )

        tag_str = "  ".join(f"`{t}`" for t in raw_tags) if raw_tags else "—"
        embed   = discord.Embed(
            title="📋 Report Filed",
            color=_TRUST_COLOR.get(trust_factor, discord.Color.light_grey()),
        )
        embed.add_field(name="Reported IGN",  value=f"**{exact_ign}**",                      inline=False)
        embed.add_field(name="Player ID",     value=str(player_id),                           inline=True)
        embed.add_field(name="Trust Factor",  value=_TRUST_DISPLAY.get(trust_factor, "—"),   inline=True)
        embed.add_field(name="Tags",          value=tag_str,                                  inline=False)
        embed.set_footer(text=f"Filed by {interaction.user.display_name}")
        await interaction.followup.send(embed=embed)


# ── Ticket view ───────────────────────────────────────────────────────────────
# Persistent view — registered once at startup, works for every ticket channel.
# Channel identity comes from interaction.channel_id (no per-instance state needed).

class TicketView(discord.ui.View):

    def __init__(self, api_client=None) -> None:
        super().__init__(timeout=None)
        self.api_client = api_client

    @discord.ui.button(
        label="🔒 Close Ticket",
        style=discord.ButtonStyle.danger,
        custom_id="ticket:close",
    )
    async def close_ticket(
        self, interaction: discord.Interaction, button: discord.ui.Button
    ) -> None:
        if not _is_admin(interaction.user):
            await interaction.response.send_message("Admins only.", ephemeral=True)
            return

        await interaction.response.send_message("Closing ticket…", ephemeral=True)
        loop = asyncio.get_event_loop()
        from db.store import close_report_ticket
        await loop.run_in_executor(_DB_EXECUTOR, close_report_ticket, interaction.channel_id)

        _CLOSED_CATEGORY_ID = 1490344234400616538
        channel  = interaction.channel
        category = interaction.guild.get_channel(_CLOSED_CATEGORY_ID)
        try:
            await channel.edit(
                category=category,
                overwrites={
                    interaction.guild.default_role: discord.PermissionOverwrite(
                        view_channel=False, send_messages=False
                    ),
                },
                reason=f"Ticket closed by {interaction.user}",
            )
            await channel.send(
                embed=discord.Embed(
                    description=f"🔒 Ticket closed by {interaction.user.mention}.",
                    color=discord.Color.dark_grey(),
                )
            )
        except Exception:
            pass

    @discord.ui.button(
        label="🧾 File Report",
        style=discord.ButtonStyle.primary,
        custom_id="ticket:file",
    )
    async def file_report(
        self, interaction: discord.Interaction, button: discord.ui.Button
    ) -> None:
        if not _is_admin(interaction.user):
            await interaction.response.send_message("Admins only.", ephemeral=True)
            return
        await interaction.response.send_modal(FileReportModal(self.api_client))


# ── /report command handler ───────────────────────────────────────────────────

async def handle_report(interaction: discord.Interaction) -> None:
    if interaction.guild_id != _HOME_GUILD_ID:
        await interaction.response.send_message(
            "This command is only available in the Syrnyk Stats server.", ephemeral=True
        )
        return

    await interaction.response.defer(ephemeral=True)
    guild    = interaction.guild
    reporter = interaction.user

    # ── Channel permission overwrites ─────────────────────────────────────────
    overwrites: dict = {
        guild.default_role: discord.PermissionOverwrite(view_channel=False),
        reporter: discord.PermissionOverwrite(
            view_channel=True, send_messages=True, read_message_history=True,
        ),
    }

    admin_role = guild.get_role(_REPORT_ADMIN_ROLE_ID)
    if admin_role:
        overwrites[admin_role] = discord.PermissionOverwrite(
            view_channel=True, send_messages=True,
            manage_channels=True, read_message_history=True, manage_messages=True,
        )

    for uid in _CO_OWNER_IDS:
        member = guild.get_member(uid)
        if member:
            overwrites[member] = discord.PermissionOverwrite(
                view_channel=True, send_messages=True,
                manage_channels=True, read_message_history=True, manage_messages=True,
            )

    # ── Reserve ticket number in DB first ────────────────────────────────────
    loop = asyncio.get_event_loop()
    from db.store import create_report_ticket, set_report_channel_id
    ticket_id = await loop.run_in_executor(
        _DB_EXECUTOR, create_report_ticket,
        guild.id, reporter.id, reporter.name,
    )
    if ticket_id is None:
        await interaction.followup.send("Database error — could not create ticket.", ephemeral=True)
        return

    # ── Create private channel named with the ticket number ───────────────────
    try:
        channel = await guild.create_text_channel(
            name=f"ticket-{ticket_id:04d}",
            overwrites=overwrites,
            reason=f"/report by {reporter}",
        )
    except discord.Forbidden:
        await interaction.followup.send("Missing permissions to create channels.", ephemeral=True)
        return

    # ── Link channel back to the DB row ───────────────────────────────────────
    await loop.run_in_executor(_DB_EXECUTOR, set_report_channel_id, ticket_id, channel.id)

    # ── Initial message ───────────────────────────────────────────────────────
    embed = discord.Embed(
        title=f"🎫 Ticket #{ticket_id:04d}",
        description=(
            f"{reporter.mention} opened this ticket.\n\n"
            "**Please provide proof of the report.**\n"
            "Upload screenshots, videos, or any relevant evidence in this channel.\n\n"
            "-# Admins can close or file this report using the buttons below."
        ),
        color=discord.Color.from_rgb(72, 172, 96),
    )
    await channel.send(embed=embed, view=TicketView(interaction.client.api_client))
    await interaction.followup.send(f"Ticket #{ticket_id:04d} created: {channel.mention}", ephemeral=True)


# ── Admin panel view (persistent button in the admin-reports channel) ─────────

class AdminPanelView(discord.ui.View):
    """
    Persistent view posted once in the admin-reports channel.
    Admins click "Create Report" instead of typing /report.
    """

    def __init__(self, api_client=None) -> None:
        super().__init__(timeout=None)
        self.api_client = api_client

    @discord.ui.button(
        label="📝 Create Report",
        style=discord.ButtonStyle.primary,
        custom_id="report_panel:create",
    )
    async def create_report(
        self, interaction: discord.Interaction, button: discord.ui.Button
    ) -> None:
        if not _is_admin(interaction.user):
            await interaction.response.send_message("Admins only.", ephemeral=True)
            return
        await interaction.response.send_modal(FileReportModal(self.api_client))


async def handle_setup_report_panel(interaction: discord.Interaction) -> None:
    """Post the admin report panel in the current channel (run once to set it up)."""
    if not _is_admin(interaction.user):
        await interaction.response.send_message("Admins only.", ephemeral=True)
        return

    embed = discord.Embed(
        title="📋 Admin Report Panel",
        description=(
            "File a report against a C-Ops player.\n"
            "Enter the player's **IGN**, **Trust Factor**, and optional **Tags**."
        ),
        color=discord.Color.from_rgb(72, 172, 96),
    )
    await interaction.channel.send(embed=embed, view=AdminPanelView(interaction.client.api_client))
    await interaction.response.send_message("Report panel posted.", ephemeral=True)
