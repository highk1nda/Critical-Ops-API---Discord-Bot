import asyncio
import copy
import logging
import time
from collections import OrderedDict, deque

import aiohttp

from config.constants import API_V2_URL, ELITE_LB_URL, CLAN_LB_URL, API_TIMEOUT
from config.settings import COPS_API_KEY, COPS_BACKUP_API_KEY

logger = logging.getLogger(__name__)

_MAX_RETRIES = 2
_RETRY_BASE_DELAY = 0.5  # seconds; doubles on each attempt

# The token's 60 calls/min are shared with the app API on the same server (it takes at most 45).
# So: answers are reused for a short time, the same call made twice at once goes out once, and
# when C-Ops says the minute is nearly used up the bot waits for the reset (up to _MAX_WAIT s)
# instead of running into 429s.
_CACHE_TTL = {"/matches/player": 60, "/matches/fetch": 3600, "/stats/weapons": 60,
              "/status/servers": 30, "/leaderboards": 300}
_CACHE_MAX = 2000
# Profiles: one cache for name and ID lookups. /syr Falcum, /syr falcum and /syrid <Falcum's ID>
# within 2 minutes cost one C-Ops call. Ranked numbers only change after a game, and a game
# lasts longer than 2 minutes, so a cached answer never hides a finished game from a
# before/after check. /link asks fresh (fresh=True).
_PROFILE_TTL = 120
_LOW_LEFT = 2      # calls left this minute at which the bot waits for the reset
# Hard cap: the token allows 60 calls/min; the app API on the same server never makes more than
# 45 in any 60 s (server/app/limiter.py). The bot keeps to the other 15, also in any 60 s (not per
# clock minute), so the two together can never go over 60.
BOT_PER_MIN = 15
_WINDOW = 60.0
_MAX_WAIT = 5.0    # seconds a command may wait for the reset


# ---------------------------------------------------------------------------
# v2 -> legacy shape adapter
# ---------------------------------------------------------------------------
# CF's public API v2 (Dec 2026) renamed fields to snake_case and moved a few.
# The rest of the bot (core/profile.py, bot/link.py, bot/report.py, app.py)
# reads the old camelCase shape, so profiles are converted here once.
# New v2-only fields are kept under "v2" so features can use them later.

def _v2_profile_to_legacy(p: dict) -> dict:
    bi = p.get("basic_info") or {}
    lvl = bi.get("player_level") or {}
    clan = p.get("clan")
    cbi = (clan or {}).get("basic_info") or {}

    legacy: dict = {
        "basicInfo": {
            "userID":   bi.get("user_id"),
            "name":     bi.get("name", ""),
            "userType": bi.get("user_type", 1),
            "iconID":   bi.get("icon_id", 0),
            "playerLevel": {
                "level":         lvl.get("level", 0),
                "current_xp":    lvl.get("current_xp", 0),
                "next_level_xp": lvl.get("next_level_xp", 0),
            },
            "lastSeenTime": bi.get("last_seen_time", ""),
        },
        "userSettings": {
            "blockFriendRequests":      p.get("blocked_friend_requests", False),
            "block_clan_requests":      p.get("blocked_clan_requests", False),
            "party_invite_permissions": p.get("party_invite_permissions", 0),
        },
        "friendStatus": 0,  # not exposed by v2
        "stats": p.get("stats") or {
            "seasonal_stats": [],
            "ranked": {
                "placement_matches_left": 0, "wins": 0, "losses": 0,
                "highest_rank": 0, "mmr": 0, "global_position": 0, "rank": 0,
            },
            "leaderboard_data": {"position": 0, "score": 0},
        },
        "ban": None,
        # v2-only extras, unused by the old code
        "v2": {
            "account_age":    p.get("account_age"),        # "1w","1m","3m","1y".."5y+"
            "clan_joined":    (clan or {}).get("joined"),  # "YYYY-MM-DD HH:MM:SS" UTC
            "clan_emblem_id": cbi.get("emblem_id"),
            "ban":            p.get("ban"),                # {type, reason, days_left}
        },
    }

    ban = p.get("ban")
    if ban:
        legacy["ban"] = {
            "Type":        ban.get("type", 0),                    # v2: 0 permanent, 1 temporary
            "Reason":      ban.get("reason", 0),
            "SecondsLeft": (ban.get("days_left", 0) or 0) * 86400,  # v2 only gives days; 0 = permanent
        }

    if clan:
        legacy["clan"] = {
            "basicInfo":  {"name": cbi.get("name", ""), "tag": cbi.get("tag", ""), "id": cbi.get("id")},
            "id":         cbi.get("id"),
            "memberRank": clan.get("member_rank", 10),
        }

    return legacy


class ProfileApiClient:
    """Async wrapper around the Critical Ops public API v2 (+ the old public leaderboards)."""

    def __init__(self, session: aiohttp.ClientSession) -> None:
        self._session = session
        self._backup_key = COPS_BACKUP_API_KEY
        self._using_backup = False
        key = COPS_API_KEY
        if not key and self._backup_key:
            logger.error("COPS_API_KEY missing from .env - using COPS_BACKUP_API_KEY")
            key, self._backup_key, self._using_backup = self._backup_key, None, True
        if not key:
            logger.error("No COPS_API_KEY in .env - v2 API calls will fail with 401")
        self._headers = {"Authorization": f"Bearer {key}"} if key else {}
        self._cache: OrderedDict[str, tuple[float, object]] = OrderedDict()
        self._profiles: OrderedDict[str, tuple[float, dict]] = OrderedDict()  # "id:123" / "name:falcum"
        self._inflight: dict[str, asyncio.Future] = {}
        self._left: int | None = None   # X-RateLimit-Remaining of the last answer (app calls included)
        self._reset_at = 0.0            # X-RateLimit-Reset (unix time)
        self._calls: deque[float] = deque()  # when each of the last 60 s of calls was made
        self._slot_lock = asyncio.Lock()

    def _switch_to_backup(self) -> bool:
        """Failover ONLY for a rejected key (401: revoked/deleted/invalid).
        Never used for 429 - spreading load over several tokens breaks CF's API terms."""
        if not self._backup_key:
            return False
        logger.error("Main COPS_API_KEY rejected (401) - switching to COPS_BACKUP_API_KEY. "
                     "Create a new main key in-game and update .env.")
        self._headers = {"Authorization": f"Bearer {self._backup_key}"}
        self._backup_key = None
        self._using_backup = True
        return True

    # ---- profiles (legacy shape, used everywhere) -----------------------

    def _profile_hit(self, key: str) -> dict | None:
        hit = self._profiles.get(key)
        if hit and hit[0] > time.monotonic():
            return _v2_profile_to_legacy(copy.deepcopy(hit[1]))
        return None

    def _keep_profiles(self, data) -> None:
        """Every profile C-Ops returned, under its ID and its name (any case)."""
        if not isinstance(data, list):
            return
        until = time.monotonic() + _PROFILE_TTL
        for p in data:
            bi = (p or {}).get("basic_info") or {}
            for key in (f"id:{bi.get('user_id')}" if bi.get("user_id") is not None else None,
                        f"name:{str(bi.get('name') or '').lower()}" if bi.get("name") else None):
                if key:
                    self._profiles[key] = (until, copy.deepcopy(p))
                    self._profiles.move_to_end(key)
        while len(self._profiles) > _CACHE_MAX:
            self._profiles.popitem(last=False)

    async def fetch_profile_by_id(self, player_id: int | str, fresh: bool = False) -> dict | None:
        key = f"id:{str(player_id).strip()}"
        if not fresh and (hit := self._profile_hit(key)):
            return hit
        data = await self._get_v2("/profile", {"ids": str(player_id).strip()}, fresh=fresh)
        self._keep_profiles(data)
        return _v2_profile_to_legacy(data[0]) if isinstance(data, list) and data else None

    async def fetch_profile(self, username: str, fresh: bool = False) -> dict | None:
        """Cached 2 min by name (any case) and ID. fresh: ask C-Ops (the /link emblem check)."""
        key = f"name:{username.strip().lower()}"
        if not fresh and (hit := self._profile_hit(key)):
            return hit
        data = await self._get_v2("/profile", {"usernames": username}, fresh=fresh)
        self._keep_profiles(data)
        return _v2_profile_to_legacy(data[0]) if isinstance(data, list) and data else None

    async def fetch_profiles(self, usernames: list[str]) -> list[dict]:
        """Batch lookup (up to 20 names). One unknown name fails the whole request."""
        data = await self._get_v2("/profile", {"usernames": ",".join(usernames)})
        self._keep_profiles(data)
        return [_v2_profile_to_legacy(p) for p in data] if isinstance(data, list) else []

    # ---- new v2 endpoints (raw v2 shape) --------------------------------

    async def fetch_weapon_stats(self, user_id: int | str, game_type: int = 1) -> list[dict] | None:
        """All-time per-weapon totals. game_type 1 = ranked, 2 = casual + custom.
        Items: {weapon_id, name, k, h, a}."""
        return await self._get_v2("/stats/weapons", {"user_id": str(user_id), "game_type": str(game_type)})

    async def fetch_match_history(self, user_id: int | str) -> list[dict] | None:
        """Recent matches, newest first. Items: {id, game_type, game_mode_id, map_id,
        result (1 win/2 loss/3 draw), team, scores, left_match, ended_at, replay_id}."""
        return await self._get_v2("/matches/player", {"user_id": str(user_id)})

    async def fetch_matches(self, match_ids: list[str]) -> list[dict] | None:
        """Full scoreboards (players with kills/deaths/assists/damage_dealt/input device...)."""
        return await self._get_v2("/matches/fetch", {"ids": ",".join(match_ids)})

    async def fetch_mmr_leaderboard(self, page: int = 1, rank: int | None = None) -> dict | None:
        """Ranked MMR leaderboard, 10 per page, pages start at 1.
        Returns {entries: [{position, score, basic_info, ranked, clan?}], leaderboard_size}."""
        params = {"type": "mmr", "page": str(page)}
        if rank is not None:
            params["rank"] = str(rank)
        return await self._get_v2("/leaderboards", params)

    async def fetch_servers(self) -> dict | None:
        """Returns {server_id: {name, status: "online"|"offline"}} or None."""
        return await self._get_v2("/status/servers", None)

    # ---- old public leaderboards (still work, no token) -----------------

    async def fetch_elite_leaderboard(self) -> list[dict] | None:
        return await self._get_plain(ELITE_LB_URL, "fetch_elite_leaderboard")

    async def fetch_clan_leaderboard(self) -> list[dict] | None:
        return await self._get_plain(CLAN_LB_URL, "fetch_clan_leaderboard")

    # ---- HTTP ------------------------------------------------------------

    async def _get_plain(self, url: str, label: str):
        timeout = aiohttp.ClientTimeout(total=API_TIMEOUT)
        try:
            async with self._session.get(url, timeout=timeout) as resp:
                if resp.status != 200:
                    logger.warning("%s: HTTP %s", label, resp.status)
                    return None
                return await resp.json(content_type=None)
        except Exception:
            logger.exception("%s failed", label)
            return None

    async def _get_v2(self, path: str, params: dict | None, fresh: bool = False):
        """Cached GET on the v2 API; callers get their own copy of the answer."""
        key = path + "?" + "&".join(f"{k}={v}" for k, v in sorted((params or {}).items()))
        hit = None if fresh else self._cache.get(key)
        if hit and hit[0] > time.monotonic():
            return copy.deepcopy(hit[1])
        pending = None if fresh else self._inflight.get(key)
        if pending is not None:
            return copy.deepcopy(await asyncio.shield(pending))
        fut = asyncio.get_running_loop().create_future()
        if not fresh:
            self._inflight[key] = fut
        data = None
        try:
            data = await self._get_v2_uncached(path, params)
            if data is not None and path in _CACHE_TTL:
                self._cache[key] = (time.monotonic() + _CACHE_TTL[path], data)
                self._cache.move_to_end(key)
                while len(self._cache) > _CACHE_MAX:
                    self._cache.popitem(last=False)
        finally:
            if self._inflight.get(key) is fut:
                self._inflight.pop(key, None)
            if not fut.done():
                fut.set_result(data)
        return copy.deepcopy(data)

    async def _take_slot(self) -> bool:
        """One of BOT_PER_MIN calls in the last 60 s. Waits up to _MAX_WAIT for a free one.
        → False when none frees up in time (the call is not made)."""
        async with self._slot_lock:
            while True:
                now = time.monotonic()
                while self._calls and now - self._calls[0] >= _WINDOW:
                    self._calls.popleft()
                if len(self._calls) < BOT_PER_MIN:
                    self._calls.append(now)
                    return True
                wait = self._calls[0] + _WINDOW - now
                if wait > _MAX_WAIT:
                    logger.warning("rate limit: bot used its %d C-Ops calls of the last 60 s; call skipped",
                                   BOT_PER_MIN)
                    return False
                await asyncio.sleep(wait)

    async def _wait_for_quota(self) -> None:
        if self._left is None or self._left > _LOW_LEFT:
            return
        wait = self._reset_at - time.time()
        if wait <= 0:
            self._left = None
            return
        if wait <= _MAX_WAIT:
            logger.info("v2: %d calls left this minute; waiting %.1fs for the reset", self._left, wait)
            await asyncio.sleep(wait)
            self._left = None

    def _read_quota(self, headers) -> None:
        left = headers.get("X-RateLimit-Remaining", "")
        if left.isdigit():
            self._left = int(left)
            try:
                self._reset_at = float(headers.get("X-RateLimit-Reset") or 0) or (time.time() // 60 + 1) * 60
            except ValueError:
                self._reset_at = (time.time() // 60 + 1) * 60

    async def _get_v2_uncached(self, path: str, params: dict | None):
        """GET on the v2 API with auth, retries on timeouts/5xx, and 429 handling."""
        url = API_V2_URL + path
        timeout = aiohttp.ClientTimeout(total=API_TIMEOUT)

        for attempt in range(1, _MAX_RETRIES + 1):
            await self._wait_for_quota()
            if not await self._take_slot():
                return None
            try:
                async with self._session.get(url, params=params, headers=self._headers,
                                             timeout=timeout) as resp:
                    self._read_quota(resp.headers)
                    left = resp.headers.get("X-RateLimit-Remaining", "")
                    if left.isdigit() and int(left) < 5:
                        logger.warning("v2 rate limit low: %s requests left this minute", left)

                    if resp.status == 200:
                        return await resp.json(content_type=None)

                    try:
                        body = await resp.json(content_type=None)
                    except Exception:
                        body = None
                    code = (body.get("error") or {}).get("code") if isinstance(body, dict) else None

                    if resp.status == 429:
                        wait = float(resp.headers.get("Retry-After", "1"))
                        logger.warning("v2 %s: rate limited, retry after %.0fs", path, wait)
                        if attempt < _MAX_RETRIES and wait <= 5:
                            await asyncio.sleep(wait)
                            continue
                        return None
                    if resp.status == 401 and self._switch_to_backup():
                        continue
                    if resp.status < 500:
                        # 400/401/403/404: no point retrying (user_not_found, missing_token, ...)
                        if code != "user_not_found":
                            logger.warning("v2 %s: HTTP %s (%s) for %r", path, resp.status, code, params)
                        return None
                    logger.warning("v2 %s: HTTP %s (%s) attempt %d/%d",
                                   path, resp.status, code, attempt, _MAX_RETRIES)
            except asyncio.TimeoutError:
                logger.warning("v2 %s: timeout for %r (attempt %d/%d)", path, params, attempt, _MAX_RETRIES)
            except aiohttp.ClientError as exc:
                logger.warning("v2 %s: client error %s (attempt %d/%d)", path, exc, attempt, _MAX_RETRIES)

            if attempt < _MAX_RETRIES:
                await asyncio.sleep(_RETRY_BASE_DELAY * (2 ** (attempt - 1)))

        logger.error("v2 %s: all %d attempts exhausted for %r", path, _MAX_RETRIES, params)
        return None
