"""
config/thresholds.py

Single source of truth for all domain-rule thresholds and classification
boundaries. Import from here instead of embedding magic numbers in core
or rendering modules.

No imports from any other project module — keeps this file safe to import
from anywhere without circular-dependency risk.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import IntEnum


# ── Rank classification ───────────────────────────────────────────────────────

class RankTier(IntEnum):
    IRON     = 0
    BRONZE   = 1
    SILVER   = 2
    GOLD     = 3
    PLATINUM = 4
    DIAMOND  = 5
    MASTER   = 6
    SPEC_OPS = 7
    ELITE    = 8


@dataclass(frozen=True)
class RankInfo:
    name:      str
    icon_file: str
    mmr_floor: int


RANK_TABLE: dict[RankTier, RankInfo] = {
    RankTier.IRON:     RankInfo("IRON",      "c-ops_mediaKit_rank_0_unranked.png",  0),
    RankTier.BRONZE:   RankInfo("BRONZE",    "c-ops_mediaKit_rank_1_bronze.png",    1200),
    RankTier.SILVER:   RankInfo("SILVER",    "c-ops_mediaKit_rank_2_silver.png",    1300),
    RankTier.GOLD:     RankInfo("GOLD",      "c-ops_mediaKit_rank_3_gold.png",      1400),
    RankTier.PLATINUM: RankInfo("PLATINUM",  "c-ops_mediaKit_rank_4_platinum.png",  1500),
    RankTier.DIAMOND:  RankInfo("DIAMOND",   "c-ops_mediaKit_rank_5_diamond.png",   1600),
    RankTier.MASTER:   RankInfo("MASTER",    "c-ops_mediaKit_rank_6_master.png",    1700),
    RankTier.SPEC_OPS: RankInfo("SPEC OPS",  "c-ops_mediaKit_rank_7_specOps.png",   1800),
    RankTier.ELITE:    RankInfo("ELITE OPS", "c-ops_mediaKit_rank_8_elite.png",     1950),
}


# ── Smurf detection ───────────────────────────────────────────────────────────

SMURF_KILLS_LOW          = 1000
SMURF_KILLS_HIGH         = 3000
SMURF_GAMES_LOW          = 300
SMURF_GAMES_HIGH         = 600
SMURF_KD_THRESHOLD       = 1.3
SMURF_WINRATE_THRESHOLD  = 65.0

SMURF_WEIGHT_KILLS   = 40
SMURF_WEIGHT_GAMES   = 30
SMURF_WEIGHT_KD      = 20
SMURF_WEIGHT_WINRATE = 10

# Rendering thresholds for the smurf score progress bar
SMURF_RENDER_HIGH = 65   # score >= this → RED
SMURF_RENDER_MID  = 35   # score >= this → ACCENT; below → GREEN


# ── Performance tier ──────────────────────────────────────────────────────────

class PerformanceTier(IntEnum):
    WEAK       = 0
    DEVELOPING = 25
    STRONG     = 50
    ELITE      = 75


PERF_TIER_LABELS: dict[PerformanceTier, str] = {
    PerformanceTier.ELITE:      "Elite",
    PerformanceTier.STRONG:     "Strong",
    PerformanceTier.DEVELOPING: "Developing",
    PerformanceTier.WEAK:       "Weak",
}


# ── Player role thresholds ────────────────────────────────────────────────────
# Deaths context: <14 DPG is good, 14–20 is fine, >20 is bad.
# KPG context:    avg player is 11–15; APG context: avg player is 0–4.

ROLE_CARRY_MIN_KD           = 1.5   # below Spec Ops
ROLE_CARRY_MIN_KD_HIGHRANK  = 1.3   # Spec Ops and above
ROLE_CARRY_MIN_KPG          = 17.0

ROLE_FRAGGER_MIN_KD         = 1.2   # below Spec Ops
ROLE_FRAGGER_MIN_KD_HIGHRANK = 1.0  # Spec Ops and above — 1.1-1.2 is already good there
ROLE_FRAGGER_MIN_KPG        = 15.0
ROLE_FRAGGER_RECENT_SEASONS = 3     # seasons checked for "last few seasons" KD

ROLE_SUPPORT_MIN_APG        = 5.0   # above confirmed avg of 0–4

ROLE_HIGH_VOLUME_MAX_KD     = 1.0   # aggressive but dies a lot
ROLE_HIGH_VOLUME_MIN_KPG    = 16.0

ROLE_SAVE_KING_MAX_DPG      = 14.0  # <14 DPG is genuinely good in C-Ops
ROLE_SAVE_KING_MIN_KDA      = 1.8


# ── Crosshair slot limits per role ───────────────────────────────────────────

CROSSHAIR_SLOT_MAX = 15   # absolute DB ceiling (slot CHECK constraint upper bound)

CROSSHAIR_ROLE_LIMITS: dict[str, int] = {
    "default":    8,
    "ukry":       15,
    "privileged": 15,
}


# ── MMR / Elo performance bonus ───────────────────────────────────────────────
# Tiered bonus added to the final performance score for high-ranked players.
# Smooth within each tier; Master (1700) is included and ramps to +3 by 1800.
#
# Bonus table:
#   < 1700 (below Master)  →  +0
#   1700–1800 (Master)     →  0 → +3  (linear)
#   1800–1950 (Spec Ops)   →  3 → +6  (linear)
#   1950–2100 (Elite)      →  6 → +10 (linear, saturates at 2100)
#
# 100 points is only reachable with an MMR bonus:
#   stat-only ceiling ≈ 97 (KDA 2.7, WR 80%, KPG 20, APG 8, CoV≈0)
#   Elite (2100+) needs base ≥ 90 — roughly: KDA ≥ 2.3, WR ≥ 65%, KPG ≥ 17, APG ≥ 5

PERF_MMR_MASTER_FLOOR  = 1700
PERF_MMR_SPECOPS_FLOOR = 1800
PERF_MMR_ELITE_FLOOR   = 1950
PERF_MMR_BONUS_MASTER  = 3     # bonus ceiling at Spec Ops floor
PERF_MMR_BONUS_SPECOPS = 8     # bonus ceiling at Elite floor (was 6)
PERF_MMR_BONUS_ELITE   = 12    # bonus ceiling at MMR 2100+ (was 10)
PERF_MMR_ELITE_SAT     = 2100  # Elite bonus saturates here


# ── Playtime estimation ───────────────────────────────────────────────────────

PLAYTIME_ROUND_MIN          = 1.58          # ~95 sec avg round (early wipes, eco rounds, quick executes)
PLAYTIME_MATCH_OVERHEAD_MIN = 1.25          # loading + halftime + scoreboard per match
PLAYTIME_DEFAULT_QUEUE_MIN  = 0.0           # avg queue wait per ranked match (min)
PLAYTIME_CONFIDENCE_LOW     = 0.75          # lower bound of ±25% confidence band
PLAYTIME_CONFIDENCE_HIGH    = 1.25          # upper bound of ±25% confidence band
