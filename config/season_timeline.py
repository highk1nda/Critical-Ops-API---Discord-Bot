"""
config/season_timeline.py

C-Ops season start dates and year mapping.

Known anchors:
  S7  = 2022-05-31  (confirmed)
  S14 = 2024-12-03  (confirmed)
  S15 = 2025-05-01  (approximate)
  S16 = 2025-10-08  (confirmed)
  S17 = 2026-04-01  (approximate)

S8–S13 are linearly interpolated between S7 and S14
(917 days / 7 gaps ≈ 131 days per season).
"""

from __future__ import annotations

from datetime import date, timedelta

# Seasons known / confirmed
_KNOWN: dict[int, date] = {
    7:  date(2022, 5, 31),
    14: date(2024, 12, 3),
    15: date(2025, 5, 1),
    16: date(2025, 10, 8),
    17: date(2026, 4, 1),
}

_INTERP_STEP = (_KNOWN[14] - _KNOWN[7]).days // (14 - 7)   # ≈ 131 days


def season_start_date(season: int) -> date | None:
    """Return the approximate start date of a given season, or None if unknown."""
    if season in _KNOWN:
        return _KNOWN[season]
    if 7 <= season <= 17:
        return _KNOWN[7] + timedelta(days=_INTERP_STEP * (season - 7))
    return None


def season_year(season: int) -> int | None:
    """Return the calendar year in which a season started, or None if unknown."""
    d = season_start_date(season)
    return d.year if d else None


# Precomputed season→year table for the range we care about.
# Seasons 7–8 started in 2022, 9–11 in 2023, 12–14 in 2024, 15–16 in 2025, 17+ in 2026.
SEASON_YEAR: dict[int, int] = {
    s: season_year(s)  # type: ignore[misc]
    for s in range(7, 18)
    if season_year(s) is not None
}

# Seasons that definitively belong to each year (both started AND ended within that year,
# or started within that year and the next season also started in the same year).
# Use season_year() for anything more precise.
YEAR_SEASONS: dict[int, list[int]] = {}
for _s, _y in SEASON_YEAR.items():
    YEAR_SEASONS.setdefault(_y, []).append(_s)
