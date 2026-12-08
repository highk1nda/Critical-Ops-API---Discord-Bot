"""
core/profile.py

Typed dataclasses for the Critical Force public profile API response and all
computed metrics previously in stats.py.  Rendering and detection modules
consume either the typed Profile object or the flat dict from to_metrics_dict().
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Optional

import core.account_year as account_year
from core.performance import (
    calculate_performance_score,
    classify_performance_tier,
    classify_player_role,
    generate_performance_reasoning,
)
from core.playtime import estimate_playtime


# ---------------------------------------------------------------------------
# Enums / constants
# ---------------------------------------------------------------------------

class UserType:
    REGULAR   = 1
    DEVELOPER = 64  # CF staff — bitmask bit, may combine with others


class MemberRank:
    MEMBER  = 10
    OWNER = 40


class BanType:
    UNKNOWN = 1


class BanReason:
    UNKNOWN = 11


# ---------------------------------------------------------------------------
# Sub-structures
# ---------------------------------------------------------------------------

@dataclass
class PlayerLevel:
    level: int
    current_xp: int
    next_level_xp: int

    @property
    def xp_progress(self) -> float:
        """XP progress toward next level as a 0.0–1.0 float."""
        if self.next_level_xp == 0:
            return 1.0
        return min(self.current_xp / self.next_level_xp, 1.0)


@dataclass
class BasicInfo:
    userID: int
    name: str
    userType: int       # UserType.*
    iconID: int
    playerLevel: PlayerLevel
    lastSeenTime: str   # ISO 8601 string or "" if hidden/unavailable
    year_info: dict     # from account_year.analyze(userID)

    @property
    def creation_year(self) -> Optional[int]:
        return self.year_info.get("year")


@dataclass
class UserSettings:
    blockFriendRequests: bool
    block_clan_requests: bool
    party_invite_permissions: int


@dataclass
class Ban:
    Type: int           # BanType.*
    Reason: int         # BanReason.*
    SecondsLeft: int    # Remaining duration; <= 0 likely means permanent

    @property
    def is_permanent(self) -> bool:
        return self.SecondsLeft <= 0

    @property
    def duration_hours(self) -> float:
        return self.SecondsLeft / 3600


@dataclass
class ModeStats:
    k: int  # kills
    d: int  # deaths
    a: int  # assists
    w: int  # wins
    l: int  # losses

    @property
    def kd(self) -> float:
        return self.k / self.d if self.d > 0 else float(self.k)

    @property
    def matches(self) -> int:
        return self.w + self.l

    @property
    def winrate(self) -> float:
        """Win rate as a 0.0–1.0 fraction."""
        return self.w / self.matches if self.matches > 0 else 0.0


@dataclass
class SeasonStats:
    season: int
    ranked: ModeStats
    casual: ModeStats
    custom: ModeStats   # includes custom_lobbies data merged at parse time


@dataclass
class RankedStats:
    placement_matches_left: int
    wins: int
    losses: int
    highest_rank: int
    mmr: int
    global_position: int
    rank: int   # 0 = unranked/in placements

    @property
    def in_placements(self) -> bool:
        return self.placement_matches_left > 0

    @property
    def matches(self) -> int:
        return self.wins + self.losses

    @property
    def winrate(self) -> float:
        return self.wins / self.matches if self.matches > 0 else 0.0


@dataclass
class LeaderboardData:
    position: int
    score: int


@dataclass
class Stats:
    seasonal_stats: list[SeasonStats]
    ranked: RankedStats
    leaderboard_data: LeaderboardData


@dataclass
class ClanBasicInfo:
    name: str
    tag: str


@dataclass
class Clan:
    basicInfo: ClanBasicInfo
    id: int
    memberRank: int     # MemberRank.*

    @property
    def role(self) -> str:
        return {
            MemberRank.OWNER:  "Owner",
            MemberRank.MEMBER: "Member",
        }.get(self.memberRank, f"Unknown({self.memberRank})")

    @property
    def is_owner(self) -> bool:
        return self.memberRank == MemberRank.OWNER


# ---------------------------------------------------------------------------
# Root profile
# ---------------------------------------------------------------------------

@dataclass
class Profile:
    basicInfo: BasicInfo
    userSettings: UserSettings
    friendStatus: int   # 0 = none; further values unconfirmed
    ban: Optional[Ban]
    stats: Stats
    clan: Optional[Clan]  # None if player is not in a clan

    # --- Identity helpers ---

    @property
    def is_developer(self) -> bool:
        return self.basicInfo.userType == UserType.DEVELOPER

    @property
    def is_banned(self) -> bool:
        return self.ban is not None

    @property
    def is_permanent_ban(self) -> bool:
        return self.ban is not None and self.ban.is_permanent

    @property
    def in_clan(self) -> bool:
        return self.clan is not None

    # --- Lifetime stat aggregation ---

    def _aggregate(self, mode: str) -> ModeStats:
        """Sum a given mode ('ranked'/'casual'/'custom') across all seasons."""
        k = d = a = w = l = 0
        for s in self.stats.seasonal_stats:
            ms: ModeStats = getattr(s, mode)
            k += ms.k; d += ms.d; a += ms.a; w += ms.w; l += ms.l
        return ModeStats(k=k, d=d, a=a, w=w, l=l)

    @property
    def lifetime_ranked(self) -> ModeStats:
        return self._aggregate("ranked")

    @property
    def lifetime_casual(self) -> ModeStats:
        return self._aggregate("casual")

    @property
    def lifetime_custom(self) -> ModeStats:
        return self._aggregate("custom")

    @property
    def lifetime_all(self) -> ModeStats:
        """Combined kills/deaths/etc. across all modes and all seasons."""
        r, c, u = self.lifetime_ranked, self.lifetime_casual, self.lifetime_custom
        return ModeStats(
            k=r.k + c.k + u.k,
            d=r.d + c.d + u.d,
            a=r.a + c.a + u.a,
            w=r.w + c.w + u.w,
            l=r.l + c.l + u.l,
        )

    def season(self, number: int) -> Optional[SeasonStats]:
        """Return stats for a specific season number, or None if not found."""
        for s in self.stats.seasonal_stats:
            if s.season == number:
                return s
        return None

    def active_seasons(self, mode: str = "ranked") -> list[SeasonStats]:
        """Return only seasons where the player had at least 1 kill in the given mode."""
        return [
            s for s in self.stats.seasonal_stats
            if getattr(s, mode).k > 0
        ]

    # --- Computed season metrics ---

    @property
    def current_season(self) -> int | str:
        """Most recent season number where the player had ranked games, or '-'."""
        num = -1
        for s in self.stats.seasonal_stats:
            if s.ranked.matches > 0 and s.season > num:
                num = s.season
        return num if num >= 0 else "-"

    @property
    def most_played_season(self) -> dict | None:
        """{'season': int, 'percentage': float} for the season with most ranked games, or None."""
        counts = [
            (s.season, s.ranked.matches)
            for s in self.stats.seasonal_stats
            if s.ranked.matches > 0
        ]
        total = sum(c for _, c in counts)
        if not counts or total == 0:
            return None
        best_season, best_games = max(counts, key=lambda x: x[1])
        return {"season": best_season, "percentage": round(best_games / total * 100, 2)}

    # --- Flat metrics dict for rendering / embed modules ---

    def to_metrics_dict(self) -> dict:
        """
        Return computed metrics as a flat dict consumed by rendering and embed modules.

        Output shape:
            clan, clan_tag, clan_role  str
            player_id                  int
            is_developer, is_banned    bool
            rank                       int   (0 = unranked/in placements)
            current_season             int | str  ("-" when no ranked data)
            current                    dict  — stats for the most recent ranked season
            ranked                     dict  — lifetime ranked totals
            non_ranked                 dict  — casual + custom combined
            most_played_season         dict | None
            creation_year              int | None
            performance_score          int   0–100
            seasonal_data              list[dict]  — per-season {season, kd, games}
        """
        ranked_k = ranked_d = ranked_a = ranked_w = ranked_l = 0
        cas_k = cas_d = cas_a = cas_w = cas_l = 0
        cus_k = cus_d = cus_a = 0
        current_ms: ModeStats | None = None
        current_season_num = -1
        season_game_counts: list[tuple[int, int]] = []
        seasonal_data: list[dict] = []
        season_kdas: list[float] = []       # per-season KDA for consistency metric

        # Single pass: aggregate ranked, casual, and custom simultaneously
        for s in sorted(self.stats.seasonal_stats, key=lambda x: x.season):
            ms = s.ranked
            if ms.matches > 0:
                ranked_k += ms.k
                ranked_d += ms.d
                ranked_a += ms.a
                ranked_w += ms.w
                ranked_l += ms.l
                season_game_counts.append((s.season, ms.matches))
                seasonal_data.append({
                    "season": s.season,
                    "kd":     _kd(ms.k, ms.d),
                    "games":  ms.matches,
                })
                season_kdas.append((ms.k + ms.a) / max(ms.d, 1))
                if s.season > current_season_num:
                    current_season_num = s.season
                    current_ms = ms

            cs = s.casual
            cas_k += cs.k; cas_d += cs.d; cas_a += cs.a
            cas_w += cs.w; cas_l += cs.l

            cu = s.custom
            cus_k += cu.k; cus_d += cu.d; cus_a += cu.a

        cur = current_ms or ModeStats(0, 0, 0, 0, 0)
        total_ranked = ranked_w + ranked_l

        nr_k = cas_k + cus_k
        nr_d = cas_d + cus_d

        playtime = estimate_playtime(
            ranked_games   = total_ranked,
            ranked_winrate = ranked_w / total_ranked if total_ranked > 0 else 0.0,
        )

        most_played: dict | None = None
        if season_game_counts and total_ranked > 0:
            best_season, best_games = max(season_game_counts, key=lambda x: x[1])
            most_played = {
                "season": best_season,
                "percentage": round(best_games / total_ranked * 100, 2),
            }

        ranked_kd = _kd(ranked_k, ranked_d)
        ranked_wr = _wr(ranked_w, total_ranked)
        performance_score = calculate_performance_score(
            ranked_k, ranked_d, ranked_a, ranked_w, ranked_l, season_kdas,
            mmr=self.stats.ranked.mmr,
        )
        performance_tier      = classify_performance_tier(performance_score)
        player_role           = classify_player_role(ranked_k, ranked_d, ranked_a, total_ranked, season_kdas, mmr=self.stats.ranked.mmr)
        performance_reasoning = generate_performance_reasoning(ranked_k, ranked_d, ranked_a, ranked_w, ranked_l, season_kdas)

        return {
            "clan":           self.clan.basicInfo.name if self.clan else "Unknown",
            "clan_tag":       self.clan.basicInfo.tag  if self.clan else "",
            "clan_role":      self.clan.role            if self.clan else "",
            "player_id":      self.basicInfo.userID,
            "is_developer":   self.is_developer,
            "is_banned":      self.is_banned,
            "rank":           self.stats.ranked.rank,
            "current_season": current_season_num if current_season_num >= 0 else "-",
            "current": {
                "kills":   cur.k,
                "deaths":  cur.d,
                "assists": cur.a,
                "wins":    cur.w,
                "losses":  cur.l,
                "kd":      _kd(cur.k, cur.d),
                "winrate": _wr(cur.w, cur.matches),
                "games":   cur.matches,
                "avg_kpg": round(cur.k / cur.matches, 2) if cur.matches > 0 else 0.0,
            },
            "ranked": {
                "kills":       ranked_k,
                "deaths":      ranked_d,
                "assists":     ranked_a,
                "wins":        ranked_w,
                "losses":      ranked_l,
                "kd":          ranked_kd,
                "winrate":     ranked_wr,
                "total_games": total_ranked,
                "avg_kpg":     round(ranked_k / total_ranked, 2) if total_ranked > 0 else 0.0,
            },
            "non_ranked": {
                "kills":  nr_k,
                "deaths": nr_d,
                "kd":     _kd(nr_k, nr_d),
            },
            "casual": {
                "kills":  cas_k,
                "deaths": cas_d,
                "assists": cas_a,
                "wins":   cas_w,
                "losses": cas_l,
                "kd":     _kd(cas_k, cas_d),
            },
            "custom": {
                "kills":  cus_k,
                "deaths": cus_d,
                "assists": cus_a,
                "kd":     _kd(cus_k, cus_d),
            },
            "most_played_season": most_played,
            "creation_year":      self.basicInfo.creation_year,
            "performance_score":     performance_score,
            "performance_tier":      performance_tier,
            "performance_reasoning": performance_reasoning,
            "player_role":           player_role,
            "seasonal_data":      seasonal_data,
            "mmr":                  self.stats.ranked.mmr,
            "leaderboard_position":    self.stats.ranked.global_position or self.stats.leaderboard_data.position,
            "playtime":             playtime,
        }


# ---------------------------------------------------------------------------
# Internal helpers
# ---------------------------------------------------------------------------

def _kd(k: int, d: int) -> float:
    return round(k / d, 2) if d > 0 else float(k)


def _wr(w: int, total: int) -> float:
    return round((w / total) * 100, 2) if total > 0 else 0.0


# ---------------------------------------------------------------------------
# Factory — parse raw API dict → Profile
# ---------------------------------------------------------------------------

def parse_profile(raw: dict) -> Profile:
    """
    Parse a single profile dict (one element from the API list response)
    into a typed Profile dataclass.
    """
    bi = raw["basicInfo"]

    # Compute first_any_kill_season up-front from raw so BasicInfo can use it.
    _first_kill_season: int | None = None
    for _s in raw["stats"]["seasonal_stats"]:
        _r, _c = _s["ranked"], _s["casual"]
        _cl    = _s.get("custom_lobbies", {})
        _cu    = _s["custom"]
        _total = _r.get("k", 0) + _c.get("k", 0) + _cu.get("k", 0) + _cl.get("k", 0)
        if _total > 0:
            sn = _s["season"]
            if _first_kill_season is None or sn < _first_kill_season:
                _first_kill_season = sn

    basic_info = BasicInfo(
        userID=bi["userID"],
        name=bi["name"],
        userType=bi["userType"],
        iconID=bi["iconID"],
        playerLevel=PlayerLevel(
            level=bi["playerLevel"]["level"],
            current_xp=bi["playerLevel"]["current_xp"],
            next_level_xp=bi["playerLevel"]["next_level_xp"],
        ),
        lastSeenTime=bi.get("lastSeenTime", ""),
        year_info=account_year.analyze(bi["userID"], first_season=_first_kill_season),
    )

    us = raw["userSettings"]
    user_settings = UserSettings(
        blockFriendRequests=us["blockFriendRequests"],
        block_clan_requests=us["block_clan_requests"],
        party_invite_permissions=us["party_invite_permissions"],
    )

    raw_ban = raw.get("ban")
    ban = Ban(
        Type=raw_ban["Type"],
        Reason=raw_ban["Reason"],
        SecondsLeft=raw_ban["SecondsLeft"],
    ) if raw_ban else None

    seasonal = []
    for s in raw["stats"]["seasonal_stats"]:
        custom_raw = s["custom"]
        cl_raw = s.get("custom_lobbies", {})
        seasonal.append(SeasonStats(
            season=s["season"],
            ranked=ModeStats(**s["ranked"]),
            casual=ModeStats(**s["casual"]),
            custom=ModeStats(
                k=custom_raw.get("k", 0) + cl_raw.get("k", 0),
                d=custom_raw.get("d", 0) + cl_raw.get("d", 0),
                a=custom_raw.get("a", 0) + cl_raw.get("a", 0),
                w=custom_raw.get("w", 0) + cl_raw.get("w", 0),
                l=custom_raw.get("l", 0) + cl_raw.get("l", 0),
            ),
        ))

    rk = raw["stats"]["ranked"]
    ranked = RankedStats(
        placement_matches_left=rk["placement_matches_left"],
        wins=rk["wins"],
        losses=rk["losses"],
        highest_rank=rk["highest_rank"],
        mmr=rk["mmr"],
        global_position=rk["global_position"],
        rank=rk["rank"],
    )

    lb = raw["stats"]["leaderboard_data"]
    leaderboard = LeaderboardData(position=lb["position"], score=lb["score"])

    stats = Stats(
        seasonal_stats=seasonal,
        ranked=ranked,
        leaderboard_data=leaderboard,
    )

    raw_clan = raw.get("clan")
    clan = Clan(
        basicInfo=ClanBasicInfo(
            name=raw_clan["basicInfo"]["name"],
            tag=raw_clan["basicInfo"]["tag"],
        ),
        # The API used to put "id" on the clan object itself; it now lives
        # under basicInfo. Accept either shape.
        id=raw_clan.get("id", raw_clan["basicInfo"].get("id")),
        memberRank=raw_clan["memberRank"],
    ) if raw_clan else None

    return Profile(
        basicInfo=basic_info,
        userSettings=user_settings,
        friendStatus=raw.get("friendStatus", 0),
        ban=ban,
        stats=stats,
        clan=clan,
    )
