"""
core/account_year.py

Estimates a C-Ops account's registration year from its user ID.
IDs are sequential registration counters — year is inferred by range lookup
against confirmed boundary accounts collected from known players.
"""

# ---------------------------------------------------------------------------
# Threshold table
# Each entry: (min_id_inclusive, year)
# The lookup returns the year of the highest matching floor.
# ---------------------------------------------------------------------------

_YEAR_THRESHOLDS: list[tuple[int, int]] = [
    (0,             None),   # below 870K — pre-2016 / unknown (2015 early access?)
    (870_351,       2016),   # confirmed: Metodi, OPS, Kir, Arxana, Flawzy
    (22_109_347,    2017),   # confirmed: no superstar, Safari, itsmynoi, kartell, MeisterZ
    (76_853_304,    2018),   # confirmed: Use Code Falcum
    (144_770_418,   2019),   # confirmed: joyo, unknown(147M), Tappi
    (160_390_089,   2020),   # confirmed: Fall
    (185_559_179,   2021),   # confirmed: Malik, unknown(193M), Lactoz, Ging
    (215_234_432,   2022),   # confirmed: unknown(215M)
    (218_291_751,   2023),   # confirmed: delayu_kotlety, -K11
    (241_175_941,   2024),   # confirmed: yobnuti, Introvert
]

# Floors that are directly confirmed by a known account.
_CONFIRMED_FLOORS: set[int] = {
    870_351,
    22_109_347,
    76_853_304,
    144_770_418,
    160_390_089,
    185_559_179,
    215_234_432,
    218_291_751,
    241_175_941,
}

# Known boundary gaps (highest confirmed ID for year N, lowest for year N+1).
# Used to compute how close an ID sits to an uncertain boundary.
_BOUNDARY_GAPS: list[tuple[int, int, int, int]] = [
    # (year, highest_confirmed_in_year, next_year_floor, next_year)
    (2016, 7_785_033,   22_109_347,  2017),
    (2017, 69_919_649,  76_853_304,  2018),
    (2018, 76_853_304,  144_770_418, 2019),  # only one 2018 point known
    (2019, 157_263_660, 160_390_089, 2020),
    (2020, 160_390_089, 185_559_179, 2021),  # only one 2020 point known
    (2021, 197_239_347, 215_234_432, 2022),
    (2022, 215_234_432, 218_291_751, 2023),
    (2023, 238_216_611, 241_175_941, 2024),
]


# ---------------------------------------------------------------------------
# Core lookup
# ---------------------------------------------------------------------------

def estimate_creation_year(user_id: int) -> int | None:
    """
    Estimate the registration year of a C-Ops account from its user ID.
    Returns None for IDs below the earliest known threshold (pre-2016).
    """
    year = None
    for min_id, y in _YEAR_THRESHOLDS:
        if user_id >= min_id:
            year = y
        else:
            break
    return year


def is_floor_confirmed(user_id: int) -> bool:
    """
    True if the user_id's year bracket starts from a directly confirmed floor.
    False means the year is inferred (sandwiched between two confirmed points).
    """
    last = None
    for min_id, _ in _YEAR_THRESHOLDS:
        if user_id >= min_id:
            last = min_id
    return last in _CONFIRMED_FLOORS


def boundary_confidence(user_id: int) -> str:
    """
    Returns a confidence label based on how close the ID sits to an uncertain
    year boundary.

    Returns one of:
      "exact"    — ID matches a known confirmed account exactly
      "high"     — ID is far from any boundary gap (safe zone)
      "medium"   — ID is within the boundary gap but closer to the confirmed side
      "low"      — ID is deep inside a boundary gap (genuinely ambiguous)
      "unknown"  — ID is below all known thresholds (pre-2016)
    """
    year = estimate_creation_year(user_id)
    if year is None:
        return "unknown"

    for min_id, _ in _YEAR_THRESHOLDS:
        if user_id == min_id:
            return "exact"

    for gap_year, highest_in_year, next_floor, _ in _BOUNDARY_GAPS:
        if gap_year == year:
            gap_size = next_floor - highest_in_year
            if user_id > highest_in_year:
                position = user_id - highest_in_year
                return "low" if position > gap_size * 0.5 else "medium"
            else:
                distance = highest_in_year - user_id
                return "high" if distance > 5_000_000 else "medium"

    return "high"


# ---------------------------------------------------------------------------
# Display helpers
# ---------------------------------------------------------------------------

def format_year(user_id: int) -> str:
    """
    Returns a display string for the estimated year.
    Prefix '~' indicates the ID falls inside a boundary gap (ambiguous).
    Returns 'Unknown' for pre-2016 accounts.

    Examples:
      340_000_000 → '2024'
      8_000_000   → '~2016'
      870_351     → '2016'
    """
    year = estimate_creation_year(user_id)
    if year is None:
        return "Unknown"
    confidence = boundary_confidence(user_id)
    prefix = "~" if confidence in ("low", "medium") else ""
    return f"{prefix}{year}"


def year_range(user_id: int) -> str:
    """
    For IDs inside a boundary gap, returns a 'YYYY–YYYY' range string.
    For unambiguous IDs, returns the single year as a string.
    Returns 'Unknown' for pre-2016 accounts.

    Examples:
      8_000_000  → '2016–2017'
      55_089_585 → '2017'
    """
    year = estimate_creation_year(user_id)
    if year is None:
        return "Unknown"

    confidence = boundary_confidence(user_id)
    if confidence not in ("low", "medium"):
        return str(year)

    for gap_year, highest_in_year, _, next_year in _BOUNDARY_GAPS:
        if gap_year == year and user_id > highest_in_year:
            return f"{year}–{next_year}"

    return str(year)


# ---------------------------------------------------------------------------
# Full result
# ---------------------------------------------------------------------------

def analyze(user_id: int) -> dict:
    """
    Returns a dict with all derived year information for a given user ID.

    Keys:
      year        — int or None
      confidence  — 'exact' | 'high' | 'medium' | 'low' | 'unknown'
      display     — short display string e.g. '2017' or '~2016'
      range       — year range string e.g. '2016–2017' or '2017'
      confirmed   — bool, True if the bracket floor is directly confirmed
    """
    return {
        "year":       estimate_creation_year(user_id),
        "confidence": boundary_confidence(user_id),
        "display":    format_year(user_id),
        "range":      year_range(user_id),
        "confirmed":  is_floor_confirmed(user_id),
    }
