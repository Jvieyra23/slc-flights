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
    try:
        con.execute("ALTER TABLE prices ADD COLUMN fastest REAL")  # fastest option Google showed that day
    except sqlite3.OperationalError:
        pass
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
    # "Cheap" = best value: price plus a penalty for every extra stop and every hour slower
    # than the fastest option Google showed. A $200 nonstop beats a $150 flight with a layover.
    fastest = min((o.get("total_duration") or 10**6) for o in offers)
    hour_cost, stop_cost = cfg.get("hour_penalty", 30), cfg.get("stop_penalty", 50)

    def value(o):
        stops = max(len(o.get("flights", [])) - 1, 0)
        slower_h = max((o.get("total_duration") or fastest) - fastest, 0) / 60
        return o["price"] + stop_cost * stops + hour_cost * slower_h
    best = min(offers, key=value)
    legs = best.get("flights", [])
    insights = data.get("price_insights", {})
    rng = insights.get("typical_price_range") or [None, None]
    return dict(price=best["price"], airline=legs[0].get("airline") if legs else "?",
                stops=max(len(legs) - 1, 0), hours=round(best.get("total_duration", 0) / 60, 1),
                google_level=insights.get("price_level"), typical_low=rng[0], typical_high=rng[1],
                fastest=round(fastest / 60, 1) if fastest < 10**6 else None)


def fetch_mock(origin, dest, depart, ret, cfg):
    random.seed(f"{dest}{depart}{ret}{time.time() // 3600}")
    base = {"LAS": 90, "LAX": 120, "SEA": 130, "DEN": 100, "PHX": 110, "JFK": 260,
            "MCO": 220, "HNL": 420, "CUN": 330, "LHR": 650}.get(dest, 250)
    price = round(base * random.uniform(0.6, 1.5))
    return dict(price=price, airline="MockAir", stops=random.choice([0, 1, 1, 2]),
                hours=round(random.uniform(2, 14), 1), google_level=None,
                typical_low=None, typical_high=None, fastest=2.5)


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
        est = "fares like this often last 1-3 days (rough guess)"
    when = "spotted today" if seen_days <= 0 else f"spotted {seen_days}d ago"
    return f"{when} \u00b7 {est}"


def live_deals(con, cfg):
    """Current best fare per (dest, depart, ret), scored, newest observation wins."""
    mins = dict(con.execute("SELECT dest, MIN(hours) FROM prices WHERE hours > 0 GROUP BY dest").fetchall())
    max_stops = cfg.get("max_stops_shown", 1)
    slack = cfg.get("max_slowdown", 1.5)  # hide trips more than 1.5x the fastest known + 1h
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
        fastest = r.get("fastest") or mins.get(r["dest"])
        too_slow = bool(r["hours"] and fastest and r["hours"] > fastest * slack + 1)
        if r["price"] <= cfg.get("max_price", 10**6) and r["stops"] <= max_stops and not too_slow:
            out.append(r)
    con.row_factory = None
    # nonstop gets a bonus so it ranks above a similar-priced connection
    return sorted(out, key=lambda r: (-(r["pct"] + (8 if r["stops"] == 0 else 0)), r["price"]))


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
                   google_level,typical_low,typical_high,fastest) VALUES(?,?,?,?,?,?,?,?,?,?,?,?)""",
                (date.today().isoformat(), dest, depart, ret, res["price"], res["airline"], res["stops"],
                 res["hours"], res["google_level"], res["typical_low"], res["typical_high"], res.get("fastest")))
    con.commit()


def nice_dates(depart, ret=None):
    """'March 4 - April 5, 2027' instead of 2027-03-04 -> 2027-04-05."""
    a = date.fromisoformat(depart)
    if not ret:
        return f"{a:%B} {a.day}, {a.year} (one-way)"
    b = date.fromisoformat(ret)
    if a.year != b.year:
        return f"{a:%b} {a.day}, {a.year} \u2013 {b:%b} {b.day}, {b.year}"
    if a.month == b.month:
        return f"{a:%B} {a.day} \u2013 {b.day}, {a.year}"
    return f"{a:%B} {a.day} \u2013 {b:%B} {b.day}, {a.year}"


def nice_duration(hours):
    if not hours:
        return ""
    h, m = divmod(round(hours * 60), 60)
    return f"{h}h {m:02d}m" if m else f"{h}h"


def ago(day):
    n = (date.today() - date.fromisoformat(day)).days
    return "today" if n <= 0 else "yesterday" if n == 1 else f"{n} days ago"


def fmt(r):
    trip = nice_dates(r["depart"], r["ret"])
    stops = "nonstop" if r["stops"] == 0 else f"{r['stops']} stop"
    stops += f", {nice_duration(r['hours'])}" if r["hours"] else ""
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

PAGE = """<!doctype html><html lang=en><head><meta charset=utf-8>
<meta name=viewport content="width=device-width,initial-scale=1">
<meta name=theme-color content="#0b1220"><title>SLC Flight Deals</title><style>
:root{--bg:#0b1220;--card:#131c2e;--line:#22304a;--txt:#e8eef9;--mut:#8b9bb8;--green:#2ee59d;--amber:#ffb454;--blue:#5aa9ff}
*{box-sizing:border-box}
body{margin:0;background:radial-gradient(1200px 500px at 50% -200px,#16305a 0,var(--bg) 70%) no-repeat,var(--bg);
color:var(--txt);font:16px/1.4 -apple-system,BlinkMacSystemFont,"Segoe UI",Roboto,sans-serif;min-height:100vh}
header{max-width:760px;margin:auto;padding:28px 18px 8px}
h1{margin:0;font-size:28px;letter-spacing:-.5px}h1 span{color:var(--blue)}
.sub{color:var(--mut);font-size:14px;margin-top:4px}
.bar{max-width:760px;margin:auto;padding:10px 18px;display:flex;gap:8px;flex-wrap:wrap}
.bar button{background:var(--card);color:var(--mut);border:1px solid var(--line);border-radius:99px;padding:8px 16px;font:600 14px inherit;cursor:pointer}
.bar button.on{background:var(--blue);color:#06101f;border-color:var(--blue)}
.wrap{max-width:760px;margin:auto;padding:4px 14px 40px}
.card{background:var(--card);border:1px solid var(--line);border-radius:18px;padding:16px 18px;margin:12px 0;position:relative}
.card.best{border-color:#2ee59d66;box-shadow:0 0 0 1px #2ee59d33,0 8px 30px #2ee59d14}
.row{display:flex;justify-content:space-between;align-items:flex-start;gap:12px}
.route{font-size:12px;letter-spacing:.8px;text-transform:uppercase;color:var(--mut)}
.dest{font-size:22px;font-weight:700;letter-spacing:-.3px;margin-top:2px}
.dest small{font-size:13px;color:var(--mut);font-weight:500}
.price{font-size:30px;font-weight:800;letter-spacing:-1px;text-align:right}
.price small{display:block;font-size:12px;font-weight:500;color:var(--mut);letter-spacing:0}
.dates{margin:10px 0 2px;font-size:17px;font-weight:600}
.nights{color:var(--mut);font-weight:500;font-size:14px}
.chips{display:flex;gap:6px;flex-wrap:wrap;margin:10px 0 4px}
.chip{font-size:13px;font-weight:600;padding:4px 10px;border-radius:99px;background:#1b2740;color:var(--txt)}
.chip.ns{background:#0e3a2c;color:var(--green)}.chip.st{background:#3d2d10;color:var(--amber)}
.chip.deal{background:var(--green);color:#04170f}.chip.ok{background:#1b2740;color:var(--mut)}
.foot{display:flex;justify-content:space-between;align-items:center;gap:10px;margin-top:12px;padding-top:12px;border-top:1px solid var(--line)}
.win{font-size:13px;color:var(--amber)}.seen{font-size:12px;color:var(--mut)}
a.go{background:var(--blue);color:#06101f;text-decoration:none;font-weight:700;font-size:14px;padding:9px 16px;border-radius:12px;white-space:nowrap}
.empty{color:var(--mut);text-align:center;padding:40px 0}
</style></head><body>
<header><h1>SLC <span>Flight Deals</span></h1>
<div class=sub>Fast, direct, good price &middot; updated {updated} &middot; {n} fares checked</div></header>
<div class=bar><button class=on data-f=all>All</button><button data-f=ns>Nonstop only</button><button data-f=deal>Best deals</button></div>
<div class=wrap>{cards}</div>
<script>
document.querySelectorAll('.bar button').forEach(b=>b.onclick=()=>{
 document.querySelectorAll('.bar button').forEach(x=>x.classList.remove('on'));b.classList.add('on');
 const f=b.dataset.f;document.querySelectorAll('.card').forEach(c=>{
  c.style.display=(f==='all'||c.dataset[f]==='1')?'':'none'})});
</script></body></html>"""


def build_report(con, cfg, limit=60):
    deals = live_deals(con, cfg)[:limit]
    cards = []
    for i, d in enumerate(deals):
        nonstop = d["stops"] == 0
        is_good = d["pct"] >= cfg["alerts"]["min_percent_below_typical"] * 0.8
        nights = ""
        if d["ret"]:
            n = (date.fromisoformat(d["ret"]) - date.fromisoformat(d["depart"])).days
            nights = f" <span class=nights>&middot; {n} nights</span>"
        chips = ["<span class='chip ns'>Nonstop</span>" if nonstop
                 else f"<span class='chip st'>{d['stops']} stop</span>"]
        if d["hours"]:
            chips.append(f"<span class=chip>{nice_duration(d['hours'])} flight</span>")
        chips.append(f"<span class=chip>{d['airline']}</span>")
        chips.append(f"<span class='chip deal'>{d['pct']:.0f}% below usual</span>" if d["pct"] > 0
                     else "<span class='chip ok'>Regular price</span>")
        why = f"vs {d['why']}" if d["pct"] > 0 else ""
        cards.append(
            f"<div class='card{' best' if i == 0 else ''}' data-ns={int(nonstop)} data-deal={int(is_good)}>"
            f"<div class=row><div><div class=route>Salt Lake City &rarr;</div>"
            f"<div class=dest>{place(d['dest'])} <small>{d['dest']}</small></div></div>"
            f"<div class=price>${d['price']:.0f}<small>{'round trip' if d['ret'] else 'one way'}</small></div></div>"
            f"<div class=dates>{nice_dates(d['depart'], d['ret']).replace(' (one-way)', '')}{nights}</div>"
            f"<div class=chips>{''.join(chips)}</div>"
            f"<div class=foot><div><div class=win>&#9201; {window_text(con, d['first_seen'], d['last_seen'])}</div>"
            f"<div class=seen>Last checked {ago(d['last_seen'])} {why}</div></div>"
            f"<a class=go href=\"{gflights_url(cfg['origin'], d['dest'], d['depart'], d['ret'])}\">Book &rarr;</a></div></div>")
    n = con.execute("SELECT COUNT(*) FROM prices").fetchone()[0]
    today = date.today()
    html = PAGE.replace("{updated}", f"{today:%b} {today.day}, {today.year}").replace("{n}", str(n)).replace(
        "{cards}", "".join(cards) or "<div class=empty>No deals yet. Check back after the next run.</div>")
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
