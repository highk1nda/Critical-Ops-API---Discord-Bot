"""
core/account_year.py

Estimates a C-Ops account's registration year from its user ID.
IDs are sequential registration counters — year is inferred by range lookup
against confirmed boundary accounts collected from known players.

The threshold and boundary-gap tables are seeded from hardcoded defaults at
import time.  Call calibrate_from_anchors() at startup to replace them with
live data pulled from the year_anchors Supabase table.  Every new anchor
automatically tightens the gaps — no code changes required.
"""

# ---------------------------------------------------------------------------
# Hardcoded seed data  (used as fallback when DB is unavailable)
# ---------------------------------------------------------------------------

_SEED_THRESHOLDS: list[tuple[int, int | None]] = [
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
    (250_811_230,   2025),   # provisional: Haha — first_season=15 (May 2025), highest ID above confirmed-2024 cluster with no s13/14 activity; replace with confirmed anchor when available
    (254_822_841,   2026),   # confirmed: itsmynoiyt (April 2026)
]

_SEED_CONFIRMED_FLOORS: set[int] = {
    870_351,
    22_109_347,
    76_853_304,
    144_770_418,
    160_390_089,
    185_559_179,
    215_234_432,
    218_291_751,
    241_175_941,
    254_822_841,
}

# (year, highest_confirmed_in_year, next_year_floor, next_year)
_SEED_BOUNDARY_GAPS: list[tuple[int, int, int, int]] = [
    (2016, 7_785_033,   22_109_347,  2017),
    (2017, 69_919_649,  76_853_304,  2018),
    (2018, 76_853_304,  144_770_418, 2019),  # only one 2018 point known
    (2019, 157_263_660, 160_390_089, 2020),
    (2020, 160_390_089, 185_559_179, 2021),  # only one 2020 point known
    (2021, 197_239_347, 215_234_432, 2022),
    (2022, 215_234_432, 218_291_751, 2023),
    (2023, 238_216_611, 241_175_941, 2024),
    (2024, 245_029_719, 250_811_230, 2025),  # highest confirmed 2024=fdsf (first_season=13, pre-Dec2024); provisional 2025 floor=Haha
    (2025, 250_811_230, 254_822_841, 2026),  # provisional 2025 range; IDs 252M–254M may still be 2025 but midpoint resolves to 2026
]

# ---------------------------------------------------------------------------
# Active tables — replaced at runtime by calibrate_from_anchors()
# ---------------------------------------------------------------------------

_YEAR_THRESHOLDS: list[tuple[int, int | None]] = list(_SEED_THRESHOLDS)
_CONFIRMED_FLOORS: set[int]                    = set(_SEED_CONFIRMED_FLOORS)
_BOUNDARY_GAPS: list[tuple[int, int, int, int]] = list(_SEED_BOUNDARY_GAPS)


# ---------------------------------------------------------------------------
# Dynamic calibration
# ---------------------------------------------------------------------------

def calibrate_from_anchors(anchors: list[dict]) -> None:
    """
    Rebuild the active threshold and boundary-gap tables from DB anchor rows.

    Each dict in `anchors` must have:
      player_id      int  — the C-Ops user ID
      confirmed_year int  — the year the account was registered

    With only one anchor per year the floor is established; with multiple
    anchors the upper bound of each year's gap is pushed higher, reducing
    the uncertain zone for neighbouring players.

    Falls back silently to the seed tables if anchors is empty or malformed.
    """
    global _YEAR_THRESHOLDS, _CONFIRMED_FLOORS, _BOUNDARY_GAPS

    if not anchors:
        return

    by_year: dict[int, list[int]] = {}
    for a in anchors:
        try:
            yr  = int(a["confirmed_year"])
            pid = int(a["player_id"])
            by_year.setdefault(yr, []).append(pid)
        except (KeyError, TypeError, ValueError):
            continue

    if not by_year:
        return

    sorted_years = sorted(by_year.keys())

    # Floor of each year = lowest anchor in that year
    new_thresholds: list[tuple[int, int | None]] = [(0, None)]
    new_floors: set[int] = set()
    for year in sorted_years:
        floor_id = min(by_year[year])
        new_thresholds.append((floor_id, year))
        new_floors.add(floor_id)

    # Boundary gaps: between the highest anchor of year N and the floor of N+1
    new_gaps: list[tuple[int, int, int, int]] = []
    for i, year in enumerate(sorted_years):
        highest = max(by_year[year])
        if i + 1 < len(sorted_years):
            next_year  = sorted_years[i + 1]
            next_floor = min(by_year[next_year])
            if highest < next_floor:
                new_gaps.append((year, highest, next_floor, next_year))

    _YEAR_THRESHOLDS = new_thresholds
    _CONFIRMED_FLOORS = new_floors
    _BOUNDARY_GAPS = new_gaps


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
                # ID is above the highest confirmed point — genuinely in the gap
                position = user_id - highest_in_year
                return "low" if position > gap_size * 0.5 else "medium"
            else:
                # ID is below the highest confirmed point — sandwiched between two
                # confirmed anchors, so the year is certain regardless of proximity
                return "high"

    return "high"


# ---------------------------------------------------------------------------
# Display helpers
# ---------------------------------------------------------------------------

def definite_year(user_id: int) -> int | None:
    """
    Always returns a single year (or None for pre-2016 accounts).

    For IDs inside a boundary gap the midpoint of the gap is used as the
    split: IDs in the lower half stay with the current year; IDs in the
    upper half are promoted to the next year.  This is still an estimate
    for gap IDs but it commits to one answer rather than a range.
    """
    year = estimate_creation_year(user_id)
    if year is None:
        return None

    for gap_year, highest_in_year, next_floor, next_year in _BOUNDARY_GAPS:
        if gap_year == year and user_id > highest_in_year:
            midpoint = (highest_in_year + next_floor) // 2
            return next_year if user_id >= midpoint else year

    return year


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
    year = definite_year(user_id)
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
    Kept for internal/debug use; display code should use definite_year().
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
# Season-based refinement
# ---------------------------------------------------------------------------

def refine_year_with_season(user_id: int, first_season: int) -> dict | None:
    """
    Cross-check the ID-based year estimate against the player's first active season.

    Returns a dict with refined info, or None if first_season adds no new information.

    Returned dict keys:
      year        — corrected int year
      confidence  — updated confidence string
      anchor      — dict | None; non-None means caller should upsert this as a year anchor

    Logic:
      - first_season gives us the EARLIEST the player could have first played.
      - It does NOT prove they registered in that season (inactive accounts may have
        registered much earlier and only played later).
      - HOWEVER: if season_year(first_season) < id_year, that is a contradiction —
        you cannot get kills in a season that started before you registered.
        This means our ID boundary table is wrong; trust the season year instead.
      - If the ID is in a boundary gap and season_year(first_season) matches one
        candidate year, we can resolve the ambiguity without a full contradiction.
    """
    from config.season_timeline import season_year

    sy = season_year(first_season)
    if sy is None:
        return None

    id_year = estimate_creation_year(user_id)
    if id_year is None:
        return None

    # ── Full contradiction: season started before our ID-based year ────────────
    if sy < id_year:
        # Player got kills in `sy` but ID table puts them in `id_year` > sy.
        # Impossible — they must have registered in `sy` (or earlier, but IDs say
        # this bracket starts after `sy-1` ended, so `sy` is the right answer).
        return {
            "year":       sy,
            "confidence": "high",   # season anchor is a direct observation
            "anchor":     {
                "player_id": user_id,
                "year":      sy,
                "source":    "season_inference",
            },
        }

    # ── Gap disambiguation: ID is in an uncertain zone ─────────────────────────
    conf = boundary_confidence(user_id)
    if conf in ("medium", "low"):
        # The midpoint heuristic in definite_year() assigned one year;
        # if first_season confirms that same year, upgrade to high confidence.
        dy = definite_year(user_id)
        if dy is not None and sy == dy:
            return {
                "year":       dy,
                "confidence": "high",
                "anchor":     None,   # confirms existing estimate, no boundary push needed
            }
        # If sy > dy (inactive account in a gap), midpoint result is still best.

    return None  # first_season adds nothing new


# ---------------------------------------------------------------------------
# Full result
# ---------------------------------------------------------------------------

def analyze(user_id: int, first_season: int | None = None) -> dict:
    """
    Returns a dict with all derived year information for a given user ID.

    Keys:
      year           — int or None  (floor year from threshold table)
      definite       — int or None  (midpoint-resolved single year, refined by season)
      confidence     — 'exact' | 'high' | 'medium' | 'low' | 'unknown'
      display        — short display string e.g. '2017' or '~2017'
      range          — year range string e.g. '2016–2017' or '2017'
      confirmed      — bool, True if the bracket floor is directly confirmed
      anchor_trigger — dict | None; non-None means the caller should upsert a year anchor
    """
    base = {
        "year":           estimate_creation_year(user_id),
        "definite":       definite_year(user_id),
        "confidence":     boundary_confidence(user_id),
        "display":        format_year(user_id),
        "range":          year_range(user_id),
        "confirmed":      is_floor_confirmed(user_id),
        "anchor_trigger": None,
    }

    if first_season is not None:
        refined = refine_year_with_season(user_id, first_season)
        if refined:
            base["definite"]       = refined["year"]
            base["confidence"]     = refined["confidence"]
            base["anchor_trigger"] = refined["anchor"]
            if refined["confidence"] == "high":
                prefix = "" if refined["anchor"] else ""
                base["display"] = str(refined["year"])

    return base
