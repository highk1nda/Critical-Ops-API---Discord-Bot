"""
Stress test for image generation (simulates the /syr render path).

Usage:
    python stress_test.py                  # 20 requests, 4 workers
    python stress_test.py -n 100 -w 8      # 100 requests, 8 workers
    python stress_test.py -n 50 -w 4 --theme soft
"""
import asyncio
import argparse
import io
import time
import statistics

from utils.executor import render_image_async
from rendering.stats_card import render_stats_card

MOCK_DATA = {
    "username":         "StressPlayer",
    "clan":             "TEST",
    "clan_tag":         "TST",
    "clan_role":        "member",
    "player_id":        123456789,
    "is_developer":     False,
    "is_banned":        False,
    "rank":             5,
    "mmr":              4200,
    "current_season":   18,
    "creation_year":    2021,
    "performance_score": 74,
    "performance_tier": "Skilled",
    "player_role":      "Fragger",
    "theme":            "green",
    "current": {
        "kills": 1800, "deaths": 900, "assists": 300,
        "wins": 220, "losses": 180, "kd": 2.0,
        "winrate": 55.0, "games": 400, "avg_kpg": 4.5,
    },
    "ranked": {
        "kills": 12000, "deaths": 6500, "assists": 2100,
        "wins": 1400, "losses": 1100, "kd": 1.85,
        "winrate": 56.0, "total_games": 2500, "avg_kpg": 4.8,
    },
    "non_ranked": {"kills": 5000, "deaths": 3000, "kd": 1.67},
    "casual":     {"kills": 3000, "deaths": 1800, "assists": 700, "wins": 600, "losses": 500, "kd": 1.67},
    "custom":     {"kills": 2000, "deaths": 1200, "assists": 400, "kd": 1.67},
    "most_played_season": {"season": 16, "percentage": 28.4},
    "seasonal_data": [
        {"season": 14, "kd": 1.6, "games": 300},
        {"season": 15, "kd": 1.75, "games": 420},
        {"season": 16, "kd": 1.9, "games": 710},
        {"season": 17, "kd": 2.05, "games": 580},
        {"season": 18, "kd": 2.1, "games": 400},
    ],
    "playtime": {"hours": 480, "label": "~480 h"},
    "smurf_score": 12.5,
}


async def run(n: int, theme: str) -> float:
    data = {**MOCK_DATA, "theme": theme}
    t0 = time.perf_counter()
    image = await render_image_async(render_stats_card, data)
    elapsed = time.perf_counter() - t0

    buf = io.BytesIO()
    image.save(buf, "PNG", optimize=True)
    size_kb = buf.tell() / 1024

    return elapsed, size_kb


async def main(n: int, workers: int, theme: str) -> None:
    print(f"Stress test: {n} renders, {workers} concurrent workers, theme={theme}\n")

    sem = asyncio.Semaphore(workers)

    async def bounded(i: int):
        async with sem:
            elapsed, size_kb = await run(i, theme)
            print(f"  [{i+1:>4}/{n}]  {elapsed*1000:6.1f} ms   {size_kb:6.1f} KB")
            return elapsed

    t_start = time.perf_counter()
    times = await asyncio.gather(*[bounded(i) for i in range(n)])
    total = time.perf_counter() - t_start

    print(f"\n{'─'*45}")
    print(f"  Total time   : {total:.2f}s")
    print(f"  Throughput   : {n/total:.1f} renders/s")
    print(f"  Latency avg  : {statistics.mean(times)*1000:.1f} ms")
    print(f"  Latency p50  : {statistics.median(times)*1000:.1f} ms")
    print(f"  Latency p95  : {sorted(times)[int(n*0.95)-1]*1000:.1f} ms")
    print(f"  Latency max  : {max(times)*1000:.1f} ms")


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("-n", type=int, default=20,    help="number of renders (default 20)")
    parser.add_argument("-w", type=int, default=4,     help="concurrent workers (default 4)")
    parser.add_argument("--theme", default="green",    help="green | soft (default green)")
    args = parser.parse_args()

    asyncio.run(main(args.n, args.w, args.theme))
