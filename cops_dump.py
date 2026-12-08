"""
Dump EVERYTHING the C-Ops public API v2 returns for one player, raw + a report.

Usage (from your bot folder, where .env has COPS_API_KEY):
    python cops_dump.py Kir
    python cops_dump.py Kir --env C:\\path\\to\\.env --boards     # also scan leaderboards (slow)

Output: ./dump_<name>/  -> raw_*.json for every call + report.md
Stdlib only, no installs needed.
"""
import argparse, json, os, sys, time, urllib.parse, urllib.request, urllib.error
from collections import Counter, defaultdict
from datetime import datetime, timezone

BASE = "https://latest.prod.copsapi.criticalforce.fi/api/public/v2"

# Fields the official openapi.json documents for /profile. Anything else = undocumented/"hidden".
DOC_PROFILE = {
    "basic_info", "basic_info.user_id", "basic_info.name", "basic_info.user_type", "basic_info.icon_id",
    "basic_info.player_level", "basic_info.player_level.level", "basic_info.player_level.current_xp",
    "basic_info.player_level.next_level_xp", "basic_info.last_seen_time",
    "account_age", "blocked_friend_requests", "blocked_clan_requests", "party_invite_permissions",
    "ban", "ban.type", "ban.reason", "ban.days_left",
    "stats", "stats.seasonal_stats", "stats.seasonal_stats[].season",
    *(f"stats.seasonal_stats[].{m}{s}" for m in ("ranked", "casual", "custom") for s in ("", ".k", ".d", ".a", ".w", ".l")),
    "stats.ranked", *(f"stats.ranked.{f}" for f in ("placement_matches_left", "wins", "losses", "highest_rank", "mmr", "global_position", "rank")),
    "stats.leaderboard_data", "stats.leaderboard_data.position", "stats.leaderboard_data.score",
    "clan", "clan.basic_info", "clan.basic_info.id", "clan.basic_info.name", "clan.basic_info.tag",
    "clan.basic_info.emblem_id", "clan.member_rank", "clan.joined",
}
BOARDS = ["mmr", "kills", "deaths", "assists", "matches", "wins", "losses", "xp", "mvp"]


def load_key(env_path):
    if os.getenv("COPS_API_KEY"):
        return os.environ["COPS_API_KEY"]
    cands = [env_path] if env_path else [".env", "../.env", "server/.env"]
    for p in cands:
        if p and os.path.exists(p):
            for line in open(p, encoding="utf-8"):
                if line.strip().startswith("COPS_API_KEY"):
                    return line.split("=", 1)[1].strip().strip('"').strip("'")
    sys.exit("COPS_API_KEY not found. Run from the bot folder or pass --env path/to/.env")


class Api:
    def __init__(self, key, out):
        self.h = {"Authorization": f"Bearer {key}", "User-Agent": "SyrnykDump/1.0"}
        self.out, self.calls, self.last = out, 0, 0.0

    def get(self, path, params, save_as):
        # 60 req/min limit -> keep ~1.1s between calls
        wait = 1.1 - (time.time() - self.last)
        if wait > 0:
            time.sleep(wait)
        url = f"{BASE}{path}?{urllib.parse.urlencode(params)}"
        for attempt in range(3):
            self.last = time.time(); self.calls += 1
            try:
                with urllib.request.urlopen(urllib.request.Request(url, headers=self.h), timeout=20) as r:
                    status, body = r.status, r.read().decode()
                    headers = dict(r.headers)
            except urllib.error.HTTPError as e:
                status, body, headers = e.code, e.read().decode(errors="replace"), dict(e.headers)
                if status == 429 and attempt < 2:
                    time.sleep(int(headers.get("Retry-After", 30))); continue
            except Exception as e:
                status, body, headers = 0, str(e), {}
            break
        try:
            data = json.loads(body)
        except Exception:
            data = body
        with open(os.path.join(self.out, f"raw_{save_as}.json"), "w", encoding="utf-8") as f:
            json.dump({"url": url, "status": status, "headers": headers, "data": data}, f, indent=2, ensure_ascii=False)
        print(f"  [{status}] {path} {params}")
        return status, data, headers


def paths(obj, prefix=""):
    """All key paths in a JSON object (lists collapsed to [])."""
    out = {}
    if isinstance(obj, dict):
        for k, v in obj.items():
            p = f"{prefix}.{k}" if prefix else k
            out[p] = v
            out.update(paths(v, p))
    elif isinstance(obj, list):
        for v in obj:
            out.update(paths(v, prefix + "[]"))
    return out


def find_rows(obj, uid):
    """Every dict anywhere in obj that belongs to this user id."""
    hits = []
    if isinstance(obj, dict):
        if any(obj.get(k) == uid for k in ("user_id", "id", "userId")) and len(obj) > 2:
            hits.append(obj)
        for v in obj.values():
            hits += find_rows(v, uid)
    elif isinstance(obj, list):
        for v in obj:
            hits += find_rows(v, uid)
    return hits


def ts_of(m):
    for k in ("start_time", "started_at", "end_time", "ended_at", "timestamp", "time", "date", "created_at"):
        v = m.get(k) if isinstance(m, dict) else None
        if v:
            try:
                return datetime.fromtimestamp(v, timezone.utc) if isinstance(v, (int, float)) else datetime.fromisoformat(str(v).replace("Z", "+00:00"))
            except Exception:
                pass
    return None


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("name"); ap.add_argument("--env"); ap.add_argument("--boards", action="store_true")
    a = ap.parse_args()
    out = f"dump_{a.name}"; os.makedirs(out, exist_ok=True)
    api = Api(load_key(a.env), out)
    R = [f"# Everything the API gives on `{a.name}`", f"_Dumped {datetime.now(timezone.utc):%Y-%m-%d %H:%M} UTC_\n"]

    # 1. profile by username (names are case-sensitive-ish; try variants)
    prof = None
    for n in dict.fromkeys([a.name, a.name.lower(), a.name.upper(), a.name.capitalize()]):
        st, d, _ = api.get("/profile", {"usernames": n}, f"profile_{n}")
        if st == 200 and isinstance(d, list) and d:
            prof = d[0]; break
    if not prof:
        sys.exit(f"Player not found. Check raw_profile_*.json in {out}/")
    uid = prof["basic_info"]["user_id"]
    api.get("/profile", {"ids": uid}, "profile_by_id")  # same player by id, in case shape differs

    pp = paths(prof)
    R += ["## Profile (every field)", "| path | value |", "|---|---|"]
    for p, v in pp.items():
        if not isinstance(v, (dict, list)):
            R.append(f"| `{p}` | `{json.dumps(v, ensure_ascii=False)}` |")
    undoc = sorted(p.replace("[]", "[]") for p in pp if p not in DOC_PROFILE)
    R.append("\n### Undocumented / hidden profile fields")
    R += [f"- `{p}` = `{json.dumps(pp[p], ensure_ascii=False)[:200]}`" for p in undoc] or ["- none, matches the spec"]
    b = prof.get("basic_info", {})
    R += ["\n### Quick read",
          f"- user_id **{uid}**, name **{b.get('name')}**, user_type `{b.get('user_type')}`, icon `{b.get('icon_id')}`",
          f"- account_age `{prof.get('account_age')}`, last_seen_time `{b.get('last_seen_time')!r}` (always empty in public API)",
          f"- ban: `{prof.get('ban')}`",
          f"- blocks friend req `{prof.get('blocked_friend_requests')}`, clan req `{prof.get('blocked_clan_requests')}`, party invites `{prof.get('party_invite_permissions')}`",
          f"- clan: `{prof.get('clan')}`"]

    # 2. weapons, ranked + casual
    R.append("\n## Weapons")
    for gt, label in ((1, "ranked"), (2, "casual+custom")):
        st, d, _ = api.get("/stats/weapons", {"user_id": uid, "game_type": gt}, f"weapons_{label.split('+')[0]}")
        if st == 200 and isinstance(d, list):
            d = sorted(d, key=lambda w: -(w.get("k") or 0))
            tk = sum(w.get("k", 0) for w in d); th = sum(w.get("h", 0) for w in d)
            R.append(f"\n**{label}**: {tk} kills, {th} HS ({th / tk * 100:.1f}% HS)" if tk else f"\n**{label}**: no kills")
            R += ["| weapon | id | k | hs | hs% | a |", "|---|---|---|---|---|---|"]
            R += [f"| {w.get('name')} | {w.get('weapon_id')} | {w.get('k')} | {w.get('h')} | {(w.get('h', 0) / w['k'] * 100 if w.get('k') else 0):.0f}% | {w.get('a')} |" for w in d]
            extra = {p for w in d for p in paths(w)} - {"weapon_id", "name", "k", "h", "a"}
            if extra:
                R.append(f"_undocumented weapon fields: {sorted(extra)}_")
        else:
            R.append(f"\n**{label}**: HTTP {st} `{str(d)[:200]}`")

    # 3. match history + every full scoreboard
    R.append("\n## Matches")
    st, hist, _ = api.get("/matches/player", {"user_id": uid}, "matches_player")
    matches = hist.get("matches", hist) if isinstance(hist, dict) else hist
    if st != 200 or not isinstance(matches, list):
        R.append(f"HTTP {st}: `{str(hist)[:300]}` (503 = history paused/wiped after game update)")
        matches = []
    R.append(f"{len(matches)} matches in history (wipes every game update).")
    ids = [m["id"] for m in matches if isinstance(m, dict) and m.get("id")]
    full = []
    for i in range(0, len(ids), 20):
        st, d, _ = api.get("/matches/fetch", {"ids": ",".join(ids[i:i + 20])}, f"matches_fetch_{i // 20}")
        if st == 200:
            full += d.get("matches", d) if isinstance(d, dict) else d

    if matches:
        R += ["\n### All match-list fields seen", *(f"- `{p}`" for p in sorted({p for m in matches for p in paths(m)}))]
    if full:
        R += ["\n### All scoreboard fields seen", *(f"- `{p}`" for p in sorted({p for m in full for p in paths(m)}))]

    # aggregates from Kir's own rows
    agg = Counter(); maps = Counter(); modes = Counter(); devices = Counter(); leaves = Counter()
    hours = Counter(); days = Counter(); mates = Counter(); foes = Counter(); servers = Counter(); party = Counter()
    for m in full:
        rows = find_rows(m, uid)
        me = rows[0] if rows else {}
        for k in ("kills", "deaths", "assists", "damage", "headshots", "k", "d", "a", "dmg", "score", "mvp"):
            if isinstance(me.get(k), (int, float)):
                agg[k] += me[k]
        for src, ctr in ((("device", "input_device", "input"), devices), (("leave_reason", "left_reason"), leaves),
                         (("party_id", "party", "party_size"), party)):
            for k in src:
                if k in me:
                    ctr[str(me[k])] += 1
        maps[str(m.get("map_id", m.get("map")))] += 1
        modes[str(m.get("game_mode_id", m.get("mode")))] += 1
        for k in ("server", "server_id", "region", "server_name"):
            if k in m:
                servers[str(m[k])] += 1
        t = ts_of(m)
        if t:
            hours[t.hour] += 1; days[t.date().isoformat()] += 1
        # teammates / opponents: other user rows with a team field
        myteam = me.get("team")
        for p in find_rows_all_players(m):
            pid = p.get("user_id") or p.get("id")
            if pid in (None, uid):
                continue
            nm = p.get("name") or p.get("username") or pid
            (mates if myteam is not None and p.get("team") == myteam else foes)[f"{nm} ({pid})"] += 1

    if full:
        R += ["\n### Totals across stored matches", *(f"- {k}: {v}" for k, v in agg.items()),
              f"- maps: {dict(maps.most_common())}", f"- modes: {dict(modes.most_common())}",
              f"- input devices: {dict(devices)}", f"- leave reasons: {dict(leaves)}", f"- party fields: {dict(party)}",
              f"- servers/regions: {dict(servers.most_common())}",
              f"- play hours (UTC): {dict(sorted(hours.items()))}",
              f"- matches per day: {dict(sorted(days.items()))}",
              "\n### Most-played-with (same team)", *(f"- {n}: {c}" for n, c in mates.most_common(15)),
              "\n### Most-played-against", *(f"- {n}: {c}" for n, c in foes.most_common(15))]

    # 4. leaderboards (optional, costs requests)
    R.append("\n## Leaderboards")
    rank = (prof.get("stats", {}).get("ranked") or {}).get("rank")
    R.append(f"profile says: leaderboard_data `{prof.get('stats', {}).get('leaderboard_data')}`, global_position `{(prof.get('stats', {}).get('ranked') or {}).get('global_position')}`")
    if a.boards:
        for t in BOARDS:
            found = None
            for page in range(1, 51):  # top 500 per board
                st, d, _ = api.get("/leaderboards", {"type": t, "page": page}, f"lb_{t}_{page}")
                ents = d.get("entries", []) if isinstance(d, dict) else []
                hit = next((e for e in ents if (e.get("basic_info") or {}).get("user_id") == uid), None)
                if hit:
                    found = hit; break
                if st != 200 or len(ents) < 10:
                    break
            R.append(f"- **{t}**: {'#%s score %s' % (found.get('position'), found.get('score')) if found else 'not in top 500'}")
    else:
        R.append("_run with --boards to scan all 9 boards (top 500 each, ~450 requests, ~8 min)_")

    st, d, _ = api.get("/status/servers", {}, "servers")
    R.append(f"\n## Server list\n`{json.dumps(d)[:1500]}`")

    R.append(f"\n---\n{api.calls} API calls. Raw JSON for every call is next to this file.")
    open(os.path.join(out, "report.md"), "w", encoding="utf-8").write("\n".join(R))
    print(f"\nDone -> {out}/report.md ({api.calls} calls)")


def find_rows_all_players(m):
    """All player-looking dicts in a scoreboard (have a user id + a name or team)."""
    out = []
    def walk(o):
        if isinstance(o, dict):
            if ("user_id" in o or "id" in o) and ("team" in o or "name" in o or "kills" in o or "k" in o) and not isinstance(o.get("id"), str):
                out.append(o)
            for v in o.values():
                walk(v)
        elif isinstance(o, list):
            for v in o:
                walk(v)
    walk(m)
    return out


if __name__ == "__main__":
    main()
