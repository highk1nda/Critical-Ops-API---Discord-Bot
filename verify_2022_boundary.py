import asyncio
import aiohttp
from dotenv import load_dotenv
load_dotenv()

from core.api import ProfileApiClient
from config.season_timeline import season_year

CHECKS = [
    ("2022 floor (215M)", "id",   215_234_432),
    ("2023 floor (218M)", "id",   218_291_751),
    ("2021 ceil (197M)",  "id",   197_239_347),
    ("delayu_kotlety",    "name", "delayu_kotlety"),
    ("-K11",              "name", "-K11"),
]

async def main():
    async with aiohttp.ClientSession() as s:
        api = ProfileApiClient(s)
        print(f"{'Label':<25} {'Player ID':>13}  {'IGN':<22} {'1st season':>10}  {'Year'}")
        print("-" * 85)
        for label, kind, val in CHECKS:
            raw = await api.fetch_profile_by_id(val) if kind == "id" else await api.fetch_profile(val)
            if not raw:
                print(f"{label:<25} {'?':>13}  NOT FOUND")
                continue
            bi  = raw.get("basicInfo", {})
            pid = bi.get("userID", "?")
            ign = bi.get("name", "?")

            # derive first_season from seasonal_stats (earliest season with any kills)
            fs = None
            for s in raw.get("stats", {}).get("seasonal_stats", []):
                r, c = s.get("ranked", {}), s.get("casual", {})
                cu   = s.get("custom", {})
                cl   = s.get("custom_lobbies", {})
                if r.get("k", 0) + c.get("k", 0) + cu.get("k", 0) + cl.get("k", 0) > 0:
                    sn = s["season"]
                    if fs is None or sn < fs:
                        fs = sn

            yr  = season_year(fs) if isinstance(fs, int) else "?"
            print(f"{label:<25} {str(pid):>13}  {ign:<22} {str(fs or '?'):>10}  {yr}")

asyncio.run(main())
