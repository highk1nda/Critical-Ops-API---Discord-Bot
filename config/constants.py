# ============================================================
# Discord IDs
# ============================================================

STATUS_CHANNEL_ID = 1477285735655538709
ADMIN_ROLE_ID = 1372986279159005265
UKRY_ROLE_ID = 1407487106271412274
REACTION_MESSAGE_ID = 1477285069432422483

# Emoji → role ID mapping for reaction roles
ROLE_MAP = {
    "⚔": 1436468159061168231,
    "♾": 1411844893705240686,
    "☢": UKRY_ROLE_ID,
}

# ============================================================
# API
# ============================================================

# Public API v2 — needs a token (COPS_API_KEY in .env). Spec: {API_V2_URL}/openapi.json
API_V2_URL      = "https://default.prod.copsapi.criticalforce.fi/api/public/v2"
API_URL         = f"{API_V2_URL}/profile"
SERVERS_API_URL = f"{API_V2_URL}/status/servers"
# Old leaderboard endpoints still work without a token

ELITE_LB_URL    = "https://default.prod.copsapi.criticalforce.fi/api/leaderboard/elite"
CLAN_LB_URL     = "https://default.prod.copsapi.criticalforce.fi/api/leaderboard/clan"
API_TIMEOUT = 5

# ============================================================
# Bot behavior
# ============================================================

COMMAND_PREFIX = "syr"
LOG_FILE = "discord.log"
SYRNYK_RESPONSE_CHANCE = 0.10
VIEW_TIMEOUT = 120

# Smurf / rank / performance / playtime thresholds → config/thresholds.py

# ============================================================
# Status embed
# ============================================================

STATUS_TIMEZONE = "Europe/Berlin"
STATUS_FOOTER = "Timezone: Europe/Berlin mala"
STATUS_STARTED_TITLE = "🟢 Bot Started"
STATUS_STARTED_DESC = "Syrnyk is online fellas"
STATUS_STOPPED_TITLE = "🔴 Maintenance"
STATUS_STOPPED_DESC = "The bot is currently down for maintenance.🥺"

# ============================================================
# Strings
# ============================================================

EMBED_FOOTER = "cwazy stats bot"
MSG_NOT_ADMIN = "You ain't an admin pal."
MSG_SHUTTING_DOWN = "Shutting down..."
MSG_PROFILE_NOT_FOUND = "Profile not found."
MSG_APPROVED = "Approved. Role assigned."
MSG_DECLINED = "Declined :D."
