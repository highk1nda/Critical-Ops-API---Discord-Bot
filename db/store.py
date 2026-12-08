import re
import logging
from datetime import datetime, timezone
from typing import Optional

from db.client import get_client
from core.profile import Profile

log = logging.getLogger(__name__)


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _escape_like(query: str) -> str:
    """Escape LIKE metacharacters so user input is treated as a literal substring."""
    return query.replace("\\", "\\\\").replace("%", r"\%").replace("_", r"\_")


# ── User themes ───────────────────────────────────────────────────────────────
# Required Supabase table:
#   user_themes(discord_id bigint primary key, theme text not null default 'green', updated_at timestamptz)

def get_user_theme(discord_id: int) -> str:
    try:
        result = (
            get_client()
            .table("user_themes")
            .select("theme")
            .eq("discord_id", discord_id)
            .single()
            .execute()
        )
        return result.data["theme"] if result.data else "green"
    except Exception:
        return "green"


def set_user_theme(discord_id: int, theme: str) -> bool:
    try:
        get_client().table("user_themes").upsert({
            "discord_id": discord_id,
            "theme":      theme,
            "updated_at": _now(),
        }).execute()
        return True
    except Exception:
        log.exception("DB: failed to set theme discord_id=%s theme=%s", discord_id, theme)
        return False


# ── Guilds ────────────────────────────────────────────────────────────────────
# Required Supabase table:
#   guilds(
#     guild_id    bigint  primary key,
#     name        text    not null,
#     member_count int,
#     active      boolean not null default true,
#     joined_at   timestamptz not null,
#     last_seen_at timestamptz not null
#   )

def upsert_guild(guild_id: int, name: str, member_count: int, active: bool = True) -> None:
    try:
        get_client().table("guilds").upsert({
            "guild_id":     guild_id,
            "name":         name,
            "member_count": member_count,
            "active":       active,
            "joined_at":    _now(),
            "last_seen_at": _now(),
        }, on_conflict="guild_id", ignore_duplicates=False).execute()
    except Exception:
        log.exception("DB: failed to upsert guild %s (%s)", guild_id, name)


def set_guild_inactive(guild_id: int) -> None:
    try:
        get_client().table("guilds").update({
            "active":       False,
            "last_seen_at": _now(),
        }).eq("guild_id", guild_id).execute()
    except Exception:
        log.exception("DB: failed to deactivate guild %s", guild_id)


# ── Guild config ──────────────────────────────────────────────────────────────
# Required Supabase table:
#   guild_config(
#     guild_id     bigint primary key,
#     auto_role_id bigint,
#     updated_at   timestamptz not null
#   )

def get_guild_auto_role(guild_id: int) -> int | None:
    try:
        result = (
            get_client()
            .table("guild_config")
            .select("auto_role_id")
            .eq("guild_id", guild_id)
            .single()
            .execute()
        )
        return result.data["auto_role_id"] if result.data else None
    except Exception:
        return None


def set_guild_auto_role(guild_id: int, role_id: int | None) -> bool:
    try:
        get_client().table("guild_config").upsert({
            "guild_id":     guild_id,
            "auto_role_id": role_id,
            "updated_at":   _now(),
        }, on_conflict="guild_id").execute()
        return True
    except Exception:
        log.exception("DB: failed to set auto_role guild=%s role=%s", guild_id, role_id)
        return False


def increment_search_count() -> None:
    try:
        get_client().rpc("increment_searches").execute()
    except Exception:
        log.exception("DB: failed to increment search count")


def get_search_count() -> int:
    try:
        result = (
            get_client()
            .table("bot_stats")
            .select("total_searches")
            .single()
            .execute()
        )
        return int(result.data["total_searches"]) if result.data else 0
    except Exception:
        log.exception("DB: failed to get search count")
        return 0


def increment_member_count() -> int:
    """Increment and return the total members-joined counter stored in bot_stats."""
    try:
        get_client().rpc("increment_members").execute()
        result = (
            get_client()
            .table("bot_stats")
            .select("total_members")
            .single()
            .execute()
        )
        return int(result.data["total_members"]) if result.data else 0
    except Exception:
        log.exception("DB: failed to increment member count")
        return 0


def get_player_highest_elo(player_id: int) -> int | None:
    try:
        result = (
            get_client()
            .table("players")
            .select("highest_elo")
            .eq("player_id", player_id)
            .single()
            .execute()
        )
        return int(result.data["highest_elo"]) if result.data else None
    except Exception:
        return None


def upsert_player(profile: Profile) -> None:
    try:
        db  = get_client()
        uid = profile.basicInfo.userID
        mmr = profile.stats.ranked.mmr
        kd  = profile.lifetime_ranked.kd

        existing = (
            db.table("players")
            .select("highest_elo, highest_kd, search_count")
            .eq("player_id", uid)
            .execute()
        )

        if existing.data:
            row       = existing.data[0]
            new_elo   = max(mmr, row["highest_elo"])
            new_kd    = max(kd,  row["highest_kd"])
            new_count = (row.get("search_count") or 0) + 1
        else:
            new_elo, new_kd = mmr, kd
            new_count = 1

        ban = profile.ban
        db.table("players").upsert({
            "player_id":      uid,
            "username":       profile.basicInfo.name,
            "is_developer":   profile.is_developer,
            "is_banned":      profile.is_banned,
            "ban_seconds_left": ban.SecondsLeft if ban else None,
            "highest_elo":    new_elo,
            "highest_kd":     new_kd,
            "search_count":   new_count,
            "last_seen_at":   _now(),
        }).execute()
    except Exception:
        log.exception("DB: failed to upsert player %s", profile.basicInfo.name)


# ── Linked accounts ───────────────────────────────────────────────────────────
# linked_accounts(discord_id bigint PK, ign text, player_id bigint, linked_at timestamptz)
#
# linked_accounts_extra — additional accounts per Discord user (no primary-key collision risk):
#   id bigserial PK, discord_id bigint, ign text, player_id bigint, linked_at timestamptz
#   UNIQUE (discord_id, player_id)
#   INDEX ON discord_id

def get_linked_account(discord_id: int) -> Optional[dict]:
    try:
        result = (
            get_client()
            .table("linked_accounts")
            .select("*")
            .eq("discord_id", discord_id)
            .single()
            .execute()
        )
        return result.data
    except Exception:
        return None


def get_linked_account_by_ign(ign: str) -> Optional[dict]:
    try:
        result = (
            get_client()
            .table("linked_accounts")
            .select("*")
            .ilike("ign", ign)
            .single()
            .execute()
        )
        return result.data
    except Exception:
        return None


def get_linked_account_by_player_id(player_id: int) -> Optional[dict]:
    try:
        result = (
            get_client()
            .table("linked_accounts")
            .select("*")
            .eq("player_id", player_id)
            .single()
            .execute()
        )
        return result.data
    except Exception:
        return None


def upsert_linked_account(discord_id: int, ign: str, player_id: int) -> bool:
    if not validate_ign(ign):
        log.warning("DB: upsert_linked_account rejected invalid ign=%r", ign)
        return False
    try:
        get_client().table("linked_accounts").upsert({
            "discord_id": discord_id,
            "ign":        ign,
            "player_id":  player_id,
            "linked_at":  _now(),
        }).execute()
        return True
    except Exception:
        log.exception("DB: failed to upsert linked account discord_id=%s ign=%s", discord_id, ign)
        return False


def get_extra_accounts(discord_id: int) -> list[dict]:
    """Return all secondary linked accounts for a Discord user."""
    try:
        result = (
            get_client()
            .table("linked_accounts_extra")
            .select("*")
            .eq("discord_id", discord_id)
            .order("linked_at")
            .execute()
        )
        return result.data or []
    except Exception:
        log.exception("DB: failed to get extra accounts discord_id=%s", discord_id)
        return []


def add_extra_account(discord_id: int, ign: str, player_id: int) -> bool:
    """Insert a secondary account. Returns False if already exists or on error."""
    if not validate_ign(ign):
        log.warning("DB: add_extra_account rejected invalid ign=%r", ign)
        return False
    try:
        get_client().table("linked_accounts_extra").insert({
            "discord_id": discord_id,
            "ign":        ign,
            "player_id":  player_id,
            "linked_at":  _now(),
        }).execute()
        return True
    except Exception:
        log.exception("DB: failed to add extra account discord_id=%s ign=%s", discord_id, ign)
        return False


def remove_extra_account(discord_id: int, ign: str) -> bool:
    """Delete a secondary linked account by IGN (case-insensitive). Returns True on success."""
    try:
        get_client().table("linked_accounts_extra").delete()\
            .eq("discord_id", discord_id)\
            .ilike("ign", ign)\
            .execute()
        return True
    except Exception:
        log.exception("DB: failed to remove extra account discord_id=%s ign=%s", discord_id, ign)
        return False


def set_account_label(discord_id: int, ign: str, label: str | None) -> bool:
    """Set or clear a custom display label on a primary or extra linked account."""
    try:
        client = get_client()
        r = (
            client.table("linked_accounts")
            .update({"label": label})
            .eq("discord_id", discord_id)
            .ilike("ign", ign)
            .execute()
        )
        if r.data:
            return True
        r = (
            client.table("linked_accounts_extra")
            .update({"label": label})
            .eq("discord_id", discord_id)
            .ilike("ign", ign)
            .execute()
        )
        return bool(r.data)
    except Exception:
        log.exception("DB: failed to set account label discord_id=%s ign=%s", discord_id, ign)
        return False


def delete_linked_account(discord_id: int) -> bool:
    """Delete primary and all extra linked accounts for a Discord user."""
    try:
        client = get_client()
        client.table("linked_accounts").delete().eq("discord_id", discord_id).execute()
        client.table("linked_accounts_extra").delete().eq("discord_id", discord_id).execute()
        return True
    except Exception:
        log.exception("DB: failed to delete linked accounts discord_id=%s", discord_id)
        return False


def search_linked_igns(query: str, limit: int = 25) -> list[str]:
    """Return IGNs from linked_accounts matching a substring query."""
    try:
        result = (
            get_client()
            .table("linked_accounts")
            .select("ign")
            .ilike("ign", f"%{_escape_like(query)}%")
            .limit(limit)
            .execute()
        )
        return [r["ign"] for r in (result.data or [])]
    except Exception:
        return []


# ── Crosshairs ────────────────────────────────────────────────────────────────
# Required Supabase table:
#   crosshairs(
#     discord_id     bigint  not null,
#     slot           int     not null,  -- 1..5
#     ign            text    not null,
#     crosshair_code text    not null,
#     label          text,              -- optional short name
#     is_best        boolean not null default false,
#     updated_at     timestamptz not null,
#     primary key (discord_id, slot),
#     check (slot between 1 and 5)
#   )

MAX_CROSSHAIRS = 15   # absolute DB ceiling — matches crosshairs.slot CHECK constraint


def get_crosshairs(discord_id: int) -> list[dict]:
    try:
        result = (
            get_client()
            .table("crosshairs")
            .select("*")
            .eq("discord_id", discord_id)
            .order("slot")
            .execute()
        )
        return result.data or []
    except Exception:
        log.exception("DB: failed to get crosshairs for discord_id=%s", discord_id)
        return []


def search_crosshair_igns(query: str, limit: int = 25) -> list[str]:
    """Return deduplicated IGNs from crosshairs matching a substring query."""
    try:
        result = (
            get_client()
            .table("crosshairs")
            .select("ign")
            .ilike("ign", f"%{_escape_like(query)}%")
            .limit(limit * 5)
            .execute()
        )
        seen: set[str] = set()
        igns: list[str] = []
        for r in result.data or []:
            key = r["ign"].lower()
            if key not in seen:
                seen.add(key)
                igns.append(r["ign"])
            if len(igns) >= limit:
                break
        return igns
    except Exception:
        log.exception("DB: failed to search crosshair igns query=%s", query)
        return []


def get_crosshairs_by_ign(ign: str) -> list[dict]:
    try:
        result = (
            get_client()
            .table("crosshairs")
            .select("*")
            .ilike("ign", ign)
            .order("slot")
            .execute()
        )
        return result.data or []
    except Exception:
        log.exception("DB: failed to get crosshairs for ign=%s", ign)
        return []


def add_crosshair(discord_id: int, ign: str, code: str, label: Optional[str] = None,
                  limit: int = 8) -> Optional[int]:
    """Add a crosshair to the next free slot up to `limit`. Returns slot or None if full."""
    if not validate_ign(ign):
        log.warning("DB: add_crosshair rejected invalid ign=%r", ign)
        return None
    rows = get_crosshairs(discord_id)
    used_slots = {r["slot"] for r in rows}
    free_slot = next((s for s in range(1, min(limit, MAX_CROSSHAIRS) + 1) if s not in used_slots), None)
    if free_slot is None:
        return None
    try:
        get_client().table("crosshairs").upsert({
            "discord_id":     discord_id,
            "slot":           free_slot,
            "ign":            ign,
            "crosshair_code": code.strip(),
            "label":          label.strip() if label else None,
            "is_best":        False,
            "updated_at":     _now(),
        }).execute()
        return free_slot
    except Exception:
        log.exception("DB: failed to add crosshair slot=%s discord_id=%s", free_slot, discord_id)
        return None


def rename_crosshair(discord_id: int, slot: int, label: str | None) -> bool:
    try:
        get_client().table("crosshairs").update({"label": label}).eq("discord_id", discord_id).eq("slot", slot).execute()
        return True
    except Exception:
        log.exception("DB: failed to rename crosshair slot=%s discord_id=%s", slot, discord_id)
        return False


def remove_crosshair(discord_id: int, slot: int) -> bool:
    try:
        get_client().table("crosshairs").delete().eq("discord_id", discord_id).eq("slot", slot).execute()
        return True
    except Exception:
        log.exception("DB: failed to remove crosshair slot=%s discord_id=%s", slot, discord_id)
        return False


def get_crosshair_stats() -> dict:
    """Return total crosshair count and number of unique players."""
    try:
        result = get_client().table("crosshairs").select("discord_id").execute()
        rows = result.data or []
        total = len(rows)
        players = len({r["discord_id"] for r in rows})
        return {"total": total, "players": players}
    except Exception:
        log.exception("DB: failed to get crosshair stats")
        return {"total": 0, "players": 0}


def get_all_crosshair_players() -> list[dict]:
    """Return list of {ign, count} sorted alphabetically by ign."""
    try:
        result = get_client().table("crosshairs").select("ign").execute()
        rows = result.data or []
        counts: dict[str, int] = {}
        for r in rows:
            counts[r["ign"]] = counts.get(r["ign"], 0) + 1
        return sorted(
            [{"ign": ign, "count": c} for ign, c in counts.items()],
            key=lambda x: x["ign"].lower(),
        )
    except Exception:
        log.exception("DB: failed to get all crosshair players")
        return []


def switch_crosshair_slots(discord_id: int, from_slot: int, to_slot: int) -> tuple[bool, str]:
    """
    Swap two occupied slots, or move one crosshair to an empty slot.
    Returns (success, action) where action is 'swapped' | 'moved' | 'not_found' | 'error'.
    """
    try:
        client = get_client()
        rows   = client.table("crosshairs").select("*").eq("discord_id", discord_id).execute()
        by_slot: dict = {r["slot"]: r for r in (rows.data or [])}

        row_a = by_slot.get(from_slot)
        if not row_a:
            return False, "not_found"

        row_b = by_slot.get(to_slot)
        now   = _now()

        if row_b:
            # Both occupied — swap contents in-place
            client.table("crosshairs").update({
                "crosshair_code": row_b["crosshair_code"],
                "label":          row_b.get("label"),
                "is_best":        row_b["is_best"],
                "updated_at":     now,
            }).eq("discord_id", discord_id).eq("slot", from_slot).execute()
            client.table("crosshairs").update({
                "crosshair_code": row_a["crosshair_code"],
                "label":          row_a.get("label"),
                "is_best":        row_a["is_best"],
                "updated_at":     now,
            }).eq("discord_id", discord_id).eq("slot", to_slot).execute()
            return True, "swapped"
        else:
            # Destination empty — insert at new slot, delete old one
            client.table("crosshairs").upsert({
                "discord_id":     discord_id,
                "slot":           to_slot,
                "ign":            row_a["ign"],
                "crosshair_code": row_a["crosshair_code"],
                "label":          row_a.get("label"),
                "is_best":        row_a["is_best"],
                "updated_at":     now,
            }).execute()
            client.table("crosshairs").delete().eq("discord_id", discord_id).eq("slot", from_slot).execute()
            return True, "moved"
    except Exception:
        log.exception("DB: failed to switch slots discord_id=%s from=%s to=%s", discord_id, from_slot, to_slot)
        return False, "error"


def set_best_crosshair(discord_id: int, slot: int) -> bool:
    """Mark one slot as best, clearing the flag on all others."""
    db = get_client()
    try:
        db.table("crosshairs").update({"is_best": False}).eq("discord_id", discord_id).execute()
        db.table("crosshairs").update({"is_best": True}).eq("discord_id", discord_id).eq("slot", slot).execute()
        return True
    except Exception:
        log.exception("DB: failed to set best crosshair slot=%s discord_id=%s", slot, discord_id)
        return False


# ── User roles ────────────────────────────────────────────────────────────────
# Required Supabase table:
#   user_roles(discord_id bigint primary key, role text not null default 'default', updated_at timestamptz)

def get_user_role(discord_id: int) -> str:
    try:
        result = (
            get_client()
            .table("user_roles")
            .select("role")
            .eq("discord_id", discord_id)
            .single()
            .execute()
        )
        return result.data["role"] if result.data else "default"
    except Exception:
        return "default"


def set_user_role(discord_id: int, role: str, ign: str | None = None) -> bool:
    try:
        payload: dict = {"discord_id": discord_id, "role": role, "updated_at": _now()}
        if ign is not None:
            payload["ign"] = ign
        get_client().table("user_roles").upsert(payload).execute()
        return True
    except Exception:
        log.exception("DB: failed to set role discord_id=%s role=%s", discord_id, role)
        return False


def get_crosshair_limit(discord_id: int) -> int:
    """Return the crosshair slot limit for a user, pulled live from crosshair_role_limits in DB."""
    role = get_user_role(discord_id)
    try:
        client = get_client()
        # Try the user's specific role first, fall back to 'default' if not found
        for lookup in (role, "default"):
            result = (
                client.table("crosshair_role_limits")
                .select("slot_limit")
                .eq("role", lookup)
                .single()
                .execute()
            )
            if result.data:
                return int(result.data["slot_limit"])
    except Exception:
        log.exception("DB: failed to get crosshair limit discord_id=%s role=%s", discord_id, role)
    return 5  # hard fallback if DB is unreachable


def upsert_user_activity(discord_id: int, username: str) -> None:
    """Record that a Discord user issued a slash command.
    Creates a new row on first use, increments times_used on repeat visits.
    Required table:
      user_activity(
        discord_id  bigint PRIMARY KEY,
        username    text NOT NULL,
        times_used  int  NOT NULL DEFAULT 1,
        first_seen  timestamptz NOT NULL,
        last_seen   timestamptz NOT NULL
      )
    """
    try:
        client = get_client()
        result = (
            client.table("user_activity")
            .select("times_used")
            .eq("discord_id", discord_id)
            .execute()
        )
        if result.data:
            client.table("user_activity").update({
                "username":   username,
                "times_used": result.data[0]["times_used"] + 1,
                "last_seen":  _now(),
            }).eq("discord_id", discord_id).execute()
        else:
            client.table("user_activity").insert({
                "discord_id": discord_id,
                "username":   username,
                "times_used": 1,
                "first_seen": _now(),
                "last_seen":  _now(),
            }).execute()
    except Exception:
        log.exception("DB: failed to upsert user activity discord_id=%s", discord_id)


def upsert_player_trust_factor(
    player_id: int, ign: str, trust_factor: str, tags: list[str] | None = None
) -> None:
    """Set or update a C-Ops player's trust factor and optional tags (keyed by player_id)."""
    payload: dict = {
        "player_id":    player_id,
        "ign":          ign,
        "trust_factor": trust_factor,
        "updated_at":   _now(),
    }
    if tags is not None:
        payload["tags"] = tags
    try:
        get_client().table("player_trust_factors").upsert(
            payload, on_conflict="player_id"
        ).execute()
    except Exception:
        log.exception("DB: failed to upsert trust factor player_id=%s", player_id)


def get_player_trust_factor(player_id: int) -> str:
    """Return the trust factor label for a C-Ops player_id, or 'not_reported'."""
    try:
        result = (
            get_client()
            .table("player_trust_factors")
            .select("trust_factor")
            .eq("player_id", player_id)
            .single()
            .execute()
        )
        return result.data["trust_factor"] if result.data else "not_reported"
    except Exception:
        return "not_reported"


def get_player_tags(player_id: int) -> list[str]:
    """Return the tag list for a C-Ops player_id, or []."""
    try:
        result = (
            get_client()
            .table("player_trust_factors")
            .select("tags")
            .eq("player_id", player_id)
            .single()
            .execute()
        )
        return result.data.get("tags") or [] if result.data else []
    except Exception:
        return []


def create_report_ticket(guild_id: int, reporter_id: int, reporter_name: str) -> int | None:
    """Insert a new report row and return its sequential id (used as ticket number)."""
    try:
        result = get_client().table("reports").insert({
            "guild_id":     guild_id,
            "reporter_id":  reporter_id,
            "reporter_name":reporter_name,
            "status":       "open",
            "created_at":   _now(),
            "trust_factor": "not_reported",
        }).execute()
        return result.data[0]["id"] if result.data else None
    except Exception:
        log.exception("DB: failed to create report ticket guild=%s", guild_id)
        return None


def set_report_channel_id(ticket_id: int, channel_id: int) -> None:
    try:
        get_client().table("reports").update({
            "ticket_channel_id": channel_id,
        }).eq("id", ticket_id).execute()
    except Exception:
        log.exception("DB: failed to set channel_id for ticket %s", ticket_id)


def file_report_ticket(
    ticket_channel_id: int,
    filed_by: int,
    reported_users: list[dict],
    trust_factor: str,
) -> bool:
    try:
        get_client().table("reports").update({
            "status":         "filed",
            "filed_by":       filed_by,
            "filed_at":       _now(),
            "reported_users": reported_users,
            "trust_factor":   trust_factor,
        }).eq("ticket_channel_id", ticket_channel_id).execute()
        return True
    except Exception:
        log.exception("DB: failed to file report ticket channel=%s", ticket_channel_id)
        return False


def close_report_ticket(ticket_channel_id: int) -> None:
    try:
        get_client().table("reports").update({
            "status":    "closed",
            "closed_at": _now(),
        }).eq("ticket_channel_id", ticket_channel_id).execute()
    except Exception:
        log.exception("DB: failed to close report ticket channel=%s", ticket_channel_id)


def get_peak_concurrent() -> int:
    try:
        result = (
            get_client()
            .table("bot_stats")
            .select("peak_concurrent")
            .single()
            .execute()
        )
        if result.data and result.data.get("peak_concurrent") is not None:
            return int(result.data["peak_concurrent"])
        return 0
    except Exception:
        return 0


def update_peak_concurrent(value: int) -> None:
    try:
        current = get_peak_concurrent()
        if value > current:
            get_client().table("bot_stats").update({"peak_concurrent": value}).execute()
    except Exception:
        log.exception("DB: failed to update peak concurrent %s", value)


# ── Year anchors ─────────────────────────────────────────────────────────────
# Required Supabase table:
#   year_anchors(
#     player_id     bigint  primary key,
#     ign           text    not null,
#     confirmed_year int    not null,
#     source        text    not null default 'manual',  -- 'manual' | 'linked' | 'inferred'
#     added_at      timestamptz not null
#   )

def get_year_anchors() -> list[dict]:
    """Return all confirmed (player_id, confirmed_year) pairs ordered by player_id."""
    try:
        result = (
            get_client()
            .table("year_anchors")
            .select("player_id, ign, confirmed_year, source")
            .order("player_id")
            .execute()
        )
        return result.data or []
    except Exception:
        log.exception("DB: failed to fetch year_anchors")
        return []


def upsert_year_anchor(player_id: int, ign: str, confirmed_year: int, source: str = "manual") -> bool:
    try:
        get_client().table("year_anchors").upsert({
            "player_id":      player_id,
            "ign":            ign,
            "confirmed_year": confirmed_year,
            "source":         source,
            "added_at":       _now(),
        }, on_conflict="player_id").execute()
        return True
    except Exception:
        log.exception("DB: failed to upsert year anchor player_id=%s ign=%s", player_id, ign)
        return False


def delete_year_anchor(player_id: int) -> bool:
    try:
        get_client().table("year_anchors").delete().eq("player_id", player_id).execute()
        return True
    except Exception:
        log.exception("DB: failed to delete year anchor player_id=%s", player_id)
        return False


# ── Elite leaderboard ─────────────────────────────────────────────────────────
# Required Supabase tables:
#
#   elite_players(
#     player_name       text        PRIMARY KEY,
#     current_rank      int         NOT NULL,
#     peak_rank         int         NOT NULL,
#     current_rating    int         NOT NULL,
#     highest_rating    int         NOT NULL,
#     total_appearances int         NOT NULL DEFAULT 1,
#     first_seen        timestamptz NOT NULL,
#     last_seen         timestamptz NOT NULL
#   )
#   CREATE INDEX ON elite_players(current_rank);
#
#   elite_snapshots(
#     id          bigserial   PRIMARY KEY,
#     snapshot_at timestamptz NOT NULL,
#     player_name text        NOT NULL,
#     rank        int         NOT NULL,
#     rating      int         NOT NULL,
#     clan_tag    text,
#     UNIQUE (snapshot_at, player_name)
#   )
#   CREATE INDEX ON elite_snapshots(player_name);
#   CREATE INDEX ON elite_snapshots(rank);
#   CREATE INDEX ON elite_snapshots(snapshot_at);
#
# ── Clan leaderboard ──────────────────────────────────────────────────────────
#
#   clan_leaderboard(
#     clan_tag          text        PRIMARY KEY,
#     clan_name         text        NOT NULL,
#     current_rank      int         NOT NULL,
#     peak_rank         int         NOT NULL,
#     current_rating    int         NOT NULL,
#     highest_rating    int         NOT NULL,
#     total_appearances int         NOT NULL DEFAULT 1,
#     first_seen        timestamptz NOT NULL,
#     last_seen         timestamptz NOT NULL
#   )
#   CREATE INDEX ON clan_leaderboard(current_rank);
#   CREATE INDEX ON clan_leaderboard(clan_name);
#
#   clan_snapshots(
#     id           bigserial   PRIMARY KEY,
#     snapshot_at  timestamptz NOT NULL,
#     clan_tag     text        NOT NULL,
#     clan_name    text        NOT NULL,
#     rank         int         NOT NULL,
#     rating       int         NOT NULL,
#     player_count int,
#     avg_rating   float,
#     kills        bigint,
#     deaths       bigint,
#     kdr          float,
#     assists      bigint,
#     wins         int,
#     losses       int,
#     wlr          float,
#     UNIQUE (snapshot_at, clan_tag)
#   )
#   CREATE INDEX ON clan_snapshots(clan_tag);
#   CREATE INDEX ON clan_snapshots(rank);
#   CREATE INDEX ON clan_snapshots(snapshot_at);


def _snapshot_bucket() -> str:
    """Truncate current UTC time to midnight for one-per-day deduplication."""
    now = datetime.now(timezone.utc)
    return now.replace(hour=0, minute=0, second=0, microsecond=0).isoformat()


def save_elite_snapshot(entries: list[dict]) -> bool:
    """Persist one Elite leaderboard snapshot. Skips if a snapshot for this hour already exists."""
    bucket = _snapshot_bucket()
    try:
        db = get_client()

        check = (
            db.table("elite_snapshots")
            .select("id")
            .eq("snapshot_at", bucket)
            .limit(1)
            .execute()
        )
        if check.data:
            log.info("Elite snapshot for %s already exists — skipping", bucket)
            return False

        now = _now()
        names = [e["name"] for e in entries]

        existing_rows = (
            db.table("elite_players")
            .select("*")
            .in_("player_name", names)
            .execute()
        )
        existing_map: dict[str, dict] = {r["player_name"]: r for r in (existing_rows.data or [])}

        player_upserts = []
        snapshot_inserts = []

        for entry in entries:
            name   = entry["name"]
            rank   = entry["rank"]
            rating = entry["rating"]
            tag    = entry.get("tag")

            snapshot_inserts.append({
                "snapshot_at": bucket,
                "player_name": name,
                "rank":        rank,
                "rating":      rating,
                "clan_tag":    tag,
            })

            if name in existing_map:
                row = existing_map[name]
                player_upserts.append({
                    "player_name":       name,
                    "current_rank":      rank,
                    "peak_rank":         min(rank, row["peak_rank"]),
                    "current_rating":    rating,
                    "highest_rating":    max(rating, row["highest_rating"]),
                    "total_appearances": row["total_appearances"] + 1,
                    "first_seen":        row["first_seen"],
                    "last_seen":         now,
                })
            else:
                player_upserts.append({
                    "player_name":       name,
                    "current_rank":      rank,
                    "peak_rank":         rank,
                    "current_rating":    rating,
                    "highest_rating":    rating,
                    "total_appearances": 1,
                    "first_seen":        now,
                    "last_seen":         now,
                })

        db.table("elite_players").upsert(player_upserts, on_conflict="player_name").execute()
        db.table("elite_snapshots").insert(snapshot_inserts).execute()
        log.info("Saved elite snapshot %s (%d entries)", bucket, len(entries))
        return True
    except Exception:
        log.exception("DB: failed to save elite snapshot bucket=%s", bucket)
        return False


def _get_latest_snapshot_at(table: str) -> str | None:
    try:
        result = (
            get_client()
            .table(table)
            .select("snapshot_at")
            .order("snapshot_at", desc=True)
            .limit(1)
            .execute()
        )
        return result.data[0]["snapshot_at"] if result.data else None
    except Exception:
        return None


def get_elite_leaderboard(page: int = 1, per_page: int = 20) -> list[dict]:
    """Return current elite leaderboard (latest snapshot), paginated."""
    latest = _get_latest_snapshot_at("elite_snapshots")
    if not latest:
        return []
    offset = (page - 1) * per_page
    try:
        result = (
            get_client()
            .table("elite_snapshots")
            .select("*")
            .eq("snapshot_at", latest)
            .order("rank")
            .range(offset, offset + per_page - 1)
            .execute()
        )
        return result.data or []
    except Exception:
        log.exception("DB: get_elite_leaderboard failed")
        return []


def get_elite_leaderboard_total() -> int:
    """Return total count of players in the latest elite snapshot."""
    latest = _get_latest_snapshot_at("elite_snapshots")
    if not latest:
        return 0
    try:
        result = (
            get_client()
            .table("elite_snapshots")
            .select("id", count="exact")
            .eq("snapshot_at", latest)
            .execute()
        )
        return result.count or 0
    except Exception:
        return 0


def search_elite_current(query: str, limit: int = 20) -> list[dict]:
    """Search players in the latest elite snapshot by partial name match."""
    latest = _get_latest_snapshot_at("elite_snapshots")
    if not latest:
        return []
    try:
        result = (
            get_client()
            .table("elite_snapshots")
            .select("*")
            .eq("snapshot_at", latest)
            .ilike("player_name", f"%{_escape_like(query)}%")
            .order("rank")
            .limit(limit)
            .execute()
        )
        return result.data or []
    except Exception:
        log.exception("DB: search_elite_current failed query=%s", query)
        return []


def get_elite_player(name: str) -> dict | None:
    """Return the elite_players summary row for a player (case-insensitive)."""
    try:
        result = (
            get_client()
            .table("elite_players")
            .select("*")
            .ilike("player_name", name)
            .limit(1)
            .execute()
        )
        return result.data[0] if result.data else None
    except Exception:
        log.exception("DB: get_elite_player failed name=%s", name)
        return None


def get_elite_player_snapshots(player_name: str, limit: int = 60) -> list[dict]:
    """Return snapshot history for a player ordered oldest-first."""
    try:
        result = (
            get_client()
            .table("elite_snapshots")
            .select("snapshot_at, rank, rating, clan_tag")
            .eq("player_name", player_name)
            .order("snapshot_at", desc=False)
            .limit(limit)
            .execute()
        )
        return result.data or []
    except Exception:
        log.exception("DB: get_elite_player_snapshots failed player=%s", player_name)
        return []


def get_elite_rank_change(player_name: str) -> tuple[int, int, int] | None:
    """Return (current_rank, prev_rank, change) comparing the last two snapshots, or None."""
    snaps = get_elite_player_snapshots(player_name, limit=2)
    if len(snaps) < 2:
        return None
    current  = snaps[-1]["rank"]
    previous = snaps[-2]["rank"]
    return current, previous, previous - current  # positive = improved


# ── Clan leaderboard ──────────────────────────────────────────────────────────

def save_clan_snapshot(entries: list[dict]) -> bool:
    """Persist one Clan leaderboard snapshot. Skips if a snapshot for this hour already exists."""
    bucket = _snapshot_bucket()
    try:
        db = get_client()

        check = (
            db.table("clan_snapshots")
            .select("id")
            .eq("snapshot_at", bucket)
            .limit(1)
            .execute()
        )
        if check.data:
            log.info("Clan snapshot for %s already exists — skipping", bucket)
            return False

        now  = _now()
        tags = [e["tag"] for e in entries]

        existing_rows = (
            db.table("clan_leaderboard")
            .select("*")
            .in_("clan_tag", tags)
            .execute()
        )
        existing_map: dict[str, dict] = {r["clan_tag"]: r for r in (existing_rows.data or [])}

        clan_upserts     = []
        snapshot_inserts = []

        for entry in entries:
            tag    = entry["tag"]
            name   = entry["name"]
            rank   = entry["rank"]
            rating = entry["rating"]

            snapshot_inserts.append({
                "snapshot_at":  bucket,
                "clan_tag":     tag,
                "clan_name":    name,
                "rank":         rank,
                "rating":       rating,
                "player_count": entry.get("players"),
                "avg_rating":   entry.get("average_rating"),
                "kills":        entry.get("kills"),
                "deaths":       entry.get("deaths"),
                "kdr":          entry.get("kdr"),
                "assists":      entry.get("assists"),
                "wins":         entry.get("wins"),
                "losses":       entry.get("losses"),
                "wlr":          entry.get("wlr"),
            })

            if tag in existing_map:
                row = existing_map[tag]
                clan_upserts.append({
                    "clan_tag":          tag,
                    "clan_name":         name,
                    "current_rank":      rank,
                    "peak_rank":         min(rank, row["peak_rank"]),
                    "current_rating":    rating,
                    "highest_rating":    max(rating, row["highest_rating"]),
                    "total_appearances": row["total_appearances"] + 1,
                    "first_seen":        row["first_seen"],
                    "last_seen":         now,
                })
            else:
                clan_upserts.append({
                    "clan_tag":          tag,
                    "clan_name":         name,
                    "current_rank":      rank,
                    "peak_rank":         rank,
                    "current_rating":    rating,
                    "highest_rating":    rating,
                    "total_appearances": 1,
                    "first_seen":        now,
                    "last_seen":         now,
                })

        db.table("clan_leaderboard").upsert(clan_upserts, on_conflict="clan_tag").execute()
        db.table("clan_snapshots").insert(snapshot_inserts).execute()
        log.info("Saved clan snapshot %s (%d entries)", bucket, len(entries))
        return True
    except Exception:
        log.exception("DB: failed to save clan snapshot bucket=%s", bucket)
        return False


def get_clan_leaderboard(page: int = 1, per_page: int = 20) -> list[dict]:
    """Return current clan leaderboard (latest snapshot), paginated."""
    latest = _get_latest_snapshot_at("clan_snapshots")
    if not latest:
        return []
    offset = (page - 1) * per_page
    try:
        result = (
            get_client()
            .table("clan_snapshots")
            .select("*")
            .eq("snapshot_at", latest)
            .order("rank")
            .range(offset, offset + per_page - 1)
            .execute()
        )
        return result.data or []
    except Exception:
        log.exception("DB: get_clan_leaderboard failed")
        return []


def get_clan_leaderboard_total() -> int:
    """Return total count of clans in the latest clan snapshot."""
    latest = _get_latest_snapshot_at("clan_snapshots")
    if not latest:
        return 0
    try:
        result = (
            get_client()
            .table("clan_snapshots")
            .select("id", count="exact")
            .eq("snapshot_at", latest)
            .execute()
        )
        return result.count or 0
    except Exception:
        return 0


def search_clan_current(query: str, limit: int = 20) -> list[dict]:
    """Search clans in the latest snapshot by partial tag or name match."""
    latest = _get_latest_snapshot_at("clan_snapshots")
    if not latest:
        return []
    try:
        safe_q = _escape_like(query)
        by_tag = (
            get_client()
            .table("clan_snapshots")
            .select("*")
            .eq("snapshot_at", latest)
            .ilike("clan_tag", f"%{safe_q}%")
            .order("rank")
            .limit(limit)
            .execute()
        )
        if by_tag.data:
            return by_tag.data

        by_name = (
            get_client()
            .table("clan_snapshots")
            .select("*")
            .eq("snapshot_at", latest)
            .ilike("clan_name", f"%{safe_q}%")
            .order("rank")
            .limit(limit)
            .execute()
        )
        return by_name.data or []
    except Exception:
        log.exception("DB: search_clan_current failed query=%s", query)
        return []


def get_clan_by_tag(tag: str) -> dict | None:
    """Return the clan_leaderboard summary row for a clan (case-insensitive tag match)."""
    try:
        result = (
            get_client()
            .table("clan_leaderboard")
            .select("*")
            .ilike("clan_tag", tag)
            .limit(1)
            .execute()
        )
        return result.data[0] if result.data else None
    except Exception:
        log.exception("DB: get_clan_by_tag failed tag=%s", tag)
        return None


def get_clan_snapshots(clan_tag: str, limit: int = 60) -> list[dict]:
    """Return snapshot history for a clan ordered oldest-first."""
    try:
        result = (
            get_client()
            .table("clan_snapshots")
            .select("snapshot_at, rank, rating, player_count, avg_rating, kills, deaths, kdr, assists, wins, losses, wlr")
            .eq("clan_tag", clan_tag)
            .order("snapshot_at", desc=False)
            .limit(limit)
            .execute()
        )
        return result.data or []
    except Exception:
        log.exception("DB: get_clan_snapshots failed tag=%s", clan_tag)
        return []


def get_clan_rank_change(clan_tag: str) -> tuple[int, int, int] | None:
    """Return (current_rank, prev_rank, change) comparing the last two snapshots, or None."""
    snaps = get_clan_snapshots(clan_tag, limit=2)
    if len(snaps) < 2:
        return None
    current  = snaps[-1]["rank"]
    previous = snaps[-2]["rank"]
    return current, previous, previous - current  # positive = improved


def upsert_clan(profile: Profile) -> None:
    if not profile.clan:
        return
    try:
        db = get_client()
        payload = {
            "tag":          profile.clan.basicInfo.tag,
            "name":         profile.clan.basicInfo.name,
            "last_seen_at": _now(),
        }
        if profile.clan.is_owner:
            payload["leader_ign"] = profile.basicInfo.name

        db.table("clans").upsert(payload, on_conflict="tag").execute()
    except Exception:
        log.exception("DB: failed to upsert clan %s", profile.clan.basicInfo.tag)


# ── Input validation ──────────────────────────────────────────────────────────

_IGN_RE = re.compile(r'^[\w. \-]{2,32}$')

def validate_ign(ign: str) -> bool:
    """Return True if the IGN is within acceptable character set and length."""
    return bool(_IGN_RE.match(ign))


# ── User data deletion (GDPR / forget-me) ────────────────────────────────────

_USER_PII_TABLES = [
    ("linked_accounts",       "discord_id"),
    ("linked_accounts_extra", "discord_id"),
    ("user_themes",           "discord_id"),
    ("user_roles",            "discord_id"),
    ("user_activity",         "discord_id"),
    ("crosshairs",            "discord_id"),
]

def delete_user_data(discord_id: int) -> bool:
    """Purge all PII rows for a Discord user. Returns True if any rows were deleted."""
    db = get_client()
    any_deleted = False
    for table, col in _USER_PII_TABLES:
        try:
            result = db.table(table).delete().eq(col, discord_id).execute()
            if result.data:
                any_deleted = True
        except Exception:
            log.exception("DB: delete_user_data failed on table=%s discord_id=***", table)
    return any_deleted
