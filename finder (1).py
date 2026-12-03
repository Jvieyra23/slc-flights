#!/usr/bin/env python3
"""SLC flight deal finder.

Each run samples random (destination, depart date, trip length) combos inside your
flexible window, fetches prices, stores them in SQLite, scores them against the
price history for that route, and prints/pushes the best deals.

Usage:
  python finder.py run [--mock] [--budget N]   # fetch a batch of searches
  python finder.py deals [--top N]             # show best deals found so far
  python finder.py report                      # rebuild deals.html (open it in a browser)
  python finder.py serve                       # host deals.html at http://localhost:8000
"""
import argparse, json, os, random, sqlite3, statistics, sys, time
from datetime import date, timedelta
from pathlib import Path

import requests
import yaml

HERE = Path(__file__).parent
DB = HERE / "prices.db"


PLACES = {
    "LAS": "Las Vegas, Nevada", "LAX": "Los Angeles, California", "SEA": "Seattle, Washington",
    "DEN": "Denver, Colorado", "PHX": "Phoenix, Arizona", "SAN": "San Diego, California",
    "SFO": "San Francisco, California", "PDX": "Portland, Oregon", "ORD": "Chicago, Illinois",
    "DFW": "Dallas-Fort Worth, Texas", "ATL": "Atlanta, Georgia", "JFK": "New York City, New York",
    "BOS": "Boston, Massachusetts", "MCO": "Orlando, Florida", "MIA": "Miami, Florida",
    "HNL": "Honolulu, Hawaii", "OGG": "Maui, Hawaii", "CUN": "Cancun, Mexico",
    "SJD": "Los Cabos, Mexico", "LHR": "London, United Kingdom", "CDG": "Paris, France",
}


def place(code):
    """City + state/country for an airport code (falls back to the code itself)."""
    return PLACES.get(code, code)


def load_config():
    return yaml.safe_load((HERE / "config.yaml").read_text())


def db():
    con = sqlite3.connect(DB)
    con.execute("""CREATE TABLE IF NOT EXISTS prices (
        id INTEGER PRIMARY KEY, fetched TEXT, dest TEXT, depart TEXT, ret TEXT,
        price REAL, airline TEXT, stops INTEGER, hours REAL, google_level TEXT,
        typical_low REAL, typical_high REAL,
        UNIQUE(dest, depart, ret, fetched))""")
    con.execute("CREATE TABLE IF NOT EXISTS alerted (key TEXT PRIMARY KEY, at TEXT)")
    return con


# ---------- providers ----------

def fetch_serpapi(origin, dest, depart, ret, cfg):
    key = os.environ.get("SERPAPI_KEY")
    if not key:
        sys.exit("Set SERPAPI_KEY (free key at serpapi.com) or use --mock")
    params = dict(engine="google_flights", departure_id=origin, arrival_id=dest,
                  outbound_date=depart, currency="USD", hl="en", api_key=key,
                  type=1 if ret else 2, stops=cfg.get("max_stops_param", 2))
    if ret:
        params["return_date"] = ret
    r = requests.get("https://serpapi.com/search.json", params=params, timeout=60)
    r.raise_for_status()
    data = r.json()
    offers = (data.get("best_flights") or []) + (data.get("other_flights") or [])
    offers = [o for o in offers if o.get("price")]
    if not offers:
        return None
    best = min(offers, key=lambda o: o["price"])
    legs = best.get("flights", [])
    insights = data.get("price_insights", {})
    rng = insights.get("typical_price_range") or [None, None]
    return dict(price=best["price"], airline=legs[0].get("airline") if legs else "?",
                stops=max(len(legs) - 1, 0), hours=round(best.get("total_duration", 0) / 60, 1),
                google_level=insights.get("price_level"), typical_low=rng[0], typical_high=rng[1])


def fetch_mock(origin, dest, depart, ret, cfg):
    random.seed(f"{dest}{depart}{ret}{time.time() // 3600}")
    base = {"LAS": 90, "LAX": 120, "SEA": 130, "DEN": 100, "PHX": 110, "JFK": 260,
            "MCO": 220, "HNL": 420, "CUN": 330, "LHR": 650}.get(dest, 250)
    price = round(base * random.uniform(0.6, 1.5))
    return dict(price=price, airline="MockAir", stops=random.choice([0, 1, 1, 2]),
                hours=round(random.uniform(2, 14), 1), google_level=None,
                typical_low=None, typical_high=None)


# ---------- scoring ----------

def deal_score(con, row):
    """Return (pct_below_typical, reason). Positive = cheaper than normal."""
    dest, price = row["dest"], row["price"]
    refs = []
    if row.get("typical_low") and row.get("typical_high"):
        refs.append(("Google typical", (row["typical_low"] + row["typical_high"]) / 2))
    hist = [r[0] for r in con.execute(
        "SELECT price FROM prices WHERE dest=? AND (ret IS NULL)=?", (dest, row.get("ret") is None))]
    if len(hist) >= 5:
        refs.append(("your history", statistics.median(hist)))
    if not refs:
        return 0.0, "not enough data yet"
    label, ref = min(refs, key=lambda x: x[1])  # be conservative
    return round((1 - price / ref) * 100, 1), f"{label} ~${ref:.0f}"


# ---------- deal tracking ----------

def gflights_url(origin, dest, depart, ret):
    q = f"Flights to {dest} from {origin} on {depart}" + (f" through {ret}" if ret else " one way")
    return "https://www.google.com/travel/flights?q=" + q.replace(" ", "%20")


def typical_lifespan_days(con):
    """Median days that past deals lasted before the price jumped >10%. None if too little data."""
    spans = []
    keys = con.execute("SELECT dest, depart, ret FROM prices GROUP BY 1,2,3 HAVING COUNT(*) >= 2").fetchall()
    for dest, depart, ret in keys:
        rows = con.execute("SELECT fetched, price FROM prices WHERE dest=? AND depart=? AND ret IS ? ORDER BY fetched",
                           (dest, depart, ret)).fetchall()
        first_day, first_price = rows[0]
        for day, price in rows[1:]:
            if price > first_price * 1.10:
                spans.append((date.fromisoformat(day) - date.fromisoformat(first_day)).days)
                break
    return statistics.median(spans) if len(spans) >= 5 else None


def window_text(con, first_seen, last_seen):
    seen_days = (date.today() - date.fromisoformat(first_seen)).days
    life = typical_lifespan_days(con)
    if life is not None:
        left = max(life - seen_days, 0)
        est = f"deals like this usually last ~{life:.0f} days; est. {left:.0f} left" if left else \
              "past the usual window, so check it soon"
    else:
        est = "fares like this often last 1-3 days (rough guess, not enough data yet)"
    return f"first seen {seen_days}d ago, {est}"


def live_deals(con, cfg):
    """Current best fare per (dest, depart, ret), scored, newest observation wins."""
    con.row_factory = sqlite3.Row
    latest = {}
    for r in con.execute("SELECT * FROM prices WHERE depart >= date('now') ORDER BY fetched"):
        r = dict(r)
        k = (r["dest"], r["depart"], r["ret"])
        first = latest[k]["first_seen"] if k in latest else r["fetched"]
        latest[k] = {**r, "first_seen": first, "last_seen": r["fetched"]}
    out = []
    for r in latest.values():
        r["pct"], r["why"] = deal_score(con, r)
        if r["price"] <= cfg.get("max_price", 10**6):
            out.append(r)
    con.row_factory = None
    return sorted(out, key=lambda r: (-r["pct"], r["price"]))


def pick_search(cfg, today):
    dest = random.choice(cfg["destinations"])
    depart = today + timedelta(days=random.randint(cfg["days_out"]["min"], cfg["days_out"]["max"]))
    if cfg.get("prefer_weekday_departures") and depart.weekday() in (4, 5, 6):
        depart += timedelta(days=(7 - depart.weekday()))
    nights = random.choice(cfg["trip_nights"]) if cfg["trip_nights"] else 0
    ret = depart + timedelta(days=nights) if nights else None
    return dest, depart.isoformat(), ret.isoformat() if ret else None


def record(con, fetch, cfg, dest, depart, ret):
    try:
        res = fetch(cfg["origin"], dest, depart, ret, cfg)
    except Exception as e:
        print(f"! {dest} {depart}: {e}")
        return
    if not res:
        print(f"- {dest} {depart}: no results")
        return
    con.execute("""INSERT OR REPLACE INTO prices(fetched,dest,depart,ret,price,airline,stops,hours,
                   google_level,typical_low,typical_high) VALUES(?,?,?,?,?,?,?,?,?,?,?)""",
                (date.today().isoformat(), dest, depart, ret, res["price"], res["airline"], res["stops"],
                 res["hours"], res["google_level"], res["typical_low"], res["typical_high"]))
    con.commit()


def fmt(r):
    trip = f"{r['depart']} -> {r['ret']}" if r["ret"] else f"{r['depart']} one-way"
    stops = "nonstop" if r["stops"] == 0 else f"{r['stops']} stop"
    return f"Salt Lake City > {place(r['dest'])} ({r['dest']})  ${r['price']:.0f}  {trip}  {r['airline']} {stops}  ({r['pct']:+.0f}% vs {r['why']})"


def run(args):
    cfg = load_config()
    con = db()
    fetch = fetch_mock if args.mock else fetch_serpapi
    budget = args.budget or cfg.get("searches_per_run", 8)
    today = date.today()

    # 1) re-check current best deals so we learn how long they last (and catch ones that vanished)
    recheck = min(cfg.get("recheck_per_run", 3), budget)
    stale = [d for d in live_deals(con, cfg) if d["pct"] >= cfg["alerts"]["min_percent_below_typical"]
             and d["last_seen"] < today.isoformat()][:recheck]
    for d in stale:
        record(con, fetch, cfg, d["dest"], d["depart"], d["ret"])
    # 2) explore new random combos with the rest
    for _ in range(budget - len(stale)):
        record(con, fetch, cfg, *pick_search(cfg, today))

    deals = [d for d in live_deals(con, cfg) if d["last_seen"] == today.isoformat() and is_deal(cfg, d)]
    alert(con, cfg, deals)
    build_report(con, cfg)


def is_deal(cfg, r):
    t = cfg["alerts"]
    return r["pct"] >= t["min_percent_below_typical"] or r["price"] <= t.get("always_alert_under", {}).get(r["dest"], -1)


def alert(con, cfg, deals):
    topic = os.environ.get("NTFY_TOPIC") or cfg["alerts"].get("ntfy_topic")
    for d in deals:
        key = f"{d['dest']}|{d['depart']}|{d['ret']}"
        if con.execute("SELECT 1 FROM alerted WHERE key=? AND at >= date('now','-3 day')", (key,)).fetchone():
            continue  # already pinged about this one recently
        body = f"{fmt(d)}\n{window_text(con, d['first_seen'], d['last_seen'])}"
        print("\nDEAL: " + body)
        if topic:
            requests.post(f"https://ntfy.sh/{topic}", data=body.encode(), timeout=15, headers={
                "Title": f"{place(d['dest'])} ${d['price']:.0f}", "Tags": "airplane",
                "Click": gflights_url(cfg["origin"], d["dest"], d["depart"], d["ret"])})
        con.execute("INSERT OR REPLACE INTO alerted VALUES(?, date('now'))", (key,))
        con.commit()


# ---------- the page you open when you're bored ----------

PAGE = """<!doctype html><html><head><meta charset=utf-8><meta name=viewport content="width=device-width,initial-scale=1">
<title>SLC Flight Deals</title><style>
body{font:16px system-ui;margin:0;background:#f4f6f8;color:#1b2430}
header{padding:18px 16px;background:#14425f;color:#fff}header h1{margin:0;font-size:20px}header small{opacity:.8}
.wrap{padding:12px;max-width:720px;margin:auto}
.card{background:#fff;border-radius:12px;padding:14px;margin-bottom:10px;box-shadow:0 1px 3px #0002}
.top{display:flex;justify-content:space-between;align-items:baseline}.dest{font-size:18px;font-weight:600}
.price{font-size:22px;font-weight:700;color:#0a7a3d}.badge{background:#0a7a3d;color:#fff;border-radius:8px;padding:2px 8px;font-size:13px}
.meta{color:#566;font-size:14px;margin:6px 0}.win{font-size:13px;color:#9a5b00}
a{color:#14425f;font-weight:600}</style></head><body>
<header><h1>SLC Flight Deals</h1><small>Updated {updated} &middot; {n} fares tracked</small></header><div class=wrap>{cards}</div></body></html>"""


def build_report(con, cfg, limit=60):
    deals = live_deals(con, cfg)[:limit]
    cards = []
    for d in deals:
        trip = f"{d['depart']} &rarr; {d['ret']}" if d["ret"] else f"{d['depart']} (one-way)"
        stops = "Nonstop" if d["stops"] == 0 else f"{d['stops']} stop"
        cards.append(
            f"<div class=card><div class=top><span class=dest>{place(d['dest'])} <small>({d['dest']})</small></span>"
            f"<span class=price>${d['price']:.0f}</span></div>"
            f"<div class=meta>{trip}<br>{d['airline']} &middot; {stops} &middot; {d['hours']}h</div>"
            + (f"<span class=badge>{d['pct']:.0f}% below usual</span> <span class=meta>({d['why']})</span>" if d["pct"] > 0
               else f"<span class=meta>Not a proven deal yet: {d['why']}. Sorted cheapest first.</span>") +
            f"<div class=win>&#9201; {window_text(con, d['first_seen'], d['last_seen'])}"
            f" (last checked {d['last_seen']})</div>"
            f"<p><a href=\"{gflights_url(cfg['origin'], d['dest'], d['depart'], d['ret'])}\">Check on Google Flights</a></p></div>")
    n = con.execute("SELECT COUNT(*) FROM prices").fetchone()[0]
    html = PAGE.replace("{updated}", date.today().isoformat()).replace("{n}", str(n)).replace(
        "{cards}", "".join(cards) or "<p>No deals yet. Run a few more searches.</p>")
    (HERE / "deals.html").write_text(html, encoding="utf-8")
    print(f"\nWrote {HERE / 'deals.html'} ({len(cards)} deals)")


def serve(_):
    import http.server, functools
    h = functools.partial(http.server.SimpleHTTPRequestHandler, directory=str(HERE))
    print("Open http://localhost:8000/deals.html  (Ctrl+C to stop)")
    http.server.ThreadingHTTPServer(("", 8000), h).serve_forever()


if __name__ == "__main__":
    p = argparse.ArgumentParser()
    sub = p.add_subparsers(dest="cmd", required=True)
    r = sub.add_parser("run"); r.add_argument("--mock", action="store_true"); r.add_argument("--budget", type=int)
    d = sub.add_parser("deals"); d.add_argument("--top", type=int, default=15)
    sub.add_parser("report"); sub.add_parser("serve")
    a = p.parse_args()
    if a.cmd == "run":
        run(a)
    elif a.cmd == "deals":
        for x in live_deals(db(), load_config())[: a.top]:
            print(fmt(x))
    elif a.cmd == "report":
        build_report(db(), load_config())
    else:
        serve(a)
