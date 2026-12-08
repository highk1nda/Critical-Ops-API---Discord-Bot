"""
core/performance.py

Compute a 0–100 performance rating from aggregated ranked match statistics.

Design
------
The score prioritises individual impact and winning over raw fragging output.

Components
~~~~~~~~~~
  35 %  KDA score          — combat efficiency    (K + A) / max(D, 1)
  20 %  Winrate            — ranked outcome        W / (W + L)
  15 %  Kills-per-game     — offensive output      K / M
  15 %  Assists-per-game   — team contribution     A / M
  15 %  Consistency        — seasonal stability    (1 − CoV of per-season KDA)

Normalisation
~~~~~~~~~~~~~
  KDA_score  = min(KDA  × 37,    100)   saturates at KDA = 2.70
  KPG_score  = min(KPG  × 5.0,  100)   saturates at KPG = 20.0  (avg player 11–15)
  APG_score  = min(APG  × 12.5, 100)   saturates at APG = 8.0   (avg player 0–4)
  WR_score   = clamp(WR × 100 + 20 × (WR − 0.5),  0, 100)
               smooth linear taper: bonus above 50 % WR, penalty below.
               No hard cliffs.

Consistency  = max(0, min(100, 100 × (1 − CoV)))
               CoV = std_sample(season_KDAs) / mean(season_KDAs)
               Uses sample variance (÷ N−1) to avoid underestimation on small N.
               Defaults to 50 (limited-history penalty) when fewer than 2 seasons.

Experience factor
~~~~~~~~~~~~~~~~~
  exp_factor = min(log10(M + 1) / log10(101), 1.0)

  Saturates at M = 100 ranked matches (a weekend of play is not a stable sample).
  Log-scaled so early games matter more than later ones.

  M =  10 → 0.52   M =  25 → 0.71   M =  50 → 0.85   M = 100 → 1.00

Final score
~~~~~~~~~~~
  score = round(min(rating × exp_factor, 100))
"""

from __future__ import annotations

import math

from config.thresholds import (
    PerformanceTier,
    PERF_TIER_LABELS,
    PERF_MMR_MASTER_FLOOR,
    PERF_MMR_SPECOPS_FLOOR,
    PERF_MMR_ELITE_FLOOR,
    PERF_MMR_BONUS_MASTER,
    PERF_MMR_BONUS_SPECOPS,
    PERF_MMR_BONUS_ELITE,
    PERF_MMR_ELITE_SAT,
    ROLE_CARRY_MIN_KD,
    ROLE_CARRY_MIN_KD_HIGHRANK,
    ROLE_CARRY_MIN_KPG,
    ROLE_FRAGGER_MIN_KD,
    ROLE_FRAGGER_MIN_KD_HIGHRANK,
    ROLE_FRAGGER_MIN_KPG,
    ROLE_FRAGGER_RECENT_SEASONS,
    ROLE_SUPPORT_MIN_APG,
    ROLE_HIGH_VOLUME_MAX_KD,
    ROLE_HIGH_VOLUME_MIN_KPG,
    ROLE_SAVE_KING_MAX_DPG,
    ROLE_SAVE_KING_MIN_KDA,
)

# ── Calibration constants ─────────────────────────────────────────────────────
# Placed here (not thresholds.py) because they are implementation details of
# the scoring formula, not domain thresholds used elsewhere.

_KDA_MULT   = 37.0          # saturates at KDA  2.70  (elite ranked ceiling)
_KPG_MULT   = 5.0            # saturates at KPG 20.0   (avg player 11–15, elite ~20)
_APG_MULT   = 12.5           # saturates at APG  8.0   (avg player 0–4, elite ~8)
_WR_SMOOTH  = 20.0           # slope of smooth WR taper above/below 50 %
_EXP_SAT    = 101            # log10 denominator — saturates at M = 100


def calculate_performance_score(
    k: int,
    d: int,
    a: int,
    w: int,
    l: int,
    season_kdas: list[float],
    mmr: int = 0,
) -> int:
    """
    Return a 0–100 performance rating.

    Parameters
    ----------
    k, d, a     : lifetime ranked kills / deaths / assists
    w, l        : lifetime ranked wins / losses
    season_kdas : per-season KDA values used for consistency measurement
    mmr         : current ranked MMR — adds a bonus at Master (1700) and above
    """
    m = w + l
    if m == 0:
        return 0

    # ── Derived metrics ───────────────────────────────────────────────────────
    kda = (k + a) / max(d, 1)
    kpg = k / m
    apg = a / m
    wr  = w / m                          # 0.0–1.0

    # ── Component scores (each 0–100) ─────────────────────────────────────────
    kda_score = min(kda * _KDA_MULT, 100.0)
    kpg_score = min(kpg * _KPG_MULT, 100.0)
    apg_score = min(apg * _APG_MULT, 100.0)

    # Winrate: smooth linear taper — no hard thresholds, no score cliffs.
    # Above 50 % WR adds a proportional bonus; below 50 % subtracts one.
    wr_score = max(0.0, min(100.0, wr * 100.0 + _WR_SMOOTH * (wr - 0.5)))

    # Consistency: sample coefficient of variation across seasons.
    # Sample variance (÷ N−1) avoids systematic underestimation on small N.
    n_seasons = len(season_kdas)
    if n_seasons < 2:
        consistency_score = 50.0          # limited-history penalty, not neutral
    else:
        mean_kda = sum(season_kdas) / n_seasons
        if mean_kda <= 0.0:
            consistency_score = 0.0
        else:
            sample_var = sum((x - mean_kda) ** 2 for x in season_kdas) / (n_seasons - 1)
            cov = math.sqrt(sample_var) / mean_kda
            consistency_score = max(0.0, min(100.0, 100.0 * (1.0 - cov)))

    # ── Weighted sum ──────────────────────────────────────────────────────────
    rating = (
        0.35 * kda_score
        + 0.20 * wr_score
        + 0.15 * kpg_score
        + 0.15 * apg_score
        + 0.15 * consistency_score
    )

    # ── Experience factor ─────────────────────────────────────────────────────
    # Saturates at 100 matches. Log-scaled so early games have more impact.
    exp_factor = min(math.log10(m + 1) / math.log10(_EXP_SAT), 1.0)

    base = rating * exp_factor

    # MMR bonus — tiered, smooth within each rank band.
    # Master is included: ramps 0→3 across 1700–1800.
    if mmr >= PERF_MMR_ELITE_FLOOR:
        t = min((mmr - PERF_MMR_ELITE_FLOOR) / (PERF_MMR_ELITE_SAT - PERF_MMR_ELITE_FLOOR), 1.0)
        mmr_bonus = PERF_MMR_BONUS_SPECOPS + t * (PERF_MMR_BONUS_ELITE - PERF_MMR_BONUS_SPECOPS)
    elif mmr >= PERF_MMR_SPECOPS_FLOOR:
        t = (mmr - PERF_MMR_SPECOPS_FLOOR) / (PERF_MMR_ELITE_FLOOR - PERF_MMR_SPECOPS_FLOOR)
        mmr_bonus = PERF_MMR_BONUS_MASTER + t * (PERF_MMR_BONUS_SPECOPS - PERF_MMR_BONUS_MASTER)
    elif mmr >= PERF_MMR_MASTER_FLOOR:
        t = (mmr - PERF_MMR_MASTER_FLOOR) / (PERF_MMR_SPECOPS_FLOOR - PERF_MMR_MASTER_FLOOR)
        mmr_bonus = t * PERF_MMR_BONUS_MASTER
    else:
        mmr_bonus = 0.0

    return round(min(base + mmr_bonus, 100.0))


def classify_performance_tier(score: int) -> str:
    """Map a 0–100 performance score to a semantic tier label."""
    for tier in (PerformanceTier.ELITE, PerformanceTier.STRONG, PerformanceTier.DEVELOPING):
        if score >= tier:
            return PERF_TIER_LABELS[tier]
    return PERF_TIER_LABELS[PerformanceTier.WEAK]


def classify_player_role(
    k: int,
    d: int,
    a: int,
    m: int,
    season_kdas: list[float] | None = None,
    mmr: int = 0,
) -> str:
    """
    Classify player playstyle from aggregate ranked stats.

    Priority order (first match wins):
      Carry       — elite KD + very high KPG
      Fragger     — KD > 1.2 (overall or recent seasons) + above-avg KPG
      Support     — high assists per game
      High Volume — aggressive risk-taker: high KPG despite sub-1.0 KD
      Save King   — low deaths + high KDA (survival-focused)
      Solid Joe   — default
    """
    if m == 0:
        return "Solid Joe"

    kpg = k / m
    apg = a / m
    dpg = d / m
    kd  = k / max(d, 1)
    kda = (k + a) / max(d, 1)

    # Recent-seasons KD (last N seasons); falls back to overall KD.
    if season_kdas and len(season_kdas) >= 1:
        recent = season_kdas[-ROLE_FRAGGER_RECENT_SEASONS:]
        recent_kd = sum(recent) / len(recent)
    else:
        recent_kd = kd

    # Spec Ops and Elite players face tougher competition — lower KD thresholds.
    if mmr >= PERF_MMR_SPECOPS_FLOOR:
        carry_kd_min   = ROLE_CARRY_MIN_KD_HIGHRANK
        fragger_kd_min = ROLE_FRAGGER_MIN_KD_HIGHRANK
    else:
        carry_kd_min   = ROLE_CARRY_MIN_KD
        fragger_kd_min = ROLE_FRAGGER_MIN_KD

    if kd >= carry_kd_min and kpg >= ROLE_CARRY_MIN_KPG:
        return "Carry"
    if (kd >= fragger_kd_min or recent_kd >= fragger_kd_min) and kpg >= ROLE_FRAGGER_MIN_KPG:
        return "Fragger"
    if apg >= ROLE_SUPPORT_MIN_APG:
        return "Support"
    if kd < ROLE_HIGH_VOLUME_MAX_KD and kpg >= ROLE_HIGH_VOLUME_MIN_KPG:
        return "High Volume"
    if dpg < ROLE_SAVE_KING_MAX_DPG and kda >= ROLE_SAVE_KING_MIN_KDA:
        return "Save King"
    return "Solid Joe"


def generate_performance_reasoning(
    k: int,
    d: int,
    a: int,
    w: int,
    l: int,
    season_kdas: list[float],
) -> str:
    """Return a short human-readable explanation of the performance score."""
    m = w + l
    if m == 0:
        return "Limited data"

    kda = (k + a) / max(d, 1)
    kpg = k / m
    apg = a / m
    wr  = w / m

    n_seasons = len(season_kdas)
    if n_seasons >= 2:
        mean_kda = sum(season_kdas) / n_seasons
        if mean_kda > 0:
            sample_var = sum((x - mean_kda) ** 2 for x in season_kdas) / (n_seasons - 1)
            cov = math.sqrt(sample_var) / mean_kda
            consistency = max(0.0, min(100.0, 100.0 * (1.0 - cov)))
        else:
            consistency = 0.0
    else:
        consistency = None

    observations: list[str] = []

    if kda > 2.0:
        observations.append("insane KDA")
    elif kda > 1.5:
        observations.append("great KDA")
    elif kda > 1.2:
        observations.append("above-avg KDA")
    elif kda < 0.8:
        observations.append("low KDA")

    if kpg > 20:
        observations.append("high avg kills per game")
    elif kpg > 14:
        observations.append("good kills per game")

    if apg > 5:
        observations.append("high assist rate")

    if wr > 0.60:
        observations.append("strong win rate")
    elif wr < 0.40:
        observations.append("loses more than wins")

    if consistency is not None:
        if consistency > 80:
            observations.append("plays the same every season")
        elif consistency < 30:
            observations.append("inconsistent across seasons")

    if not observations:
        return "Average on all stats"

    result = ", ".join(observations[:3])
    return result[0].upper() + result[1:]
