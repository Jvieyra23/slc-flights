#!/usr/bin/env python3
"""SLC flight deal finder.

Each run samples (destination, depart date, trip length) combos inside your flexible
window, fetches prices, stores them in SQLite, scores them against the price history
for that route, pings your phone about the good ones, and rebuilds the deals page.
It also checks any specific trips you "watch" (see the watch: section in config.yaml).

Usage:
  python finder.py run [--mock] [--budget N]   # fetch a batch of searches
  python finder.py deals [--top N]             # show best deals found so far
  python finder.py report                      # rebuild deals.html (open it in a browser)
  python finder.py serve                       # host deals.html at http://localhost:8000
"""
import argparse, copy, html, os, random, sqlite3, statistics, sys, time
from datetime import date, timedelta
from pathlib import Path

import requests
import yaml

HERE = Path(__file__).parent
DB = HERE / "prices.db"

LONG_HAUL = {"Europe", "Asia", "South America", "Middle East"}
REGION_ORDER = ["Mexico", "Asia", "Europe", "South America", "Middle East", "USA"]


def D(name, region, wiki, tips, dream=False, ids=None):
    return dict(name=name, region=region, wiki=wiki, tips=tips, dream=dream, ids=ids)


# Names are plain ASCII on purpose (they go in phone-notification titles).
# "tips" are things to eat / see / do. "ids" lets one city search several airports.
DEST = {
    # ---- Mexico ----
    "MEX": D("Mexico City, Mexico", "Mexico", "Mexico_City", [
        "Eat tacos al pastor, then browse a market like Mercado de Coyoacan",
        "Day trip to the Teotihuacan pyramids",
        "Visit Casa Azul (the Frida Kahlo Museum) and ride a trajinera at Xochimilco"], True),
    "CUN": D("Cancun, Mexico", "Mexico", "Canc%C3%BAn", [
        "Day trip to the Chichen Itza pyramid",
        "Swim in a cenote (Ik Kil is the famous one)",
        "Ferry to Isla Mujeres and eat cochinita pibil"], True),
    "GDL": D("Guadalajara, Mexico", "Mexico", "Guadalajara", [
        "Tour the agave fields and distilleries in the town of Tequila",
        "Eat a torta ahogada, the local specialty",
        "See the Orozco murals at Hospicio Cabanas and catch live mariachi"], True),
    "MTY": D("Monterrey, Mexico", "Mexico", "Monterrey", [
        "Try cabrito (roast kid), the northern classic",
        "Walk the Paseo Santa Lucia riverwalk and Parque Fundidora",
        "Hike or tour the mountains around Cerro de la Silla"], True),
    "SJD": D("Los Cabos, Mexico", "Mexico", "Cabo_San_Lucas", [
        "Boat out to El Arco at Land's End",
        "Winter whale watching (roughly December to April)",
        "Fish tacos in San Jose del Cabo and a day trip to Todos Santos"], True),
    # ---- Asia ----
    "TYO": D("Tokyo, Japan", "Asia", "Tokyo", [
        "Eat sushi and street food at the Tsukiji Outer Market, ramen anywhere",
        "Shibuya Crossing, Meiji Shrine, and Akihabara",
        "Car culture: Daikoku Parking Area in Yokohama (car meets, usually busiest on weekend nights; check it's open) and the Nissan Crossing showroom in Ginza"],
        True, ids="HND,NRT"),
    "KIX": D("Osaka, Japan", "Asia", "Osaka", [
        "Street food in Dotonbori: takoyaki and okonomiyaki",
        "Osaka Castle, then a day trip to Nara's deer park or Kyoto's temples",
        "Universal Studios Japan if you like theme parks"], True),
    "ICN": D("Seoul, South Korea", "Asia", "Seoul", [
        "Korean BBQ, plus street food at Gwangjang Market",
        "Gyeongbokgung Palace and the Bukchon hanok village",
        "Hongdae nightlife, or a DMZ tour from the city"], True),
    "BKK": D("Bangkok, Thailand", "Asia", "Bangkok", [
        "Street food in Yaowarat (Chinatown), pad thai and mango sticky rice",
        "Grand Palace and Wat Pho",
        "Chatuchak weekend market and a long-tail boat on the river"], True),
    "DPS": D("Bali, Indonesia", "Asia", "Bali", [
        "Rice terraces near Ubud and the Monkey Forest",
        "Sunset at Uluwatu Temple, surf Canggu or Uluwatu",
        "Eat babi guling or nasi campur at a warung"], True),
    "CGK": D("Jakarta, Indonesia", "Asia", "Jakarta", [
        "Kota Tua old town and the National Monument (Monas)",
        "Eat nasi goreng and soto betawi",
        "Day trip by boat to the Thousand Islands"], True),
    # ---- South America ----
    "BOG": D("Bogota, Colombia", "South America", "Bogot%C3%A1", [
        "Cable car up Monserrate for the view",
        "Gold Museum and La Candelaria street art",
        "Eat ajiaco, the local chicken and potato soup"], True),
    "MDE": D("Medellin, Colombia", "South America", "Medell%C3%ADn", [
        "Comuna 13 neighborhood tour and the Metrocable",
        "Day trip to Guatape and the Piedra del Penol rock",
        "Eat a bandeja paisa"], True),
    "GRU": D("Sao Paulo, Brazil", "South America", "S%C3%A3o_Paulo", [
        "Mortadella sandwich at the Mercado Municipal",
        "Avenida Paulista and MASP, plus the Liberdade Japanese district",
        "Car culture: the Interlagos circuit hosts the Brazilian F1 Grand Prix (usually November)"], True),
    "GIG": D("Rio de Janeiro, Brazil", "South America", "Rio_de_Janeiro", [
        "Christ the Redeemer and the Sugarloaf cable car",
        "Ipanema and Copacabana beaches",
        "Feijoada on a Saturday and samba in Lapa"], True),
    # ---- Middle East ----
    "RUH": D("Riyadh, Saudi Arabia", "Middle East", "Riyadh", [
        "Diriyah and At-Turaif, the UNESCO historic district",
        "Day trip to the Edge of the World cliffs",
        "Eat kabsa and check the Kingdom Centre Tower"], True),
    "JED": D("Jeddah, Saudi Arabia", "Middle East", "Jeddah", [
        "Al-Balad, the UNESCO old town",
        "Red Sea Corniche and the King Fahd Fountain",
        "Snorkel or dive the Red Sea reefs"], True),
    # ---- Europe ----
    "LIS": D("Lisbon, Portugal", "Europe", "Lisbon", [
        "Pasteis de nata at Pasteis de Belem",
        "Tram 28 through Alfama, sunset from a miradouro",
        "Day trip to Sintra's palaces"], True),
    "WAW": D("Warsaw, Poland", "Europe", "Warsaw", [
        "Pierogi at a classic milk bar (bar mleczny)",
        "Rebuilt Old Town and the POLIN Museum",
        "Note: Ukraine's airports are closed to passenger flights and official advisories warn against travel there, so treat Warsaw as a Poland trip, not a way into Ukraine"], True),
    "BEG": D("Belgrade, Serbia", "Europe", "Belgrade", [
        "Cevapi in the Skadarlija bohemian quarter",
        "Kalemegdan Fortress at sunset",
        "River clubs (splavovi) on the Sava and Danube"], True),
    "VNO": D("Vilnius, Lithuania", "Europe", "Vilnius", [
        "Walk the UNESCO Old Town",
        "Eat cepelinai (potato dumplings)",
        "Day trip to Trakai's island castle"], True),
    "RIX": D("Riga, Latvia", "Europe", "Riga", [
        "Art Nouveau district and the Old Town",
        "Central Market in the old Zeppelin hangars",
        "Beach day in Jurmala"], True),
    "TLL": D("Tallinn, Estonia", "Europe", "Tallinn", [
        "Medieval Old Town walls and towers",
        "Telliskivi Creative City cafes and street art",
        "Day trip to Helsinki by ferry"], True),
    "KIV": D("Chisinau, Moldova", "Europe", "Chi%C8%99in%C4%83u", [
        "Underground wine cellars at Cricova or Milestii Mici",
        "Orheiul Vechi cave monastery",
        "Eat placinte and mamaliga"], True),
    "LHR": D("London, United Kingdom", "Europe", "London", [
        "Free museums: the British Museum and the Natural History Museum",
        "Borough Market for food",
        "Tower of London and a Thames walk"], False),
    "CDG": D("Paris, France", "Europe", "Paris", [
        "Louvre and the Eiffel Tower",
        "Croissants and cafes in Montmartre",
        "Day trip to Versailles"], False),
    "MAD": D("Madrid, Spain", "Europe", "Madrid", [
        "Prado Museum and Retiro Park",
        "Churros con chocolate at San Gines",
        "Tapas crawl in La Latina"], False),
    "BCN": D("Barcelona, Spain", "Europe", "Barcelona", [
        "Sagrada Familia and Park Guell",
        "La Boqueria market",
        "Montjuic views at sunset"], False),
    "FCO": D("Rome, Italy", "Europe", "Rome", [
        "Colosseum and Roman Forum",
        "Carbonara or cacio e pepe in Trastevere",
        "Vatican Museums and the Trevi Fountain at night"], False),
    "AMS": D("Amsterdam, Netherlands", "Europe", "Amsterdam", [
        "Rijksmuseum and the Van Gogh Museum",
        "Canal boat tour",
        "Bike out to the Zaanse Schans windmills"], False),
    # ---- USA ----
    "LAS": D("Las Vegas, Nevada", "USA", "Las_Vegas", [
        "Fremont Street and the Strip at night",
        "Day trip to Red Rock Canyon or Valley of Fire",
        "A big buffet or a show"]),
    "LAX": D("Los Angeles, California", "USA", "Los_Angeles", [
        "Griffith Observatory and Santa Monica Pier",
        "Tacos anywhere, and Grand Central Market",
        "Car culture: the Petersen Automotive Museum"]),
    "SEA": D("Seattle, Washington", "USA", "Seattle", [
        "Pike Place Market and the original Starbucks",
        "Space Needle and the waterfront",
        "Ferry to Bainbridge Island"]),
    "DEN": D("Denver, Colorado", "USA", "Denver", [
        "Concert or hike at Red Rocks",
        "Day trip to Rocky Mountain National Park",
        "Union Station and the craft beer scene"]),
    "PHX": D("Phoenix, Arizona", "USA", "Phoenix,_Arizona", [
        "Sunrise hike up Camelback Mountain",
        "Desert Botanical Garden",
        "Day trip to Sedona's red rocks"]),
    "SAN": D("San Diego, California", "USA", "San_Diego", [
        "Fish tacos and the La Jolla cove",
        "Balboa Park and the San Diego Zoo",
        "USS Midway museum"]),
    "SFO": D("San Francisco, California", "USA", "San_Francisco", [
        "Golden Gate Bridge and Alcatraz",
        "Ferry Building market and sourdough",
        "Day trip to Muir Woods"]),
    "PDX": D("Portland, Oregon", "USA", "Portland,_Oregon", [
        "Food carts and Powell's Books",
        "Columbia River Gorge waterfalls",
        "Craft coffee and beer"]),
    "ORD": D("Chicago, Illinois", "USA", "Chicago", [
        "Deep dish pizza",
        "Art Institute and Millennium Park",
        "Architecture river cruise"]),
    "DFW": D("Dallas-Fort Worth, Texas", "USA", "Dallas", [
        "Texas BBQ",
        "Fort Worth Stockyards",
        "Sixth Floor Museum at Dealey Plaza"]),
    "IAH": D("Houston, Texas", "USA", "Houston", [
        "BBQ and Tex-Mex, plus the huge food scene",
        "Space Center Houston (NASA's Johnson Space Center)",
        "Museum District and Buffalo Bayou Park"], ids="IAH,HOU"),
    "ATL": D("Atlanta, Georgia", "USA", "Atlanta", [
        "Georgia Aquarium",
        "Ponce City Market and the BeltLine",
        "Martin Luther King Jr. National Historical Park"]),
    "JFK": D("New York City, New York", "USA", "New_York_City", [
        "Pizza slices and bagels",
        "Central Park and the Met",
        "Walk the Brooklyn Bridge at sunset"]),
    "BOS": D("Boston, Massachusetts", "USA", "Boston", [
        "Freedom Trail walk",
        "Lobster roll and clam chowder",
        "A Fenway Park tour"]),
    "MCO": D("Orlando, Florida", "USA", "Orlando,_Florida", [
        "Theme parks (Disney and Universal)",
        "Day trip to Kennedy Space Center",
        "Winter Park cafes"]),
    "MIA": D("Miami, Florida", "USA", "Miami", [
        "South Beach and the Wynwood Walls",
        "Cuban coffee in Little Havana",
        "Everglades airboat ride"]),
    "HNL": D("Honolulu, Hawaii", "USA", "Honolulu", [
        "Snorkel at Hanauma Bay",
        "Hike Diamond Head and visit Pearl Harbor",
        "Poke and kalua pork"]),
    "OGG": D("Maui, Hawaii", "USA", "Maui", [
        "Drive the Road to Hana",
        "Sunrise at Haleakala (reservation needed)",
        "Snorkel Molokini; winter whale season"]),
}


# "Vibe" tags for the page filter (a place can have several).
VIBES = {
    "beach": "CUN SJD HNL OGG MIA SAN GIG DPS",
    "city": "MEX TYO KIX ICN BKK CGK GRU GIG BOG LHR CDG MAD BCN FCO AMS JFK ORD LAX SFO DFW ATL BOS MIA LAS SEA IAH",
    "food": "MEX GDL MTY TYO KIX ICN BKK DPS LIS BCN FCO MAD CDG BOG MDE ORD DFW JFK PDX HNL SAN LAX WAW BEG KIV RUH IAH",
    "history": "MEX CUN CDG LHR FCO LIS VNO RIX TLL BEG KIV WAW RUH JED KIX TYO ICN BKK BOS",
    "nature": "SJD OGG HNL DEN SEA PDX PHX SAN DPS MDE GIG CUN LAS SFO",
    "nightlife": "LAS MIA MEX BCN AMS BEG ICN BKK TYO MAD LHR GIG MDE CUN SJD ORD",
}
for _v, _codes in VIBES.items():
    for _c in _codes.split():
        if _c in DEST:
            DEST[_c].setdefault("vibes", []).append(_v)


def place(code):
    """City + state/country for an airport code (falls back to the code itself)."""
    return DEST.get(code, {}).get("name", code)


def region_of(code):
    return DEST.get(code, {}).get("region", "USA")


DEFAULTS = dict(
    origin="SLC",
    days_out={"min": 14, "max": 330},
    trip_nights=[3, 4, 5, 7, 10],
    trip_nights_longhaul=[7, 10, 14, 21],
    weekend_share=0.15,             # share of USA/Mexico searches that are Thu/Fri -> Sun/Mon trips
    prefer_weekday_departures=True,
    max_stops_param=2,              # SerpApi: 1=nonstop only, 2=<=1 stop, 3=<=2 stops
    max_stops_shown=1,
    searches_per_run=8,
    recheck_per_run=2,
    watch_per_run=4,                # max searches per run spent on trips you're watching
    exploit_share=0.4,              # share of new searches spent near dates that already looked cheap
    dream_weight=3,                 # your dream destinations get searched this much more often
    max_price=600,
    max_price_longhaul=1600,
    max_slowdown=1.5,
    hour_penalty=30, stop_penalty=50,
    hour_penalty_longhaul=12, stop_penalty_longhaul=40,
    page_per_dest=3, page_limit=80,
    stopover_min_hours=6, stopover_max_hours=30,  # a layover this long = time to explore a city
    stopover_per_dest=3, stopover_limit=30,
    watch=[],
    alerts=dict(
        min_percent_below_typical=20,
        drop_percent=10,
        always_alert_under={"LAS": 80, "LAX": 100, "SEA": 110, "HNL": 350, "CUN": 280, "SJD": 280,
                            "MEX": 260, "GDL": 260, "MTY": 240, "LHR": 500, "LIS": 550, "BOG": 450,
                            "MDE": 450, "TYO": 750, "ICN": 800, "BKK": 800, "DPS": 900, "GRU": 750,
                            "GIG": 750, "WAW": 550, "RIX": 600, "VNO": 600, "TLL": 600, "BEG": 600},
        ntfy_topic=""),
)


def load_config():
    cfg = copy.deepcopy(DEFAULTS)
    path = HERE / "config.yaml"
    user = (yaml.safe_load(path.read_text()) if path.exists() else None) or {}
    for k, v in user.items():
        if k == "destinations":
            continue  # destinations live in finder.py now
        if isinstance(v, dict) and isinstance(cfg.get(k), dict):
            cfg[k].update(v)
        else:
            cfg[k] = v
    return cfg


def db():
    con = sqlite3.connect(DB)
    con.execute("""CREATE TABLE IF NOT EXISTS prices (
        id INTEGER PRIMARY KEY, fetched TEXT, dest TEXT, depart TEXT, ret TEXT,
        price REAL, airline TEXT, stops INTEGER, hours REAL, google_level TEXT,
        typical_low REAL, typical_high REAL,
        UNIQUE(dest, depart, ret, fetched))""")
    con.execute("CREATE TABLE IF NOT EXISTS alerted (key TEXT PRIMARY KEY, at TEXT)")
    con.execute("""CREATE TABLE IF NOT EXISTS stopovers (
        id INTEGER PRIMARY KEY, fetched TEXT, dest TEXT, depart TEXT, ret TEXT, price REAL, airline TEXT,
        hours REAL, city TEXT, layover_hours REAL, overnight INTEGER,
        UNIQUE(dest, depart, ret, fetched))""")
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
    arrival = DEST.get(dest, {}).get("ids") or dest
    params = dict(engine="google_flights", departure_id=origin, arrival_id=arrival,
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
    # Long-haul trips use gentler penalties (a 1-stop to Asia is normal).
    fastest = min((o.get("total_duration") or 10**6) for o in offers)
    lh = region_of(dest) in LONG_HAUL
    hour_cost = cfg["hour_penalty_longhaul"] if lh else cfg["hour_penalty"]
    stop_cost = cfg["stop_penalty_longhaul"] if lh else cfg["stop_penalty"]

    def value(o):
        stops = max(len(o.get("flights", [])) - 1, 0)
        slower_h = max((o.get("total_duration") or fastest) - fastest, 0) / 60
        return o["price"] + stop_cost * stops + hour_cost * slower_h
    best = min(offers, key=value)
    legs = best.get("flights", [])
    insights = data.get("price_insights", {})
    rng = insights.get("typical_price_range") or [None, None]
    stop = None
    if lh:  # cheapest option with exactly one long layover (time to explore a city on the way)
        lo, hi = cfg["stopover_min_hours"] * 60, cfg["stopover_max_hours"] * 60
        cands = [o for o in offers if len(o.get("layovers") or []) == 1
                 and lo <= (o["layovers"][0].get("duration") or 0) <= hi
                 and o["price"] <= best["price"] * 1.4 + 100]
        if cands:
            o = min(cands, key=lambda o: o["price"])
            lay, legs2 = o["layovers"][0], o.get("flights", [])
            stop = dict(price=o["price"], airline=legs2[0].get("airline") if legs2 else "?",
                        hours=round((o.get("total_duration") or 0) / 60, 1),
                        city=lay.get("name") or lay.get("id") or "?",
                        layover_hours=round(lay["duration"] / 60, 1), overnight=int(bool(lay.get("overnight"))))
    return dict(price=best["price"], airline=legs[0].get("airline") if legs else "?",
                stops=max(len(legs) - 1, 0), hours=round(best.get("total_duration", 0) / 60, 1),
                google_level=insights.get("price_level"), typical_low=rng[0], typical_high=rng[1],
                fastest=round(fastest / 60, 1) if fastest < 10**6 else None, stopover=stop)


def fetch_mock(origin, dest, depart, ret, cfg):
    random.seed(f"{dest}{depart}{ret}{time.time() // 3600}")
    lh = region_of(dest) in LONG_HAUL
    base = {"LAS": 90, "LAX": 120, "SEA": 130, "DEN": 100, "PHX": 110, "JFK": 260,
            "MCO": 220, "HNL": 420, "CUN": 330, "LHR": 650}.get(dest, 700 if lh else 250)
    price = round(base * random.uniform(0.6, 1.5))
    fast = random.uniform(9, 14) if lh else random.uniform(1.5, 4)
    stops = random.choice([0, 1, 1]) if lh else random.choice([0, 0, 1, 2])
    stop = None
    if lh and random.random() < 0.5:
        stop = dict(price=round(price * random.uniform(0.9, 1.25)), airline="Delta",
                    hours=round(fast + random.uniform(8, 20), 1),
                    city=random.choice(["Keflavik International Airport", "Amsterdam Airport Schiphol",
                                        "Istanbul Airport", "Madrid Barajas Airport", "Lisbon Airport"]),
                    layover_hours=round(random.uniform(7, 22), 1), overnight=random.choice([0, 1]))
    return dict(price=price, airline=random.choice(["Delta", "United", "Southwest", "Frontier"]),
                stops=stops, hours=round(fast + stops * random.uniform(1, 5), 1), google_level=None,
                typical_low=round(base * 1.1), typical_high=round(base * 1.5), fastest=round(fast, 1), stopover=stop)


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
    return f"{when} · {est}"


def observations(con, where="depart >= date('now')", args=()):
    """Newest observation per (dest, depart, ret), with first_seen and the previous price."""
    con.row_factory = sqlite3.Row
    latest = {}
    for r in con.execute(f"SELECT * FROM prices WHERE {where} ORDER BY fetched", args):
        r = dict(r)
        k = (r["dest"], r["depart"], r["ret"])
        if k in latest:
            latest[k] = {**r, "first_seen": latest[k]["first_seen"], "prev": latest[k]["price"],
                         "last_seen": r["fetched"]}
        else:
            latest[k] = {**r, "first_seen": r["fetched"], "prev": None, "last_seen": r["fetched"]}
    con.row_factory = None
    return latest


def live_deals(con, cfg):
    """Current best fare per (dest, depart, ret), scored. Hides itineraries that are too slow,
    have too many stops, or cost too much."""
    mins = dict(con.execute("SELECT dest, MIN(hours) FROM prices WHERE hours > 0 GROUP BY dest").fetchall())
    max_stops = cfg.get("max_stops_shown", 1)
    out = []
    for r in observations(con).values():
        r["pct"], r["why"] = deal_score(con, r)
        lh = region_of(r["dest"]) in LONG_HAUL
        cap = cfg["max_price_longhaul"] if lh else cfg["max_price"]
        fastest = r.get("fastest") or mins.get(r["dest"])
        slack, extra = cfg["max_slowdown"], (2 if lh else 1)
        too_slow = bool(r["hours"] and fastest and r["hours"] > fastest * slack + extra)
        if r["price"] <= cap and r["stops"] <= max_stops and not too_slow:
            out.append(r)
    # nonstop gets a bonus so it ranks above a similar-priced connection
    return sorted(out, key=lambda r: (-(r["pct"] + (8 if r["stops"] == 0 else 0)), r["price"]))


# ---------- watched trips ----------

def watch_specs(cfg):
    """Trips you asked to track (config.yaml > watch:). Exact dates, or a range of departure dates."""
    out = []
    for w in cfg.get("watch") or []:
        try:
            if w.get("depart"):
                a = b = date.fromisoformat(str(w["depart"]))
            else:
                a, b = date.fromisoformat(str(w["from"])), date.fromisoformat(str(w["to"]))
            out.append(dict(dest=str(w["dest"]).upper(), a=a, b=b, nights=int(w.get("nights", 3)),
                            ret=date.fromisoformat(str(w["ret"])) if w.get("ret") else None,
                            target=w.get("target"), name=w.get("name")))
        except (KeyError, ValueError, TypeError) as e:
            print(f"! skipping a watch entry ({e}); check config.yaml")
    return out


def watch_search(spec, today):
    """One search for a watched trip (a random departure date inside its range). None if it has passed."""
    lo = max(spec["a"], today + timedelta(days=1))
    if lo > spec["b"]:
        return None
    depart = lo + timedelta(days=random.randint(0, (spec["b"] - lo).days))
    ret = spec["ret"] if (spec["ret"] and spec["a"] == spec["b"]) else depart + timedelta(days=spec["nights"])
    return spec["dest"], depart.isoformat(), ret.isoformat()


def watch_rows(con, cfg):
    """Cheapest few observed fares for each watched trip (no hide-filters: you asked for it)."""
    rows = []
    for spec in watch_specs(cfg):
        obs = observations(con, "dest=? AND depart BETWEEN ? AND ? AND depart >= date('now')",
                           (spec["dest"], spec["a"].isoformat(), spec["b"].isoformat()))
        cand = []
        for r in obs.values():
            if spec["ret"] is None or r["ret"] == spec["ret"].isoformat():
                r["pct"], r["why"] = deal_score(con, r)
                r["watch"] = spec
                cand.append(r)
        rows += sorted(cand, key=lambda r: r["price"])[:3]
    return rows


def pick_search(con, cfg, today):
    # 1) Exploit: look near dates that already looked cheap (a deal's neighbors are often cheap too)
    if random.random() < cfg["exploit_share"]:
        good = [d for d in live_deals(con, cfg) if d["pct"] >= 10][:15]
        if good:
            g = random.choice(good)
            depart = date.fromisoformat(g["depart"]) + timedelta(days=random.choice([-7, -5, -3, 3, 5, 7]))
            if depart >= today + timedelta(days=cfg["days_out"]["min"]):
                nights = (date.fromisoformat(g["ret"]) - date.fromisoformat(g["depart"])).days if g["ret"] else 0
                ret = depart + timedelta(days=nights) if nights else None
                return g["dest"], depart.isoformat(), ret.isoformat() if ret else None
    # 2) Explore: random destination (your dream list is weighted heavier) and random dates
    codes = list(DEST)
    weights = [cfg["dream_weight"] if DEST[c]["dream"] else 1 for c in codes]
    dest = random.choices(codes, weights)[0]
    region = region_of(dest)
    depart = today + timedelta(days=random.randint(cfg["days_out"]["min"], cfg["days_out"]["max"]))
    if region in ("USA", "Mexico") and random.random() < cfg["weekend_share"]:
        depart += timedelta(days=(3 - depart.weekday()) % 7 + random.choice([0, 1]))  # Thu or Fri
        nights = random.choice([2, 3])
    else:
        if cfg.get("prefer_weekday_departures") and depart.weekday() in (4, 5, 6):
            depart += timedelta(days=(7 - depart.weekday()))
        pool = cfg["trip_nights_longhaul"] if region in LONG_HAUL else cfg["trip_nights"]
        nights = random.choice(pool) if pool else 0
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
    st_ = res.get("stopover")
    if st_:
        con.execute("""INSERT OR REPLACE INTO stopovers(fetched,dest,depart,ret,price,airline,hours,city,
                       layover_hours,overnight) VALUES(?,?,?,?,?,?,?,?,?,?)""",
                    (date.today().isoformat(), dest, depart, ret, st_["price"], st_["airline"], st_["hours"],
                     st_["city"], st_["layover_hours"], st_["overnight"]))
    con.commit()


# ---------- friendly text ----------

def nice_dates(depart, ret=None):
    """'March 4 - April 5, 2027' instead of 2027-03-04 -> 2027-04-05."""
    a = date.fromisoformat(depart)
    if not ret:
        return f"{a:%B} {a.day}, {a.year} (one-way)"
    b = date.fromisoformat(ret)
    if a.year != b.year:
        return f"{a:%b} {a.day}, {a.year} – {b:%b} {b.day}, {b.year}"
    if a.month == b.month:
        return f"{a:%B} {a.day} – {b.day}, {a.year}"
    return f"{a:%B} {a.day} – {b:%B} {b.day}, {a.year}"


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


# ---------- running + alerts ----------

def run(args):
    cfg = load_config()
    con = db()
    fetch = fetch_mock if args.mock else fetch_serpapi
    budget = args.budget or cfg.get("searches_per_run", 8)
    today = date.today()

    # 0) trips you're watching come first
    watched = [s for s in (watch_search(sp, today) for sp in watch_specs(cfg)) if s][:cfg["watch_per_run"]]
    watched = watched[:budget]
    for w in watched:
        record(con, fetch, cfg, *w)
    budget -= len(watched)
    # 1) re-check current best deals so we learn how long they last (and catch ones that vanished)
    recheck = min(cfg.get("recheck_per_run", 2), budget)
    stale = [d for d in live_deals(con, cfg) if d["pct"] >= cfg["alerts"]["min_percent_below_typical"]
             and d["last_seen"] < today.isoformat()][:recheck]
    for d in stale:
        record(con, fetch, cfg, d["dest"], d["depart"], d["ret"])
    # 2) explore (and exploit) with the rest
    for _ in range(budget - len(stale)):
        record(con, fetch, cfg, *pick_search(con, cfg, today))

    deals = [d for d in live_deals(con, cfg) if d["last_seen"] == today.isoformat() and is_deal(cfg, d)]
    # watched trips: ping on a drop or when your target price is hit
    for d in watch_rows(con, cfg):
        if d["last_seen"] != today.isoformat():
            continue
        tgt = d["watch"]["target"]
        label = d["watch"]["name"] or place(d["dest"])
        if tgt and d["price"] <= float(tgt):
            d["head"] = f"TARGET HIT for {label} (target ${float(tgt):.0f}): "
        elif dropped(cfg, d):
            d["head"] = f"WATCHED TRIP DROPPED for {label} (was ${d['prev']:.0f}): "
        else:
            continue
        d["alert_key"] = f"watch|{d['dest']}|{d['depart']}|{d['ret']}|{d['price']:.0f}"
        deals.append(d)
    alert(con, cfg, deals)
    build_report(con, cfg)


def dropped(cfg, r):
    pct = cfg["alerts"]["drop_percent"]
    return bool(r.get("prev") and r["price"] <= r["prev"] * (1 - pct / 100))


def is_deal(cfg, r):
    t = cfg["alerts"]
    return (r["pct"] >= t["min_percent_below_typical"]
            or r["price"] <= t.get("always_alert_under", {}).get(r["dest"], -1)
            or dropped(cfg, r))


def alert(con, cfg, deals):
    topic = os.environ.get("NTFY_TOPIC") or cfg["alerts"].get("ntfy_topic")
    for d in deals:
        drop = dropped(cfg, d)
        key = d.get("alert_key") or (f"{d['dest']}|{d['depart']}|{d['ret']}" + (f"|drop{d['price']:.0f}" if drop else ""))
        if con.execute("SELECT 1 FROM alerted WHERE key=? AND at >= date('now','-3 day')", (key,)).fetchone():
            continue  # already pinged about this one recently
        head = d.get("head") or (f"PRICE DROP (was ${d['prev']:.0f}): " if drop else "")
        body = f"{head}{fmt(d)}\n{window_text(con, d['first_seen'], d['last_seen'])}"
        print("\nDEAL: " + body)
        if topic:
            title = ("Nonstop " if d["stops"] == 0 else "") + f"{place(d['dest'])} ${d['price']:.0f}"
            if d.get("head"):
                title = ("Target hit: " if d["head"].startswith("TARGET") else "Trip dropped: ") + title
            elif drop:
                title = "Price drop: " + title
            requests.post(f"https://ntfy.sh/{topic}", data=body.encode("utf-8"), timeout=15, headers={
                "Title": title, "Tags": "airplane", "Priority": "high" if (d["pct"] >= 35 or d.get("head")) else "default",
                "Click": gflights_url(cfg["origin"], d["dest"], d["depart"], d["ret"])})
        con.execute("INSERT OR REPLACE INTO alerted VALUES(?, date('now'))", (key,))
        con.commit()


# ---------- the page you open when you're bored ----------

PAGE = r"""<!doctype html><html lang=en data-theme=day><head><meta charset=utf-8>
<meta name=viewport content="width=device-width,initial-scale=1,viewport-fit=cover">
<meta name=theme-color content="#0f6b6b"><title>SLC Flight Deals</title>
<link rel=icon href=icon.png><link rel=apple-touch-icon href=icon.png>
<meta name=apple-mobile-web-app-capable content=yes><meta name=apple-mobile-web-app-title content="SLC Flights">
<style>
:root,[data-theme=day]{--page:#0f6b6b;--card:#fbf1d4;--ink:#2b1b12;--mut:#6a5842;--line:#d8c186;--red:#c1272d;--red2:#8c1d18;--gold:#f2a900;--teal:#0e7c7b;--green:#1f7a45;--amber:#a85400;--chip:#f0dfae;--chipb:#d8c186;--onpage:#fbf1d4;--nsbg:#d3eedb;--nsink:#14532d;--stbg:#ffe0a8;--stink:#6b3300;--drbg:#e5d6f6;--drink:#46277f;--tok:#fbf1d4;--tokink:#2b1b12;--gobg:#0e7c7b;--goink:#fff;--pat:.16}
[data-theme=night]{--page:#0d1424;--card:#1c2540;--ink:#f6ecd0;--mut:#b4bdd2;--line:#3a4875;--red:#e04a4f;--red2:#9c2b30;--gold:#f2b632;--teal:#4cc9c6;--green:#46d68c;--amber:#ffb454;--chip:#2a3558;--chipb:#3e4d7d;--onpage:#f6ecd0;--nsbg:#123d2c;--nsink:#58e8a1;--stbg:#3f2f12;--stink:#ffc36b;--drbg:#3a2660;--drink:#d9b8ff;--tok:#1c2540;--tokink:#f6ecd0;--gobg:#4cc9c6;--goink:#06201f;--pat:.07}
*{box-sizing:border-box}
body{margin:0;background:var(--page);color:var(--ink);font:16px/1.45 -apple-system,BlinkMacSystemFont,"Segoe UI",Roboto,sans-serif;min-height:100vh}
body:before{content:"";position:fixed;inset:0;z-index:-1;opacity:var(--pat);background:url("data:image/svg+xml,%3Csvg xmlns='http://www.w3.org/2000/svg' width='44' height='44'%3E%3Cpath d='M22 6L38 22L22 38L6 22Z' fill='none' stroke='%23f2c14e' stroke-width='2'/%3E%3C/svg%3E")}
:focus-visible{outline:3px solid var(--gold);outline-offset:2px}
.pk{display:block;width:100%;height:42px}
header{max-width:780px;margin:auto;padding:12px 18px 6px;display:flex;justify-content:space-between;align-items:flex-start;gap:12px}
h1{margin:0;font:800 34px/1.05 Rockwell,"Rockwell Nova","Roboto Slab",Georgia,serif;color:var(--onpage);text-shadow:2px 2px 0 var(--red2);letter-spacing:.2px}
.sub{color:var(--onpage);font-size:15px;margin-top:6px;opacity:.92}
.sub b{font-weight:700}
button,select{font:700 14px inherit;font-family:inherit}
.theme,.tabs button,.bar button{background:var(--tok);color:var(--tokink);border:2px solid var(--red2);border-radius:99px;padding:7px 14px;cursor:pointer}
.tabs button.on,.bar button.on{background:var(--red);color:#fbf1d4}
.tabs,.bar{max-width:780px;margin:auto;padding:7px 18px;display:flex;gap:8px;flex-wrap:wrap;align-items:center}
.tabs button{font-size:15px;padding:8px 16px}
.bar select{background:var(--tok);color:var(--tokink);border:2px solid var(--red2);border-radius:12px;padding:8px 10px}
.wrap{max-width:780px;margin:auto;padding:4px 14px 40px}
.card,.lcard{position:relative;background:var(--card);border:4px solid var(--red2);border-radius:18px;margin:18px 0;padding:16px 16px 14px;outline:2px dashed var(--gold);outline-offset:-10px;box-shadow:0 6px 0 #0004}
.card.best{border-color:var(--gold);box-shadow:0 0 0 3px var(--red2),0 6px 0 #0004}
.card.watch{border-color:var(--teal)}
.ph{height:196px;position:relative;border-radius:8px;overflow:hidden;background:linear-gradient(135deg,#0e7c7b,#0a4f66) center/cover;box-shadow:0 0 0 3px var(--card),0 0 0 6px var(--red)}
.ph:before{content:"";position:absolute;inset:0;background:linear-gradient(transparent 50%,rgba(20,8,4,.4))}
.ph>*{position:absolute}
.num{left:10px;top:10px;width:40px;height:40px;border-radius:50%;background:#fbf1d4;color:#8c1d18;border:3px solid #c1272d;display:grid;place-items:center;font:800 19px/1 Rockwell,"Roboto Slab",Georgia,serif}
.star{left:58px;top:10px;width:40px;height:40px;border-radius:50%;background:#fbf1d4;color:#8c1d18;border:3px solid #c1272d;font-size:19px;line-height:1;cursor:pointer;padding:0}
.star.on{background:var(--gold)}
.price{right:10px;top:10px;background:#c1272d;color:#fbf1d4;border:3px solid #fbf1d4;border-radius:12px;padding:5px 11px 4px;text-align:center;font:800 27px/1 Rockwell,"Roboto Slab",Georgia,serif;box-shadow:0 3px 0 #8c1d18}
.price small{display:block;margin-top:3px;font:600 11px/1 -apple-system,"Segoe UI",sans-serif}
.ban{left:12px;right:12px;bottom:12px;text-align:center;background:#c1272d;color:#fbf1d4;border:3px solid #f2a900;box-shadow:0 0 0 2px #8c1d18;border-radius:7px;padding:5px 10px 6px}
.route{font-size:12px;opacity:.92}
.dest{font:800 21px/1.12 Rockwell,"Roboto Slab",Georgia,serif;text-transform:uppercase;letter-spacing:.6px}
.dest small{font:600 12px -apple-system,"Segoe UI",sans-serif;opacity:.9;letter-spacing:0}
.body{padding:16px 2px 0}
.dates{font:800 21px/1.2 Rockwell,"Roboto Slab",Georgia,serif}
.nights{color:var(--mut);font:500 14px -apple-system,"Segoe UI",sans-serif}
.chips{display:flex;gap:6px;flex-wrap:wrap;margin:11px 0 2px}
.chip{font-size:13.5px;font-weight:600;padding:4px 10px;border-radius:8px;background:var(--chip);color:var(--ink);border:1.5px solid var(--chipb)}
.chip.ns{background:var(--nsbg);color:var(--nsink);border-color:transparent}
.chip.st{background:var(--stbg);color:var(--stink);border-color:transparent}
.chip.deal{background:var(--green);color:#fff;border-color:transparent}
[data-theme=night] .chip.deal{color:#04170f}
.chip.wow{background:var(--gold);color:#2b1b12;border:2px solid var(--red2);font:800 14px Rockwell,"Roboto Slab",Georgia,serif}
.chip.ok{color:var(--mut)}
.chip.dream{background:var(--drbg);color:var(--drink);border-color:transparent}
.chip.watch{background:var(--teal);color:#fff;border-color:transparent}
[data-theme=night] .chip.watch{color:#06201f}
.trend{display:flex;align-items:center;gap:10px;margin:11px 0 0;font-size:13.5px;color:var(--mut)}
.trend b{color:var(--green)}.trend b.up{color:var(--amber)}
details.tips{margin-top:12px}
details.tips summary{cursor:pointer;font-weight:700;color:var(--teal);font-size:15px}
details.tips ul{margin:8px 0 0;padding-left:20px;font-size:14.5px;line-height:1.5}details.tips li{margin:5px 0}
.foot{display:flex;justify-content:space-between;align-items:center;gap:12px;margin-top:14px;padding-top:12px;border-top:2px dashed var(--line)}
.win{font-size:13.5px;color:var(--amber);font-weight:600}.seen{font-size:13px;color:var(--mut)}
a.go{background:var(--gobg);color:var(--goink);text-decoration:none;font-weight:800;font-size:15px;padding:11px 16px;border-radius:10px;white-space:nowrap;box-shadow:0 3px 0 #0004}
.empty{color:var(--onpage);text-align:center;padding:40px 0;font-size:16px}
.note{color:var(--onpage);opacity:.85;font-size:13px;max-width:780px;margin:0 auto;padding:0 18px 34px}
.tblwrap{overflow-x:auto;border:3px solid var(--red2);border-radius:14px;background:var(--card)}
table.m{border-collapse:collapse;font-size:14px;min-width:100%}
table.m th,table.m td{padding:9px 10px;text-align:center;white-space:nowrap;border-bottom:1px solid var(--line)}
table.m th:first-child,table.m td:first-child{text-align:left;position:sticky;left:0;background:var(--card);font-weight:700;color:var(--ink);border-right:1px solid var(--line)}
table.m th{color:var(--mut);font-weight:700}table.m td{color:var(--mut)}
table.m td.v{color:var(--ink);font-weight:700}table.m td.low{color:var(--green);font-weight:800}
tr.rg td{background:var(--chip);color:var(--ink);font:800 14px Rockwell,"Roboto Slab",Georgia,serif;text-align:left;position:static}
</style></head><body>
<svg class=pk viewBox="0 0 264 42" preserveAspectRatio="none" aria-hidden=true><defs><pattern id=fl width=264 height=42 patternUnits=userSpaceOnUse>
<g stroke="#8c1d18" stroke-width="1">
<polygon points="0,4 44,4 44,30 33,40 22,30 11,40 0,30" fill="#d6246e"/><polygon points="44,4 88,4 88,30 77,40 66,30 55,40 44,30" fill="#f58220"/>
<polygon points="88,4 132,4 132,30 121,40 110,30 99,40 88,30" fill="#f2c200"/><polygon points="132,4 176,4 176,30 165,40 154,30 143,40 132,30" fill="#3aa655"/>
<polygon points="176,4 220,4 220,30 209,40 198,30 187,40 176,30" fill="#2a7fd4"/><polygon points="220,4 264,4 264,30 253,40 242,30 231,40 220,30" fill="#8a5ad6"/></g>
<g style="fill:var(--page)"><circle cx="22" cy="14" r="4"/><circle cx="66" cy="14" r="4"/><circle cx="110" cy="14" r="4"/><circle cx="154" cy="14" r="4"/><circle cx="198" cy="14" r="4"/><circle cx="242" cy="14" r="4"/></g>
</pattern></defs><line x1=0 y1=4 x2=264 y2=4 stroke="#8c1d18" stroke-width=3 /><rect width=100% height=42 fill="url(#fl)"/></svg>
<header><div><h1>SLC Flight Deals</h1>
<div class=sub><b>Lotería de vuelos.</b> Nonstop, fast, and a good price.</div>
<div class=sub style="font-size:13.5px;margin-top:2px">Updated %%UPDATED%%, %%N%% fares checked</div></div>
<button class=theme id=theme>Night</button></header>
<div class=tabs><button class=on data-tab=deals>Deals</button><button data-tab=months>By month</button><button data-tab=layovers>Layover trips</button></div>
<section id=deals>
<div class=bar><button class=on data-f=all>All</button><button data-f=ns>Nonstop</button><button data-f=deal>Best deals</button><button data-f=wow>Wow deals</button><button data-f=roots>Roots</button><button data-f=dream>Dream list</button><button data-f=watch>Watching</button><button data-f=fav>&#9733; Saved</button></div>
<div class=bar><select id=region><option value=all>All places</option>%%REGIONS%%</select>
<select id=vibe><option value=all>Any vibe</option><option value=beach>Beach</option><option value=city>Big city</option><option value=food>Food trip</option><option value=history>History &amp; culture</option><option value=nature>Nature &amp; hikes</option><option value=nightlife>Nightlife</option></select>
<select id=budget><option value=0>Any price</option><option value=200>Under $200</option><option value=400>Under $400</option><option value=800>Under $800</option><option value=1200>Under $1,200</option></select>
<select id=sort><option value=best>Best match</option><option value=cheap>Cheapest</option><option value=fast>Fastest</option><option value=soon>Soonest</option></select></div>
<div class=wrap id=list>%%CARDS%%<div class=empty id=none style="display:none">Nothing matches that filter yet.</div></div>
</section>
<section id=months style="display:none"><div class=wrap>
<p class=sub style="margin:8px 4px 12px">Cheapest fare we've found for each month (fast routes only). &#9679; = nonstop. Green = cheapest month for that place. It fills in as more searches run.</p>
%%MONTHS%%</div></section>
<section id=layovers style="display:none"><div class=wrap>
<p class=sub style="margin:8px 4px 12px">Long layovers (about 6 to 30 hours) on the way to far-away places, so you can see a city for a day and then fly on. Sorted by how little extra they cost. Some airlines also run official stopover programs (for example TAP Air Portugal and Icelandair), so check their sites for free or cheap stopovers.</p>
%%LAYOVERS%%</div></section>
<div class=note>Check passport and visa rules before booking international trips. Photos from Wikipedia. Prices come from Google Flights and can change quickly.</div>
<script>
const $=s=>document.querySelector(s),$$=s=>[...document.querySelectorAll(s)];
function st(k,v){try{if(v===undefined)return localStorage.getItem(k);localStorage.setItem(k,v)}catch(e){return null}}
let favs=new Set(JSON.parse(st('slcfav')||'[]')),filt='all';
const root=document.documentElement;
function theme(t){root.dataset.theme=t;$('#theme').textContent=t==='day'?'Night':'Day';st('slctheme',t)}
theme(st('slctheme')==='night'?'night':'day');$('#theme').onclick=()=>theme(root.dataset.theme==='day'?'night':'day');
$$('.tabs button').forEach(b=>b.onclick=()=>{$$('.tabs button').forEach(x=>x.classList.toggle('on',x===b));
 ['deals','months','layovers'].forEach(id=>$('#'+id).style.display=b.dataset.tab===id?'':'none')});
const keyf={best:c=>+c.dataset.rank,cheap:c=>+c.dataset.price,fast:c=>+c.dataset.hours||999,soon:c=>+c.dataset.depart};
const pin=c=>favs.has(c.dataset.key)||c.dataset.watch==='1';
function apply(){
 const list=$('#list'),cards=$$('.card'),r=$('#region').value,s=$('#sort').value,vb=$('#vibe').value,bd=+$('#budget').value;
 cards.sort((a,b)=>(pin(b)-pin(a))||(keyf[s](a)-keyf[s](b)));
 let shown=0;
 cards.forEach(c=>{list.insertBefore(c,$('#none'));
  const ok=(filt==='all'||(filt==='fav'?favs.has(c.dataset.key):c.dataset[filt]==='1'))&&(r==='all'||c.dataset.region===r)&&(vb==='all'||(' '+c.dataset.vibes+' ').includes(' '+vb+' '))&&(!bd||+c.dataset.price<=bd);
  c.style.display=ok?'':'none';if(ok)shown++;const nm=c.querySelector('.num');if(nm&&ok)nm.textContent=shown;
  c.querySelector('.star').classList.toggle('on',favs.has(c.dataset.key));c.querySelector('.star').textContent=favs.has(c.dataset.key)?'★':'☆'});
 $('#none').style.display=shown?'none':''}
$$('.bar button').forEach(b=>b.onclick=()=>{$$('.bar button').forEach(x=>x.classList.toggle('on',x===b));filt=b.dataset.f;apply()});
$('#region').onchange=$('#sort').onchange=$('#vibe').onchange=$('#budget').onchange=apply;
$('#list').addEventListener('click',e=>{const b=e.target.closest('.star');if(!b)return;
 const k=b.closest('.card').dataset.key;favs.has(k)?favs.delete(k):favs.add(k);st('slcfav',JSON.stringify([...favs]));apply()});
async function photo(w){const c=st('slcp:'+w);if(c)return c;
 try{const r=await fetch('https://en.wikipedia.org/api/rest_v1/page/summary/'+w);const j=await r.json();
  const u=j.thumbnail&&j.thumbnail.source;if(u){st('slcp:'+w,u);return u}}catch(e){}return null}
const io='IntersectionObserver' in window?new IntersectionObserver(es=>es.forEach(async e=>{if(!e.isIntersecting)return;io.unobserve(e.target);
 const u=await photo(e.target.dataset.wiki);if(u)e.target.style.backgroundImage='url("'+u+'")'}),{rootMargin:'300px'}):null;
$$('.ph').forEach(p=>io?io.observe(p):photo(p.dataset.wiki).then(u=>u&&(p.style.backgroundImage='url("'+u+'")')));
apply();
</script></body></html>"""


def clean_airport(name):
    for junk in (" International Airport", " Airport", " Intl"):
        name = name.replace(junk, "")
    return name.strip()


def stopover_rows(con, cfg):
    """Newest long-layover fare per trip, with the normal fare for the same dates for comparison."""
    con.row_factory = sqlite3.Row
    newest = {}
    for r in con.execute("SELECT * FROM stopovers WHERE depart >= date('now') ORDER BY fetched"):
        newest[(r["dest"], r["depart"], r["ret"])] = dict(r)
    con.row_factory = None
    rows = []
    for k, r in newest.items():
        b = con.execute("SELECT price FROM prices WHERE dest=? AND depart=? AND ret IS ? ORDER BY fetched DESC LIMIT 1", k).fetchone()
        r["base"] = b[0] if b else None
        if r["price"] <= cfg["max_price_longhaul"]:
            rows.append(r)
    rows.sort(key=lambda r: (r["price"] - (r["base"] or r["price"]), r["price"]))  # smallest extra cost first
    per, out = {}, []
    for r in rows:
        per[r["dest"]] = per.get(r["dest"], 0) + 1
        if per[r["dest"]] <= cfg["stopover_per_dest"]:
            out.append(r)
    return out[:cfg["stopover_limit"]]


def stopover_card(cfg, r):
    info = DEST.get(r["dest"], {})
    city = html.escape(clean_airport(r["city"]))
    n = ""
    if r["ret"]:
        nn = (date.fromisoformat(r["ret"]) - date.fromisoformat(r["depart"])).days
        n = f" <span class=nights>&middot; {nn} nights</span>"
    delta = None if r["base"] is None else r["price"] - r["base"]
    chips = [f"<span class='chip ns'>{nice_duration(r['layover_hours'])} in {city}</span>"]
    if r["overnight"]:
        chips.append("<span class='chip dream'>Overnight</span>")
    if delta is not None:
        chips.append("<span class='chip deal'>No extra cost</span>" if delta <= 0
                     else f"<span class=chip>+${delta:.0f} vs fastest option</span>")
    chips.append(f"<span class=chip>{html.escape(str(r['airline']))}</span>")
    if r["hours"]:
        chips.append(f"<span class=chip>{nice_duration(r['hours'])} total travel</span>")
    return (
        f"<div class=lcard><div class=ph data-wiki='{info.get('wiki', '')}'><span class=num>&#9992;&#xFE0E;</span>"
        f"<div class=ban><div class=route>from Salt Lake City, stop in {city}</div>"
        f"<div class=dest>{html.escape(place(r['dest']))} <small>{r['dest']}</small></div></div>"
        f"<div class=price>${r['price']:.0f}<small>round trip</small></div></div>"
        f"<div class=body><div class=dates>{nice_dates(r['depart'], r['ret']).replace(' (one-way)', '')}{n}</div>"
        f"<div class=chips>{''.join(chips)}</div>"
        f"<div class=seen style='margin-top:10px'>Land in {city}, explore, then fly on to {html.escape(place(r['dest']).split(',')[0])}. "
        f"On Google Flights, pick the option with the {city} layover.</div>"
        f"<div class=foot><div class=seen>Last checked {ago(r['fetched'])}</div>"
        f"<a class=go href=\"{gflights_url(cfg['origin'], r['dest'], r['depart'], r['ret'])}\">Book flight</a></div></div></div>")


def sparkline(values, w=96, h=26):
    lo, hi = min(values), max(values)
    span = (hi - lo) or 1
    pts = " ".join(f"{i * w / (len(values) - 1):.1f},{h - 3 - (v - lo) / span * (h - 6):.1f}"
                   for i, v in enumerate(values))
    color = "var(--green)" if values[-1] <= values[0] else "var(--amber)"
    return (f"<svg width={w} height={h} viewBox='0 0 {w} {h}'><polyline points='{pts}' fill=none "
            f"stroke='{color}' stroke-width=2 stroke-linecap=round stroke-linejoin=round /></svg>")


def price_history(con, d):
    return [r[0] for r in con.execute(
        "SELECT price FROM prices WHERE dest=? AND depart=? AND ret IS ? ORDER BY fetched",
        (d["dest"], d["depart"], d["ret"]))]


def month_table(deals):
    today = date.today()
    months, y, m = [], today.year, today.month
    for _ in range(13):
        months.append((y, m))
        m += 1
        if m > 12:
            m, y = 1, y + 1
    best = {}
    for d in deals:
        dt = date.fromisoformat(d["depart"])
        k = (d["dest"], (dt.year, dt.month))
        if k not in best or d["price"] < best[k][0]:
            best[k] = (d["price"], d["stops"] == 0)
    codes = {d["dest"] for d in deals}
    if not codes:
        return "<div class=empty>No fares yet. Check back after the next run.</div>"
    head = "".join(f"<th>{date(y, m, 1):%b '%y}</th>" for y, m in months)
    rows, cur = [], None
    for c in sorted(codes, key=lambda c: (REGION_ORDER.index(region_of(c)) if region_of(c) in REGION_ORDER else 99,
                                          place(c))):
        if region_of(c) != cur:
            cur = region_of(c)
            rows.append(f"<tr class=rg><td colspan={len(months) + 1}>{html.escape(cur)}</td></tr>")
        prices = [best[(c, mo)][0] for mo in months if (c, mo) in best]
        low = min(prices) if prices else None
        cells = []
        for mo in months:
            if (c, mo) in best:
                p, ns = best[(c, mo)]
                cells.append(f"<td class='v{' low' if p == low else ''}'>${p:.0f}{' &#9679;' if ns else ''}</td>")
            else:
                cells.append("<td>&ndash;</td>")
        rows.append(f"<tr><td>{html.escape(place(c).split(',')[0])}</td>{''.join(cells)}</tr>")
    return f"<div class=tblwrap><table class=m><tr><th>Place</th>{head}</tr>{''.join(rows)}</table></div>"


def card_html(con, cfg, d, rank, first=False):
    info = DEST.get(d["dest"], {})
    spec = d.get("watch")
    nonstop = d["stops"] == 0
    is_good = d["pct"] >= cfg["alerts"]["min_percent_below_typical"] * 0.8
    nights = ""
    if d["ret"]:
        n = (date.fromisoformat(d["ret"]) - date.fromisoformat(d["depart"])).days
        nights = f" <span class=nights>&middot; {n} nights</span>"
    chips = []
    if spec:
        chips.append("<span class='chip watch'>Watching</span>")
        if spec.get("target"):
            chips.append(f"<span class=chip>Target ${float(spec['target']):.0f}</span>")
    chips.append("<span class='chip ns'>Nonstop</span>" if nonstop
                 else f"<span class='chip st'>{d['stops']} stop{'s' if d['stops'] > 1 else ''}</span>")
    if d["hours"]:
        chips.append(f"<span class=chip>{nice_duration(d['hours'])} each way</span>")
    chips.append(f"<span class=chip>{html.escape(str(d['airline']))}</span>")
    if d["pct"] >= 30:
        chips.append(f"<span class='chip wow'>&iexcl;Loter&iacute;a! {d['pct']:.0f}% below usual</span>")
    elif d["pct"] > 0:
        chips.append(f"<span class='chip deal'>{d['pct']:.0f}% below usual</span>")
    else:
        chips.append("<span class='chip ok'>Regular price</span>")
    if info.get("dream") and not spec:
        chips.append("<span class='chip dream'>Dream list</span>")
    hist = price_history(con, d)
    trend = ""
    if len(hist) >= 2:
        diff = hist[-1] - hist[0]
        word = (f"<b>down ${-diff:.0f}</b>" if diff < 0 else f"<b class=up>up ${diff:.0f}</b>"
                if diff > 0 else "<b>flat</b>")
        trend = (f"<div class=trend>{sparkline(hist)}<span>{word} since first seen "
                 f"(${hist[0]:.0f} &rarr; ${hist[-1]:.0f})</span></div>")
    elif d.get("prev") and d["price"] < d["prev"]:
        trend = f"<div class=trend><span><b>down ${d['prev'] - d['price']:.0f}</b> from last check</span></div>"
    tips = ""
    if info.get("tips"):
        lis = "".join(f"<li>{html.escape(t)}</li>" for t in info["tips"])
        tips = (f"<details class=tips><summary>Things to do in {html.escape(place(d['dest']).split(',')[0])}"
                f"</summary><ul>{lis}</ul></details>")
    key = f"{d['dest']}|{d['depart']}|{d['ret']}"
    why = f"vs {d['why']}" if d["pct"] > 0 else ""
    title = html.escape(spec["name"]) if spec and spec.get("name") else html.escape(place(d["dest"]))
    cls = "card" + (" watch" if spec else " best" if first else "")
    return (
        f"<div class='{cls}' data-key='{key}' data-region='{html.escape(region_of(d['dest']))}' "
        f"data-ns={int(nonstop)} data-deal={int(is_good)} data-watch={int(bool(spec))} data-rank={rank} "
        f"data-wow={int(d['pct'] >= 30)} data-roots={int(region_of(d['dest']) == 'Mexico')} "
        f"data-dream={int(bool(info.get('dream')))} data-vibes='{' '.join(info.get('vibes', []))}' "
        f"data-price={d['price']:.0f} data-hours={d['hours'] or 0} data-depart={date.fromisoformat(d['depart']).toordinal()}>"
        f"<div class=ph data-wiki='{info.get('wiki', '')}'><span class=num></span><button class=star aria-label='Save this flight'>&#9734;</button>"
        f"<div class=ban><div class=route>from Salt Lake City</div>"
        f"<div class=dest>{title} <small>{d['dest']}</small></div></div>"
        f"<div class=price>${d['price']:.0f}<small>{'round trip' if d['ret'] else 'one way'}</small></div></div>"
        f"<div class=body><div class=dates>{nice_dates(d['depart'], d['ret']).replace(' (one-way)', '')}{nights}</div>"
        f"<div class=chips>{''.join(chips)}</div>{trend}{tips}"
        f"<div class=foot><div><div class=win>&#9201; {window_text(con, d['first_seen'], d['last_seen'])}</div>"
        f"<div class=seen>Last checked {ago(d['last_seen'])} {why}</div></div>"
        f"<a class=go href=\"{gflights_url(cfg['origin'], d['dest'], d['depart'], d['ret'])}\">Book flight</a></div></div></div>")


def build_report(con, cfg):
    all_deals = live_deals(con, cfg)
    watched = watch_rows(con, cfg)
    watched_keys = {(w["dest"], w["depart"], w["ret"]) for w in watched}
    # keep the list varied: at most N cards per destination
    seen, deals = {}, []
    for d in all_deals:
        if (d["dest"], d["depart"], d["ret"]) in watched_keys:
            continue
        seen[d["dest"]] = seen.get(d["dest"], 0) + 1
        if seen[d["dest"]] <= cfg["page_per_dest"]:
            deals.append(d)
    deals = deals[:cfg["page_limit"]]
    cards = [card_html(con, cfg, w, rank=-100 + i) for i, w in enumerate(watched)]
    cards += [card_html(con, cfg, d, rank=i, first=(i == 0)) for i, d in enumerate(deals)]
    regions = sorted({region_of(d["dest"]) for d in deals + watched},
                     key=lambda r: REGION_ORDER.index(r) if r in REGION_ORDER else 99)
    n = con.execute("SELECT COUNT(*) FROM prices").fetchone()[0]
    stops = stopover_rows(con, cfg)
    today = date.today()
    page = (PAGE.replace("%%UPDATED%%", f"{today:%b} {today.day}, {today.year}").replace("%%N%%", str(n))
            .replace("%%REGIONS%%", "".join(f"<option>{html.escape(r)}</option>" for r in regions))
            .replace("%%MONTHS%%", month_table(all_deals))
            .replace("%%LAYOVERS%%", "".join(stopover_card(cfg, r) for r in stops)
                     or "<div class=empty>No long-layover trips found yet. These show up as far-away routes get searched.</div>")
            .replace("%%CARDS%%", "".join(cards) or "<div class=empty>No deals yet. Check back after the next run.</div>"))
    (HERE / "deals.html").write_text(page, encoding="utf-8")
    print(f"\nWrote {HERE / 'deals.html'} ({len(cards)} cards, {len(watched)} watched)")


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
