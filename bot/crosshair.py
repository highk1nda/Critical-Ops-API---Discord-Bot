"""
bot/crosshair.py

Subcommand group  /crosshair <sub> ...
  add     code (required)  label (optional)   — linked account required, max 5 slots
  remove  slot (autocomplete: your occupied slots only)
  best    slot (autocomplete: your occupied slots only)
  list    [target] — omit to see your own; provide IGN to see someone else's
  players — player database overview
  rename  slot [label]
  copy    target (autocomplete: IGN search)  slot (autocomplete: their occupied slots)

show_own_crosshairs(interaction) — shared helper used by /crosshair list (no arg)
  and /mycrosshair. Caller must defer before invoking.
"""

from __future__ import annotations

import asyncio

import discord

_pending_adds: set[int] = set()
from discord import app_commands

from db.store import (
    get_linked_account,
    get_linked_account_by_ign,
    get_user_role,
    get_crosshair_limit,
    set_user_role,
    get_crosshairs,
    get_crosshairs_by_ign,
    get_crosshair_stats,
    get_all_crosshair_players,
    search_crosshair_igns,
    add_crosshair,
    remove_crosshair,
    rename_crosshair,
    set_best_crosshair,
    switch_crosshair_slots,
)


# ── Embed helpers ─────────────────────────────────────────────────────────────

def _err(title: str, description: str) -> discord.Embed:
    return discord.Embed(title=title, description=description, color=discord.Color.red())


def _info(title: str, description: str) -> discord.Embed:
    return discord.Embed(title=title, description=description, color=discord.Color.orange())


def _build_crosshairs_embed(
    rows: list[dict],
    ign: str,
    limit: int | None = None,
    role: str | None = None,
) -> discord.Embed:
    embed = discord.Embed(title=f"Crosshairs — {ign}", color=discord.Color.blurple())
    if not rows:
        embed.description = "No crosshairs saved."
    else:
        lines = []
        for r in rows:
            star = " ⭐" if r["is_best"] else ""
            name = f"  *{r['label']}*" if r.get("label") else ""
            lines.append(f"**[{r['slot']}]**{star}{name}\n`{r['crosshair_code']}`")
        embed.description = "\n\n".join(lines)

    parts: list[str] = []
    if limit is not None:
        remaining = limit - len(rows)
        parts.append(f"{len(rows)} of {limit} slots used  ·  {remaining} available")
    else:
        parts.append(f"{len(rows)} crosshair{'s' if len(rows) != 1 else ''} saved")
    if role:
        parts.append(f"Tag: {role}")
    embed.set_footer(text="  ·  ".join(parts))
    return embed


def _slot_label(r: dict) -> str:
    star = "⭐ " if r["is_best"] else ""
    suffix = f" — {r['label']}" if r.get("label") else ""
    return f"{star}Slot {r['slot']}{suffix}"


# ── Autocomplete callbacks ────────────────────────────────────────────────────

async def _ac_own_slot(
    interaction: discord.Interaction, current: str
) -> list[app_commands.Choice[int]]:
    """Occupied slots belonging to the invoking user."""
    rows = get_crosshairs(interaction.user.id)
    return [app_commands.Choice(name=_slot_label(r), value=r["slot"]) for r in rows]




async def _ac_copy_target(
    interaction: discord.Interaction, current: str
) -> list[app_commands.Choice[str]]:
    """IGNs matching the typed text, excluding the caller's own IGN."""
    linked = get_linked_account(interaction.user.id)
    own = linked["ign"].lower() if linked else None
    return [
        app_commands.Choice(name=ign, value=ign)
        for ign in search_crosshair_igns(current)
        if not own or ign.lower() != own
    ][:25]


async def _ac_copy_slot(
    interaction: discord.Interaction, current: str
) -> list[app_commands.Choice[int]]:
    """Occupied slots of the already-typed copy target."""
    target_ign: str | None = getattr(interaction.namespace, "target", None)
    if not target_ign:
        return []
    rows = get_crosshairs_by_ign(target_ign)
    return [app_commands.Choice(name=_slot_label(r), value=r["slot"]) for r in rows]


# ── Copy button views ─────────────────────────────────────────────────────────

class _CopyView(discord.ui.View):
    """Single 'Copy Code' button — sends the code as an ephemeral plain-text message."""

    def __init__(self, code: str) -> None:
        super().__init__(timeout=120)
        self._code = code

    @discord.ui.button(label="Copy Code", style=discord.ButtonStyle.secondary, emoji="📋")
    async def copy(self, interaction: discord.Interaction, button: discord.ui.Button) -> None:
        await interaction.response.send_message(self._code, ephemeral=True)


class _CopyListView(discord.ui.View):
    """One 'Copy' button per crosshair slot, for /crosshair list output."""

    def __init__(self, rows: list[dict]) -> None:
        super().__init__(timeout=120)
        for r in rows:
            label = f"Slot {r['slot']}"
            if r.get("label"):
                label += f" — {r['label']}"
            btn = discord.ui.Button(
                label=label,
                style=discord.ButtonStyle.secondary,
                emoji="📋",
                custom_id=f"copy_{r['slot']}",
            )
            code = r["crosshair_code"]
            btn.callback = _make_copy_callback(code)
            self.add_item(btn)


def _make_copy_callback(code: str):
    async def callback(interaction: discord.Interaction) -> None:
        await interaction.response.send_message(code, ephemeral=True)
    return callback


# ── Slot request flow ─────────────────────────────────────────────────────────

_SLOT_REQUEST_OWNER = 1138551138317258813


class _ApprovalModal(discord.ui.Modal, title="Add a message (optional)"):
    reason = discord.ui.TextInput(
        label="Message / reason",
        style=discord.TextStyle.short,
        placeholder="Write a reason or leave empty...",
        required=False,
        max_length=300,
    )

    def __init__(self, approved: bool, requester: discord.User,
                 channel_id: int, role: str, ign: str) -> None:
        super().__init__()
        self.approved   = approved
        self.requester  = requester
        self.channel_id = channel_id
        self.role       = role
        self.ign        = ign

    async def on_submit(self, interaction: discord.Interaction) -> None:
        verdict = "Approved" if self.approved else "Denied"
        color   = discord.Color.green() if self.approved else discord.Color.red()
        reason  = self.reason.value.strip() or "No reason provided"

        embed = discord.Embed(title=f"Judge Verdict: {verdict}", color=color)
        embed.add_field(name="Requested Role", value=self.role,  inline=True)
        embed.add_field(name="Reason",         value=reason,     inline=False)

        await interaction.response.send_message("Verdict sent.", ephemeral=True)

        channel = interaction.client.get_channel(self.channel_id)
        if channel:
            try:
                await channel.send(self.requester.mention, embed=embed)
            except Exception:
                pass

        if self.approved:
            loop = asyncio.get_running_loop()
            await loop.run_in_executor(None, set_user_role, self.requester.id, self.role, self.ign)


class _ApprovalView(discord.ui.View):
    def __init__(self, requester: discord.User, channel_id: int, role: str, ign: str) -> None:
        super().__init__(timeout=None)
        self.requester  = requester
        self.channel_id = channel_id
        self.role       = role
        self.ign        = ign

    async def _respond(self, interaction: discord.Interaction, approved: bool) -> None:
        for item in self.children:
            item.disabled = True
        await interaction.response.send_modal(
            _ApprovalModal(approved, self.requester, self.channel_id, self.role, self.ign)
        )
        await interaction.message.edit(view=self)
        self.stop()

    @discord.ui.button(label="APPROVE", style=discord.ButtonStyle.success)
    async def approve(self, interaction: discord.Interaction, button: discord.ui.Button) -> None:
        await self._respond(interaction, True)

    @discord.ui.button(label="DENY", style=discord.ButtonStyle.danger)
    async def deny(self, interaction: discord.Interaction, button: discord.ui.Button) -> None:
        await self._respond(interaction, False)


class _RoleChoiceView(discord.ui.View):
    def __init__(self, requester: discord.User, channel_id: int, ign: str) -> None:
        super().__init__(timeout=60)
        self.requester  = requester
        self.channel_id = channel_id
        self.ign        = ign

    async def _send_request(self, interaction: discord.Interaction, role: str) -> None:
        await interaction.response.defer(ephemeral=True)
        try:
            owner = await interaction.client.fetch_user(_SLOT_REQUEST_OWNER)
            embed = discord.Embed(
                title="Slot Request",
                description=(
                    f"**{self.requester.display_name}** (`{self.requester.id}`)\n"
                    f"IGN: **{self.ign}**\n"
                    f"Requests: **{role}** role"
                ),
                color=discord.Color.orange(),
            )
            await owner.send(
                embed=embed,
                view=_ApprovalView(self.requester, self.channel_id, role, self.ign),
            )
            await interaction.followup.send(
                "Request sent! You'll be notified of the verdict.", ephemeral=True
            )
        except discord.Forbidden:
            await interaction.followup.send(
                "Couldn't reach the owner via DM. Try again later.", ephemeral=True
            )
        self.stop()

    @discord.ui.button(label="ukry clan member", style=discord.ButtonStyle.secondary)
    async def req_ukry(self, interaction: discord.Interaction, button: discord.ui.Button) -> None:
        await self._send_request(interaction, "ukry")

    @discord.ui.button(label="Privileged", style=discord.ButtonStyle.secondary)
    async def req_privileged(self, interaction: discord.Interaction, button: discord.ui.Button) -> None:
        await self._send_request(interaction, "privileged")


class _MineView(_CopyListView):
    def __init__(self, rows: list[dict], requester: discord.User,
                 channel_id: int, ign: str) -> None:
        super().__init__(rows)
        self._requester  = requester
        self._channel_id = channel_id
        self._ign        = ign
        btn = discord.ui.Button(
            label="Request more slots",
            style=discord.ButtonStyle.primary,
            row=4,
        )
        btn.callback = self._on_request
        self.add_item(btn)

    async def _on_request(self, interaction: discord.Interaction) -> None:
        await interaction.response.send_message(
            "Which role are you requesting?",
            view=_RoleChoiceView(self._requester, self._channel_id, self._ign),
            ephemeral=True,
        )


def _build_everyone_embed(stats: dict, players: list[dict]) -> discord.Embed:
    embed = discord.Embed(title="Crosshair Database", color=discord.Color.blurple())
    embed.add_field(name="Total crosshairs", value=str(stats["total"]), inline=True)
    embed.add_field(name="Players", value=str(stats["players"]), inline=True)
    if players:
        lines = [
            f"`{p['ign']}` — {p['count']} crosshair{'s' if p['count'] != 1 else ''}"
            for p in players
        ]
        embed.add_field(name="​", value="\n".join(lines), inline=False)
    embed.set_footer(text="Use /crosshair list <IGN> to see a player's crosshairs")
    return embed


# ── Command group ─────────────────────────────────────────────────────────────

crosshair_group = app_commands.Group(
    name="crosshair", description="Manage and browse crosshair codes"
)


@crosshair_group.command(name="add", description="Save a crosshair to your collection (max 5)")
@app_commands.describe(
    code="Crosshair code string",
    label="Short name for this crosshair (optional)",
)
async def crosshair_add(
    interaction: discord.Interaction,
    code: str,
    label: str | None = None,
) -> None:
    await interaction.response.defer()

    if len(code) > 512:
        await interaction.followup.send(
            embed=_err("Code too long", "Crosshair codes must be 512 characters or fewer."),
            ephemeral=True,
        )
        return
    if label and len(label) > 64:
        await interaction.followup.send(
            embed=_err("Label too long", "Labels must be 64 characters or fewer."),
            ephemeral=True,
        )
        return

    linked = get_linked_account(interaction.user.id)
    if not linked:
        await interaction.followup.send(
            embed=_err(
                "Not linked",
                "Link your C-Ops account first: `/account link <IGN>`.\n\nTag <@itsmynoi> if you need help.",
            )
        )
        return

    if interaction.user.id in _pending_adds:
        await interaction.followup.send(
            embed=_err("Hold on", "Your previous add is still processing."),
            ephemeral=True,
        )
        return
    _pending_adds.add(interaction.user.id)
    try:
        limit    = get_crosshair_limit(interaction.user.id)
        new_slot = add_crosshair(interaction.user.id, linked["ign"], code, label, limit=limit)
        if new_slot is None:
            await interaction.followup.send(
                embed=_err(
                    "Slots full",
                    f"You already have {limit} crosshairs saved. "
                    "Remove one with `/crosshair remove` first.",
                )
            )
            return

        title = f"Crosshair added — slot {new_slot}"
        if label:
            title += f' "{label.strip()}"'
        embed = discord.Embed(
            title=title,
            description=f"```\n{code.strip()}\n```",
            color=discord.Color.green(),
        )
        embed.set_footer(text=f"IGN: {linked['ign']}")
        await interaction.followup.send(embed=embed, view=_CopyView(code.strip()))
    finally:
        _pending_adds.discard(interaction.user.id)


@crosshair_group.command(name="remove", description="Delete one of your saved crosshairs")
@app_commands.describe(slot="Which slot to remove")
@app_commands.autocomplete(slot=_ac_own_slot)
async def crosshair_remove(
    interaction: discord.Interaction,
    slot: int,
) -> None:
    await interaction.response.defer()

    rows = get_crosshairs(interaction.user.id)
    entry = next((r for r in rows if r["slot"] == slot), None)
    if not entry:
        await interaction.followup.send(
            embed=_info("Already empty", f"Slot {slot} has no crosshair saved.")
        )
        return

    if not remove_crosshair(interaction.user.id, slot):
        await interaction.followup.send(embed=_err("Error", "Could not remove the crosshair. Try again."))
        return
    label_part = f' "{entry["label"]}"' if entry.get("label") else ""
    await interaction.followup.send(
        embed=discord.Embed(
            title=f"Crosshair removed — slot {slot}{label_part}",
            description=f"```\n{entry['crosshair_code']}\n```",
            color=discord.Color.red(),
        ),
        view=_CopyView(entry["crosshair_code"]),
    )


@crosshair_group.command(name="best", description="Mark one of your crosshairs as your best")
@app_commands.describe(slot="Which slot to mark as best")
@app_commands.autocomplete(slot=_ac_own_slot)
async def crosshair_best(
    interaction: discord.Interaction,
    slot: int,
) -> None:
    await interaction.response.defer()

    rows = get_crosshairs(interaction.user.id)
    entry = next((r for r in rows if r["slot"] == slot), None)
    if not entry:
        await interaction.followup.send(
            embed=_err("Slot empty", f"No crosshair in slot {slot}. Add one with `/crosshair add`.")
        )
        return

    if not set_best_crosshair(interaction.user.id, slot):
        await interaction.followup.send(embed=_err("Error", "Could not update the best crosshair. Try again."))
        return
    title = f"⭐ Best crosshair — slot {slot}"
    if entry.get("label"):
        title += f' "{entry["label"]}"'
    await interaction.followup.send(
        embed=discord.Embed(
            title=title,
            description=f"```\n{entry['crosshair_code']}\n```",
            color=discord.Color.gold(),
        ),
        view=_CopyView(entry["crosshair_code"]),
    )


@crosshair_group.command(name="players", description="Show all players and their crosshair counts")
async def crosshair_players(interaction: discord.Interaction) -> None:
    await interaction.response.defer()
    stats   = get_crosshair_stats()
    players = get_all_crosshair_players()
    await interaction.followup.send(embed=_build_everyone_embed(stats, players))


# ── Shared helper: show the caller's own crosshairs ───────────────────────────
# Called by /crosshair list (no target) AND /mycrosshair in app.py.
# Caller must defer the interaction before invoking this.

async def show_own_crosshairs(interaction: discord.Interaction) -> None:
    linked = get_linked_account(interaction.user.id)
    if not linked:
        await interaction.followup.send(
            embed=_err(
                "Not linked",
                "Link your C-Ops account first: `/account link <IGN>`.\n\nTag <@itsmynoi> if you need help.",
            )
        )
        return
    rows  = get_crosshairs(interaction.user.id)
    limit = get_crosshair_limit(interaction.user.id)
    role  = get_user_role(interaction.user.id)
    view  = _MineView(rows, interaction.user, interaction.channel_id, linked["ign"]) if rows else None
    await interaction.followup.send(
        embed=_build_crosshairs_embed(rows, linked["ign"], limit=limit, role=role),
        view=view,
    )


@crosshair_group.command(name="list", description="View crosshairs — yours if no IGN given, or look up someone else")
@app_commands.describe(target="Player IGN to look up (leave blank to see your own)")
@app_commands.autocomplete(target=_ac_copy_target)
async def crosshair_list(
    interaction: discord.Interaction,
    target: str | None = None,
) -> None:
    await interaction.response.defer()
    if target is None:
        await show_own_crosshairs(interaction)
        return
    rows = get_crosshairs_by_ign(target)
    if not rows:
        await interaction.followup.send(
            embed=_info("No crosshairs", f"No crosshairs found for **{target}**.")
        )
        return

    # Look up target's discord_id → role + limit (gracefully absent if not linked)
    linked_row  = get_linked_account_by_ign(target)
    target_limit: int | None = None
    target_role:  str | None = None
    if linked_row:
        target_limit = get_crosshair_limit(linked_row["discord_id"])
        target_role  = get_user_role(linked_row["discord_id"])

    await interaction.followup.send(
        embed=_build_crosshairs_embed(rows, target, limit=target_limit, role=target_role),
        view=_CopyListView(rows),
    )


@crosshair_group.command(name="rename", description="Rename or clear the label of one of your crosshairs")
@app_commands.describe(slot="Which slot to rename", label="New label (leave empty to clear)")
@app_commands.autocomplete(slot=_ac_own_slot)
async def crosshair_rename(
    interaction: discord.Interaction,
    slot: int,
    label: str | None = None,
) -> None:
    await interaction.response.defer()

    rows = get_crosshairs(interaction.user.id)
    entry = next((r for r in rows if r["slot"] == slot), None)
    if not entry:
        await interaction.followup.send(
            embed=_err("Slot empty", f"No crosshair in slot {slot}.")
        )
        return

    new_label = label.strip() if label else None
    if not rename_crosshair(interaction.user.id, slot, new_label):
        await interaction.followup.send(embed=_err("Error", "Could not rename the crosshair. Try again."))
        return

    old_label = entry.get("label")
    if new_label:
        desc = f'Slot {slot} renamed to **"{new_label}"**.'
    elif old_label:
        desc = f'Label **"{old_label}"** removed from slot {slot}.'
    else:
        desc = f"Slot {slot} has no label to clear."

    await interaction.followup.send(
        embed=discord.Embed(description=desc, color=discord.Color.orange())
    )


async def _ac_switch_target(
    interaction: discord.Interaction, current: str
) -> list[app_commands.Choice[int]]:
    """All 5 slots labelled as 'swap' (occupied) or 'move here' (empty)."""
    rows     = get_crosshairs(interaction.user.id)
    occupied = {r["slot"]: r for r in rows}
    choices  = []
    for i in range(1, 6):
        if i in occupied:
            r      = occupied[i]
            star   = "⭐ " if r["is_best"] else ""
            suffix = f" — {r['label']}" if r.get("label") else ""
            label  = f"{star}Slot {i}{suffix}  ↔ swap"
        else:
            label = f"Slot {i}  (empty — move here)"
        choices.append(app_commands.Choice(name=label, value=i))
    return choices


@crosshair_group.command(name="switch", description="Swap two slots, or move a crosshair to an empty slot")
@app_commands.describe(
    from_slot="Slot you want to move",
    to_slot="Destination slot — occupied = swap, empty = move",
)
@app_commands.autocomplete(from_slot=_ac_own_slot, to_slot=_ac_switch_target)
async def crosshair_switch(
    interaction: discord.Interaction,
    from_slot: int,
    to_slot: int,
) -> None:
    if from_slot == to_slot:
        await interaction.response.send_message(
            embed=_err("Same slot", "Pick two different slots."), ephemeral=True
        )
        return

    await interaction.response.defer()
    ok, action = switch_crosshair_slots(interaction.user.id, from_slot, to_slot)

    if not ok:
        if action == "not_found":
            await interaction.followup.send(
                embed=_err("Slot empty", f"Slot {from_slot} has no crosshair to move.")
            )
        else:
            await interaction.followup.send(embed=_err("Error", "Could not switch slots, try again."))
        return

    if action == "swapped":
        desc = f"Swapped slot **{from_slot}** ↔ slot **{to_slot}**."
    else:
        desc = f"Moved slot **{from_slot}** → slot **{to_slot}**."

    await interaction.followup.send(
        embed=discord.Embed(description=desc, color=discord.Color.green())
    )


@crosshair_group.command(
    name="copy", description="Copy someone else's crosshair into your collection"
)
@app_commands.describe(
    target="Player IGN to copy from",
    slot="Their slot to copy",
)
@app_commands.autocomplete(target=_ac_copy_target, slot=_ac_copy_slot)
async def crosshair_copy(
    interaction: discord.Interaction,
    target: str,
    slot: int,
) -> None:
    await interaction.response.defer()

    linked = get_linked_account(interaction.user.id)
    if not linked:
        await interaction.followup.send(
            embed=_err(
                "Not linked",
                "Link your C-Ops account first: `/link <IGN>`.\n\nTag <@itsmynoi> if you need help.",
            )
        )
        return

    source_rows = get_crosshairs_by_ign(target)
    source = next((r for r in source_rows if r["slot"] == slot), None)
    if not source:
        await interaction.followup.send(
            embed=_err("Not found", f"Slot {slot} for **{target}** doesn't exist.")
        )
        return

    limit    = get_crosshair_limit(interaction.user.id)
    new_slot = add_crosshair(
        interaction.user.id, linked["ign"], source["crosshair_code"], source.get("label"),
        limit=limit,
    )
    if new_slot is None:
        await interaction.followup.send(
            embed=_err(
                "Slots full",
                f"You already have {limit} crosshairs. "
                "Remove one with `/crosshair remove` first.",
            )
        )
        return

    title = f"Crosshair copied — saved to your slot {new_slot}"
    if source.get("label"):
        title += f' "{source["label"]}"'
    embed = discord.Embed(
        title=title,
        description=f"```\n{source['crosshair_code']}\n```\nCopied from **{target}**",
        color=discord.Color.green(),
    )
    await interaction.followup.send(embed=embed, view=_CopyView(source["crosshair_code"]))
