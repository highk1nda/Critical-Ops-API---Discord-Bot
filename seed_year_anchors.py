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
