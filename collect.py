"""Unit Lab data collector: snapshots PrizePicks + Underdog lines and SharpAPI
(DraftKings/FanDuel) odds every run. Writes to ./out; the workflow publishes it."""
import csv, datetime as dt, glob, gzip, json, os, shutil, urllib.request

UA = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
      "(KHTML, like Gecko) Chrome/124.0 Safari/537.36", "Accept": "application/json"}
NOW = dt.datetime.now(dt.timezone.utc)
TS = NOW.strftime("%Y-%m-%dT%H:%M:%SZ")
FIELDS = ["ts", "app", "league", "player", "team", "stat", "line", "type", "higher", "lower", "start"]


def get(url, headers=None):
    req = urllib.request.Request(url, headers={**UA, **(headers or {})})
    with urllib.request.urlopen(req, timeout=45) as r:
        body = r.read()
        if r.headers.get("Content-Encoding") == "gzip":
            body = gzip.decompress(body)
        return json.loads(body)


ATTEMPTS = []


def first_ok(urls, headers):
    """Try each URL; log every status so status.json shows what works."""
    err = None
    for u in urls:
        try:
            d = get(u, headers)
            ATTEMPTS.append(f"OK {u}")
            return d
        except Exception as e:
            ATTEMPTS.append(f"{getattr(e, 'code', repr(e)[:60])} {u}")
            err = e
    raise err


def prizepicks():
    h = {"Origin": "https://app.prizepicks.com", "Referer": "https://app.prizepicks.com/",
         "Accept-Language": "en-US,en;q=0.9"}
    d = first_ok(["https://api.prizepicks.com/projections?per_page=10000&single_stat=true",
                  "https://partner-api.prizepicks.com/projections?per_page=1000",
                  "https://api.prizepicks.com/projections?league_id=7&per_page=1000"], h)
    inc = d.get("included", [])
    players = {i["id"]: i.get("attributes", {}) for i in inc if i.get("type") in ("new_player", "player")}
    leagues = {i["id"]: i.get("attributes", {}).get("name") for i in inc if i.get("type") == "league"}
    rows = []
    for p in d.get("data", []):
        a, rel = p.get("attributes", {}), p.get("relationships", {})
        pl = players.get(((rel.get("new_player") or {}).get("data") or {}).get("id"), {})
        lid = ((rel.get("league") or {}).get("data") or {}).get("id")
        rows.append({"app": "PP", "league": leagues.get(lid) or pl.get("league"),
                     "player": pl.get("name") or pl.get("display_name"), "team": pl.get("team"),
                     "stat": a.get("stat_type"), "line": a.get("line_score"),
                     "type": a.get("odds_type") or "standard", "higher": None, "lower": None,
                     "start": a.get("start_time")})
    return rows


def underdog():
    h = {"Origin": "https://underdogfantasy.com", "Referer": "https://underdogfantasy.com/",
         "Client-Type": "web", "Client-Version": "20261220"}
    urls = [f"https://api.underdogfantasy.com/beta/{v}/over_under_lines" for v in ("v7", "v6", "v5", "v3")]
    urls += [f"https://api.underdogfantasy.com/{v}/over_under_lines" for v in ("v2", "v1")]
    d = first_ok(urls, h)
    players = {p.get("id"): p for p in d.get("players", [])}
    apps = {a.get("id"): a for a in d.get("appearances", [])}
    games = {g.get("id"): g for g in d.get("games", []) + d.get("solo_games", [])}
    rows = []
    for ln in d.get("over_under_lines", []):
        ou = ln.get("over_under") or {}
        st = ou.get("appearance_stat") or {}
        ap = apps.get(st.get("appearance_id"), {})
        pl = players.get(ap.get("player_id"), {})
        g = games.get(ap.get("match_id"), {})
        opts = {o.get("choice"): o.get("payout_multiplier") for o in ln.get("options", [])}
        name = f"{pl.get('first_name', '')} {pl.get('last_name', '')}".strip()
        rows.append({"app": "UD", "league": pl.get("sport_id"), "player": name or ou.get("title"),
                     "team": pl.get("team_id"), "stat": st.get("display_stat") or st.get("stat"),
                     "line": ln.get("stat_value"), "type": ln.get("line_type") or "standard",
                     "higher": opts.get("higher"), "lower": opts.get("lower"),
                     "start": g.get("scheduled_at")})
    return rows


def sharpapi():
    """Player props only, main lines, pregame, paged by cursor (free tier: 12 requests/min)."""
    import time
    key = os.environ.get("SHARPAPI_KEY")
    if not key:
        raise RuntimeError("SHARPAPI_KEY secret is not set")
    keep = ("sportsbook", "league", "event_id", "home_team", "away_team", "market_type", "selection",
            "selection_type", "line", "odds_american", "odds_probability", "event_start_time",
            "is_main_line", "is_alternate_line", "price_updated_at")
    props, calls = [], 0
    for lg in ("nba", "nfl", "nhl", "ncaab"):
        cursor = None
        for _ in range(6):
            q = f"league={lg}&is_player_prop=true&is_live=false&limit=200"
            if cursor:
                q += f"&cursor={cursor}"
            if calls:
                time.sleep(5.5)
            d = get(f"https://api.sharpapi.io/api/v1/odds?{q}", {"X-API-Key": key})
            calls += 1
            rows = [r for r in d.get("data", []) if r.get("is_player_prop")]
            ATTEMPTS.append(f"sharpapi {lg}: {len(d.get('data', []))} rows, {len(rows)} props")
            props += [{k: v for k, v in r.items() if k in keep or "player" in k or "participant" in k}
                      for r in rows]
            pg = d.get("pagination") or {}
            cursor = pg.get("next_cursor")
            if not pg.get("has_more") or not cursor:
                break
    return {"ts": TS, "count": len(props), "props": props}


def main():
    os.makedirs("out/history", exist_ok=True)
    for f in sorted(glob.glob("prev/history/*.csv"))[-14:]:  # keep 14 days of history
        shutil.copy(f, "out/history/")
    status, latest = {"ts": TS, "errors": {}, "counts": {}}, {"ts": TS}
    for name, fn in (("pp", prizepicks), ("ud", underdog)):
        try:
            latest[name] = fn()
            status["counts"][name] = len(latest[name])
        except Exception as e:
            status["errors"][name] = repr(e)[:300]
            latest[name] = []
    try:
        sa = sharpapi()
        json.dump(sa, open("out/sharpapi_props.json", "w"))
        status["counts"]["sharpapi_props"] = sa["count"]
    except Exception as e:
        status["errors"]["sharpapi"] = repr(e)[:300]
    # history: append only new or changed lines since the previous snapshot
    prev = {}
    if os.path.exists("prev/latest.json"):
        old = json.load(open("prev/latest.json"))
        for r in old.get("pp", []) + old.get("ud", []):
            prev[(r["app"], r["player"], r["stat"], r["type"])] = (r["line"], r["higher"], r["lower"])
    hist = f"out/history/{NOW:%Y-%m-%d}.csv"
    new = not os.path.exists(hist)
    with open(hist, "a", newline="") as f:
        w = csv.DictWriter(f, FIELDS)
        if new:
            w.writeheader()
        for r in latest["pp"] + latest["ud"]:
            k = (r["app"], r["player"], r["stat"], r["type"])
            if prev.get(k) != (r["line"], r["higher"], r["lower"]):
                w.writerow({"ts": TS, **r})
    status["attempts"] = ATTEMPTS
    json.dump(latest, open("out/latest.json", "w"))
    json.dump(status, open("out/status.json", "w"), indent=1)
    print(json.dumps(status))


if __name__ == "__main__":
    main()
