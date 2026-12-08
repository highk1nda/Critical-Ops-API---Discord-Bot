"""
core/playtime.py

Estimates ranked playtime from Critical Ops career statistics.

Formula
───────
Ranked defuse is first-to-13 rounds. The number of rounds played per match
depends on how evenly the teams are matched — not linearly on winrate:

  avg_rounds = 13 + 10 × (1 − |2×WR − 1| ^ 0.5)

  WR = 50 % → 23 rounds  (evenly matched, games go the distance)
  WR = 0 % or 100 % → 13 rounds  (one-sided stomp, ends fast)

Match time = avg_rounds × ROUND_MIN + MATCH_OVERHEAD_MIN
  ROUND_MIN          = 2:10  (defuse round cap)
  MATCH_OVERHEAD_MIN = 2:00  (loading + halftime + scoreboard)

Only ranked data is used. Casual and custom game counts are not estimated
because their per-match duration is untrackable (TDM/defuse mix, custom rules).
"""

from __future__ import annotations

from config.thresholds import (
    PLAYTIME_ROUND_MIN,
    PLAYTIME_MATCH_OVERHEAD_MIN,
    PLAYTIME_DEFAULT_QUEUE_MIN,
    PLAYTIME_CONFIDENCE_LOW,
    PLAYTIME_CONFIDENCE_HIGH,
)


def estimate_playtime(
    ranked_games:   int,
    ranked_winrate: float,           # 0.0 – 1.0
    queue_time_min: float = PLAYTIME_DEFAULT_QUEUE_MIN,
) -> dict:
    """
    Estimate ranked playtime from game count and winrate.

    Parameters
    ----------
    ranked_games    : total ranked games played (wins + losses)
    ranked_winrate  : ranked wins / total games, range 0.0–1.0
    queue_time_min  : avg queue wait added per match (default 0.0)

    Returns
    -------
    dict
        ranked_hrs      float   — point estimate in hours
        total_hrs       float   — same as ranked_hrs (kept for compatibility)
        total_low_hrs   float   — total × 0.90  (−10 % bound)
        total_high_hrs  float   — total × 1.10  (+10 % bound)
        ranked_games    int
        ranked_avg_min  float   — estimated average match duration in minutes
        avg_rounds      float   — estimated average rounds per match
    """
    if ranked_games == 0:
        return {
            "ranked_hrs":     0.0,
            "total_hrs":      0.0,
            "total_low_hrs":  0.0,
            "total_high_hrs": 0.0,
            "ranked_games":   0,
            "ranked_avg_min": 0.0,
            "avg_rounds":     0.0,
        }

    wr = max(0.0, min(1.0, ranked_winrate))

    # Symmetric parabolic curve: peak at WR=0.5 (23 rounds), floor at 0/100% (13 rounds)
    avg_rounds     = 13.0 + 10.0 * (1.0 - abs(2.0 * wr - 1.0) ** 0.5)
    ranked_avg_min = avg_rounds * PLAYTIME_ROUND_MIN + PLAYTIME_MATCH_OVERHEAD_MIN + queue_time_min
    ranked_hrs     = ranked_games * ranked_avg_min / 60.0

    return {
        "ranked_hrs":     round(ranked_hrs,     1),
        "total_hrs":      round(ranked_hrs,     1),
        "total_low_hrs":  round(ranked_hrs * PLAYTIME_CONFIDENCE_LOW,  1),
        "total_high_hrs": round(ranked_hrs * PLAYTIME_CONFIDENCE_HIGH, 1),
        "ranked_games":   ranked_games,
        "ranked_avg_min": round(ranked_avg_min, 2),
        "avg_rounds":     round(avg_rounds,     1),
    }


def playtime_embed_fields(result: dict, ranked_winrate: float) -> list[tuple[str, str]]:
    """
    Return ranked playtime as (name, value) embed field pairs.
    ranked_winrate should be in 0.0–1.0 range.
    """
    total   = result["total_hrs"]
    low     = result["total_low_hrs"]
    high    = result["total_high_hrs"]
    r_games = result["ranked_games"]
    avg_min = result["ranked_avg_min"]
    rounds  = result["avg_rounds"]
    wr_pct  = round(ranked_winrate * 100)

    return [
        (
            "⏱ Estimated Playtime (Ranked)",
            f"~**{total:,} hrs**  *(±25%,  {low:,}–{high:,} hrs)*\n"
            f"{r_games:,} games · ~{avg_min:.0f} min/game · {rounds:.0f} avg rounds · {wr_pct}% WR",
        ),
    ]


# ── Convenience: build from raw API seasonal_stats ───────────────────────────

def aggregate_seasons(seasonal_stats: list[dict]) -> dict:
    """Sum k/d/a/w/l across all seasons per mode from the raw API response."""
    result = {
        "ranked_kills":   0, "ranked_deaths":  0, "ranked_assists": 0,
        "ranked_wins":    0, "ranked_losses":  0,
        "casual_kills":   0, "casual_deaths":  0, "casual_assists": 0,
        "casual_wins":    0, "casual_losses":  0,
        "custom_kills":   0, "custom_deaths":  0, "custom_assists": 0,
    }
    for season in seasonal_stats:
        for mode, prefix in (("ranked", "ranked"), ("casual", "casual"), ("custom", "custom")):
            m = season.get(mode, {})
            result[f"{prefix}_kills"]   += m.get("k", 0)
            result[f"{prefix}_deaths"]  += m.get("d", 0)
            result[f"{prefix}_assists"] += m.get("a", 0)
            if mode != "custom":
                result[f"{prefix}_wins"]   += m.get("w", 0)
                result[f"{prefix}_losses"] += m.get("l", 0)
    return result
