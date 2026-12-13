"""
bot/link.py

/link <IGN>        — verify ownership via icon change, store primary DC↔IGN mapping.
/add account <IGN> — same verification, store as secondary account (keeps primary intact).

Verification flow (shared):
  1. Fetch current iconID for the IGN.
  2. Tell the user to switch to Icon ID 2 (T emblem), or Icon ID 3 (CT emblem) if they already have 2.
  3. Re-fetch after VERIFY_WINDOW seconds; if iconID matches target → ownership confirmed.
"""

from __future__ import annotations

import asyncio
import os

import discord

from db.store import (
    get_linked_account, get_linked_account_by_player_id,
    upsert_linked_account, get_extra_accounts, add_extra_account,
    remove_extra_account, validate_ign,
)

_EMBLEM_IMG = os.path.normpath(
    os.path.join(os.path.dirname(__file__), "..", "assets", "emblem_selet.webp")
)

VERIFY_WINDOW = 20  # seconds the user has to change their icon

MAX_EXTRA_ACCOUNTS = 5

# Discord users with an active verification in progress — prevents concurrent /link calls
_pending_verifications: set[int] = set()
_pending_lock = asyncio.Lock()


# ── Shared verification helper ────────────────────────────────────────────────

async def _verify_ownership(
    interaction: discord.Interaction,
    ign: str,
    api_client,
) -> dict | None:
    """
    Fetch profile, send the verification prompt, wait, re-fetch.
    Returns the verified raw profile dict, or None if verification failed/errored.
    The caller is responsible for sending the initial defer.
    """
    raw = await api_client.fetch_profile(ign, fresh=True)  # the emblem it starts from must be current
    if not raw:
        await interaction.followup.send(
            embed=discord.Embed(
                title="Profile not found",
                description=f"Could not find a C-Ops profile for **{ign}**. Check the spelling.",
                color=discord.Color.red(),
            ),
        )
        return None

    initial_icon = raw["basicInfo"]["iconID"]
    exact_name   = raw["basicInfo"]["name"]
    player_id    = raw["basicInfo"]["userID"]

    # Pre-flight: reject if this C-Ops account is already linked to a different Discord user
    existing_link = get_linked_account_by_player_id(player_id)
    if existing_link and existing_link["discord_id"] != interaction.user.id:
        await interaction.followup.send(
            embed=discord.Embed(
                title="Account already linked",
                description=(
                    f"**{exact_name}** is already linked to another Discord account. "
                    "Contact an admin if you believe this is an error."
                ),
                color=discord.Color.red(),
            ),
            ephemeral=True,
        )
        return None

    target_icon = 3 if initial_icon == 2 else 2
    target_name = "CT emblem avatar" if target_icon == 3 else "T emblem avatar"

    embed = discord.Embed(
        title="Account verification",
        description=(
            f"**{interaction.user.mention} is verifying ownership of `{exact_name}`.**\n\n"
            f"Change your in-game emblem to **Icon ID {target_icon}** ({target_name}) "
            f"within **{VERIFY_WINDOW} seconds** to confirm.\n\n"
            "Go to: **Main Menu -> Inventory -> Emblem** and select the icon shown below.\n\n"
            f"You have **{VERIFY_WINDOW}s** — make sure to save before the timer runs out."
        ),
        color=discord.Color.orange(),
    )
    embed.set_image(url="attachment://emblem_selet.webp")

    file = discord.File(_EMBLEM_IMG, filename="emblem_selet.webp")
    await interaction.followup.send(embed=embed, file=file)

    await asyncio.sleep(VERIFY_WINDOW)

    raw_after = await api_client.fetch_profile(exact_name, fresh=True)  # never the cached one
    if not raw_after:
        await interaction.followup.send(
            embed=discord.Embed(
                title="Verification error",
                description="Could not re-fetch the profile after the verification window. Try again.",
                color=discord.Color.red(),
            ),
        )
        return None

    new_icon = raw_after["basicInfo"]["iconID"]
    # Require the icon both changed from its initial value and matches the target.
    # `new_icon == initial_icon` catches the case where the account owner never acted
    # and the icon coincidentally equalled target_icon at t=0 (shouldn't happen by design,
    # but also catches a replay where the attacker fetches an account that already has the
    # target icon due to a timing window).
    if new_icon != target_icon or new_icon == initial_icon:
        await interaction.followup.send(
            embed=discord.Embed(
                title="Verification failed",
                description=(
                    f"Expected Icon ID `{target_icon}` but got `{new_icon}` — "
                    f"make sure to select the correct emblem and save before the timer runs out."
                ),
                color=discord.Color.red(),
            ),
        )
        return None

    return raw_after


# ── /link ─────────────────────────────────────────────────────────────────────

async def handle_link(
    interaction: discord.Interaction,
    ign: str,
    api_client,
) -> None:
    await interaction.response.defer(ephemeral=False)

    if not validate_ign(ign):
        await interaction.followup.send(
            embed=discord.Embed(
                title="Invalid IGN",
                description="IGN must be 2–32 characters and contain only letters, numbers, spaces, dots, underscores, or hyphens.",
                color=discord.Color.red(),
            ),
            ephemeral=True,
        )
        return

    existing = get_linked_account(interaction.user.id)
    if existing:
        await interaction.followup.send(
            embed=discord.Embed(
                title="Already linked",
                description=(
                    f"Your Discord account is already linked to **{existing['ign']}**.\n"
                    "Contact an admin if you need to re-link."
                ),
                color=discord.Color.orange(),
            ),
            ephemeral=True,
        )
        return

    async with _pending_lock:
        already_pending = interaction.user.id in _pending_verifications
        if not already_pending:
            _pending_verifications.add(interaction.user.id)

    if already_pending:
        await interaction.followup.send(
            embed=discord.Embed(
                title="Verification in progress",
                description="You already have a verification running. Wait for it to finish.",
                color=discord.Color.orange(),
            ),
            ephemeral=True,
        )
        return

    try:
        raw = await _verify_ownership(interaction, ign, api_client)
        if not raw:
            return

        exact_name = raw["basicInfo"]["name"]
        player_id  = raw["basicInfo"]["userID"]

        ok = upsert_linked_account(interaction.user.id, exact_name, player_id)
        if not ok:
            await interaction.followup.send(
                embed=discord.Embed(
                    title="Error",
                    description="Verification passed but the account could not be saved. Try again.",
                    color=discord.Color.red(),
                ),
                ephemeral=True,
            )
            return

        await interaction.followup.send(
            embed=discord.Embed(
                title="Account linked!",
                description=f"Successfully linked **{interaction.user.mention}** -> **{exact_name}**.",
                color=discord.Color.green(),
            )
        )
    finally:
        _pending_verifications.discard(interaction.user.id)


# ── /add account ──────────────────────────────────────────────────────────────

async def handle_add_account(
    interaction: discord.Interaction,
    ign: str,
    api_client,
) -> None:
    await interaction.response.defer()

    if not validate_ign(ign):
        await interaction.followup.send(
            embed=discord.Embed(
                title="Invalid IGN",
                description="IGN must be 2–32 characters and contain only letters, numbers, spaces, dots, underscores, or hyphens.",
                color=discord.Color.red(),
            ),
            ephemeral=True,
        )
        return

    # Must have a primary account first
    primary = get_linked_account(interaction.user.id)
    if not primary:
        await interaction.followup.send(
            embed=discord.Embed(
                title="Not linked",
                description="Woooah, not that fast. Link your main account first with `/account link <IGN>` before adding extras.",
                color=discord.Color.red(),
            ),
            ephemeral=True,
        )
        return

    # Can't add primary IGN again as extra
    if ign.lower() == primary["ign"].lower():
        await interaction.followup.send(
            embed=discord.Embed(
                title="Already your primary",
                description=f"**{primary['ign']}** is already your primary linked account.",
                color=discord.Color.orange(),
            ),
            ephemeral=True,
        )
        return

    # Can't add duplicate extra
    extras = get_extra_accounts(interaction.user.id)
    if any(e["ign"].lower() == ign.lower() for e in extras):
        await interaction.followup.send(
            embed=discord.Embed(
                title="Already added",
                description=f"**{ign}** is already in your extra accounts.",
                color=discord.Color.orange(),
            ),
            ephemeral=True,
        )
        return

    if len(extras) >= MAX_EXTRA_ACCOUNTS:
        await interaction.followup.send(
            embed=discord.Embed(
                title="Account limit reached",
                description=f"You can have at most **{MAX_EXTRA_ACCOUNTS}** extra linked accounts. Remove one first with `/account remove`.",
                color=discord.Color.red(),
            ),
            ephemeral=True,
        )
        return

    async with _pending_lock:
        already_pending = interaction.user.id in _pending_verifications
        if not already_pending:
            _pending_verifications.add(interaction.user.id)

    if already_pending:
        await interaction.followup.send(
            embed=discord.Embed(
                title="Verification in progress",
                description="You already have a verification running. Wait for it to finish.",
                color=discord.Color.orange(),
            ),
            ephemeral=True,
        )
        return
    try:
        raw = await _verify_ownership(interaction, ign, api_client)
        if not raw:
            return

        exact_name = raw["basicInfo"]["name"]
        player_id  = raw["basicInfo"]["userID"]

        ok = add_extra_account(interaction.user.id, exact_name, player_id)
        if not ok:
            await interaction.followup.send(
                embed=discord.Embed(
                    title="Error",
                    description="Could not save the account. It may already be registered.",
                    color=discord.Color.red(),
                ),
                ephemeral=True,
            )
            return

        all_accounts = [primary["ign"]] + [e["ign"] for e in get_extra_accounts(interaction.user.id)]
        await interaction.followup.send(
            embed=discord.Embed(
                title="Account added!",
                description=(
                    f"**{interaction.user.mention}** linked **{exact_name}** as an extra account.\n\n"
                    "All accounts: " + ", ".join(f"**{a}**" for a in all_accounts)
                ),
                color=discord.Color.green(),
            ),
        )
    finally:
        _pending_verifications.discard(interaction.user.id)


# ── /remove account ───────────────────────────────────────────────────────────

async def handle_remove_account(
    interaction: discord.Interaction,
    ign: str,
) -> None:
    await interaction.response.defer(ephemeral=True)

    if not validate_ign(ign):
        await interaction.followup.send(
            embed=discord.Embed(
                title="Invalid IGN",
                description="IGN must be 2–32 characters and contain only letters, numbers, spaces, dots, underscores, or hyphens.",
                color=discord.Color.red(),
            ),
        )
        return

    extras = get_extra_accounts(interaction.user.id)
    if not any(e["ign"].lower() == ign.lower() for e in extras):
        await interaction.followup.send(
            embed=discord.Embed(
                title="Not found",
                description=f"**{ign}** is not in your extra linked accounts.",
                color=discord.Color.red(),
            ),
        )
        return

    ok = remove_extra_account(interaction.user.id, ign)
    if not ok:
        await interaction.followup.send(
            embed=discord.Embed(
                title="Error",
                description="Could not remove the account. Try again.",
                color=discord.Color.red(),
            ),
        )
        return

    remaining = [e["ign"] for e in get_extra_accounts(interaction.user.id)]
    desc = f"**{ign}** has been removed from your extra accounts."
    if remaining:
        desc += "\n\nRemaining extras: " + ", ".join(f"**{a}**" for a in remaining)
    await interaction.followup.send(
        embed=discord.Embed(
            title="Account removed",
            description=desc,
            color=discord.Color.green(),
        ),
    )
