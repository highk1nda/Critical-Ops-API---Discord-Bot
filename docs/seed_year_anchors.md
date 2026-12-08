# Task: Seed Year Anchors to Supabase

## What & Why
The `year_anchors` Supabase table needs to be populated with the hardcoded boundary data from `core/account_year.py` (`_SEED_THRESHOLDS` + `_SEED_BOUNDARY_GAPS`). On bot startup, `calibrate_from_anchors()` replaces the in-memory fallback with DB data — so the table needs to be seeded first.

Run standalone, no bot/Discord startup required.

---

## Implementation

Create `seed_year_anchors.py` at the project root:

```python
from dotenv import load_dotenv
load_dotenv()

from core.account_year import _SEED_THRESHOLDS, _SEED_BOUNDARY_GAPS
from db.store import upsert_year_anchor

entries: list[tuple[int, str, int]] = []

for player_id, year in _SEED_THRESHOLDS:
    if year is not None and player_id > 0:
        entries.append((player_id, f"seed:floor:{year}", year))

for year, highest_id, _next_floor, _next_year in _SEED_BOUNDARY_GAPS:
    entries.append((highest_id, f"seed:ceil:{year}", year))

# deduplicate by player_id (floor takes precedence)
seen: set[int] = set()
unique: list[tuple[int, str, int]] = []
for pid, ign, yr in entries:
    if pid not in seen:
        seen.add(pid)
        unique.append((pid, ign, yr))

unique.sort(key=lambda x: x[0])

print(f"Seeding {len(unique)} year anchors...")
for pid, ign, yr in unique:
    ok = upsert_year_anchor(pid, ign, yr, source="manual")
    print(f"  {'OK  ' if ok else 'FAIL'} | {pid:>12,} | {ign:<20} | {yr}")

print("Done.")
```

Run with:
```
python seed_year_anchors.py
```

---

## Data seeded (~17 rows)

**Floor IDs** (from `_SEED_THRESHOLDS` — minimum player_id per year):

| player_id | year |
|---|---|
| 870,351 | 2016 |
| 22,109,347 | 2017 |
| 76,853,304 | 2018 |
| 144,770,418 | 2019 |
| 160,390,089 | 2020 |
| 185,559,179 | 2021 |
| 215,234,432 | 2022 |
| 218,291,751 | 2023 |
| 241,175,941 | 2024 |
| 250,811,230 | 2025 |
| 254,822,841 | 2026 |

**Ceiling IDs** (from `_SEED_BOUNDARY_GAPS` — highest confirmed per year, deduped):

| player_id | year |
|---|---|
| 7,785,033 | 2016 |
| 69,919,649 | 2017 |
| 157,263,660 | 2019 |
| 197,239,347 | 2021 |
| 238,216,611 | 2023 |
| 245,029,719 | 2024 |

IGN field uses `seed:floor:YYYY` / `seed:ceil:YYYY` labels — only `player_id` + `confirmed_year` matter for `calibrate_from_anchors()`.

---

## Verification
1. Run the script — all rows print `OK`
2. Supabase Table Editor → `year_anchors` shows ~17 rows
3. Start the bot — logs `Year anchors loaded: 17`
