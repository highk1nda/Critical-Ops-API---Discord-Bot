import io
import logging
import random
import asyncio
import contextlib
import datetime as _dt
from zoneinfo import ZoneInfo

import aiohttp
import discord
from discord.ext import commands, tasks

from config.settings import DISCORD_TOKEN
from config.constants import (
    STATUS_CHANNEL_ID,
    ADMIN_ROLE_ID,
    UKRY_ROLE_ID,
    ROLE_MAP,
    COMMAND_PREFIX,
    LOG_FILE,
    SYRNYK_RESPONSE_CHANCE,
    MSG_NOT_ADMIN,
    MSG_SHUTTING_DOWN,
    MSG_PROFILE_NOT_FOUND,
)
from core.api import ProfileApiClient
from core.account_year import calibrate_from_anchors
try:  # local-only helper (gitignored), so a fresh clone runs without it
    from core.gap_collector import record_gap_id
except ImportError:
    def record_gap_id(profile) -> bool:
        return False
from core.profile import parse_profile
from core.smurf import calculate_smurf_score
from rendering.stats_card import render_stats_card
from utils.executor import render_image_async, IMAGE_QUEUE, _DB_EXECUTOR, PRIORITY_STATS, PRIORITY_WELCOME
from bot.profile import build_minimal_embed, ProfileStatsView, HelpView, get_help_file, build_help_embed
from bot.roles import build_status_embed, VerificationView, handle_reaction_add, handle_reaction_remove
from bot.link import handle_link, handle_add_account, handle_remove_account
from bot.youtube import YouTubeChatBot
from bot.crosshair import crosshair_group, show_own_crosshairs
from bot.partyup import check_party, build_partyup_embed, PartyUpCopyView
from bot.report import handle_report, handle_setup_report_panel, TicketView, AdminPanelView
from bot.leaderboard import handle_clans, handle_clan
from db.store import (
    increment_search_count, upsert_player, upsert_clan, upsert_guild, set_guild_inactive,
    get_user_theme, set_user_role, get_linked_account, get_player_highest_elo,
    increment_member_count, get_guild_auto_role, set_guild_auto_role, delete_linked_account,
    search_linked_igns, get_linked_account_by_ign, get_extra_accounts,
    update_peak_concurrent,
    set_account_label,
    upsert_user_activity,
    get_player_trust_factor,
    get_year_anchors,
    upsert_year_anchor,
    save_clan_snapshot,
    delete_user_data,
)

# =-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=
# LOGGING
# =-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=

import re as _re

class _MaskPIIFilter(logging.Filter):
    """Redact Discord/Supabase IDs (17-19 digit integers) from log output."""
    _ID_RE = _re.compile(r'\b\d{17,19}\b')

    def filter(self, record: logging.LogRecord) -> bool:
        # Build the finished message first, then mask it. Turning the args into
        # strings broke every "%d" log line ("real number is required, not str").
        try:
            message = record.getMessage()
        except (TypeError, ValueError):
            message = f"{record.msg} {record.args!r}"
        record.msg = self._ID_RE.sub('***', message)
        record.args = None
        return True

# The log is kept across restarts (it was rewritten on every start, so a crash left no trace)
# and also printed: the Vaxon launcher reads the bot's output and DMs the owner on errors, so
# every line carries its level. The ID mask sits on the handlers: a filter on the root logger
# only sees records logged on the root logger itself, not the ones from db.store, core.api, discord.*.
from logging.handlers import RotatingFileHandler
import sys as _sys

_LOG_FORMAT = logging.Formatter("%(asctime)s %(levelname)s %(name)s: %(message)s", "%Y-%m-%d %H:%M:%S")
handler = RotatingFileHandler(filename=LOG_FILE, encoding="utf-8", maxBytes=5_000_000, backupCount=3)
console = logging.StreamHandler(_sys.stdout)
for _h in (handler, console):
    _h.setFormatter(_LOG_FORMAT)
    _h.addFilter(_MaskPIIFilter())

# =-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=
# INTENTS
# =-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=

intents = discord.Intents.default()
intents.message_content = True
intents.members = True


# =-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=
# BOT SUBCLASS
# =-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=

class Bot(commands.Bot):

    def __init__(self) -> None:
        super().__init__(
            command_prefix=COMMAND_PREFIX,
            intents=intents,
            # Slash commands work everywhere: servers, DMs with the bot, and (once the bot is
            # added to a Discord account, not only a server) group chats and other people's DMs.
            # Server-admin commands below opt out with _SERVER_ONLY.
            allowed_contexts=discord.app_commands.AppCommandContext(guild=True, dm_channel=True, private_channel=True),
            allowed_installs=discord.app_commands.AppInstallationType(guild=True, user=True),
        )
        self._http_session: aiohttp.ClientSession | None = None
        self.api_client: ProfileApiClient | None = None

    async def setup_hook(self) -> None:
        self._http_session = aiohttp.ClientSession()
        self.api_client    = ProfileApiClient(self._http_session)
        self.add_view(VerificationView(ADMIN_ROLE_ID, UKRY_ROLE_ID))
        self.add_view(TicketView(self.api_client))
        self.add_view(AdminPanelView(self.api_client))
        IMAGE_QUEUE.start()
        self._yt_bot = YouTubeChatBot(self.api_client)
        asyncio.create_task(self._yt_bot.start())
        _leaderboard_task.start()
        _leaderboard_retry_task.start()
    
    async def close(self) -> None:
        print("Shutting down gracefully...")

        with contextlib.suppress(Exception):
            channel = self.get_channel(STATUS_CHANNEL_ID)
            if channel:
                await asyncio.wait_for(
                    channel.send(embed=build_status_embed("stopped")),
                    timeout=3,
                )

        if self._http_session and not self._http_session.closed:
            await self._http_session.close()

        await super().close()
        print("Shutdown complete.")


bot = Bot()


def _SERVER_ONLY(cmd):
    """Only in servers that added the bot: these commands manage roles, channels or tickets."""
    cmd = discord.app_commands.allowed_contexts(guilds=True, dms=False, private_channels=False)(cmd)
    return discord.app_commands.allowed_installs(guilds=True, users=False)(cmd)


# =-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=
# @Syrnyk mention tracking
# =-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=

# Both IDs receive mention notifications and can reply to forward a response
_MENTION_MANAGERS = {497455034670383119, 1138551138317258813}

# Maps DM notification message ID → original server message, for reply forwarding
_mention_reply_map: dict[int, discord.Message] = {}


class _MentionActionView(discord.ui.View):
    """Buttons attached to each mention DM: mute the author or unmute them early."""

    def __init__(self, guild_id: int, member_id: int) -> None:
        super().__init__(timeout=3600)
        self.guild_id  = guild_id
        self.member_id = member_id

    async def _get_member(self, interaction: discord.Interaction) -> discord.Member | None:
        guild = bot.get_guild(self.guild_id)
        if not guild:
            await interaction.response.send_message("Guild not found.", ephemeral=True)
            return None
        member = guild.get_member(self.member_id)
        if not member:
            try:
                member = await guild.fetch_member(self.member_id)
            except Exception:
                await interaction.response.send_message("Member not found in guild.", ephemeral=True)
                return None
        return member

    @discord.ui.button(label="⏱️ Mute 1 min", style=discord.ButtonStyle.danger)
    async def mute_btn(self, interaction: discord.Interaction, button: discord.ui.Button) -> None:
        from datetime import timedelta
        member = await self._get_member(interaction)
        if not member:
            return
        try:
            await member.timeout(timedelta(minutes=1), reason="Muted via Syrnyk mention DM")
            button.disabled = True
            button.label    = "⏱️ Muted"
            for item in self.children:
                if isinstance(item, discord.ui.Button) and item.custom_id == "unmute":
                    item.disabled = False
            await interaction.response.edit_message(view=self)
        except discord.Forbidden:
            await interaction.response.send_message("Missing permission to timeout this member.", ephemeral=True)
        except Exception as exc:
            await interaction.response.send_message(f"Error: {exc}", ephemeral=True)

    @discord.ui.button(label="Unmute", style=discord.ButtonStyle.secondary, disabled=True, custom_id="unmute")
    async def unmute_btn(self, interaction: discord.Interaction, button: discord.ui.Button) -> None:
        member = await self._get_member(interaction)
        if not member:
            return
        try:
            await member.timeout(None, reason="Unmuted via Syrnyk mention DM")
            button.disabled = True
            for item in self.children:
                if isinstance(item, discord.ui.Button) and item.label == "⏱️ Muted":
                    item.label    = "⏱️ Mute 1 min"
                    item.disabled = False
            await interaction.response.edit_message(view=self)
        except discord.Forbidden:
            await interaction.response.send_message("Missing permission to remove timeout.", ephemeral=True)
        except Exception as exc:
            await interaction.response.send_message(f"Error: {exc}", ephemeral=True)


async def _handle_syrnyk_mention(message: discord.Message) -> None:
    """DM all mention managers whenever the bot is @mentioned in a server."""
    guild_name = message.guild.name if message.guild else "DM"
    content = (
        f"**{message.author}** mentioned Syrnyk in **{guild_name}** / <#{message.channel.id}>:\n\n"
        f">>> {message.content}\n\n"
        f"{message.jump_url}\n\n"
        f"↩️ **Reply to this message** to have Syrnyk respond in that channel."
    )
    # Only attach mute controls when the mention happened in a real server
    view = _MentionActionView(message.guild.id, message.author.id) if message.guild else None
    for uid in _MENTION_MANAGERS:
        try:
            user   = bot.get_user(uid) or await bot.fetch_user(uid)
            dm_msg = await user.send(content, view=view)
            _mention_reply_map[dm_msg.id] = message
        except Exception:
            logging.exception("Failed to DM mention manager %s", uid)


# =-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=
# EVENTS
# =-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=

_BOOST_CHANNEL_ID = 1511491992465440798

@bot.event
async def on_member_update(before: discord.Member, after: discord.Member) -> None:
    if before.premium_since is None and after.premium_since is not None:
        channel = bot.get_channel(_BOOST_CHANNEL_ID)
        if channel:
            msg = random.choice([
                f"{after.mention} actually spent money on this server 💀 respect tho",
                f"bro {after.mention} boosted?? didn't have to do that but u r the goat 🫡",
                f"{after.mention} 💀 we appreciate you fr",
                f"wait {after.mention} is real for this one, boosted the server",
                f"{after.mention} boosted the server, goat behavior 🐐",
            ])
            await channel.send(msg)


@bot.event
async def on_guild_join(guild: discord.Guild) -> None:
    loop = asyncio.get_event_loop()
    loop.run_in_executor(_DB_EXECUTOR, upsert_guild, guild.id, guild.name, guild.member_count)
    try:
        await bot.tree.sync(guild=guild)
    except Exception:
        logging.exception("Failed to sync commands to guild %s", guild.id)


@bot.event
async def on_guild_remove(guild: discord.Guild) -> None:
    loop = asyncio.get_event_loop()
    loop.run_in_executor(_DB_EXECUTOR, set_guild_inactive, guild.id)


_HOME_GUILD_ID      = 1490341628274147460
_WELCOME_CHANNEL_ID = 1512032180048625745

@bot.event
async def on_member_join(member: discord.Member) -> None:
    if member.guild.id != _HOME_GUILD_ID:
        return

    loop = asyncio.get_event_loop()
    auto_role_id = await loop.run_in_executor(_DB_EXECUTOR, get_guild_auto_role, member.guild.id)
    if auto_role_id:
        role = member.guild.get_role(auto_role_id)
        if role:
            try:
                await member.add_roles(role, reason="auto-role on join")
            except Exception:
                logging.exception("on_member_join: failed to assign auto-role to %s", member)

    from rendering.welcome_card import render_welcome_card
    channel = bot.get_channel(_WELCOME_CHANNEL_ID)
    if not channel:
        return
    try:
        avatar_bytes  = await member.display_avatar.with_size(256).read()
        member_number = await loop.run_in_executor(_DB_EXECUTOR, increment_member_count)

        # Welcome card has lower priority than /syr stats cards
        img_bytes = await render_image_async(
            lambda d: render_welcome_card(d["avatar_bytes"], d["name"], d["number"]),
            {"avatar_bytes": avatar_bytes, "name": member.display_name, "number": member_number},
            priority=PRIORITY_WELCOME,
        )
        file  = discord.File(io.BytesIO(img_bytes), filename="welcome.png")
        embed = discord.Embed(color=discord.Color.from_rgb(32, 185, 178))
        embed.set_image(url="attachment://welcome.png")
        await channel.send(member.mention, embed=embed, file=file)
    except Exception:
        logging.exception("on_member_join: failed to render welcome card")
        embed = discord.Embed(
            description=f"## Welcome {member.mention} to Syrnyk Stats, pal 👋",
            color=discord.Color.from_rgb(72, 172, 96),
        )
        embed.set_image(url=member.display_avatar.url)
        await channel.send(member.mention, embed=embed)


@bot.event
async def on_interaction(interaction: discord.Interaction) -> None:
    # on_interaction is a notification only — the tree processes the command separately.
    # Only count slash command invocations (not button clicks, autocomplete, etc.)
    if interaction.type != discord.InteractionType.application_command:
        return
    global _active_requests, _peak_requests
    _active_requests += 1
    if _active_requests > _peak_requests:
        _peak_requests = _active_requests
    loop = asyncio.get_event_loop()
    loop.run_in_executor(_DB_EXECUTOR, update_peak_concurrent, _peak_requests)
    loop.run_in_executor(_DB_EXECUTOR, upsert_user_activity, interaction.user.id, interaction.user.name)


@bot.event
async def on_app_command_completion(
    interaction: discord.Interaction,
    command: discord.app_commands.Command | discord.app_commands.ContextMenu,
) -> None:
    global _active_requests
    _active_requests = max(0, _active_requests - 1)


@bot.tree.error
async def on_tree_error(
    interaction: discord.Interaction,
    error: discord.app_commands.AppCommandError,
) -> None:
    global _active_requests
    _active_requests = max(0, _active_requests - 1)

    if isinstance(error, discord.app_commands.CommandOnCooldown):
        retry = int(error.retry_after)
        msg = f"Slow down — try again in **{retry}s**."
        try:
            if interaction.response.is_done():
                await interaction.followup.send(msg, ephemeral=True)
            else:
                await interaction.response.send_message(msg, ephemeral=True)
        except Exception:
            pass            
        return

    logging.exception("App command error in %s", interaction.command, exc_info=error)
    msg = "Something was overcooked and went wrong — try again in a moment."
    try:
        if interaction.response.is_done():
            await interaction.followup.send(msg, ephemeral=True)
        else:
            await interaction.response.send_message(msg, ephemeral=True)
    except Exception:
        pass


@bot.event
async def on_raw_reaction_add(payload):
    await handle_reaction_add(bot, payload, ROLE_MAP, ADMIN_ROLE_ID, UKRY_ROLE_ID)


@bot.event
async def on_raw_reaction_remove(payload):
    await handle_reaction_remove(bot, payload, ROLE_MAP)


@bot.event
async def on_message(message: discord.Message) -> None:
    if message.author.bot:
        return

    # ── DM reply forwarding: manager replies to a mention notification → post in original channel ──
    if (
        message.guild is None
        and message.author.id in _MENTION_MANAGERS
        and message.reference
        and message.reference.message_id in _mention_reply_map
    ):
        original = _mention_reply_map.pop(message.reference.message_id)
        try:
            await original.reply(message.content)
            await message.add_reaction("✅")
        except Exception:
            logging.exception("Failed to forward DM reply to original mention")
            await message.channel.send("❌ Failed to send reply to original message.")
        return

    # ── Bot @mention in a server → DM owner ──
    if (
        message.guild is not None
        and bot.user is not None
        and bot.user.mentioned_in(message)
        and not message.mention_everyone
    ):
        await _handle_syrnyk_mention(message)

    # ── Random "syrnyk" text response ──
    if "syrnyk" in message.content.lower():
        if random.random() < SYRNYK_RESPONSE_CHANCE:
            await message.channel.send(f"{message.author.mention}, wanna get banned?")

    await bot.process_commands(message)


# =-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=
# SHARED HELPER
# =-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=

async def _slow_notice(interaction: discord.Interaction, delay: float = 2.5) -> None:
    await asyncio.sleep(delay)
    with contextlib.suppress(Exception):
        await interaction.followup.send("a lot of requests bud, hold up just a sec", ephemeral=True)


# ── Concurrent request tracking ──────────────────────────────────────────────
# Counts how many slash commands are being handled right now (any command).
_active_requests = 0
_peak_requests   = 0




async def _fetch_and_render(
    interaction: discord.Interaction,
    raw_profile: dict,
) -> None:
    """
    Shared core for /syr and /syrid: parse → upsert → render → send..
    Looks up linked accounts so the view shows account-switcher buttons.
    """
    name    = raw_profile["basicInfo"]["name"]
    profile = parse_profile(raw_profile)
    record_gap_id(profile)
    loop = asyncio.get_event_loop()
    loop.run_in_executor(_DB_EXECUTOR, increment_search_count)
    loop.run_in_executor(_DB_EXECUTOR, upsert_player, profile)
    loop.run_in_executor(_DB_EXECUTOR, upsert_clan,   profile)

    anchor = profile.basicInfo.year_info.get("anchor_trigger")
    if anchor:
        loop.run_in_executor(
            _DB_EXECUTOR, upsert_year_anchor,
            anchor["player_id"], profile.basicInfo.name, anchor["year"], anchor["source"],
        )

    metrics = profile.to_metrics_dict()
    _r  = metrics["ranked"]
    _nr = metrics["non_ranked"]
    smurf_score = calculate_smurf_score(
        ranked_k         = _r["kills"],
        ranked_d         = _r["deaths"],
        ranked_w         = _r["wins"],
        ranked_l         = _r["losses"],
        non_ranked_kills = _nr["kills"],
    )

    current_mmr = profile.stats.ranked.mmr
    db_highest  = await loop.run_in_executor(_DB_EXECUTOR, get_player_highest_elo, profile.basicInfo.userID)
    highest_elo = max(current_mmr, db_highest) if db_highest is not None else current_mmr

    theme = await loop.run_in_executor(_DB_EXECUTOR, get_user_theme, interaction.user.id)

    # ── Multi-account lookup (ign, custom_label_or_None) ──
    linked_row   = await loop.run_in_executor(_DB_EXECUTOR, get_linked_account_by_ign, name)
    all_accounts: list[tuple[str, str | None]] = []
    if linked_row:
        extras       = await loop.run_in_executor(_DB_EXECUTOR, get_extra_accounts, linked_row["discord_id"])
        all_accounts = [(linked_row["ign"], linked_row.get("label"))] + [
            (e["ign"], e.get("label")) for e in extras
        ]

    # Trust factor + tags: keyed by C-Ops player_id, set via /report → File Report
    c_ops_id     = profile.basicInfo.userID
    from db.store import get_player_tags
    trust_factor = await loop.run_in_executor(_DB_EXECUTOR, get_player_trust_factor, c_ops_id)
    player_tags  = await loop.run_in_executor(_DB_EXECUTOR, get_player_tags,          c_ops_id)

    pl = profile.basicInfo.playerLevel
    render_data  = {
        **metrics,
        "smurf_score":  smurf_score,
        "username":     name,
        "theme":        theme,
        "trust_factor": trust_factor,
        "tags":         player_tags,
        "player_level": {
            "level":         pl.level,
            "current_xp":    pl.current_xp,
            "next_level_xp": pl.next_level_xp,
            "xp_progress":   pl.xp_progress,
        },
    }
    image       = await render_image_async(render_stats_card, render_data, priority=PRIORITY_STATS)

    buf = io.BytesIO()
    image.save(buf, "PNG", optimize=True)
    buf.seek(0)
    file  = discord.File(buf, filename="stats.png")
    embed = build_minimal_embed(name, profile, metrics, highest_elo=highest_elo)
    view  = ProfileStatsView(
        name, metrics, profile, smurf_score,
        theme=theme, highest_elo=highest_elo,
        server_count=len(bot.guilds),
        all_accounts=all_accounts,
        api_client=bot.api_client,
        trust_factor=trust_factor,
        tags=player_tags,
    )
    await interaction.followup.send(embed=embed, file=file, view=view)


# =-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=
# SLASH COMMANDS
# =-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=

_MENTION_RE = __import__("re").compile(r"^<@!?(\d+)>$")


@bot.tree.command(name="syr", description="Search player profile — IGN or @mention a linked user")
@discord.app_commands.describe(name="Player IGN, or @mention a Discord user with a linked account")
async def syr(interaction: discord.Interaction, name: str) -> None:
    await interaction.response.defer()
    _notice = asyncio.create_task(_slow_notice(interaction))

    # If input looks like a Discord mention, resolve to linked IGN
    m = _MENTION_RE.match(name.strip())
    if m:
        user_id = int(m.group(1))
        loop    = asyncio.get_event_loop()
        linked  = await loop.run_in_executor(_DB_EXECUTOR, get_linked_account, user_id)
        if not linked:
            _notice.cancel()
            await interaction.followup.send(
                "That user doesn't have a linked IGN. They need to run `/link` first.",
                ephemeral=True,
            )
            return
        name = linked["ign"]

    raw_profile = await bot.api_client.fetch_profile(name)
    _notice.cancel()

    if not raw_profile:
        await interaction.followup.send(MSG_PROFILE_NOT_FOUND)
        return

    await _fetch_and_render(interaction, raw_profile)


@bot.tree.command(name="servers", description="Show C-Ops server statuses")
async def servers(interaction: discord.Interaction) -> None:
    await interaction.response.defer()
    data = await bot.api_client.fetch_servers()

    if not data:
        await interaction.followup.send("Couldn't reach the server status API.", ephemeral=True)
        return

    _NODE_FLAGS: dict[str, str] = {
        "US": "🇺🇸", "CA": "🇨🇦",
        "BR": "🇧🇷",
        "EU": "🇪🇺", "FR": "🇫🇷",
        "TR": "🇹🇷",
        "IN": "🇮🇳", "SG": "🇸🇬",
    }

    def _flag(node: str) -> str:
        code = node.split("-")[0].upper()
        return _NODE_FLAGS.get(code, "🌐")

    # Group by region (part before the slash)
    regions: dict[str, list[tuple[str, str]]] = {}
    for entry in data.values():
        name: str   = entry["name"]
        status: str = entry["status"]
        region, _, node = name.partition("/")
        regions.setdefault(region.strip(), []).append((node.strip(), status))

    for region in regions:
        regions[region].sort(key=lambda x: x[0])

    online_total  = sum(1 for e in data.values() if e["status"] == "online")
    offline_total = len(data) - online_total

    embed = discord.Embed(
        title="C-Ops Server Status",
        color=discord.Color.from_rgb(72, 172, 96) if offline_total == 0
              else discord.Color.from_rgb(220, 130, 45),
    )

    for region in sorted(regions):
        lines = []
        for node, status in regions[region]:
            dot  = "🟢" if status == "online" else "🔴"
            flag = _flag(node)
            lines.append(f"{dot} {flag} {node}")
        embed.add_field(name=region, value="\n".join(lines), inline=True)

    summary = f"**{online_total}/{len(data)}** servers online"
    if offline_total:
        summary += f" · **{offline_total}** offline"
    embed.set_footer(text=f"{summary}  ·  cwazy stats bot")

    await interaction.followup.send(embed=embed)


@bot.tree.command(name="syrid", description="Search player profile by numeric ID")
@discord.app_commands.describe(player_id="Numeric C-Ops player ID")
async def syrid(interaction: discord.Interaction, player_id: str) -> None:
    if not player_id.strip().isdigit():
        await interaction.response.send_message("Player ID must be a number.", ephemeral=True)
        return

    await interaction.response.defer()
    _notice = asyncio.create_task(_slow_notice(interaction))

    raw_profile = await bot.api_client.fetch_profile_by_id(player_id.strip())
    _notice.cancel()

    if not raw_profile:
        await interaction.followup.send(MSG_PROFILE_NOT_FOUND)
        return

    await _fetch_and_render(interaction, raw_profile)


# ── /account group ───────────────────────────────────────────────────────────

_account_group = discord.app_commands.Group(
    name="account", description="Manage your linked C-Ops accounts"
)

@_account_group.command(name="link", description="Link your Discord account to a C-Ops IGN")
@discord.app_commands.describe(ign="Your in-game name")
@discord.app_commands.checks.cooldown(1, 15.0, key=lambda i: i.user.id)
async def account_link(interaction: discord.Interaction, ign: str) -> None:
    await handle_link(interaction, ign, bot.api_client)


@_account_group.command(name="add", description="Link an additional C-Ops account to your Discord")
@discord.app_commands.describe(ign="IGN of the extra account to add")
@discord.app_commands.checks.cooldown(1, 15.0, key=lambda i: i.user.id)
async def account_add(interaction: discord.Interaction, ign: str) -> None:
    await handle_add_account(interaction, ign, bot.api_client)


@_account_group.command(name="remove", description="Remove an extra linked C-Ops account")
@discord.app_commands.describe(ign="IGN of the extra account to remove")
async def account_remove(interaction: discord.Interaction, ign: str) -> None:
    await handle_remove_account(interaction, ign)


@account_remove.autocomplete("ign")
async def _account_remove_autocomplete(
    interaction: discord.Interaction,
    current: str,
) -> list[discord.app_commands.Choice[str]]:
    loop   = asyncio.get_event_loop()
    extras = await loop.run_in_executor(_DB_EXECUTOR, get_extra_accounts, interaction.user.id)
    return [
        discord.app_commands.Choice(name=e["ign"], value=e["ign"])
        for e in extras
        if current.lower() in e["ign"].lower()
    ][:25]


@_account_group.command(name="label", description="Set a display label for one of your linked accounts")
@discord.app_commands.describe(
    ign="IGN of the account to label",
    label="New label (e.g. 'Main', 'Smurf') — leave empty to reset to default",
)
async def account_label(
    interaction: discord.Interaction,
    ign: str,
    label: str | None = None,
) -> None:
    loop   = asyncio.get_event_loop()
    linked = await loop.run_in_executor(_DB_EXECUTOR, get_linked_account, interaction.user.id)
    if not linked:
        await interaction.response.send_message(
            "You don't have any linked accounts. Use `/account link` first.", ephemeral=True
        )
        return
    ok = await loop.run_in_executor(_DB_EXECUTOR, set_account_label, interaction.user.id, ign, label or None)
    if not ok:
        await interaction.response.send_message(
            f"Couldn't find **{ign}** in your linked accounts.", ephemeral=True
        )
        return
    if label:
        await interaction.response.send_message(f"**{ign}** is now labelled **{label}**.", ephemeral=True)
    else:
        await interaction.response.send_message(f"Label for **{ign}** reset to default.", ephemeral=True)


@_account_group.command(name="unlink", description="Remove all your linked C-Ops accounts")
async def account_unlink(interaction: discord.Interaction) -> None:
    loop = asyncio.get_event_loop()
    ok   = await loop.run_in_executor(_DB_EXECUTOR, delete_linked_account, interaction.user.id)
    if ok:
        await interaction.response.send_message("All your linked accounts have been removed.", ephemeral=True)
    else:
        await interaction.response.send_message("DB error — could not unlink.", ephemeral=True)


bot.tree.add_command(_account_group)
bot.tree.add_command(crosshair_group)


# ── /mystats — shortcut: your own stats card ─────────────────────────────────

@bot.tree.command(name="mystats", description="Show your own C-Ops stats")
async def mystats(interaction: discord.Interaction) -> None:
    await interaction.response.defer()
    loop   = asyncio.get_event_loop()
    linked = await loop.run_in_executor(_DB_EXECUTOR, get_linked_account, interaction.user.id)
    if not linked:
        await interaction.followup.send(
            "You have no linked account. Use `/account link <IGN>` first.", ephemeral=True
        )
        return
    _notice     = asyncio.create_task(_slow_notice(interaction))
    raw_profile = await bot.api_client.fetch_profile(linked["ign"])
    _notice.cancel()
    if not raw_profile:
        await interaction.followup.send(MSG_PROFILE_NOT_FOUND)
        return
    await _fetch_and_render(interaction, raw_profile)


# ── /mycrosshair — shortcut: your own crosshairs ─────────────────────────────

@bot.tree.command(name="mycrosshair", description="Show your saved crosshairs")
async def mycrosshair(interaction: discord.Interaction) -> None:
    await interaction.response.defer()
    await show_own_crosshairs(interaction)


async def _partyup_autocomplete(_interaction: discord.Interaction, current: str) -> list[discord.app_commands.Choice[str]]:
    parts  = current.split(",")
    prefix = ", ".join(p.strip() for p in parts[:-1])
    query  = parts[-1].strip()
    loop   = asyncio.get_event_loop()
    igns   = await loop.run_in_executor(_DB_EXECUTOR, search_linked_igns, query, 25)
    choices = []
    for ign in igns:
        value = f"{prefix}, {ign}" if prefix else ign
        if len(value) <= 100:
            choices.append(discord.app_commands.Choice(name=value, value=value))
    return choices[:25]


@bot.tree.command(name="party", description="Check if players can queue ranked together (IGNs separated by commas)")
@discord.app_commands.autocomplete(players=_partyup_autocomplete)
async def party(interaction: discord.Interaction, players: str) -> None:
    await interaction.response.defer()

    igns = [ign.strip() for ign in players.split(",") if ign.strip()]
    if len(igns) < 2:
        await interaction.followup.send("Provide at least 2 IGNs separated by commas.", ephemeral=True)
        return
    if len(igns) > 5:
        await interaction.followup.send("Maximum 5 players at once.", ephemeral=True)
        return

    seen, dupes = set(), []
    for ign in igns:
        key = ign.lower()
        if key in seen:
            dupes.append(ign)
        seen.add(key)
    if dupes:
        await interaction.followup.send(
            f"**{dupes[0]}** appears more than once 💀 one person can't carry the whole team, remove the duplicate.",
            ephemeral=True,
        )
        return

    profiles = await asyncio.gather(*[bot.api_client.fetch_profile(ign) for ign in igns])

    party_players = []
    not_found     = []
    banned        = []
    for ign, raw in zip(igns, profiles):
        if raw is None:
            not_found.append(ign)
            continue
        name = raw["basicInfo"]["name"]
        if raw.get("ban"):
            banned.append(name)
        rk = raw["stats"]["ranked"]
        party_players.append((
            name,
            rk["mmr"],
            rk["placement_matches_left"] > 0,
        ))

    if not_found:
        missing = ", ".join(f"**{n}**" for n in not_found)
        await interaction.followup.send(f"Profile(s) not found: {missing}", ephemeral=True)
        return

    if banned:
        names_str = ", ".join(f"**{n}**" for n in banned)
        await interaction.followup.send(
            f"🚫 {names_str} {'is' if len(banned) == 1 else 'are'} banned — "
            f"{'this homie' if len(banned) == 1 else 'these homies'} can't play, forget the party 💀"
        )
        return

    result = check_party(party_players)
    names  = [p[0] for p in party_players]
    await interaction.followup.send(embed=build_partyup_embed(result), view=PartyUpCopyView(names))


@_SERVER_ONLY
@bot.tree.command(name="report", description="Open a private report ticket")
async def report(interaction: discord.Interaction) -> None:
    await handle_report(interaction)


@_SERVER_ONLY
@bot.tree.command(name="-setup-report-panel", description="Post the admin report panel in this channel (run once)")
async def setup_report_panel(interaction: discord.Interaction) -> None:
    await handle_setup_report_panel(interaction)


@bot.tree.command(name="boost", description="Why boost the Syrnyk Stats server?")
async def boost(interaction: discord.Interaction) -> None:
    await interaction.response.defer()
    from rendering.boost_card import get_boost_card_bytes
    loop = asyncio.get_event_loop()
    png  = await loop.run_in_executor(_DB_EXECUTOR, get_boost_card_bytes)
    file = discord.File(io.BytesIO(png), filename="boost.png")
    embed = discord.Embed(color=discord.Color.from_rgb(220, 130, 45))
    embed.set_image(url="attachment://boost.png")
    await interaction.followup.send(embed=embed, file=file)


@bot.tree.command(name="help", description="Show available commands")
async def help_command(interaction: discord.Interaction) -> None:
    await interaction.response.defer()
    try:
        f = await get_help_file("general")
        await interaction.followup.send(embed=build_help_embed("general"), file=f, view=HelpView(server_count=len(bot.guilds)))
    except Exception as exc:
        logging.exception("help_command failed")
        await interaction.followup.send(f"⚠️ `{type(exc).__name__}: {exc}`", ephemeral=True)


@_SERVER_ONLY
@bot.tree.command(name="-set-auto-role", description="Set a role to assign automatically to every new member")
@discord.app_commands.describe(role="Role to assign on join, or leave empty to disable")
@discord.app_commands.default_permissions(administrator=True)
async def set_auto_role(interaction: discord.Interaction, role: discord.Role | None = None) -> None:
    loop = asyncio.get_event_loop()
    await loop.run_in_executor(_DB_EXECUTOR, set_guild_auto_role, interaction.guild.id, role.id if role else None)
    if role:
        await interaction.response.send_message(f"Auto-role set to {role.mention}.", ephemeral=True)
    else:
        await interaction.response.send_message("Auto-role disabled.", ephemeral=True)



_ROLE_OWNER  = 1138551138317258813
_VALID_ROLES = {"default", "ukry", "privileged"}

@_SERVER_ONLY
@bot.tree.command(name="-setrole", description="Assign a bot role to a user")
@discord.app_commands.describe(user="Discord user to assign the role to", role="Role: default | ukry | privileged")
async def setrole(interaction: discord.Interaction, user: discord.Member, role: str) -> None:
    if interaction.user.id != _ROLE_OWNER:
        await interaction.response.send_message("nope.", ephemeral=True)
        return
    if role not in _VALID_ROLES:
        await interaction.response.send_message(
            f"Invalid role. Choose from: {', '.join(_VALID_ROLES)}", ephemeral=True
        )
        return
    loop   = asyncio.get_event_loop()
    linked = await loop.run_in_executor(_DB_EXECUTOR, get_linked_account, user.id)
    ign    = linked["ign"] if linked else None
    ok     = await loop.run_in_executor(_DB_EXECUTOR, set_user_role, user.id, role, ign)
    if ok:
        ign_note = f" (`{ign}`)" if ign else " (no linked IGN)"
        await interaction.response.send_message(
            f"Set **{role}** role for {user.mention}{ign_note}.", ephemeral=True
        )
    else:
        await interaction.response.send_message("DB error — role not saved.", ephemeral=True)


_STOP_ALLOWED = {497455034670383119, 1138551138317258813}

# ── Leaderboard commands ──────────────────────────────────────────────────────


@bot.tree.command(name="clans", description="Show the current Top 100 clan leaderboard")
async def clans(interaction: discord.Interaction) -> None:
    await interaction.response.defer()
    await handle_clans(interaction, api_client=bot.api_client)


@bot.tree.command(name="clan", description="Look up a clan's leaderboard stats")
@discord.app_commands.describe(tag="Clan tag (e.g. MNCY)")
async def clan(interaction: discord.Interaction, tag: str) -> None:
    await interaction.response.defer()
    loop = asyncio.get_event_loop()
    await handle_clan(interaction, tag=tag, executor=_DB_EXECUTOR, loop=loop, api_client=bot.api_client)


# ── Leaderboard background task ───────────────────────────────────────────────

_BERLIN = ZoneInfo("Europe/Berlin")


async def _run_snapshot() -> None:
    loop = asyncio.get_event_loop()
    try:
        data = await bot.api_client.fetch_clan_leaderboard()
        if data:
            saved = await loop.run_in_executor(_DB_EXECUTOR, save_clan_snapshot, data)
            if saved:
                logging.info("Leaderboard snapshot saved (%d entries)", len(data))
            else:
                logging.info("Leaderboard snapshot already exists for today — skipped")
        else:
            logging.warning("Leaderboard snapshot: API returned no data")
    except Exception:
        logging.exception("Leaderboard snapshot failed — will retry in 20 min")


@tasks.loop(time=_dt.time(23, 30, tzinfo=_BERLIN))
async def _leaderboard_task() -> None:
    await _run_snapshot()


@tasks.loop(minutes=20)
async def _leaderboard_retry_task() -> None:
    now_berlin = _dt.datetime.now(_BERLIN)
    cutoff = now_berlin.replace(hour=23, minute=30, second=0, microsecond=0)
    if now_berlin < cutoff:
        return
    await _run_snapshot()


@_leaderboard_task.before_loop
@_leaderboard_retry_task.before_loop
async def _before_leaderboard_task() -> None:
    await bot.wait_until_ready()


@bot.tree.command(name="forget-me", description="Delete all your personal data stored by this bot")
async def forget_me(interaction: discord.Interaction) -> None:
    await interaction.response.defer(ephemeral=True)
    loop = asyncio.get_event_loop()
    deleted = await loop.run_in_executor(_DB_EXECUTOR, delete_user_data, interaction.user.id)
    if deleted:
        await interaction.followup.send(
            embed=discord.Embed(
                title="Data deleted",
                description=(
                    "All your personal data (linked accounts, crosshairs, themes, activity) "
                    "has been removed. You can re-link at any time with `/link`."
                ),
                color=discord.Color.green(),
            ),
            ephemeral=True,
        )
    else:
        await interaction.followup.send(
            embed=discord.Embed(
                title="Nothing to delete",
                description="No personal data was found for your account.",
                color=discord.Color.orange(),
            ),
            ephemeral=True,
        )


@bot.tree.command(name="-stop", description="Gracefully shut down the bot")
async def stop(interaction: discord.Interaction) -> None:
    if interaction.user.id not in _STOP_ALLOWED:
        await interaction.response.send_message(MSG_NOT_ADMIN, ephemeral=True)
        return
    await interaction.response.send_message(MSG_SHUTTING_DOWN, ephemeral=True)
    asyncio.get_event_loop().create_task(bot.close())


# =-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=
# READY EVENT
# =-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=

@bot.event
async def on_ready() -> None:
    try:
        await bot.tree.sync()
    except Exception:
        logging.exception("Failed to sync command tree")

    print(f"Logged in as {bot.user}")

    loop = asyncio.get_event_loop()
    anchors = await loop.run_in_executor(_DB_EXECUTOR, get_year_anchors)
    calibrate_from_anchors(anchors)
    print(f"Year anchors loaded: {len(anchors)}")

    for guild in bot.guilds:
        loop.run_in_executor(_DB_EXECUTOR, upsert_guild, guild.id, guild.name, guild.member_count)

    channel = bot.get_channel(STATUS_CHANNEL_ID)
    if channel:
        with contextlib.suppress(Exception):
            await asyncio.wait_for(
                channel.send(embed=build_status_embed("started")),
                timeout=3,
            )


# =-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=
# MAIN
# =-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=

async def main() -> None:
    async with bot:
        await bot.start(DISCORD_TOKEN)


if __name__ == "__main__":
    logging.basicConfig(handlers=[handler, console], level=logging.INFO)

    try:
        asyncio.run(main())
    except KeyboardInterrupt:
        pass
