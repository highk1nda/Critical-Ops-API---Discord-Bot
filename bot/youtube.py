"""
bot/youtube.py

YouTube Live chat integration.
Listens for !search <IGN> or /search <IGN> in a live stream's chat and
replies with a short plain-text C-Ops stats summary.

Setup (one-time):
  Set YOUTUBE_CLIENT_ID, YOUTUBE_CLIENT_SECRET, and YOUTUBE_REFRESH_TOKEN in .env.
  Get the refresh token from Google OAuth Playground — see README for steps.

The bot auto-detects your active live stream via liveBroadcasts.list.
No stream key or video ID needed.
"""

from __future__ import annotations

import asyncio
import logging
import os
import time
from pathlib import Path

from db.store import validate_ign

log = logging.getLogger(__name__)

_TOKEN_FILE   = Path(__file__).parent.parent / "youtube_token.json"
_SCOPES       = ["https://www.googleapis.com/auth/youtube"]
_SEARCH_PREFIXES = ("!search ", "/search ")
_COOLDOWN_S   = 30.0   # per-user cooldown in seconds
_POLL_S       = 60     # seconds between live-stream detection polls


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
            roman = {1: "I", 2: "II", 3: "III", 4: "IV"}[div]
            return f"{name} {roman}"
    if mmr >= 1175: return "Iron IV"
    if mmr >= 1150: return "Iron III"
    if mmr >= 1125: return "Iron II"
    return "Iron I"


def _format_response(name: str, metrics: dict, smurf_score: float) -> str:
    mmr     = metrics["mmr"]
    ranked  = metrics["ranked"]
    yi      = metrics.get("year_info") or {}
    year    = str(yi["definite"]) if yi.get("definite") else yi.get("range", "?")

    return (
        f"[Syrnyk] {name} | {_mmr_to_rank_tag(mmr)} ({mmr}) | "
        f"KD: {ranked['kd']} | WR: {ranked['winrate']}% | "
        f"Games: {ranked['total_games']:,} | "
        f"Smurf: {smurf_score:.0f}% | "
        f"Created: {year}"
    )


class YouTubeChatBot:
    """Connects to a YouTube live stream chat and handles !search commands."""

    def __init__(self, api_client) -> None:
        self._api_client = api_client
        self._cooldowns: dict[str, float] = {}   # channel_id → last search timestamp
        self._youtube = None    # Google API client, built after OAuth

    # ── OAuth / API client setup ──────────────────────────────────────────────

    def _build_youtube_client(self):
        """Build and return an authenticated YouTube API client using a stored refresh token."""
        from google.oauth2.credentials import Credentials
        from google.auth.transport.requests import Request
        from googleapiclient.discovery import build

        from config.settings import YOUTUBE_CLIENT_ID, YOUTUBE_CLIENT_SECRET, YOUTUBE_REFRESH_TOKEN

        creds = Credentials(
            token         = None,
            refresh_token = YOUTUBE_REFRESH_TOKEN,
            token_uri     = "https://oauth2.googleapis.com/token",
            client_id     = YOUTUBE_CLIENT_ID,
            client_secret = YOUTUBE_CLIENT_SECRET,
            scopes        = _SCOPES,
        )
        creds.refresh(Request())   # exchanges refresh token for a live access token
        return build("youtube", "v3", credentials=creds)

    # ── Stream detection ──────────────────────────────────────────────────────

    def _get_active_broadcast(self) -> tuple[str, str] | None:
        """Return (video_id, live_chat_id) of the current active broadcast, or None."""
        try:
            resp = (
                self._youtube.liveBroadcasts()
                .list(part="snippet", broadcastStatus="active", broadcastType="all")
                .execute()
            )
            items = resp.get("items", [])
            if not items:
                return None
            snippet      = items[0]["snippet"]
            video_id     = items[0]["id"]
            live_chat_id = snippet["liveChatId"]
            title        = snippet.get("title", video_id)
            log.info("YouTube: connected to stream '%s'", title)
            return video_id, live_chat_id
        except Exception:
            log.exception("YouTube: failed to fetch active broadcast")
            return None

    # ── Main loop ─────────────────────────────────────────────────────────────

    async def start(self) -> None:
        """Entry point — build OAuth client then poll for streams indefinitely."""
        from config.settings import YOUTUBE_CLIENT_ID, YOUTUBE_CLIENT_SECRET, YOUTUBE_REFRESH_TOKEN
        if not YOUTUBE_CLIENT_ID or not YOUTUBE_CLIENT_SECRET or not YOUTUBE_REFRESH_TOKEN:
            log.info("YouTube integration disabled (YOUTUBE_CLIENT_ID / YOUTUBE_CLIENT_SECRET / YOUTUBE_REFRESH_TOKEN not set in .env)")
            return

        loop = asyncio.get_running_loop()
        try:
            self._youtube = await loop.run_in_executor(None, self._build_youtube_client)
        except Exception:
            log.exception("YouTube: OAuth setup failed — integration disabled")
            return

        log.info("YouTube: OAuth ready, polling for active stream every %ds", _POLL_S)
        while True:
            broadcast = await loop.run_in_executor(None, self._get_active_broadcast)
            if broadcast:
                video_id, live_chat_id = broadcast
                await self._listen_chat(video_id, live_chat_id)
                # _listen_chat returned → stream ended; resume polling
            await asyncio.sleep(_POLL_S)

    # ── Chat listener ─────────────────────────────────────────────────────────

    async def _listen_chat(self, video_id: str, live_chat_id: str) -> None:
        import pytchat
        try:
            chat = pytchat.create_as_aio(video_id=video_id)
            async for c in chat.get():
                for item in c.items:
                    await self._on_message(item, live_chat_id)
        except Exception:
            log.exception("YouTube: chat listener error for video %s", video_id)

    # ── Message handling ──────────────────────────────────────────────────────

    async def _on_message(self, item, live_chat_id: str) -> None:
        msg = item.message.strip()
        ign = None
        for prefix in _SEARCH_PREFIXES:
            if msg.lower().startswith(prefix):
                ign = msg[len(prefix):].strip()
                break
        if not ign or not validate_ign(ign):
            return

        author_id = item.channelId
        now       = time.monotonic()
        if now - self._cooldowns.get(author_id, 0) < _COOLDOWN_S:
            return
        self._cooldowns[author_id] = now

        asyncio.create_task(self._handle_search(ign, live_chat_id))

    # ── Stats fetch + reply ───────────────────────────────────────────────────

    async def _handle_search(self, ign: str, live_chat_id: str) -> None:
        from core.profile import parse_profile
        from core.smurf import calculate_smurf_score

        raw = await self._api_client.fetch_profile(ign)
        if not raw:
            await self._post_reply(live_chat_id, f"[Syrnyk] Profile not found: {ign}")
            return

        profile = parse_profile(raw)
        metrics = profile.to_metrics_dict()
        _r      = metrics["ranked"]
        _nr     = metrics["non_ranked"]

        # Add year_info into metrics for _format_response
        metrics["year_info"] = profile.basicInfo.year_info

        smurf = calculate_smurf_score(
            ranked_k         = _r["kills"],
            ranked_d         = _r["deaths"],
            ranked_w         = _r["wins"],
            ranked_l         = _r["losses"],
            non_ranked_kills = _nr["kills"],
        )
        text = _format_response(profile.basicInfo.name, metrics, smurf)
        await self._post_reply(live_chat_id, text)

    async def _post_reply(self, live_chat_id: str, text: str) -> None:
        loop = asyncio.get_running_loop()
        try:
            await loop.run_in_executor(
                None,
                lambda: (
                    self._youtube.liveChatMessages()
                    .insert(
                        part="snippet",
                        body={
                            "snippet": {
                                "liveChatId":  live_chat_id,
                                "type":        "textMessageEvent",
                                "textMessageDetails": {"messageText": text},
                            }
                        },
                    )
                    .execute()
                ),
            )
        except Exception:
            log.exception("YouTube: failed to post reply: %s", text)
