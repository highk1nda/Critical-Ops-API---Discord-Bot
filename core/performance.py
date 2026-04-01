"""
core/performance.py

Compute a 0–100 performance rating from aggregated ranked match statistics.

Design
------
The score prioritises individual impact over team outcome.

Components
~~~~~~~~~~
  35 %  KDA score          — combat efficiency  (K + A) / max(D, 1)
  25 %  Kills-per-game     — offensive output    K / M
  15 %  Assists-per-game   — team contribution   A / M
  15 %  Consistency        — seasonal stability  (1 - CoV of per-season KDA)
  10 %  Winrate            — team success        W / (W + L)  [limited weight]

Normalisation
~~~~~~~~~~~~~
  KDA_score  = min(KDA  * 25, 100)
  KPG_score  = min(KPG  * 10, 100)
  APG_score  = min(APG  *  8, 100)
  WR_score   = WR * 100  ±5 bonus/penalty at extremes

Consistency  = max(0, min(100, 100 * (1 - CoV)))
               where CoV = std(season_KDAs) / mean(season_KDAs)
               Defaults to 50 (neutral) if fewer than 2 seasons.

Experience factor
~~~~~~~~~~~~~~~~~
  exp_factor = min(log10(M + 1) / log10(51), 1.0)

  Saturates at M = 50 ranked matches.  Players below that threshold receive
  a proportionally lower score because their sample is less reliable.

Final score
~~~~~~~~~~~
  score = min(Rating * exp_factor, 100)  → rounded integer
"""

from __future__ import annotations

import math


def calculate_performance_score(
    k: int,
    d: int,
    a: int,
    w: int,
    l: int,
    season_kdas: list[float],
) -> int:
    """
    Return a 0 - 100 performance rating.

    Parameters
    ----------
    k, d, a     : lifetime ranked kills / deaths / assists
    w, l        : lifetime ranked wins / losses
    season_kdas : per-season KDA values used for consistency measurement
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
    kda_score = min(kda * 30.0, 100.0)
    kpg_score = min(kpg * 12.0, 100.0)
    apg_score = min(apg * 10.0, 100.0)

    # Winrate: base score plus a small bonus/penalty at clear thresholds
    wr_score = wr * 100.0
    if wr >= 0.60:
        wr_score = min(wr_score + 5.0, 100.0)   # dominant carry bonus
    elif wr < 0.40:
        wr_score = max(wr_score - 5.0,   0.0)   # consistent losing penalty

    # Consistency: coefficient of variation of per-season KDA.
    # CoV = 0  → perfectly stable  → 100
    # CoV = 1  → std equals mean   →   0
    # CoV > 1  → clamped to        →   0
    if len(season_kdas) < 2:
        consistency_score = 50.0             # neutral — not enough seasons
    else:
        mean_kda = sum(season_kdas) / len(season_kdas)
        if mean_kda <= 0.0:
            consistency_score = 0.0
        else:
            variance = sum((x - mean_kda) ** 2 for x in season_kdas) / len(season_kdas)
            cov = math.sqrt(variance) / mean_kda
            consistency_score = max(0.0, min(100.0, 100.0 * (1.0 - cov)))

    # ── Weighted rata in coing ───────────────────────────────────────────────────────
    rating = (
        0.35 * kda_score
        + 0.25 * kpg_score
        + 0.15 * apg_score
        + 0.15 * consistency_score
        + 0.10 * wr_score
    )

    # ── Experience factor ─────────────────────────────────────────────────────
    # Dampens scores for players with few ranked matches.
    # Reaches 1.0 at 25 matches; players with more are not penalised further.
    exp_factor = min(math.log10(m + 1) / math.log10(26), 1.0)

    return round(min(rating * exp_factor, 100.0))


def classify_performance_tier(score: int) -> str:
    """Map a 0 - 100 performance score to a semantic tier label."""
    if score >= 75: return "Elite"
    if score >= 50: return "Strong"
    if score >= 25: return "Developing"
    return "Weak"


def classify_player_role(k: int, d: int, a: int, m: int) -> str:
    """
    Classify player playstyle from aggregate ranked stats.

    Priority order (first match wins):
      Save king      — very low deaths per game + high KDA (survival + efficiency)
      Fragger     — high kills per game, kills heavily outpace assists
      Support     — assists are a significant fraction of total output
      All-Rounder — balanced or no dominant characteristic
    """
    if m == 0:
        return "All-Rounder"

    kpg = k / m
    apg = a / m
    dpg = d / m
    kda = (k + a) / max(d, 1)

    if dpg <= 5.0 and kda >= 1.8:
        return "Save king"
    if kpg >= 6.0 and kpg >= apg * 2.5:
        return "Fragger"
    if apg >= 1.5 and apg / max(kpg, 0.01) >= 0.35:
        return "Support"
    return "All-Rounder"
