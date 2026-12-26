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
import argparse, base64, copy, html, json, os, random, sqlite3, statistics, sys, time, zlib
from datetime import date, timedelta
from pathlib import Path

import requests
import yaml

HERE = Path(__file__).parent
DB = HERE / "prices.db"

LONG_HAUL = {"Europe", "Asia", "South America", "Middle East", "Africa", "Oceania"}
SHORT_INTL = {"Mexico", "Caribbean", "Central America"}
REGION_ORDER = ["Mexico", "Caribbean", "Central America", "Asia", "Europe", "South America", "Africa", "Oceania", "Middle East", "USA"]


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

def _nd(name, region, wiki, tips):
    return D(name, region, wiki, tips, False)


DEST.update({
    "DUB": _nd("Dublin, Ireland", "Europe", "Dublin", ["Pint of Guinness at the Storehouse, then live music in Temple Bar", "Trinity College and the Book of Kells", "Day trip to the Cliffs of Moher or the Wicklow Mountains"]),
    "KEF": _nd("Reykjavik, Iceland", "Europe", "Reykjav%C3%ADk", ["Soak in the Blue Lagoon or a local geothermal pool", "Drive the Golden Circle: Thingvellir, Geysir and Gullfoss", "Northern lights tours in the dark months (roughly September to March)"]),
    "ATH": _nd("Athens, Greece", "Europe", "Athens", ["The Acropolis and the Parthenon", "Eat souvlaki and gyros around Monastiraki", "Day trip to Cape Sounion for a sunset temple view"]),
    "IST": _nd("Istanbul, Turkey", "Europe", "Istanbul", ["Hagia Sophia, the Blue Mosque and the Grand Bazaar", "A Bosphorus ferry between Europe and Asia", "Turkish breakfast, simit and baklava"]),
    "LIM": _nd("Lima, Peru", "South America", "Lima", ["Ceviche in Miraflores, widely called the food capital of South America", "Walk the cliffs of Barranco and Miraflores", "Fly on to Cusco for Machu Picchu"]),
    "SCL": _nd("Santiago, Chile", "South America", "Santiago", ["Ride the funicular up Cerro San Cristobal", "Day trip to Valparaiso or the Casablanca wine valley", "The Andes are close: ski in winter, hike in summer"]),
    "EZE": _nd("Buenos Aires, Argentina", "South America", "Buenos_Aires", ["Beef at a parrilla steakhouse, with Malbec", "Watch tango in San Telmo or La Boca", "Recoleta Cemetery and the Ateneo Grand Splendid bookstore"]),
    "SJO": _nd("San Jose, Costa Rica", "Central America", "San_Jos%C3%A9,_Costa_Rica", ["Cloud forests and hot springs near Arenal volcano", "Beaches on both coasts, about 2 to 4 hours away", "Coffee farm tours near the capital"]),
    "PTY": _nd("Panama City, Panama", "Central America", "Panama_City", ["Watch ships pass through the Panama Canal at Miraflores Locks", "Walk Casco Viejo, the old town", "Day trip to the San Blas islands"]),
    "SJU": _nd("San Juan, Puerto Rico", "Caribbean", "San_Juan,_Puerto_Rico", ["Walk Old San Juan and visit El Morro fort", "Mofongo and fresh seafood", "Bioluminescent bay kayaking (Fajardo or Vieques)"]),
    "PUJ": _nd("Punta Cana, Dominican Republic", "Caribbean", "Punta_Cana", ["White-sand beaches and all-inclusive resorts", "Day trip to Saona Island", "Cave swimming at Hoyo Azul"]),
    "SGN": _nd("Ho Chi Minh City, Vietnam", "Asia", "Ho_Chi_Minh_City", ["Pho, banh mi and street food on every corner", "Cu Chi Tunnels and the War Remnants Museum", "Mekong Delta day trip"]),
    "SIN": _nd("Singapore, Singapore", "Asia", "Singapore", ["Hawker centers: chicken rice, laksa and chili crab", "Gardens by the Bay and the Supertrees light show", "Free to wander: Little India, Chinatown and Kampong Glam"]),
    "DEL": _nd("Delhi, India", "Asia", "Delhi", ["Old Delhi street food and Jama Masjid", "Humayun's Tomb and the Red Fort", "Day trip to the Taj Mahal in Agra"]),
    "CPT": _nd("Cape Town, South Africa", "Africa", "Cape_Town", ["Table Mountain by cable car or on foot", "Drive the Cape Peninsula to Boulders Beach penguins", "Wine tasting in Stellenbosch and Franschhoek"]),
    "CMN": _nd("Casablanca, Morocco", "Africa", "Casablanca", ["Hassan II Mosque, one of the largest in the world", "Day trip to Marrakech or Rabat", "Tagine and mint tea"]),
    "SYD": _nd("Sydney, Australia", "Oceania", "Sydney", ["Opera House and a walk over the Harbour Bridge", "Bondi to Coogee coastal walk", "Ferry to Manly and the Blue Mountains day trip"]),
})
VIBES["beach"] += " SJU PUJ SYD SJO"
VIBES["city"] += " DUB ATH IST LIM SCL EZE PTY SGN SIN DEL CPT CMN SYD"
VIBES["food"] += " IST LIM SGN SIN DEL ATH EZE CMN DUB"
VIBES["history"] += " ATH IST DUB DEL CMN LIM"
VIBES["nature"] += " KEF SJO SCL CPT SYD"
VIBES["nightlife"] += " EZE SJU SGN SIN DUB IST"
DEST.update({
    "JTR": _nd("Santorini, Greece", "Europe", "Santorini", ["Watch sunset in Oia", "Walk the caldera path from Fira to Oia", "Local wine from volcanic soil and fresh seafood in Ammoudi Bay"]),
    "HER": _nd("Crete, Greece", "Europe", "Crete", ["Knossos, the Minoan palace near Heraklion", "Day trips to the beaches around Chania and Rethymno", "Hike the Samaria Gorge (open roughly May to October)"]),
    "SAL": _nd("San Salvador, El Salvador", "Central America", "San_Salvador", ["Surf and beach towns like El Tunco and El Zonte, under an hour away", "Eat pupusas, the national dish", "The Ruta de las Flores: coffee towns and food markets in the west"]),
    "GUA": _nd("Guatemala City, Guatemala", "Central America", "Antigua_Guatemala", ["Antigua, a colonial town about an hour away with volcano views", "Hike Pacaya volcano", "Lake Atitlan, a few hours away"]),
    "BZE": _nd("Belize City, Belize", "Central America", "Belize_City", ["Snorkel or dive the Belize Barrier Reef", "Great Blue Hole day trips", "Mayan ruins at Xunantunich and Altun Ha"]),
    "SPU": _nd("Split, Croatia", "Europe", "Split,_Croatia", ["Diocletian's Palace in the old town", "Ferry to the islands of Hvar and Brac", "Day trip to Krka waterfalls"]),
    "DBV": _nd("Dubrovnik, Croatia", "Europe", "Dubrovnik", ["Walk the old city walls", "Ferry to Lokrum island", "Cable car up Mount Srd for the view"]),
    "PRG": _nd("Prague, Czechia", "Europe", "Prague", ["Prague Castle and Charles Bridge", "Czech beer and goulash in a traditional pub", "Day trip to the bone church in Kutna Hora"]),
    "BUD": _nd("Budapest, Hungary", "Europe", "Budapest", ["Soak in a thermal bath such as Szechenyi", "Buda Castle and the Fisherman's Bastion", "Ruin bars in the old Jewish Quarter"]),
    "VCE": _nd("Venice, Italy", "Europe", "Venice", ["Ride the vaporetto along the Grand Canal", "St. Mark's Square and the basilica", "Day trip to the islands of Murano and Burano"]),
    "NAP": _nd("Naples, Italy", "Europe", "Naples", ["Eat the original Neapolitan pizza", "Day trips to Pompeii and Mount Vesuvius", "Ferry to Capri or head down the Amalfi Coast"]),
    "TBS": _nd("Tbilisi, Georgia", "Asia", "Tbilisi", ["Khachapuri and khinkali dumplings", "Sulfur baths in the old town", "Day trip to the Kakheti wine region or the mountains near Kazbegi"]),
    "RAK": _nd("Marrakech, Morocco", "Africa", "Marrakesh", ["Wander the Jemaa el-Fnaa square and the souks", "Stay in a riad inside the medina", "Day trip to the Atlas Mountains"]),
    "TPE": _nd("Taipei, Taiwan", "Asia", "Taipei", ["Night markets such as Shilin and Raohe", "Taipei 101 and the hot springs at Beitou", "Day trip to Jiufen"]),
    "HKT": _nd("Phuket, Thailand", "Asia", "Phuket_Province", ["Boat trips to the Phi Phi islands and Phang Nga Bay", "Old Phuket Town and its street food", "Beaches like Kata, Karon and Patong"]),
    "CTG": _nd("Cartagena, Colombia", "South America", "Cartagena,_Colombia", ["The walled old city and Getsemani street art", "Boat to the Rosario Islands", "Fresh ceviche and arepas de huevo"]),
    "PVR": _nd("Puerto Vallarta, Mexico", "Mexico", "Puerto_Vallarta", ["The Malecon boardwalk and its sculptures", "Boat to Yelapa or Las Caletas", "Whale watching (roughly December to March)"]),
    "OAX": _nd("Oaxaca, Mexico", "Mexico", "Oaxaca_City", ["Mole, tlayudas and a mezcal tasting", "Monte Alban ruins", "Hierve el Agua petrified waterfalls"]),
    "CUZ": _nd("Cusco, Peru", "South America", "Cusco", ["Machu Picchu by train from Ollantaytambo", "The Sacred Valley ruins and markets", "Cusco sits near 11,000 feet, so rest the first day"]),
    "AUA": _nd("Aruba, Aruba", "Caribbean", "Aruba", ["Eagle Beach and Palm Beach", "Arikok National Park", "Snorkel the Antilla shipwreck"]),
})
VIBES["beach"] += " JTR HER SAL BZE SPU DBV HKT PVR AUA CTG"
VIBES["city"] += " PRG BUD VCE NAP TBS RAK TPE CTG CUZ GUA"
VIBES["food"] += " NAP TBS RAK TPE HKT OAX CTG PRG BUD SAL VCE"
VIBES["history"] += " JTR HER SPU DBV PRG BUD VCE NAP TBS RAK CTG CUZ OAX GUA"
VIBES["nature"] += " SAL GUA BZE CUZ HKT OAX AUA HER"
VIBES["nightlife"] += " BUD PRG PVR TPE SAL"

for _v, _codes in VIBES.items():
    for _c in _codes.split():
        if _c in DEST:
            DEST[_c].setdefault("vibes", []).append(_v)

# lat, lon for the globe pins
COORDS = {
    "MEX": (19.43, -99.13), "CUN": (21.16, -86.85), "GDL": (20.67, -103.35), "MTY": (25.69, -100.32),
    "SJD": (22.89, -109.92), "TYO": (35.68, 139.69), "KIX": (34.69, 135.50), "ICN": (37.57, 126.98),
    "BKK": (13.76, 100.50), "DPS": (-8.65, 115.22), "CGK": (-6.21, 106.85), "BOG": (4.71, -74.07),
    "MDE": (6.24, -75.58), "GRU": (-23.55, -46.63), "GIG": (-22.91, -43.17), "RUH": (24.71, 46.68),
    "JED": (21.54, 39.17), "LIS": (38.72, -9.14), "WAW": (52.23, 21.01), "BEG": (44.79, 20.45),
    "VNO": (54.69, 25.28), "RIX": (56.95, 24.11), "TLL": (59.44, 24.75), "KIV": (47.01, 28.86),
    "LHR": (51.51, -0.13), "CDG": (48.86, 2.35), "MAD": (40.42, -3.70), "BCN": (41.39, 2.17),
    "FCO": (41.90, 12.50), "AMS": (52.37, 4.90), "LAS": (36.17, -115.14), "LAX": (34.05, -118.24),
    "SEA": (47.61, -122.33), "DEN": (39.74, -104.99), "PHX": (33.45, -112.07), "SAN": (32.72, -117.16),
    "SFO": (37.77, -122.42), "PDX": (45.52, -122.68), "ORD": (41.88, -87.63), "DFW": (32.78, -96.80),
    "IAH": (29.76, -95.37), "ATL": (33.75, -84.39), "JFK": (40.71, -74.01), "BOS": (42.36, -71.06),
    "MCO": (28.54, -81.38), "MIA": (25.76, -80.19), "HNL": (21.31, -157.86), "OGG": (20.89, -156.47),
}
COORDS.update({
    "DUB": (53.35, -6.26), "KEF": (64.15, -21.94), "ATH": (37.98, 23.73), "IST": (41.01, 28.98), "LIM": (-12.05, -77.04),
    "SCL": (-33.45, -70.67), "EZE": (-34.60, -58.38), "SJO": (9.93, -84.08), "PTY": (8.98, -79.52), "SJU": (18.47, -66.11),
    "PUJ": (18.58, -68.40), "SGN": (10.82, 106.63), "SIN": (1.35, 103.82), "DEL": (28.61, 77.21), "CPT": (-33.92, 18.42),
    "CMN": (33.57, -7.59), "SYD": (-33.87, 151.21),
    "JTR": (36.39, 25.46), "HER": (35.34, 25.13), "SAL": (13.69, -89.19), "GUA": (14.63, -90.51), "BZE": (17.50, -88.20),
    "SPU": (43.51, 16.44), "DBV": (42.65, 18.09), "PRG": (50.08, 14.44), "BUD": (47.50, 19.04), "VCE": (45.44, 12.32),
    "NAP": (40.85, 14.27), "TBS": (41.72, 44.79), "RAK": (31.63, -8.01), "TPE": (25.03, 121.57), "HKT": (7.88, 98.39),
    "CTG": (10.39, -75.48), "PVR": (20.65, -105.23), "OAX": (17.07, -96.73), "CUZ": (-13.53, -71.97), "AUA": (12.52, -70.03),
})
ORIGIN_COORDS = {"SLC": (40.79, -111.98), **COORDS}
for _c, (_la, _lo) in COORDS.items():
    if _c in DEST:
        DEST[_c]["lat"], DEST[_c]["lon"] = _la, _lo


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
    max_stops_param=3,              # SerpApi: 1=nonstop only, 2=<=1 stop, 3=<=2 stops
    max_stops_shown=1,
    searches_per_run=8,                            # the most one day may use
    serpapi_month_limit=235, serpapi_reset_day=19,   # account made Dec 19, so it renews on the 19th (check Your Plan on serpapi.com)
    usage_seed={"2026-12-25": 251},               # searches already used before the app started counting (dashboard said 251 of 250)
     # free plan is 250 a month; keep 15 spare. Set the reset day to your renewal day
    biz_weekday=0,                                 # business-class check once a week (0 = Monday), 1 search
    trip_close_days=45,                            # within this many days of a tracked trip, check it twice a day
    recheck_per_run=2,
    watch_per_run=4,
    focus=["TYO"],                 # always searched a couple of times per run (your top dream spots)
    focus_per_run=1,
    intl_nights=[10, 10, 10, 10, 7, 14],   # trips abroad: 10 is the sweet spot
    domestic_nights=[4, 5, 7],             # USA trips that are not weekends
    weekend_share_usa=0.7,                 # share of USA searches that are Thursday to Monday trips
    weekend_share_mexico=0.4,                # max searches per run spent on trips you're watching
    exploit_share=0.4,              # share of new searches spent near dates that already looked cheap
    dream_weight=3,                 # your dream destinations get searched this much more often
    max_price=600,
    max_price_longhaul=1600,
    max_slowdown=1.2,
    slowdown_slack=0.5, slowdown_slack_longhaul=1.5,   # extra hours allowed beyond the fastest option
    good_deal_max_hours=24,         # a real good deal is shown whatever the route, if the trip takes 24 hours or less
    good_deal_max_stops=2,
    cool_layover_slowdown=2.0,      # a slower trip is still shown if it stops in a city worth seeing (and is a good deal)
    hour_penalty=30, stop_penalty=50,
    hour_penalty_longhaul=12, stop_penalty_longhaul=40,
    long_share=0.2, long_nights=[17, 21, 28],      # some far-away trips are longer than 10 nights
    holiday_share=0.15,                            # share of searches aimed at holiday weekends and long weekends
    flex_per_run=1,                                # searches spent on a day or two either side of a good deal
    biz_per_run=1, biz_min_saving=0,               # business class checks for your far-away places
    scout_per_run=2, scout_share=0.6,              # one Explore search a day finds cheap places and dates; most other searches then check those
    near_share=0.3, near_min=7, near_max=60,       # share of searches aimed at the next two months
    max_nights_usa=6,                              # USA trips longer than this are never searched or shown (no 14 nights in Vegas)
    page_per_dest=5, page_limit=140,
    stopover_min_hours=6, stopover_max_hours=30,  # a layover this long = time to explore a city
    stopover_per_dest=3, stopover_limit=30,
    trip=dict(enabled=True, name="My March trip", depart="2027-03-24",
              returns=["2027-03-31", "2027-04-01", "2027-04-02"],   # back on the 31st; the 1st or 2nd are the flexible options
              per_run=1, show=5, rows=10),                          # 1 search a day (2 when close to the trip); show the 5 cheapest places
    watch=[],
    alerts=dict(
        min_percent_below_typical=20,
        big_deal_percent=30,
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
    con.execute("""CREATE TABLE IF NOT EXISTS biz (
        id INTEGER PRIMARY KEY, fetched TEXT, dest TEXT, depart TEXT, ret TEXT, price REAL, airline TEXT,
        stops INTEGER, hours REAL, level TEXT, low REAL, high REAL,
        UNIQUE(dest, depart, ret, fetched))""")
    con.execute("""CREATE TABLE IF NOT EXISTS scout (
        id INTEGER PRIMARY KEY, fetched TEXT, dest TEXT, depart TEXT, ret TEXT, price REAL, stops INTEGER,
        hours REAL, airline TEXT, hotel REAL, UNIQUE(dest, depart, ret, fetched))""")
    con.execute("""CREATE TABLE IF NOT EXISTS trip (
        id INTEGER PRIMARY KEY, fetched TEXT, dest TEXT, depart TEXT, ret TEXT, price REAL, stops INTEGER,
        hours REAL, airline TEXT, nonstop_only INTEGER, UNIQUE(dest, depart, ret, nonstop_only, fetched))""")
    con.execute("CREATE TABLE IF NOT EXISTS usage (day TEXT PRIMARY KEY, n INTEGER)")
    con.execute("CREATE TABLE IF NOT EXISTS alerted (key TEXT PRIMARY KEY, at TEXT)")
    con.execute("""CREATE TABLE IF NOT EXISTS stopovers (
        id INTEGER PRIMARY KEY, fetched TEXT, dest TEXT, depart TEXT, ret TEXT, price REAL, airline TEXT,
        hours REAL, city TEXT, layover_hours REAL, overnight INTEGER,
        UNIQUE(dest, depart, ret, fetched))""")
    for col in ("fastest REAL", "via TEXT"):   # fastest option Google showed that day; layover airports of the pick
        try:
            con.execute("ALTER TABLE prices ADD COLUMN " + col)
        except sqlite3.OperationalError:
            pass
    return con


# ---------- search budget: the free SerpApi plan is 250 searches a month ----------
_USED = {"n": 0, "hit": False}


def serp_get(params):
    """Every real search goes through here, so each one is counted. After a 'too many requests' answer
    the rest of the run stops asking instead of wasting time (and searches)."""
    if _USED["hit"]:
        raise RuntimeError("search limit reached, skipping the rest of this run")
    _USED["n"] += 1
    r = requests.get("https://serpapi.com/search.json", params=params, timeout=60)
    if r.status_code == 429:
        _USED["hit"] = True
    return r


def period_start(cfg, today):
    """First day of the current SerpApi month (it renews on the same day each month)."""
    d = min(max(int(cfg.get("serpapi_reset_day", 1)), 1), 28)
    return today.replace(day=d) if today.day >= d else (today.replace(day=1) - timedelta(days=1)).replace(day=d)


def period_end(cfg, today):
    a = period_start(cfg, today)
    return (a.replace(day=28) + timedelta(days=4)).replace(day=a.day)


def search_allowance(con, cfg, today):
    """How many searches this run may use: what is left this month, spread evenly over the days that are left,
    minus what today has already used (so clicking Run workflow again costs nothing extra)."""
    a, b = period_start(cfg, today), period_end(cfg, today)
    before = con.execute("SELECT COALESCE(SUM(n),0) FROM usage WHERE day >= ? AND day < ?", (a.isoformat(), today.isoformat())).fetchone()[0]
    now = con.execute("SELECT COALESCE(SUM(n),0) FROM usage WHERE day = ?", (today.isoformat(),)).fetchone()[0]
    days_left = max((b - today).days, 1)
    todays = -(-max(cfg.get("serpapi_month_limit", 235) - before, 0) // days_left)   # round up
    return max(min(todays, cfg.get("searches_per_run", 8)) - now, 0), before + now, days_left


# ---------- providers ----------

def fetch_serpapi(origin, dest, depart, ret, cfg):
    key = os.environ.get("SERPAPI_KEY")
    if not key:
        sys.exit("Set SERPAPI_KEY (free key at serpapi.com) or use --mock")
    arrival = DEST.get(dest, {}).get("ids") or dest
    params = dict(engine="google_flights", departure_id=origin, arrival_id=arrival,
                  outbound_date=depart, currency="USD", hl="en", api_key=key,
                  type=1 if ret else 2, stops=cfg.get("max_stops_param", 2))
    if cfg.get("travel_class"):
        params["travel_class"] = cfg["travel_class"]
    if ret:
        params["return_date"] = ret
    r = serp_get(params)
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

    def cool(o):  # every layover is in a city worth a stop
        ids = [l.get("id") for l in (o.get("layovers") or [])]
        return bool(ids) and all(i in COOL_LAYOVER for i in ids)

    def value(o):
        stops = max(len(o.get("flights", [])) - 1, 0)
        slower_h = max((o.get("total_duration") or fastest) - fastest, 0) / 60
        k = 0.3 if cool(o) else 1   # a layover in Paris costs less than a layover in a boring hub
        return o["price"] + stop_cost * stops * k + hour_cost * slower_h * (0.4 if cool(o) else 1)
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
    via = ",".join(l.get("id") for l in (best.get("layovers") or []) if l.get("id"))
    return dict(price=best["price"], via=via, airline=legs[0].get("airline") if legs else "?",
                stops=max(len(legs) - 1, 0), hours=round(best.get("total_duration", 0) / 60, 1),
                google_level=insights.get("price_level"), typical_low=rng[0], typical_high=rng[1],
                fastest=round(fastest / 60, 1) if fastest < 10**6 else None, stopover=stop)


def fetch_explore(origin, cfg):
    """One Google Travel Explore search: many places with a flight price, dates and stops, for one search credit."""
    key = os.environ.get("SERPAPI_KEY")
    if not key:
        sys.exit("Set SERPAPI_KEY (free key at serpapi.com) or use --mock")
    params = dict(engine="google_travel_explore", departure_id=origin, currency="USD", hl="en", gl="us", api_key=key,
                  travel_duration=random.choice([1, 2, 2, 3]), stops=2)
    if random.random() < 0.5:   # sometimes look further out than the default six months
        params["month"] = (date.today().month - 1 + random.randint(0, 10)) % 12 + 1
    r = serp_get(params)
    r.raise_for_status()
    out = []
    for d in r.json().get("destinations") or []:
        code = (d.get("destination_airport") or {}).get("code")
        price, a, b = d.get("flight_price"), d.get("start_date"), d.get("end_date")
        if not (code and price and a and b):
            continue
        try:
            date.fromisoformat(a), date.fromisoformat(b)
        except ValueError:
            continue
        out.append(dict(code=code, depart=a, ret=b, price=float(price), stops=d.get("number_of_stops"),
                        hours=(d.get("flight_duration") or 0) / 60, airline=d.get("airline") or "", hotel=d.get("hotel_price")))
    return out


def fetch_explore_trip(origin, cfg, depart, ret, nonstop=False):
    """One Explore search for exact dates: a price for many places at once, for a single search credit."""
    key = os.environ.get("SERPAPI_KEY")
    if not key:
        sys.exit("Set SERPAPI_KEY (free key at serpapi.com) or use --mock")
    params = dict(engine="google_travel_explore", departure_id=origin, currency="USD", hl="en", gl="us", api_key=key,
                  outbound_date=depart, return_date=ret)
    if nonstop:
        params["stops"] = 1   # 1 = nonstop only
    r = serp_get(params)
    r.raise_for_status()
    out = []
    for d in r.json().get("destinations") or []:
        code = (d.get("destination_airport") or {}).get("code")
        price = d.get("flight_price")
        if not (code and price):
            continue
        out.append(dict(code=code, depart=d.get("start_date") or depart, ret=d.get("end_date") or ret, price=float(price),
                        stops=d.get("number_of_stops"), hours=(d.get("flight_duration") or 0) / 60, airline=d.get("airline") or ""))
    return out


def fetch_explore_trip_mock(origin, cfg, depart, ret, nonstop=False):
    random.seed(f"trip{time.time() // 600}{ret}{nonstop}")
    out = []
    for code in random.sample(sorted(DEST), 40):
        lh = region_of(code) in LONG_HAUL
        st = 0 if nonstop else random.choice([0, 1, 1, 2])
        out.append(dict(code=code, depart=depart, ret=ret, price=round((900 if lh else 350) * random.uniform(0.5, 1.4)),
                        stops=st, hours=random.uniform(2, 16) + st * 3, airline="Delta"))
    return out


def fetch_explore_mock(origin, cfg):
    random.seed(f"explore{time.time() // 3600}")
    out = []
    for code in random.sample(sorted(DEST), 25):
        lh = region_of(code) in LONG_HAUL
        dep = date.today() + timedelta(days=random.randint(20, 170))
        n = random.choice([7, 14])
        out.append(dict(code=code, depart=dep.isoformat(), ret=(dep + timedelta(days=n)).isoformat(),
                        price=round((700 if lh else 250) * random.uniform(0.5, 1.4)), stops=random.choice([0, 1]),
                        hours=random.uniform(2, 14), airline="Delta", hotel=None))
    return out


def fetch_mock(origin, dest, depart, ret, cfg):
    random.seed(f"{dest}{depart}{ret}{time.time() // 3600}")
    lh = region_of(dest) in LONG_HAUL
    base = {"LAS": 90, "LAX": 120, "SEA": 130, "DEN": 100, "PHX": 110, "JFK": 260,
            "MCO": 220, "HNL": 420, "CUN": 330, "LHR": 650}.get(dest, 700 if lh else 250)
    price = round(base * random.uniform(0.6, 1.5) * (3.5 if cfg.get("travel_class") == 3 else 1))
    fast = random.uniform(9, 14) if lh else random.uniform(1.5, 4)
    stops = random.choice([0, 1, 1]) if lh else random.choice([0, 0, 1, 2])
    stop = None
    if lh and random.random() < 0.5:
        stop = dict(price=round(price * random.uniform(0.9, 1.25)), airline="Delta",
                    hours=round(fast + random.uniform(8, 20), 1),
                    city=random.choice(["Keflavik International Airport", "Amsterdam Airport Schiphol",
                                        "Istanbul Airport", "Madrid Barajas Airport", "Lisbon Airport"]),
                    layover_hours=round(random.uniform(7, 22), 1), overnight=random.choice([0, 1]))
    via = random.choice(["CDG", "AMS", "LHR", "IST", "DXB", "ATL", "DFW", "DEN", "SEA"]) if stops else ""
    return dict(price=price, via=via, airline=random.choice(["Delta", "United", "Southwest", "Frontier"]),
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
        if r["ret"] and region_of(r["dest"]) == "USA" and (date.fromisoformat(r["ret"]) - date.fromisoformat(r["depart"])).days > cfg.get("max_nights_usa", 99):
            continue
        lh = region_of(r["dest"]) in LONG_HAUL
        cap = cfg["max_price_longhaul"] if lh else cfg["max_price"]
        fastest = r.get("fastest") or mins.get(r["dest"])
        extra = cfg["slowdown_slack_longhaul"] if lh else cfg["slowdown_slack"]
        via = [v for v in (r.get("via") or "").split(",") if v]
        r["cool"] = [v for v in via if v in COOL_LAYOVER]
        r["lay"] = False
        if r["price"] > cap:
            continue
        good = r["pct"] >= cfg["alerts"]["min_percent_below_typical"] * 0.8
        hours_ok = not r["hours"] or r["hours"] <= cfg["good_deal_max_hours"]
        r["slow"] = False
        if r["stops"] > max_stops:
            if good and hours_ok and r["stops"] <= cfg["good_deal_max_stops"]:
                r["slow"] = True   # more connections, but a real deal and under 24 hours
                out.append(r)
            continue
        fast_enough = not (r["hours"] and fastest) or r["hours"] <= fastest * cfg["max_slowdown"] + extra
        if r["stops"] > 0 and not fast_enough:
            if r["cool"] and r["hours"] <= fastest * cfg["cool_layover_slowdown"] + 3:
                r["lay"] = True   # slower, but it stops in a city worth seeing
            elif good and hours_ok:
                r["slow"] = True  # slower, but a real deal and under 24 hours
            else:
                continue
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


def _long_or(cfg, dest, pool):
    """Trip length: mostly your usual, sometimes a 3 to 4 week trip to somewhere far away."""
    if region_of(dest) in LONG_HAUL and random.random() < cfg.get("long_share", 0):
        return random.choice(cfg.get("long_nights", [21]))
    return random.choice(pool)


def _pick_gap(cfg):
    """Days from today for a new search: some are aimed at the next two months so nearby dates fill in."""
    if random.random() < cfg.get("holiday_share", 0):
        t = date.today()
        hs = [h for y in (t.year, t.year + 1) for h in _holidays(y)]
        hs = [h[0] for h in hs if t + timedelta(days=cfg.get("near_min", 7) + 4) <= h[0] <= t + timedelta(days=330)]
        if hs:
            return (random.choice(hs) - t).days - random.randint(0, 3)
    if random.random() < cfg.get("near_share", 0):
        return random.randint(cfg.get("near_min", 7), cfg.get("near_max", 60))
    return random.randint(cfg["days_out"]["min"], cfg["days_out"]["max"])


def focus_search(cfg, today):
    """One search for a spotlight destination, on random dates (long trips for far-away places)."""
    dest = random.choice([c for c in cfg["focus"] if c in DEST] or list(DEST))
    depart = today + timedelta(days=_pick_gap(cfg))
    if depart.weekday() in (4, 5, 6):
        depart += timedelta(days=7 - depart.weekday())
    nights = _long_or(cfg, dest, cfg["intl_nights"] if region_of(dest) in LONG_HAUL else cfg["domestic_nights"])
    ret = depart + timedelta(days=nights) if nights else None
    return dest, depart.isoformat(), ret.isoformat() if ret else None


def flex_search(con, cfg, today):
    """A day or two either side of a good deal, to see if moving the dates is cheaper."""
    good = [d for d in live_deals(con, cfg) if d["pct"] >= 15][:20]
    if not good:
        return None
    g = random.choice(good)
    depart = date.fromisoformat(g["depart"]) + timedelta(days=random.choice([-2, -1, 1, 2]))
    if depart < today + timedelta(days=cfg.get("near_min", 7)):
        return None
    nights = (date.fromisoformat(g["ret"]) - date.fromisoformat(g["depart"])).days if g["ret"] else 0
    ret = depart + timedelta(days=nights) if nights else None
    return g["dest"], depart.isoformat(), ret.isoformat() if ret else None


_ALIAS = {"HND": "TYO", "NRT": "TYO", "ITM": "KIX", "GMP": "ICN", "DMK": "BKK", "LGW": "LHR", "STN": "LHR", "LCY": "LHR",
          "ORY": "CDG", "HOU": "IAH", "SAW": "IST", "EWR": "JFK", "LGA": "JFK", "PBI": "MIA", "FLL": "MIA", "OAK": "SFO", "SJC": "SFO"}
for _k, _v in DEST.items():
    for _a in (_v.get("ids") or "").split(","):
        if _a:
            _ALIAS[_a] = _k


def record_scout(con, explore, cfg, today):
    try:
        items = explore(cfg["origin"], cfg)
    except Exception as e:
        print(f"! explore: {e}")
        return
    n = 0
    for it in items:
        code = _ALIAS.get(it["code"], it["code"])
        if code not in DEST:
            continue
        con.execute("INSERT OR REPLACE INTO scout(fetched,dest,depart,ret,price,stops,hours,airline,hotel) VALUES(?,?,?,?,?,?,?,?,?)",
                    (today.isoformat(), code, it["depart"], it["ret"], it["price"], it.get("stops"), it.get("hours"), it.get("airline"), it.get("hotel")))
        n += 1
    con.commit()
    print(f"explore: {len(items)} places, {n} of yours")


def scout_pick(con, cfg, today):
    """A trip that Explore showed as cheap, which we have not checked properly yet."""
    rows = con.execute("SELECT dest, depart, ret, price FROM scout WHERE fetched >= date('now','-6 day')").fetchall()
    cands = []
    for dest, depart, ret, price in rows:
        if dest not in DEST or date.fromisoformat(depart) < today + timedelta(days=cfg.get("near_min", 7)):
            continue
        if region_of(dest) == "USA" and (date.fromisoformat(ret) - date.fromisoformat(depart)).days > cfg.get("max_nights_usa", 99):
            continue
        cap = cfg["max_price_longhaul"] if region_of(dest) in LONG_HAUL else cfg["max_price"]
        if price > cap:
            continue
        if con.execute("SELECT 1 FROM prices WHERE dest=? AND depart=? AND ret IS ? AND fetched >= date('now','-7 day')",
                       (dest, depart, ret)).fetchone():
            continue
        cands.append((price / cap, dest, depart, ret))
    if not cands:
        return None
    cands.sort()
    top = cands[:12]
    w = [3 if DEST[c[1]].get("dream") else 1 for c in top]
    c = random.choices(top, w)[0]
    return c[1], c[2], c[3]


# ---------- tracked trip: one set of dates, anywhere outside the USA ----------

def trip_on(cfg):
    t = cfg.get("trip") or {}
    try:
        return bool(t.get("enabled")) and date.fromisoformat(str(t["depart"])) > date.today()
    except (KeyError, ValueError):
        return False


def trip_rets(cfg):
    return [str(r) for r in cfg["trip"].get("returns") or []]


def trip_plan(cfg, today, n):
    """Which searches to run today. First: the main dates, any stops. Second: rotates between nonstop-only
    and the flexible later returns, so over a few days every option gets a fresh price."""
    rets = trip_rets(cfg)
    if not rets or n <= 0:
        return []
    rot = [(rets[0], False), (rets[0], True)] + [(r, False) for r in rets[1:]]   # main dates, nonstop-only, then later returns
    return [rot[(today.toordinal() // 2 + i) % len(rot)] for i in range(n)]


def record_trip(con, explore, cfg, today, ret, nonstop):
    depart = str(cfg["trip"]["depart"])
    try:
        items = explore(cfg["origin"], cfg, depart, ret, nonstop)
    except Exception as e:
        print(f"! trip search: {e}")
        return 0
    n = 0
    rets = set(trip_rets(cfg))
    for it in items:
        code = _ALIAS.get(it["code"], it["code"])
        if code not in DEST or region_of(code) == "USA":
            continue
        if it["depart"] != depart or it["ret"] not in rets:
            continue   # a different date than the one you asked about
        stops = it.get("stops") if it.get("stops") is not None else 0
        con.execute("INSERT OR REPLACE INTO trip(fetched,dest,depart,ret,price,stops,hours,airline,nonstop_only) VALUES(?,?,?,?,?,?,?,?,?)",
                    (today.isoformat(), code, depart, it["ret"], it["price"], stops, it.get("hours"), it.get("airline"), int(nonstop)))
        # also keep it as a normal fare, so history, trends and the place details page work
        con.execute("""INSERT OR REPLACE INTO prices(fetched,dest,depart,ret,price,airline,stops,hours,
                       google_level,typical_low,typical_high,fastest,via) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                    (today.isoformat(), code, depart, it["ret"], it["price"], it.get("airline") or "", stops,
                     it.get("hours"), None, None, None, it.get("hours"), ""))
        n += 1
    con.commit()
    print(f"trip: {ret}{' nonstop' if nonstop else ''}: {len(items)} places, {n} outside the USA that you track")
    return n


def trip_summary(con, cfg):
    """Per place: cheapest fare overall, and the nonstop (or else the fastest) fare, from the last week of checks."""
    depart = str(cfg["trip"]["depart"])
    rows = con.execute("SELECT dest, ret, price, stops, hours, airline, nonstop_only, fetched FROM trip "
                       "WHERE depart=? AND fetched >= date('now','-7 day') ORDER BY fetched", (depart,)).fetchall()
    latest = {}
    for dest, ret, price, stops, hours, airline, nso, fetched in rows:
        latest[(dest, ret, nso)] = dict(dest=dest, ret=ret, price=price, stops=stops, hours=hours or 0, airline=airline, fetched=fetched)
    by = {}
    for r in latest.values():
        by.setdefault(r["dest"], []).append(r)
    out = []
    for dest, rs in by.items():
        cheap = min(rs, key=lambda r: (r["price"], r["stops"]))
        ns = [r for r in rs if r["stops"] == 0]
        nsr = min(ns, key=lambda r: r["price"]) if ns else None
        fast = min(rs, key=lambda r: (r["hours"] or 99, r["price"]))
        out.append(dict(dest=dest, cheap=cheap, ns=nsr, fast=fast))
    out.sort(key=lambda x: (x["cheap"]["price"], 0 if DEST[x["dest"]].get("dream") else 1))
    return out


def trip_rows(con, cfg):
    """Fares for the tracked trip as normal deal rows (no hide-filters), cheapest places first."""
    if not (cfg.get("trip") or {}).get("enabled"):
        return []
    top = trip_summary(con, cfg)[: cfg["trip"].get("rows", 10)]
    obs = observations(con, "depart=? AND depart >= date('now')", (str(cfg["trip"]["depart"]),))
    rows = []
    for t in top:
        wanted = {(t["dest"], str(cfg["trip"]["depart"]), t["cheap"]["ret"])}
        if t["ns"]:
            wanted.add((t["dest"], str(cfg["trip"]["depart"]), t["ns"]["ret"]))
        for k in wanted:
            r = obs.get(k)
            if r:
                r["pct"], r["why"] = deal_score(con, r)
                r["trk"] = True
                rows.append(r)
    return rows


def trip_json(con, cfg):
    t = cfg.get("trip") or {}
    if not t.get("enabled"):
        return None
    dep = date.fromisoformat(str(t["depart"]))
    rets = [date.fromisoformat(r) for r in trip_rets(cfg)]
    items = []
    for x in trip_summary(con, cfg)[: t.get("show", 5)]:
        c, ns, f = x["cheap"], x["ns"], x["fast"]
        d = dest_json(x["dest"], cfg["origin"])
        nn = (date.fromisoformat(c["ret"]) - dep).days
        row = dict(dest=x["dest"], short=d["short"], sub=d["sub"], dream=d["dream"], price=round(c["price"]), nights=nn,
                   stops=c["stops"], hrs=nice_duration(c["hours"]) if c["hours"] else "", back=nice_dates(c["ret"]).replace(" (one-way)", ""),
                   key=f"{x['dest']}|{dep.isoformat()}|{c['ret']}")
        pick = ns or (f if f["hours"] and (not c["hours"] or f["hours"] < c["hours"] - 0.5) else None)
        if pick and pick is not c:
            row["alt"] = dict(price=round(pick["price"]), stops=pick["stops"], hrs=nice_duration(pick["hours"]) if pick["hours"] else "", nn=(date.fromisoformat(pick["ret"]) - dep).days)
        items.append(row)
    last = con.execute("SELECT MAX(fetched) FROM trip WHERE depart=?", (dep.isoformat(),)).fetchone()[0]
    back = f"{rets[0]:%b} {rets[0].day}" + (f" (or {rets[1]:%b} {rets[1].day}-{rets[-1].day})" if len(rets) > 1 else "")
    return dict(name=t.get("name") or "My trip", dates=f"{dep:%b} {dep.day} to {back}", checked=ago(last) if last else "", items=items)


def trip_alerts(con, cfg, today):
    """Ping for a drop of 10% or more, or a big deal. Small changes stay quiet."""
    out = []
    for d in trip_rows(con, cfg):
        if d["last_seen"] != today.isoformat():
            continue
        if d["pct"] >= cfg["alerts"].get("big_deal_percent", 30):
            d["head"] = f"MY {cfg['trip'].get('name', 'TRIP').upper()}, BIG DEAL: "
        elif dropped(cfg, d):
            d["head"] = f"MY {cfg['trip'].get('name', 'TRIP').upper()} DROPPED (was ${d['prev']:.0f}): "
        else:
            continue
        d["alert_key"] = f"trip|{d['dest']}|{d['depart']}|{d['ret']}|{d['price']:.0f}"
        out.append(d)
    return out


def pick_search(con, cfg, today):
    if random.random() < cfg.get("scout_share", 0):
        sp = scout_pick(con, cfg, today)
        if sp:
            return sp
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
    depart = today + timedelta(days=_pick_gap(cfg))
    share = cfg["weekend_share_usa"] if region == "USA" else cfg["weekend_share_mexico"] if region == "Mexico" else 0
    if random.random() < share:
        depart += timedelta(days=(3 - depart.weekday()) % 7)  # the next Thursday ...
        nights = 4                                            # ... back on Monday
    else:
        if cfg.get("prefer_weekday_departures") and depart.weekday() in (4, 5, 6):
            depart += timedelta(days=(7 - depart.weekday()))
        pool = cfg["intl_nights"] if region in LONG_HAUL else [5, 7, 10] if region in SHORT_INTL else cfg["domestic_nights"]
        nights = _long_or(cfg, dest, pool)
    ret = depart + timedelta(days=nights) if nights else None
    return dest, depart.isoformat(), ret.isoformat() if ret else None


def record_biz(con, fetch, cfg, today):
    """Business class price for a far-away trip you already have an economy fare for."""
    cands = [d for d in live_deals(con, cfg) if region_of(d["dest"]) in LONG_HAUL and DEST.get(d["dest"], {}).get("dream")]
    if not cands:
        cands = [d for d in live_deals(con, cfg) if region_of(d["dest"]) in LONG_HAUL]
    if not cands:
        return
    d = random.choice(cands)
    try:
        res = fetch(cfg["origin"], d["dest"], d["depart"], d["ret"], dict(cfg, travel_class=3))
    except Exception as e:
        print(f"! business {d['dest']}: {e}")
        return
    if not res:
        return
    con.execute("INSERT OR REPLACE INTO biz(fetched,dest,depart,ret,price,airline,stops,hours,level,low,high) VALUES(?,?,?,?,?,?,?,?,?,?,?)",
                (today.isoformat(), d["dest"], d["depart"], d["ret"], res["price"], res["airline"], res["stops"], res["hours"],
                 res.get("google_level"), res.get("typical_low"), res.get("typical_high")))
    con.commit()
    print(f"business {d['dest']} ${res['price']:.0f} (economy ${d['price']:.0f})")


def biz_for(con, d):
    r = con.execute("""SELECT MIN(price), level, low, high FROM biz WHERE dest=? AND depart=? AND ret IS ?
                        AND fetched >= date('now','-14 day')""", (d["dest"], d["depart"], d["ret"])).fetchone()
    if not r or r[0] is None:
        return None
    return dict(price=round(r[0]), low=(r[1] == "low"), lo=round(r[2]) if r[2] else None, hi=round(r[3]) if r[3] else None)


def flex_for(con, d):
    """Cheaper nearby start dates for the same trip length, from fares we've already seen."""
    if not d["ret"]:
        return None
    dep = date.fromisoformat(d["depart"])
    nn = (date.fromisoformat(d["ret"]) - dep).days
    rows = con.execute("""SELECT depart, ret, MIN(price) FROM prices WHERE dest=? AND fetched >= date('now','-10 day')
                          AND depart BETWEEN ? AND ? AND depart<>? AND ret IS NOT NULL GROUP BY depart, ret""",
                       (d["dest"], (dep - timedelta(days=3)).isoformat(), (dep + timedelta(days=3)).isoformat(), d["depart"])).fetchall()
    best = None
    for a, b, price in rows:
        if (date.fromisoformat(b) - date.fromisoformat(a)).days != nn:
            continue
        save = d["price"] - price
        if save >= 30 and (best is None or save > best["save"]):
            best = dict(label=f"{date.fromisoformat(a):%a %b} {date.fromisoformat(a).day}", price=round(price), save=round(save))
    return best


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
                   google_level,typical_low,typical_high,fastest,via) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                (date.today().isoformat(), dest, depart, ret, res["price"], res["airline"], res["stops"],
                 res["hours"], res["google_level"], res["typical_low"], res["typical_high"], res.get("fastest"), res.get("via", "")))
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
    today = date.today()
    for day, n in (cfg.get("usage_seed") or {}).items():
        con.execute("INSERT OR IGNORE INTO usage(day,n) VALUES(?,?)", (str(day), int(n)))
    con.commit()
    if args.budget:
        budget = args.budget
    elif args.mock:
        budget = cfg.get("searches_per_run", 8)
    else:
        budget, used, left = search_allowance(con, cfg, today)
        print(f"searches: {used} used so far this month, {left} days left, {budget} for this run")
        if budget <= 0:
            print("No searches left for today. Rebuilding the page from what we already know.")
    nbiz = min(cfg.get("biz_per_run", 0), max(budget - 5, 0)) if today.weekday() == cfg.get("biz_weekday", 0) else 0
    budget -= nbiz
    ntrip = 0
    if trip_on(cfg):
        ntrip = (cfg["trip"].get("per_run", 1) + (1 if (date.fromisoformat(str(cfg["trip"]["depart"])) - today).days <= cfg.get("trip_close_days", 45) else 0))
        if (date.fromisoformat(str(cfg["trip"]["depart"])) - today).days > cfg.get("trip_close_days", 45) and today.toordinal() % 2:
            ntrip = 0   # far from the trip: every other day is plenty, the search goes to finding new deals
        ntrip = min(ntrip, budget)
    budget -= ntrip
    for ret, nso in trip_plan(cfg, today, ntrip):
        record_trip(con, fetch_explore_trip_mock if args.mock else fetch_explore_trip, cfg, today, ret, nso)
    nscout = min(cfg.get("scout_per_run", 0), max(budget - 4, 0))
    budget -= nscout
    for _ in range(nscout):
        record_scout(con, fetch_explore_mock if args.mock else fetch_explore, cfg, today)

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
    # 1b) spotlight: your top dream destinations get searched every run
    nfocus = min(cfg.get("focus_per_run", 0), budget - len(stale)) if cfg.get("focus") else 0
    for _ in range(nfocus):
        record(con, fetch, cfg, *focus_search(cfg, today))
    # 2) explore (and exploit) with the rest
    explore_n = budget - len(stale) - nfocus
    nflex = min(cfg.get("flex_per_run", 0), explore_n)
    for i in range(explore_n):
        sp = flex_search(con, cfg, today) if i < nflex else None
        record(con, fetch, cfg, *(sp or pick_search(con, cfg, today)))
    for _ in range(nbiz):
        record_biz(con, fetch, cfg, today)
    if _USED["n"] and not args.mock:
        con.execute("INSERT INTO usage(day,n) VALUES(?,?) ON CONFLICT(day) DO UPDATE SET n=n+excluded.n", (today.isoformat(), _USED["n"]))
        con.commit()
        print(f"used {_USED['n']} searches this run" + (" (hit the limit, stopped early)" if _USED["hit"] else ""))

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
    if trip_on(cfg):
        deals += trip_alerts(con, cfg, today)
    alert(con, cfg, deals)
    build_report(con, cfg)


def dropped(cfg, r):
    pct = cfg["alerts"]["drop_percent"]
    return bool(r.get("prev") and r["price"] <= r["prev"] * (1 - pct / 100))


def is_deal(cfg, r):
    t = cfg["alerts"]
    dream = bool(DEST.get(r["dest"], {}).get("dream"))
    big = t.get("big_deal_percent", 30)
    if r["pct"] >= big:
        return True  # a really big deal anywhere
    if dream:  # dream places: a normal good deal, a set price, or a price drop is enough
        return (r["pct"] >= t["min_percent_below_typical"]
                or r["price"] <= t.get("always_alert_under", {}).get(r["dest"], -1)
                or dropped(cfg, r))
    return False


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
                title = ("Target hit: " if d["head"].startswith("TARGET") else "March trip: " if d["head"].startswith("MY ") else "Trip dropped: ") + title
            elif drop:
                title = "Price drop: " + title
            requests.post(f"https://ntfy.sh/{topic}", data=body.encode("utf-8"), timeout=15, headers={
                "Title": title, "Tags": "airplane", "Priority": "high" if (d["pct"] >= 35 or d.get("head")) else "default",
                "Click": gflights_url(cfg["origin"], d["dest"], d["depart"], d["ret"])})
        con.execute("INSERT OR REPLACE INTO alerted VALUES(?, date('now'))", (key,))
        con.commit()


# ---------- travel guides: what to eat, see, and know ----------
# Format: "Name: what it is". "know" lines are plain advice. Cities without a guide fall back to the short "tips".
GUIDE = {
    "TYO": dict(
        eat=["Ramen: wheat noodles in a rich pork, soy or miso broth. Try a shop where you order at a ticket machine",
             "Sushi: vinegared rice with raw fish. Counter sushi is a splurge, conveyor-belt sushi is cheap and fun",
             "Tonkatsu: a breaded, deep-fried pork cutlet served with shredded cabbage",
             "Monjayaki: a runny pan-fried batter you cook yourself on a griddle, a Tsukishima specialty",
             "Yakitori: grilled chicken skewers, best in the smoky alleys under the Yurakucho train tracks",
             "Tamago sando: a fluffy egg sandwich from any convenience store, a local obsession"],
        see=["Senso-ji (Asakusa): Tokyo's oldest temple, with a snack street leading up to it",
             "Meiji Shrine and Harajuku: a quiet forest shrine right next to youth fashion streets",
             "Shibuya Crossing and Shibuya Sky: the busiest crossing in the world, plus a rooftop view",
             "teamLab: a digital art museum you walk through. Book ahead",
             "Akihabara: arcades, anime shops and retro game stores",
             "Yanaka: a leftover old-Tokyo neighborhood with small shops and cats"],
        trips=["Kamakura: the Great Buddha statue and a beach town, about 1 hour by train",
               "Nikko: ornate UNESCO shrines in the mountains, about 2 hours",
               "Hakone: hot springs and Mt. Fuji views",
               "Kawaguchiko: the classic Mt. Fuji lake views"],
        know=["Tipping isn't expected, and can confuse people",
              "Add a Suica or Pasmo card to your phone wallet for trains and shops",
              "Eating while walking is considered rude in many places. Stand by the shop or sit down",
              "Keep your voice down and skip phone calls on trains",
              "Many small shops are still cash only, so carry some yen"],
        cars=["Daikoku Parking Area (Yokohama): the famous car meet spot, busiest on weekend nights. Check it's open first",
              "Nissan Crossing (Ginza): a showroom with GT-R and Z models",
              "Tokyo Auto Salon (every January): Japan's huge custom and tuner car show"],
        when="Late March to early April for cherry blossoms, and November for fall colors. Summer is hot and humid."),
    "KIX": dict(
        eat=["Takoyaki: crispy balls of batter with a piece of octopus inside, topped with sauce and bonito flakes",
             "Okonomiyaki: a savory cabbage pancake cooked on a griddle, with sauce and mayo",
             "Kushikatsu: breaded and fried skewers. One rule: never double-dip in the shared sauce",
             "Kuidaore: Osaka's motto means eat until you drop. Street food around Dotonbori is the place for it"],
        see=["Dotonbori: the neon canal street with the Glico running man sign",
             "Osaka Castle: a rebuilt castle surrounded by moats and a big park",
             "Shinsekai and Tsutenkaku Tower: retro neighborhood full of fried food",
             "Universal Studios Japan: home of Super Nintendo World. Buy timed entry ahead",
             "Kuromon Market: seafood and snacks, known as Osaka's kitchen"],
        trips=["Kyoto: temples and geisha districts, about 30 to 45 minutes by train",
               "Nara: friendly wild deer in the park and a giant Buddha, about 45 minutes",
               "Himeji Castle: Japan's best-preserved castle, about 1 hour",
               "Koyasan: temple lodging on a sacred mountain"],
        know=["Osaka people are famously funny and friendly. Jokes are welcome",
              "On escalators, stand on the right in Osaka (Tokyo is the opposite)",
              "No tipping. Get an IC card for trains"],
        when="Spring and fall are best. Summer is very hot and humid."),
    "ICN": dict(
        eat=["Korean BBQ: grill pork belly (samgyeopsal) at your table and wrap it in lettuce with garlic and sauce",
             "Tteokbokki: chewy rice cakes in a sweet and spicy red sauce, the classic street snack",
             "Kimchi jjigae: a bubbling stew of fermented kimchi, pork and tofu",
             "Bibimbap: a rice bowl topped with vegetables, egg and gochujang chili paste",
             "Hotteok: a sweet pancake filled with brown sugar and nuts, a winter street treat",
             "Chimaek: fried chicken and beer, a national tradition"],
        see=["Gyeongbokgung Palace: guard ceremony, and wearing a hanbok (traditional dress) gets you in free",
             "Bukchon Hanok Village: old traditional houses on hillside lanes",
             "Myeongdong: street food and Korean skincare shops",
             "N Seoul Tower: city views, especially at night",
             "Hongdae: nightlife, buskers and indie shops",
             "Jjimjilbang: a Korean bathhouse with saunas, a very local experience"],
        trips=["DMZ tour: the border with North Korea. Book a guided tour well ahead",
               "Suwon Hwaseong Fortress: an UNESCO fortress wall you can walk",
               "Nami Island: a tree-lined island, beautiful in fall"],
        know=["Use two hands when giving or receiving something from an elder",
              "The oldest person at the table starts eating first",
              "Naver Map or Kakao Map work much better than Google Maps there",
              "Tipping isn't expected"],
        when="Spring (cherry blossoms) and fall (colors) are best. Winters are very cold."),
    "BKK": dict(
        eat=["Pad thai: stir-fried rice noodles with egg, peanuts and lime",
             "Tom yum: a hot and sour soup with shrimp, lemongrass and chili",
             "Mango sticky rice: sweet coconut sticky rice with fresh mango, a classic dessert",
             "Boat noodles: small bowls of dark, rich broth. Order several",
             "Som tam: a spicy green papaya salad. Say how much chili you want",
             "Yaowarat (Chinatown) at night: a huge street food scene"],
        see=["Grand Palace and Wat Phra Kaew: Thailand's most sacred temple. Cover shoulders and knees",
             "Wat Pho: the giant reclining Buddha, and Thailand's traditional massage school",
             "Wat Arun: take the little ferry across the river at sunset",
             "Chatuchak Weekend Market: thousands of stalls, go early",
             "Chao Phraya river boat: a cheap way to see the city",
             "Jim Thompson House: a traditional teak house museum"],
        trips=["Ayutthaya: ancient temple ruins of the old capital, about 1.5 hours",
               "Maeklong Railway Market: a market where the train drives through the stalls",
               "Kanchanaburi: the bridge over the River Kwai and waterfalls"],
        know=["Greet with a wai: palms together and a small bow",
              "Never touch someone's head, and don't point your feet at people or Buddha images",
              "Dress modestly at temples. Take off shoes before entering",
              "The royal family is deeply respected, so avoid jokes about them",
              "Use the Grab app for rides, or insist on the meter"],
        cars=["Bangkok International Motor Show (usually spring): one of Southeast Asia's biggest car shows"],
        when="November to February is cool and dry. March to May is very hot. June to October is rainy."),
    "DPS": dict(
        eat=["Babi guling: spit-roast suckling pig, the famous dish in Ubud",
             "Nasi campur: a plate of rice with small portions of meat, vegetables and sambal",
             "Sate lilit: minced fish on lemongrass sticks",
             "Bebek betutu: duck slow-cooked in spices and banana leaf",
             "Nasi goreng: Indonesian fried rice, often with a fried egg"],
        see=["Ubud: rice terraces, the Monkey Forest and art markets",
             "Tegallalang Rice Terraces: the iconic stepped green fields",
             "Uluwatu Temple at sunset: a cliffside temple with a Kecak fire dance",
             "Tirta Empul: a holy spring where locals purify themselves",
             "Tanah Lot: a sea temple on a rock",
             "Nusa Penida: boat trip to dramatic cliffs and beaches"],
        trips=["Mount Batur sunrise hike: a volcano trek that starts around 3 AM",
               "Nusa Penida or Nusa Lembongan: island day trips by fast boat",
               "Lovina: dolphin boat tours on the north coast"],
        know=["Little woven offerings (canang sari) sit on the ground. Don't step on them",
              "Wear a sarong and cover shoulders and knees at temples",
              "Use your right hand to give and receive. Don't touch heads",
              "Drink bottled water only. Bali charges foreign visitors a small arrival levy, so check current rules",
              "Rent a driver by the day, which is cheap and easier than driving a scooter"],
        when="April to October is the dry season. The rest of the year is warm and rainy."),
    "CGK": dict(
        eat=["Soto Betawi: a creamy beef soup, the Jakarta classic",
             "Gado-gado: vegetables and tofu with a peanut sauce",
             "Kerak telor: a spicy sticky-rice omelet cooked over charcoal",
             "Nasi goreng: fried rice with egg, sold everywhere"],
        see=["Kota Tua: the old Dutch colonial town with museums and bikes to rent",
             "Monas: the national monument with a view from the top",
             "Istiqlal Mosque: Southeast Asia's largest mosque, next to a cathedral",
             "Thousand Islands: boat trip to small beach islands"],
        trips=["Bogor Botanical Gardens: about 1 hour south, cooler and green",
               "Bandung: mountain city with tea fields and volcano views",
               "Thousand Islands: snorkeling and quiet beaches"],
        know=["Dress modestly and use your right hand to give and receive",
              "Traffic is heavy, so use Grab or Gojek and allow extra time",
              "Friday midday is prayer time and some places pause"],
        when="May to September is the drier season."),
    "MEX": dict(
        eat=["Tacos al pastor: spit-roasted marinated pork with pineapple. Mexico City's signature taco",
             "Chilaquiles: crispy tortilla chips simmered in salsa, a classic breakfast",
             "Tamales: steamed corn dough wrapped in a husk with filling inside",
             "Mole poblano: a deep sauce of chiles, spices and chocolate over chicken",
             "Esquites: a cup of corn with mayo, cheese, lime and chile",
             "Pozole: a hominy soup with pork or chicken, served with toppings on the side",
             "Churros at El Moro: famous 24-hour churreria with thick hot chocolate"],
        see=["Zocalo and Templo Mayor: the main square, with the Aztec temple ruins right next to it",
             "Museo Nacional de Antropologia: one of the world's best museums, in Chapultepec Park",
             "Chapultepec Castle: the only royal castle in the Americas, with city views",
             "Coyoacan: Casa Azul (Frida Kahlo's house) and a lively market. Book Casa Azul ahead",
             "Xochimilco: colorful boats called trajineras on old canals",
             "Roma and Condesa: leafy streets full of cafes and bookshops"],
        trips=["Teotihuacan: giant ancient pyramids, about 1 hour. Go early",
               "Puebla and Cholula: mole country and a pyramid with a church on top",
               "Taxco: a silver-mining town on a hillside",
               "Tepoztlan: a magical mountain town with a hike to a pyramid"],
        know=["Tip about 10 to 15 percent at restaurants",
              "Mexico City sits at about 7,350 ft (2,240 m), so take it easy the first day",
              "Use Uber or DiDi, and stick to bottled water",
              "Day of the Dead (Nov 1 to 2) is huge and beautiful. Book far ahead for that week"],
        cars=["Mexico City Grand Prix (usually Oct or Nov): Formula 1 at the Autodromo Hermanos Rodriguez"],
        when="October to April is dry and mild. Late afternoon showers are common in summer."),
    "CUN": dict(
        eat=["Cochinita pibil: pork slow-roasted in achiote and sour orange, the Yucatan classic",
             "Sopa de lima: a lime and chicken soup",
             "Papadzules: tortillas dipped in pumpkin seed sauce and filled with egg",
             "Marquesitas: crispy rolled crepes filled with cheese and sweet spreads, a street snack",
             "Fresh ceviche and aguachile on the beach"],
        see=["Chichen Itza: a Wonder of the World. Go at opening time to beat the heat and crowds",
             "Cenote Ik Kil and Dos Ojos: swim in freshwater sinkholes",
             "Tulum ruins: Mayan ruins right on a cliff above the sea",
             "Isla Mujeres: a short ferry to a laid-back island with calm water",
             "Xcaret or Xel-Ha: big eco parks for snorkeling and shows"],
        trips=["Tulum and Coba: ruins and cenotes in one day",
               "Valladolid: a pastel colonial town, near Chichen Itza",
               "Holbox: a car-free island, known for whale sharks in summer",
               "Cozumel: great reef snorkeling and diving"],
        know=["Use biodegradable sunscreen in cenotes to protect the water",
              "Seaweed (sargassum) can cover some beaches in spring and summer",
              "Hurricane season runs June to November",
              "Take an ADO bus between towns, it's cheap and comfortable"],
        when="December to April is dry and sunny. Summer is hot and humid."),
    "GDL": dict(
        eat=["Torta ahogada: a 'drowned' pork sandwich smothered in a spicy sauce, the Guadalajara classic",
             "Birria: slow-cooked goat or beef stew from Jalisco, served with tortillas",
             "Carne en su jugo: beef and beans in a savory broth with bacon",
             "Tejuino: a cold, fermented corn drink with lime and salt",
             "Tequila: try it neat and slow, with sangrita on the side"],
        see=["Centro Historico and the Cathedral: the heart of the city",
             "Hospicio Cabanas: an UNESCO building filled with murals by Jose Clemente Orozco",
             "Tlaquepaque: artisan shops, restaurants and strolling mariachi",
             "Tonala market (Thursdays and Sundays): pottery and crafts",
             "Mercado San Juan de Dios: one of the biggest indoor markets in Latin America"],
        trips=["Tequila town: agave fields and distilleries (UNESCO landscape). Take the Tequila Express train",
               "Lake Chapala and Ajijic: a lakeside town with a big expat community",
               "Tapalpa: a cool pine-forest mountain town"],
        know=["Guadalajara is the birthplace of mariachi music and the charreada (Mexican rodeo)",
              "People from here are called tapatios, and they're proud of it",
              "Ask for the local specialty, locals love to recommend"],
        when="October to May is dry and pleasant. June to September is rainy."),
    "MTY": dict(
        eat=["Cabrito: kid goat roasted over coals, the signature dish of the north",
             "Machacado con huevo: dried shredded beef scrambled with eggs",
             "Carne asada: grilled beef. Monterrey takes it very seriously, and families grill on Sundays",
             "Glorias: sweet pecan and milk candies from nearby Linares",
             "Frijoles charros: pinto bean stew with bacon and chorizo"],
        see=["Macroplaza and Barrio Antiguo: a huge central plaza and the old district with bars",
             "Paseo Santa Lucia: a riverwalk with boats from the museum to the park",
             "Fundidora Park: a former steel mill turned into a park and museum",
             "Cerro de la Silla: the saddle-shaped mountain you see everywhere. Hike it",
             "MARCO museum: contemporary art"],
        trips=["Grutas de Garcia: a huge cave system with a cable car",
               "Cola de Caballo waterfall: in the mountains near Santiago",
               "Cañon de la Huasteca: giant canyon walls for climbing and hiking",
               "Saltillo: a cooler colonial city, about 1 hour"],
        know=["Soccer is a religion. Rayados and Tigres are huge rivals",
              "Summers are very hot, so plan outdoor things early or late",
              "Northern Mexican food is more meat and flour tortillas than the south"],
        when="October to April is the most comfortable."),
    "SJD": dict(
        eat=["Baja fish tacos: battered fried fish with cabbage and a creamy sauce",
             "Aguachile: raw shrimp cured in lime, chile and cucumber",
             "Chocolate clams (almeja chocolata): large local clams, often grilled or served raw",
             "Tacos de arrachera: grilled skirt steak with salsa"],
        see=["El Arco: the rock arch at Land's End, by boat from the marina",
             "Medano Beach: the swimmable main beach in Cabo",
             "San Jose del Cabo: an art district and plaza with a mission church",
             "Cabo Pulmo: a protected coral reef great for snorkeling",
             "Whale watching from December to April"],
        trips=["Todos Santos: a pastel art town with murals, about 1 hour",
               "Cabo Pulmo: snorkel in a national marine park",
               "Santiago: palm oasis in the mountains",
               "East Cape: quiet beaches and surf"],
        know=["Many Pacific-side beaches have dangerous currents. Swim only where locals do",
              "Hurricane season is September and October",
              "Take a boat tour at sunrise, when the water is calm"],
        when="November to May is best. Whales are around from December to April."),
    "BOG": dict(
        eat=["Ajiaco: a chicken, potato and corn soup, served with capers and cream. Bogota's signature dish",
             "Chocolate santafereno: hot chocolate served with a slab of cheese you drop in and eat with a spoon",
             "Arepas: grilled corn cakes, often stuffed with cheese",
             "Tamal bogotano: steamed corn dough with pork and chicken, a weekend breakfast",
             "Empanadas: fried turnovers filled with beef or potato",
             "Colombian coffee: try a specialty cafe, it's some of the world's best"],
        see=["La Candelaria: the colonial old town with colorful streets and graffiti tours",
             "Monserrat: a mountaintop church at 10,000 ft, by cable car or funicular",
             "Museo del Oro (Gold Museum): over 50,000 pre-Hispanic gold pieces",
             "Botero Museum: free, with the artist's round, playful sculptures",
             "Usaquen Sunday market: crafts and food in a charming old village",
             "Ciclovia (Sundays): main roads close to cars and fill with cyclists"],
        trips=["Zipaquira Salt Cathedral: a cathedral carved inside a salt mine",
               "Lake Guatavita: the legend behind El Dorado",
               "Villa de Leyva: a whitewashed colonial town with a huge square"],
        know=["Bogota sits at about 8,660 ft (2,640 m). Drink water and go easy on day one",
              "Weather changes quickly, so bring layers and a rain jacket",
              "Use Uber, inDrive or Cabify rather than hailing taxis, and keep your phone out of sight on the street"],
        when="December to March and July to August are drier."),
    "MDE": dict(
        eat=["Bandeja paisa: the giant platter of beans, rice, chicharron, egg, plantain and arepa",
             "Arepa paisa: a thick white corn cake, with butter and cheese",
             "Buñuelos: warm fried cheese dough balls",
             "Sancocho: a hearty soup with meat, plantain and yuca",
             "Aguardiente: anise-flavored liquor, drunk in shots with friends"],
        see=["Comuna 13: a transformed neighborhood with outdoor escalators and street art. Go with a local guide",
             "Plaza Botero: a plaza filled with Fernando Botero's large bronze sculptures",
             "Metrocable: ride the cable cars up the hillside neighborhoods",
             "Parque Arvi: a green park above the city, reached by cable car",
             "Pueblito Paisa: a replica of a traditional village on a hill"],
        trips=["Guatape and El Penol: a giant rock with 740 steps to climb, and a colorful lake town",
               "Santa Elena: flower-growing country, with a big flower parade in August",
               "Jardin: a bright, small coffee town"],
        know=["Medellin is called the City of Eternal Spring, with mild weather all year",
              "Choose tours that tell the Pablo Escobar story from the victims' point of view",
              "Use apps for rides, and never accept a drink from a stranger",
              "People here are warm and proud of how far the city has come"],
        when="December to February and June to August are drier. The Flower Festival is in early August."),
    "GRU": dict(
        eat=["Mortadella sandwich at the Mercado Municipal: a giant stack of meat on bread, plus fried pastel",
             "Feijoada: a black bean and pork stew, the Saturday classic",
             "Pizza paulistana: Sao Paulo is a pizza capital, thin crust, and Sundays are tradition",
             "Pao de queijo: warm cheese bread",
             "Coxinha: shredded chicken in a fried dough teardrop",
             "Liberdade district: Sao Paulo has the biggest Japanese community outside Japan, so the sushi and ramen are superb"],
        see=["Avenida Paulista: MASP art museum, and car-free on Sundays",
             "Beco do Batman: an alley covered in street art in Vila Madalena",
             "Ibirapuera Park: the city's central park, with museums",
             "Mercado Municipal: a historic market hall with a stained-glass ceiling",
             "Pinacoteca: Brazilian art in a beautiful building"],
        trips=["Santos and Guaruja: beach towns, about 1.5 hours",
               "Paranapiacaba: a misty English-style railway village",
               "Campos do Jordao: a cool mountain town with chocolate and fondue"],
        know=["Dinner is late, often 9 PM or after",
              "Use Uber, and pay with Pix if you have it (cards are widely accepted)",
              "Paulistanos work hard and play hard, and nightlife runs late"],
        cars=["Brazilian Grand Prix (usually November): Formula 1 at Interlagos"],
        when="March to May and September to November are mild."),
    "GIG": dict(
        eat=["Acai na tigela: a frozen acai bowl with banana and granola, a Rio beach staple",
             "Feijoada: black bean and pork stew, the Saturday classic",
             "Churrasco rodizio: all-you-can-eat grilled meats brought to your table",
             "Caipirinha: cachaca, lime and sugar, the national cocktail",
             "Biscoito Globo and mate: a salty beach snack and iced tea sold on the sand",
             "Pao de queijo: warm cheese bread"],
        see=["Christ the Redeemer: take the little train up Corcovado, and go early or on a clear day",
             "Sugarloaf Mountain: cable car at sunset",
             "Ipanema and Copacabana: the famous beaches. Watch the sunset from Arpoador rock",
             "Selaron Steps: a staircase covered in colorful tiles",
             "Santa Teresa: a hilltop artist district with a vintage tram",
             "Tijuca Forest: the biggest urban rainforest, with waterfalls"],
        trips=["Paraty: a colonial coastal town with cobblestones and boats",
               "Ilha Grande: a car-free island with jungle and beaches",
               "Petropolis: the old imperial summer capital in the mountains"],
        know=["Leave valuables at the hotel, and carry only what you need to the beach",
              "Be careful at night, and use Uber instead of walking late",
              "Carnival is in February or March, and prices triple, so book far ahead",
              "Beach clothing is small and totally normal"],
        when="April to June and September to October are nice. December to March is very hot."),
    "RUH": dict(
        eat=["Kabsa: spiced rice with lamb or chicken, the national dish",
             "Mandi: meat slow-cooked in an underground oven until falling-apart tender",
             "Saudi coffee (gahwa): lightly roasted with cardamom, poured in tiny cups. Shake the cup to say you're done",
             "Dates: Saudi Arabia grows some of the best, often with coffee",
             "Mutabbaq: a thin pastry stuffed with meat or sweets and pan-fried"],
        see=["Diriyah (At-Turaif): the UNESCO mud-brick birthplace of the Saudi state",
             "Edge of the World: dramatic cliffs in the desert. Go with a guide and a 4x4",
             "Kingdom Centre Sky Bridge: a skybridge with a city view",
             "Masmak Fortress: the old fort where the kingdom's founder began his rise",
             "Riyadh Boulevard: a huge entertainment district with restaurants and shows"],
        trips=["Edge of the World: a half-day desert trip, best around sunset",
               "Diriyah: just outside the city, with restaurants inside the old village",
               "Desert camping: overnight tents under the stars"],
        know=["Tourist visas are available online (including for US citizens), so check before you go",
              "Dress modestly, shoulders and knees covered. Women aren't required to wear an abaya but modest dress is expected",
              "Alcohol isn't sold. Many shops close briefly for prayer times",
              "Ask before photographing people, and don't photograph government buildings"],
        when="November to March is pleasant. Summers are extremely hot."),
    "JED": dict(
        eat=["Sayadieh: spiced fish over rice, a Red Sea favorite",
             "Foul (ful medames): stewed fava beans, a breakfast classic",
             "Mutabbaq: pan-fried stuffed pastry",
             "Kunafa: warm cheese pastry soaked in syrup",
             "Cardamom coffee and dates, offered to guests"],
        see=["Al-Balad: the UNESCO old town of coral-stone houses with carved wooden balconies",
             "Jeddah Corniche: a long seaside promenade with sculptures",
             "King Fahd Fountain: one of the world's tallest fountains",
             "Floating Mosque (Al-Rahmah): a white mosque that looks like it floats at high tide",
             "Red Sea reefs: snorkeling and diving just offshore"],
        trips=["Red Sea dive or snorkel day trip: clear water and reefs",
               "Obhur Creek: calm water and a beach scene",
               "Taif: a cooler mountain city about 2 hours away"],
        know=["Jeddah is the gateway to Mecca. Non-Muslims cannot enter Mecca",
              "Dress modestly, and expect many places to pause for prayer times",
              "Alcohol isn't sold"],
        cars=["Saudi Arabian Grand Prix (usually spring): Formula 1 on the Jeddah Corniche Circuit"],
        when="November to March is pleasant."),
    "LIS": dict(
        eat=["Pastel de nata: a flaky custard tart. The original is at Pasteis de Belem",
             "Bacalhau: salted cod, cooked in hundreds of ways",
             "Bifana: a seasoned pork sandwich, the best cheap lunch",
             "Grilled sardines: in June, the whole city grills them for street festivals",
             "Ginjinha: a cherry liqueur shot sold in tiny bars"],
        see=["Alfama: the oldest quarter, with winding lanes and fado music",
             "Belem Tower and Jeronimos Monastery: riverfront landmarks from the Age of Discovery",
             "Tram 28: the old yellow tram through the hills. Go early or ride from the start",
             "Miradouros: hilltop viewpoints, great at sunset",
             "LX Factory: a former factory turned into shops and cafes"],
        trips=["Sintra: fairytale palaces in the hills, about 40 minutes by train",
               "Cascais and Cabo da Roca: a beach town and Europe's westernmost point",
               "Obidos: a walled medieval town",
               "Arrabida: coastal cliffs and beaches"],
        know=["Wear grippy shoes. The hills and cobblestones get slippery",
              "Bread and olives at the table aren't free if you touch them",
              "Fado is Portugal's soul music. Catch a small live show",
              "Dinner starts after 8 PM"],
        when="April to June and September to October are best. Santo Antonio festival is mid-June."),
    "WAW": dict(
        eat=["Pierogi: dumplings filled with potato and cheese (ruskie), meat, or sweet fruit",
             "Zurek: a sour rye soup, often served in a bread bowl",
             "Bigos: a hearty hunter's stew of cabbage and meats",
             "Paczki: Polish doughnuts, huge on Fat Thursday",
             "Milk bar (bar mleczny): cheap canteen-style restaurants from the old days, still serving great food"],
        see=["Old Town: rebuilt brick by brick after World War II, now UNESCO listed",
             "POLIN Museum: the history of Polish Jews, an outstanding museum",
             "Warsaw Uprising Museum: a powerful look at the 1944 uprising",
             "Lazienki Park: palaces and peacocks, with free Chopin piano concerts on summer Sundays",
             "Palace of Culture and Science: view from the top"],
        trips=["Krakow: about 2.5 hours by train",
               "Zelazowa Wola: Chopin's birthplace, with a garden and concerts",
               "Bialowieza Forest: Europe's last primeval forest and its bison"],
        know=["Ukraine's airports are closed to passenger flights and official advisories warn against travel there. Treat this as a Poland trip",
              "Say 'dziekuje' (jen-KOO-yeh) for thank you",
              "Tip about 10 percent. Cards are accepted nearly everywhere"],
        when="May to September is pleasant. December has Christmas markets."),
    "BEG": dict(
        eat=["Cevapi: small grilled minced-meat sausages in flatbread with onions",
             "Burek: a flaky pastry with cheese or meat, eaten with yogurt for breakfast",
             "Pljeskavica: a big Serbian burger patty",
             "Kajmak: a creamy dairy spread, served with grilled meats",
             "Rakija: fruit brandy, usually plum (sljivovica). Toast with 'Ziveli!'"],
        see=["Kalemegdan Fortress: a hilltop fortress above where the Sava and Danube meet",
             "Skadarlija: a cobbled bohemian street with live music and old taverns",
             "Temple of Saint Sava: one of the largest Orthodox churches in the world",
             "Splavovi: floating river clubs on the Sava and Danube",
             "Zemun: an old Danube town with a hilltop tower"],
        trips=["Novi Sad: a young, pretty city with a big fortress, about 1 hour",
               "Sremski Karlovci: a baroque wine town",
               "Fruska Gora: monasteries in national park forest"],
        know=["Both Cyrillic and Latin letters are used",
              "Indoor smoking is still common in some places",
              "Serbians are famously hospitable. Accept the coffee or rakija when offered",
              "Avoid political topics like Kosovo unless a local brings it up"],
        when="May to September is best for the river clubs."),
    "VNO": dict(
        eat=["Cepelinai: giant potato dumplings stuffed with meat, nicknamed 'zeppelins'",
             "Saltibarsciai: a cold, bright pink beet soup, a summer favorite",
             "Kepta duona: fried garlic rye bread sticks with cheese sauce, the ultimate bar snack",
             "Kibinai: baked pastries filled with meat, from Trakai",
             "Midus: Lithuanian honey mead"],
        see=["Old Town: one of Europe's largest baroque old towns, UNESCO listed",
             "Uzupis: a self-declared artists' republic with its own constitution, posted on a wall",
             "Gediminas Tower: a hilltop tower with city views",
             "Vilnius Cathedral and Bell Tower: the main square",
             "Gate of Dawn: a chapel with a revered icon"],
        trips=["Trakai Island Castle: a red-brick castle on a lake, about 30 minutes",
               "Kaunas: interwar architecture and museums, about 1 hour by train",
               "Hill of Crosses: a hill covered in thousands of crosses, a long day trip"],
        know=["Lithuanians can seem reserved at first, then very warm",
              "Use Bolt for rides, it's cheap",
              "Winter is cold and dark, but the Christmas market is lovely"],
        when="May to September is best. December is magical for Christmas markets."),
    "RIX": dict(
        eat=["Rye bread: dark, sour and dense, Latvia's national food",
             "Grey peas with bacon: a traditional dish, especially at Christmas",
             "Sprats on rye: smoked fish on dark bread",
             "Rupjmaizes kartojums: a dessert layering rye bread crumbs, berry jam and whipped cream",
             "Black Balsam: a dark herbal liqueur, famous in Riga"],
        see=["Old Town: the UNESCO center with the House of the Blackheads",
             "Art Nouveau district (Alberta iela): one of the best collections in the world",
             "Central Market: housed in old zeppelin hangars, with food stalls inside",
             "Freedom Monument: a national symbol",
             "Jurmala: a beach resort town with wooden villas"],
        trips=["Jurmala: a 30-minute train to a long sandy beach",
               "Sigulda and Gauja National Park: castles and caves, about 1 hour",
               "Rundale Palace: a baroque palace with formal gardens"],
        know=["Latvians value personal space and quiet",
              "The Song and Dance Festival is a huge tradition held every five years",
              "Use Bolt for rides, the euro is the currency"],
        when="June to August is lovely. Winter is cold with festive markets."),
    "TLL": dict(
        eat=["Black bread and kama: Estonian dark bread, and a roasted grain mix eaten with kefir or yogurt",
             "Verivorst: blood sausage with lingonberry jam, a Christmas dish",
             "Kohuke: a chocolate-covered sweet curd snack",
             "Kilu: sprats on dark rye bread",
             "Vana Tallinn: a rum-based liqueur with vanilla and cinnamon"],
        see=["Old Town: a medieval walled town, UNESCO listed, with towers",
             "Toompea Hill: viewing platforms over the red roofs",
             "Kadriorg Park and Palace: a baroque palace and gardens",
             "Telliskivi Creative City: street art, cafes and markets",
             "Seaplane Harbour: a museum with a submarine and a real seaplane hangar"],
        trips=["Lahemaa National Park: bogs, manor houses and coast, about 1 hour",
               "Helsinki: a 2-hour ferry across the Gulf of Finland",
               "Tartu: a lively student city",
               "Parnu: beach and spa town"],
        know=["Estonia is a digital country: nearly everything is done online, and Wi-Fi is everywhere",
              "Sauna is part of normal life. Public saunas are common",
              "The euro is the currency"],
        when="June to August has nearly endless daylight. December has a famous Christmas market."),
    "KIV": dict(
        eat=["Mamaliga: a cornmeal porridge, served with cheese and sour cream",
             "Placinte: stuffed flatbread pies filled with cheese, potato or cabbage",
             "Sarmale: cabbage rolls with meat and rice",
             "Zeama: a chicken noodle soup with lemon and herbs",
             "Moldovan wine: the country is a wine giant. Try Feteasca Neagra red",
             "Divin: Moldovan brandy"],
        see=["Cricova: an underground wine city with miles of tunnels",
             "Milestii Mici: has one of the world's largest wine collections, about 2 million bottles",
             "Orheiul Vechi: a cave monastery carved into a cliff above a river",
             "Central Market: stalls of produce, honey and wine",
             "Great National Assembly Square and Triumphal Arch: the center of Chisinau",
             "Soviet-era architecture: blocky buildings and mosaics around the city"],
        trips=["Orheiul Vechi: about 1 hour from Chisinau",
               "Cricova or Milestii Mici: wine cellars just outside the city",
               "Saharna: a monastery and waterfalls"],
        know=["Moldova is not in the EU, and US citizens can visit visa-free for up to 90 days",
              "Romanian is the main language. Russian is also widely spoken",
              "Don't travel into Transnistria (the breakaway region) unless on an organized tour",
              "Prices are low, and people are generous hosts. Expect to be offered wine"],
        when="May to October is best. National Wine Day is in early October."),
    "LHR": dict(
        eat=["Fish and chips: battered fish with thick fries and mushy peas",
             "Sunday roast: roast meat, Yorkshire pudding and gravy, a pub tradition",
             "Full English breakfast: eggs, bacon, sausage, beans and black pudding",
             "Afternoon tea: tea with scones, clotted cream and tiny sandwiches",
             "Curry on Brick Lane: London's famous South Asian food street"],
        see=["British Museum and Natural History Museum: both free",
             "Tower of London: the Crown Jewels and a thousand years of history",
             "Borough Market: one of the best food markets in the world",
             "Westminster: Big Ben, Parliament and the Abbey",
             "Notting Hill and Camden: colorful streets and markets"],
        trips=["Windsor Castle: about 40 minutes by train",
               "Oxford or Cambridge: historic university towns",
               "Bath and Stonehenge: a long day trip",
               "Greenwich: the Prime Meridian and a hilltop view"],
        know=["US visitors need a UK ETA (online travel permission) before flying. Apply on the official government site",
              "Stand on the right on escalators and queue patiently",
              "Tap a contactless card or phone on the Tube instead of buying tickets",
              "Tip about 10 to 12.5 percent unless service is already added"],
        when="May to September is mildest. December has lights and markets."),
    "CDG": dict(
        eat=["Croissant and baguette: from a neighborhood boulangerie",
             "Steak frites: steak and fries, the bistro classic",
             "Crepes: sweet or savory (galettes), from a creperie or street stall",
             "Croque monsieur: a toasted ham and cheese sandwich",
             "Cheese plate and wine: ask the waiter to choose"],
        see=["Louvre: book timed entry ahead, and use a side entrance",
             "Eiffel Tower: go at sunset, and climb or book ahead",
             "Montmartre and Sacre-Coeur: a hilltop village with views and artists",
             "Notre-Dame: reopened in late 2024 after the fire",
             "Musee d'Orsay: Impressionist masterpieces in an old train station",
             "Seine walk: stroll the river banks and bridges"],
        trips=["Versailles: the palace and gardens, about 40 minutes by train",
               "Giverny: Monet's garden, spring and summer",
               "Reims: champagne houses, about 45 minutes by fast train",
               "Mont Saint-Michel: a long but unforgettable day"],
        know=["Always start with 'Bonjour' before asking anything",
              "Service is included in the bill, so tip just a little for great service",
              "Watch for pickpockets on the metro and near big sights",
              "Many museums close on Mondays or Tuesdays"],
        when="April to June and September to October are best."),
    "MAD": dict(
        eat=["Cocido madrileno: a hearty chickpea and meat stew, a winter classic",
             "Bocadillo de calamares: a crispy fried squid sandwich, a Madrid specialty",
             "Churros con chocolate: dunk into thick hot chocolate at San Gines",
             "Tortilla espanola: a thick potato and egg omelet",
             "Jamon iberico: cured ham, sliced thin",
             "Tapas crawl: a drink and a small bite in each bar"],
        see=["Prado Museum: Velazquez, Goya and more",
             "Reina Sofia: home of Picasso's Guernica",
             "Retiro Park: a big park with a lake and rowboats",
             "Royal Palace: one of the largest royal palaces in Europe",
             "Plaza Mayor and Mercado de San Miguel: the old center and a gourmet market"],
        trips=["Toledo: a hilltop medieval city, about 30 minutes by fast train",
               "Segovia: a Roman aqueduct and roast suckling pig",
               "Avila: complete medieval walls"],
        know=["Dinner starts around 9 or 10 PM, and lunch is the big meal",
              "Many shops close mid-afternoon for siesta",
              "Spaniards are loud and social, so conversations may look louder than they are"],
        when="April to June and September to October. July and August are very hot."),
    "BCN": dict(
        eat=["Pa amb tomaquet: bread rubbed with tomato and olive oil, with everything",
             "Patatas bravas: fried potatoes with spicy sauce",
             "Crema catalana: a custard dessert with a burnt sugar crust",
             "Paella: rice with seafood or meat, best when you order it fresh",
             "Cava: Catalonia's sparkling wine"],
        see=["Sagrada Familia: Gaudi's unfinished basilica. Book ahead",
             "Park Guell: Gaudi's mosaic park",
             "Gothic Quarter: narrow medieval lanes",
             "La Boqueria: a lively food market off Las Ramblas",
             "Barceloneta: the city beach",
             "Montjuic: a hill with museums and city views"],
        trips=["Montserrat: a monastery on a jagged mountain, about 1 hour",
               "Girona: a colorful medieval city, about 40 minutes by fast train",
               "Sitges: a beach town"],
        know=["Pickpockets target Las Ramblas and the metro, so keep bags closed",
              "Catalan is the local language and a point of pride, so a 'gracies' helps",
              "Dinner is late, after 9 PM"],
        when="May to June and September to October are best."),
    "FCO": dict(
        eat=["Carbonara: guanciale, egg and pecorino. Real Roman carbonara has no cream",
             "Cacio e pepe: pasta with pecorino cheese and black pepper",
             "Pizza al taglio: pizza by the slice, sold by weight",
             "Suppli: fried rice balls with a mozzarella center",
             "Gelato: look for natural colors and covered tubs",
             "Carciofi alla giudia: crispy fried artichokes from the Jewish quarter"],
        see=["Colosseum and Roman Forum: book timed entry ahead",
             "Vatican Museums and the Sistine Chapel: book ahead and go early",
             "Pantheon: a nearly 2,000-year-old temple with a perfect dome",
             "Trevi Fountain: go early in the morning to avoid crowds",
             "Trastevere: charming cobbled streets with trattorias",
             "Villa Borghese: a big park with a great museum"],
        trips=["Pompeii: a Roman city frozen by a volcano, about 1 hour 10 minutes by fast train",
               "Tivoli: Villa d'Este fountains and Hadrian's Villa",
               "Ostia Antica: an ancient port city, easy by train",
               "Orvieto: a hilltop town with a stunning cathedral"],
        know=["Cover shoulders and knees at churches, including the Vatican",
              "A 'coperto' (cover charge) is normal, and tipping isn't expected",
              "Coffee at the bar standing up is cheaper than sitting",
              "Cappuccino is a morning drink, and Italians rarely order it after lunch"],
        when="April to June and September to October are best."),
    "AMS": dict(
        eat=["Stroopwafel: a thin waffle with caramel syrup in the middle, best warm from a market",
             "Bitterballen: crispy fried meat croquette balls, served with mustard",
             "Haring: raw herring with onions and pickles, a Dutch rite of passage",
             "Poffertjes: tiny fluffy pancakes with butter and sugar",
             "Rijsttafel: an Indonesian 'rice table' of many small dishes, a Dutch colonial legacy"],
        see=["Rijksmuseum and Van Gogh Museum: book ahead",
             "Anne Frank House: book weeks ahead, tickets sell out",
             "Canal cruise: the 17th-century canal ring is UNESCO listed",
             "Jordaan: a quiet neighborhood of small shops and cafes",
             "Vondelpark: a big park where locals relax",
             "Albert Cuyp Market: street food and stroopwafels"],
        trips=["Keukenhof: millions of tulips from late March to May",
               "Zaanse Schans: working windmills, about 20 minutes by train",
               "Haarlem: a lovely small city, 15 minutes by train",
               "Utrecht: canals with sunken wharf cafes"],
        know=["Bikes rule. Never walk in the red bike lanes",
              "Cannabis coffeeshops sell cannabis, regular cafes serve coffee",
              "Cards are accepted nearly everywhere, and cash can be refused"],
        when="April to May for tulips. Summer is busy and pleasant."),
}


# ---------- explore more of the country (shown when a fare is a good deal) ----------
COUNTRY = {
    "Japan": ["Kyoto: temples, bamboo groves and geisha districts, about 2h15 from Tokyo by bullet train",
              "Osaka: Japan's street food capital, about 15 minutes from Kyoto by fast train",
              "Hiroshima and Miyajima: the Peace Memorial and a floating shrine gate, about 4 hours from Tokyo by bullet train",
              "Hokkaido (Sapporo): snow, ski resorts and seafood in winter, about 1.5 hours by plane from Tokyo",
              "Okinawa: beaches and a unique island culture, about 3 hours by plane",
              "Tip: compare single tickets with a rail pass first. Since the 2023 price rise, passes pay off less often"],
    "South Korea": ["Busan: beaches, fish markets and temples by the sea, about 2h40 from Seoul by KTX train",
                    "Jeju Island: volcano hikes, waterfalls and black-sand beaches, about 1 hour by plane",
                    "Gyeongju: the ancient Silla capital, called a museum without walls, about 2 hours by KTX",
                    "Jeonju: the home of bibimbap and a big traditional village, about 1.5 hours by train",
                    "Seoraksan National Park: jagged mountains and hiking, about 2.5 hours by bus"],
    "Thailand": ["Chiang Mai: temples, night markets and cooking classes, about 1h20 by plane from Bangkok",
                 "Phuket and Krabi: beaches and limestone islands, about 1h30 by plane",
                 "Koh Samui: palm beaches and a relaxed island, about 1 hour by plane",
                 "Ayutthaya: ancient ruins, an easy day trip from Bangkok",
                 "Tip: choose ethical elephant sanctuaries where you don't ride the animals"],
    "Indonesia": ["Yogyakarta: Borobudur and Prambanan temples, about 1h30 by plane from Bali or Jakarta",
                  "Labuan Bajo (Komodo): Komodo dragons and snorkeling, about 1h45 by plane from Bali",
                  "Lombok and the Gili Islands: quiet beaches, a fast boat from Bali takes about 2 hours",
                  "Ubud and the Bali highlands: rice terraces, waterfalls and temples",
                  "Mount Bromo (East Java): a sunrise volcano view, about 1h30 by plane to Surabaya, then a drive"],
    "Mexico": ["Oaxaca: mole, mezcal, markets and ruins at Monte Alban, about 1 hour by plane from Mexico City",
               "Merida and the Yucatan: cenotes, Mayan ruins and colonial streets, about 1h45 by plane from Mexico City",
               "Guanajuato and San Miguel de Allende: colorful colonial towns, about 4 hours from Mexico City",
               "Puebla: mole and talavera tile, about 2 hours by bus from Mexico City",
               "Chiapas (San Cristobal and Palenque): highland markets and jungle ruins, about 1h45 by plane from Mexico City",
               "Guadalajara to Tequila and Lake Chapala: easy day trips for the agave landscape and a lakeside town"],
    "Colombia": ["Cartagena: a walled Caribbean city with colorful streets, about 1h30 by plane from Bogota",
                 "Medellin: city of eternal spring with great food, about 1 hour by plane from Bogota",
                 "Coffee Region (Salento and Valle de Cocora): tall wax palms and coffee farms, about 1 hour by plane to Pereira",
                 "Tayrona National Park: jungle and beaches near Santa Marta, about 1h30 by plane to Santa Marta",
                 "Tip: pair a high-altitude city like Bogota with a Caribbean coast stay for contrast"],
    "Brazil": ["Rio de Janeiro: beaches and mountains, about 1 hour by plane from Sao Paulo",
               "Salvador: Afro-Brazilian music, food and history, about 2.5 hours by plane from Rio",
               "Iguazu Falls: one of the world's biggest waterfall systems, about 2 hours by plane from Rio or Sao Paulo",
               "Florianopolis: island beaches and surf, about 1h20 by plane from Sao Paulo",
               "Paraty: a colonial seaside town, about 4 hours by bus from Rio"],
    "Saudi Arabia": ["AlUla: rock tombs at Hegra and desert canyons, about 2 hours by plane from Riyadh or Jeddah",
                     "Jeddah and the Red Sea: old town, reefs and a long seaside corniche, about 2 hours by plane from Riyadh",
                     "Diriyah: the historic mud-brick district, a short drive from Riyadh",
                     "Abha and the Asir mountains: cool green mountains and villages, about 1h45 by plane from Riyadh",
                     "Tip: check current visa rules, and book AlUla stays well ahead"],
    "Portugal": ["Porto: port wine cellars and tiled buildings, about 3 hours by train from Lisbon",
                 "The Algarve: cliffs, caves and beaches, about 3 hours by train or bus from Lisbon",
                 "Sintra: fairytale palaces, about 40 minutes by train from Lisbon",
                 "Madeira: green hiking islands, about 1h30 by plane from Lisbon",
                 "The Azores: volcanic lakes and whale watching, about 2h30 by plane from Lisbon",
                 "Evora: Roman temple and chapel of bones, about 1h30 by train"],
    "Poland": ["Krakow: the historic old town and Wawel Castle, about 2.5 hours by train from Warsaw",
               "Gdansk: a Baltic port with colorful streets, about 3 hours by train",
               "Wroclaw: a colorful market square and bridges, about 4 hours by train",
               "Zakopane: Tatra mountain hiking and skiing, a few hours south of Krakow",
               "Wieliczka Salt Mine: chapels carved in salt, near Krakow"],
    "Serbia": ["Novi Sad: a young, pretty city and a huge fortress, about 1 hour from Belgrade",
               "Nis: a gateway to southern Serbia, about 2.5 hours by train or car",
               "Zlatibor mountain: green hills for hiking and skiing, about 3 hours by car",
               "Tara National Park: forest and a Drina river canyon, about 3.5 hours",
               "Subotica: Art Nouveau architecture near the Hungarian border"],
    "Lithuania": ["Kaunas: interwar architecture and museums, about 1 hour by train from Vilnius",
                  "Trakai: a castle on an island, about 30 minutes from Vilnius",
                  "Curonian Spit (Nida): UNESCO sand dunes on the Baltic coast, about 4 hours by bus",
                  "Klaipeda: a sea port and gateway to the spit, about 4 hours by train",
                  "Hill of Crosses: thousands of crosses, a long day trip"],
    "Latvia": ["Sigulda and Gauja National Park: castles and caves, about 1 hour from Riga",
               "Jurmala: a long beach and wooden villas, 30 minutes by train from Riga",
               "Cesis: a medieval castle town, about 1.5 hours",
               "Kuldiga: a cute old town with Europe's widest waterfall, about 2.5 hours",
               "Tip: Tallinn and Vilnius are each about 4 hours away by bus, which makes a Baltic trio easy"],
    "Estonia": ["Tartu: a lively university city, about 2.5 hours by bus from Tallinn",
                "Parnu: a summer beach and spa town, about 2 hours by bus",
                "Lahemaa National Park: bogs, coast and manors, about 1 hour by car",
                "Saaremaa island: windmills, a castle and calm roads, about 3.5 hours with a ferry",
                "Helsinki: a 2-hour ferry from Tallinn for an easy second country"],
    "Moldova": ["Orheiul Vechi: a cave monastery above a river, about 1 hour from Chisinau",
                "Cricova and Milestii Mici: huge underground wine cellars right by Chisinau",
                "Saharna: a monastery and waterfalls, about 2 hours",
                "Gagauzia: a region with its own culture and wineries in the south",
                "Tip: Moldova pairs well with Romania next door, and buses run to Iasi"],
    "United Kingdom": ["Edinburgh: a castle on a volcanic rock, about 4h30 by train from London",
                       "The Cotswolds: honey-stone villages, about 1.5 hours from London",
                       "Bath: Roman baths and Georgian streets, about 1.5 hours by train",
                       "Lake District: lakes and hiking, about 3 hours by train",
                       "Oxford and Cambridge: historic university towns, about 1 hour each"],
    "France": ["Lyon: France's food capital, about 2 hours by TGV from Paris",
               "Normandy: D-Day beaches and Mont Saint-Michel, about 2 hours from Paris",
               "Provence: lavender, markets and Roman ruins, about 2h40 by TGV to Avignon",
               "The French Riviera (Nice): beaches and old town, about 5h30 by TGV",
               "Bordeaux: wine country, about 2 hours by TGV",
               "Loire Valley: fairytale chateaux, about 1 hour by train to Tours"],
    "Spain": ["Seville and Granada: Moorish palaces and flamenco, Madrid to Seville is about 2.5 hours by fast train",
              "Valencia: beaches and paella, about 1h40 by fast train from Madrid",
              "San Sebastian: pintxos and surf beaches, about 5 hours by train from Madrid",
              "Mallorca: calm bays and mountain villages, about 1h15 by plane from Barcelona",
              "Tip: book the Alhambra tickets weeks ahead"],
    "Italy": ["Florence: Renaissance art, about 1h30 by fast train from Rome",
              "Venice: canals and glass-blowing islands, about 3h45 by fast train from Rome",
              "Naples and the Amalfi Coast: pizza, Pompeii and coastal drives, about 1h10 from Rome",
              "Cinque Terre: five cliffside villages, about 3 hours from Florence",
              "Sicily: Greek temples, markets and volcano hikes, about 1h20 by plane from Rome"],
    "Netherlands": ["Rotterdam: bold modern architecture, about 40 minutes by train from Amsterdam",
                    "Utrecht: canals with wharf cafes, about 30 minutes",
                    "The Hague and Delft: royal city and blue pottery, about 1 hour",
                    "Giethoorn: a village with canals and no cars, about 1.5 hours",
                    "Keukenhof: millions of tulips, late March to May"],
    "Hawaii": ["Kauai: the Garden Isle with Na Pali cliffs, about 40 minutes by plane from Honolulu",
               "Maui: Haleakala sunrise and the Road to Hana, about 40 minutes by plane",
               "Big Island: active volcanoes and black sand beaches, about 50 minutes by plane",
               "Oahu's North Shore: surf beaches and shrimp trucks, about 1 hour by car from Honolulu"],
}


# airports where a layover is a treat (a real city worth a stop on the way)
COOL_LAYOVER = {
    "CDG": "Paris", "ORY": "Paris", "LHR": "London", "LGW": "London", "AMS": "Amsterdam", "MUC": "Munich",
    "ZRH": "Zurich", "CPH": "Copenhagen", "KEF": "Reykjavik", "LIS": "Lisbon", "MAD": "Madrid",
    "BCN": "Barcelona", "FCO": "Rome", "IST": "Istanbul", "DXB": "Dubai", "DOH": "Doha", "AUH": "Abu Dhabi",
    "HEL": "Helsinki", "VIE": "Vienna", "DUB": "Dublin", "ARN": "Stockholm", "OSL": "Oslo", "BRU": "Brussels",
    "MXP": "Milan", "ATH": "Athens", "PRG": "Prague", "BUD": "Budapest", "WAW": "Warsaw",
    "HND": "Tokyo", "NRT": "Tokyo", "ICN": "Seoul", "SIN": "Singapore", "HKG": "Hong Kong", "TPE": "Taipei",
    "BKK": "Bangkok", "MEX": "Mexico City", "PTY": "Panama City", "BOG": "Bogota", "LIM": "Lima",
    "SCL": "Santiago", "GRU": "Sao Paulo", "HNL": "Honolulu", "YVR": "Vancouver",
}
# names for ordinary hubs, so a card can say "1 stop in Denver"
LAYOVER_NAMES = {**COOL_LAYOVER, "ATL": "Atlanta", "DFW": "Dallas", "ORD": "Chicago", "DEN": "Denver", "IAH": "Houston",
                 "JFK": "New York", "EWR": "Newark", "SEA": "Seattle", "LAX": "Los Angeles", "SFO": "San Francisco",
                 "MSP": "Minneapolis", "DTW": "Detroit", "PHX": "Phoenix", "LAS": "Las Vegas", "PDX": "Portland",
                 "BOS": "Boston", "CLT": "Charlotte", "IAD": "Washington", "YYZ": "Toronto", "FRA": "Frankfurt",
                 "MIA": "Miami", "SLC": "Salt Lake City", "SAN": "San Diego", "DCA": "Washington", "PHL": "Philadelphia"}


# ---------- the page you open when you're bored ----------

PAGE = r"""<!doctype html><html lang=en><head><meta charset=utf-8>
<meta name=viewport content="width=device-width,initial-scale=1,viewport-fit=cover">
<meta name=theme-color content="#05070d"><title>SLC Flight Deals</title>
<link rel=icon href=icon.png><link rel=apple-touch-icon href=icon.png>
<meta name=apple-mobile-web-app-capable content=yes><meta name=apple-mobile-web-app-title content="SLC Flights">
<meta name=apple-mobile-web-app-status-bar-style content=black-translucent>
<style>
:root{--bg:#05070d;--ink:#eef2fa;--mut:#93a0bb;--line:rgba(160,185,255,.16);--glass:rgba(12,17,32,.68);--amber:#ffc15e;--coral:#ff6a55;--cyan:#7fdcff;--green:#5ee6a8;--vio:#c1aeff;--disp:"Avenir Next","SF Pro Display","Segoe UI Variable Display",system-ui,-apple-system,sans-serif}
*{box-sizing:border-box;-webkit-tap-highlight-color:transparent}
html,body{height:100%;margin:0;background:var(--bg);color:var(--ink);overflow:hidden;font:15px/1.4 "Avenir Next","SF Pro Text","Segoe UI Variable Text",system-ui,-apple-system,sans-serif}
button,select,input{font:inherit;color:inherit}
button{cursor:pointer}
:focus-visible{outline:2px solid var(--cyan);outline-offset:2px}
#cv{position:fixed;inset:0;width:100%;height:100%;touch-action:none;cursor:grab;display:block}
#cv:active{cursor:grabbing}
.pill{background:var(--glass);-webkit-backdrop-filter:blur(16px);backdrop-filter:blur(16px);border:1px solid var(--line);color:var(--ink);border-radius:99px;padding:8px 14px;font-weight:600;font-size:13px;white-space:nowrap}
.pill.on{background:var(--ink);color:#0a0f1c;border-color:var(--ink)}
#top{position:fixed;left:0;right:0;top:0;z-index:20;display:flex;justify-content:space-between;align-items:center;gap:12px;padding:calc(env(safe-area-inset-top) + 12px) 16px 6px;pointer-events:none}
#top>*{pointer-events:auto}
.tb{display:flex;gap:8px;align-items:center}#sbtn{padding:9px 11px;display:flex}
#sov{position:fixed;inset:0;z-index:60;background:rgba(5,7,13,.94);-webkit-backdrop-filter:blur(18px);backdrop-filter:blur(18px);display:none;overflow-y:auto}
#sov.open{display:block}.sin{max-width:560px;margin:0 auto;padding:calc(env(safe-area-inset-top) + 14px) 16px 40px}
.srow{display:flex;gap:10px;align-items:center}
#q{flex:1;min-width:0;background:rgba(255,255,255,.08);border:1px solid var(--line);color:var(--ink);border-radius:14px;padding:12px 14px;font:inherit;font-size:16px}
#sres{margin-top:12px}.sr{display:flex;justify-content:space-between;align-items:center;gap:12px;padding:13px 4px;border-bottom:1px solid var(--line);cursor:pointer}
.sr b{font:700 16px var(--disp)}.sr span{display:block;color:var(--mut);font-size:13px;margin-top:2px}.sr em{font:700 17px var(--disp);color:var(--amber);font-style:normal}.sr em.no{color:var(--mut);font:500 12.5px var(--disp)}
.qp{display:flex;flex-wrap:wrap;gap:8px;margin-bottom:6px}#fpanel .qp .pill{width:auto;margin-top:0;padding:7px 11px;font-size:12.5px}
#fpanel{max-height:calc(100vh - 100px);overflow-y:auto}
.emptyd a{color:var(--amber);font-weight:700}
.brand b{font:700 21px/1 var(--disp);letter-spacing:-.4px}
.brand{min-width:0;flex:1}.brand small{display:block;color:var(--mut);font-size:12px;margin-top:4px;white-space:nowrap;overflow:hidden;text-overflow:ellipsis}
#fbtn{position:relative}
#fbtn i{position:absolute;right:-3px;top:-3px;width:16px;height:16px;border-radius:50%;background:var(--coral);color:#fff;font:700 10px/16px var(--disp);text-align:center;font-style:normal;display:none}
#chips{position:fixed;left:0;right:0;top:calc(env(safe-area-inset-top) + 62px);z-index:19;display:flex;gap:8px;overflow-x:auto;padding:4px 16px 8px;scrollbar-width:none}
#mpop{position:fixed;left:16px;right:16px;top:calc(env(safe-area-inset-top) + 112px);z-index:41;max-width:420px;margin:0 auto;padding:14px;border-radius:18px;background:rgba(10,14,26,.96);-webkit-backdrop-filter:blur(20px);backdrop-filter:blur(20px);border:1px solid var(--line);display:none}
#mpop.open{display:block}
#mpop label{display:block;color:var(--mut);font-size:12px;margin:12px 0 6px}
#mpop label:first-child{margin-top:0}
#mpop .mg{display:flex;flex-wrap:wrap;gap:8px}
#chips::-webkit-scrollbar{display:none}
#chips{gap:6px}
@media(max-width:379px){.sx{display:none}}
#chips .pill{flex:none;padding:7px 10px;font-size:12.5px}
@media(min-width:900px){#chips{gap:8px}#chips .pill{padding:8px 14px;font-size:13px}}
#fpanel{position:fixed;right:16px;top:calc(env(safe-area-inset-top) + 56px);z-index:40;width:min(300px,calc(100% - 32px));padding:14px;border-radius:18px;background:rgba(10,14,26,.94);-webkit-backdrop-filter:blur(20px);backdrop-filter:blur(20px);border:1px solid var(--line);display:none}
#fpanel.open{display:block}
#fpanel label{display:block;color:var(--mut);font-size:12px;margin:10px 0 5px}
#fpanel label:first-child{margin-top:0}
select{width:100%;background:#0e1527;border:1px solid var(--line);border-radius:12px;padding:10px 12px;appearance:none}
#fpanel input[type=date],#fpanel select{width:100%;box-sizing:border-box}
#fpanel input[type=date]{background:rgba(255,255,255,.08);border:1px solid var(--line);color:var(--ink);border-radius:10px;padding:9px 10px;font:inherit;font-size:14px;color-scheme:dark}
#fmore summary{margin-top:14px;cursor:pointer;color:var(--mut);font-size:13px;font-weight:600;list-style:none}#fmore summary::-webkit-details-marker{display:none}#fmore summary::after{content:' ▾'}#fmore[open] summary::after{content:' ▴'}
#fpanel .pill{margin-top:14px;width:100%;text-align:center}
.pane{position:fixed;inset:0;z-index:10;background:radial-gradient(120% 60% at 50% 0%,#0d1630 0%,var(--bg) 60%);overflow-y:auto;padding:calc(env(safe-area-inset-top) + 112px) 16px calc(env(safe-area-inset-bottom) + 110px);display:none;overscroll-behavior:contain}
.pane .in{max-width:760px;margin:auto}
body[data-view=months] .pane#v-months,body[data-view=layovers] .pane#v-layovers,body[data-view=list] .pane#v-list,body[data-view=swipe] .pane#v-swipe{display:block}
body[data-view=months] #mpop,body[data-view=layovers] #mpop,body[data-view=months] #chips,body[data-view=layovers] #chips,body[data-view=months] #fbtn,body[data-view=layovers] #fbtn{display:none}
.pane#v-months,.pane#v-layovers{padding-top:calc(env(safe-area-inset-top) + 76px)}
h2.pt{font:700 26px/1.1 var(--disp);letter-spacing:-.5px;margin:0 0 6px}
p.lead{color:var(--mut);margin:0 0 18px;max-width:60ch}
.note{color:var(--mut);font-size:12.5px;margin:26px 0 0;max-width:60ch}
#modes{position:fixed;right:16px;top:calc(env(safe-area-inset-top) + 112px);z-index:18;display:flex;gap:4px;padding:4px;border-radius:99px;background:var(--glass);-webkit-backdrop-filter:blur(16px);backdrop-filter:blur(16px);border:1px solid var(--line)}
#modes button{background:none;border:0;border-radius:99px;padding:6px 13px;font-weight:600;font-size:13px;color:var(--mut)}
#modes button.on{background:var(--ink);color:#0a0f1c}
#hint{position:fixed;left:16px;top:calc(env(safe-area-inset-top) + 112px);z-index:18;max-width:min(230px,50vw);color:var(--mut);font-size:13px;line-height:1.35;transition:opacity .6s;pointer-events:none}
#hint b{display:block;color:var(--ink);font:600 15px var(--disp);margin-bottom:3px}
#dock{position:fixed;left:50%;transform:translateX(-50%);bottom:calc(env(safe-area-inset-bottom) + 84px);width:min(560px,calc(100% - 24px));z-index:15;padding:13px 16px 14px;border-radius:20px;background:var(--glass);-webkit-backdrop-filter:blur(18px);backdrop-filter:blur(18px);border:1px solid var(--line);transition:opacity .25s,transform .25s}
body:not([data-view=explore]) #dock,body:not([data-view=explore]) #modes,body:not([data-view=explore]) #hint{display:none}
body.sheet #dock,body.sheet #modes,body.sheet #hint{opacity:0;pointer-events:none}
.drow{display:flex;align-items:baseline;justify-content:space-between;gap:10px}
#dlab{font:700 22px/1 var(--disp);letter-spacing:-.4px;font-variant-numeric:tabular-nums}
#dwhen{color:var(--ink);font-size:12.5px;margin-top:6px;opacity:.9}#dwhen b{color:var(--amber)}
#fpanel .mb{display:grid;grid-template-columns:repeat(4,1fr);gap:6px}
.mb button{background:rgba(255,255,255,.06);border:1px solid var(--line);color:var(--ink);border-radius:10px;padding:6px 2px;font:inherit;font-size:11.5px;line-height:1.25}
.mb button b{display:block;font-size:12.5px}.mb button i{display:block;color:var(--amber);font-style:normal;font-weight:700}.mb button.on{border-color:var(--amber)}.mb button.no{opacity:.35}.mb .nt{grid-column:1/-1;color:var(--mut);font-size:12px}
#dcnt{color:var(--mut);font-size:13px}
.drow2{display:flex;align-items:center;gap:14px;margin-top:12px}
input[type=range]{flex:1;-webkit-appearance:none;appearance:none;height:28px;background:transparent;margin:0}
input[type=range]::-webkit-slider-runnable-track{height:5px;border-radius:9px;background:linear-gradient(90deg,var(--amber) var(--p,100%),rgba(255,255,255,.14) var(--p,100%))}
input[type=range]::-moz-range-track{height:5px;border-radius:9px;background:linear-gradient(90deg,var(--amber) var(--p,100%),rgba(255,255,255,.14) var(--p,100%))}
input[type=range]::-webkit-slider-thumb{-webkit-appearance:none;width:24px;height:24px;margin-top:-9.5px;border-radius:50%;background:#fff;border:0;box-shadow:0 0 0 5px rgba(255,193,94,.28),0 2px 8px #0008}
input[type=range]::-moz-range-thumb{width:24px;height:24px;border-radius:50%;background:#fff;border:0;box-shadow:0 0 0 5px rgba(255,193,94,.28)}
.legend{display:flex;gap:14px;margin-top:10px;color:var(--mut);font-size:12px}
.legend i{display:inline-block;width:9px;height:9px;border-radius:50%;margin-right:6px;vertical-align:-1px}
#nav{position:fixed;left:50%;transform:translateX(-50%);bottom:calc(env(safe-area-inset-bottom) + 14px);z-index:30;display:flex;gap:2px;padding:6px;background:rgba(10,14,26,.82);-webkit-backdrop-filter:blur(20px);backdrop-filter:blur(20px);border:1px solid var(--line);border-radius:24px;max-width:calc(100% - 16px)}
#nav button{background:none;border:0;border-radius:18px;padding:8px 0;width:66px;color:var(--mut);font-weight:600;font-size:11.5px;display:flex;flex-direction:column;align-items:center;gap:4px}
#nav button.on{background:rgba(255,255,255,.1);color:var(--ink)}
#nav svg{width:22px;height:22px;fill:none;stroke:currentColor;stroke-width:1.8;stroke-linecap:round;stroke-linejoin:round}
.chip{display:inline-block;font-size:12.5px;font-weight:600;padding:4px 10px;border-radius:99px;background:rgba(255,255,255,.08);color:var(--ink);border:1px solid rgba(255,255,255,.08);white-space:nowrap}
.chip.ns{background:rgba(94,230,168,.14);color:var(--green);border-color:transparent}
.chip.st{background:rgba(255,193,94,.14);color:var(--amber);border-color:transparent}
.chip.deal{background:rgba(127,220,255,.14);color:var(--cyan);border-color:transparent}
.chip.wow{background:var(--coral);color:#fff;border-color:transparent}
.chip.ok{color:var(--mut)}
.chip.via{background:rgba(94,230,208,.14);color:#5ee6d0;border-color:transparent}
.chip.wxg{background:rgba(94,230,168,.14);color:var(--green);border-color:transparent}
.chip.wxo{color:var(--mut)}
.chip.wxp{background:rgba(255,193,94,.14);color:var(--amber);border-color:transparent}
.chip.hol{background:rgba(255,120,110,.16);color:#ff9d94;border-color:transparent}
.chip.ev{background:rgba(193,174,255,.16);color:var(--vio);border-color:transparent}
.chip.car{background:rgba(127,220,255,.14);color:var(--cyan);border-color:transparent}
.alt{margin-top:12px;padding:10px 12px;border-radius:12px;background:rgba(94,230,168,.1);border:1px solid rgba(94,230,168,.28);font-size:13px;line-height:1.4}.alt b{color:var(--green)}
.fx{margin-top:10px;font-size:13px;color:var(--mut)}.fx b{color:var(--ink)}
.bud{margin-top:12px;font-size:13px;color:var(--mut)}.bud b{color:var(--txt,#fff)}
.acts .sh{flex:0 0 auto}
.plan li{margin:6px 0}.plan .dy{font-weight:700}
.chip.dream{background:rgba(193,174,255,.16);color:var(--vio);border-color:transparent}
.chip.watch{background:var(--cyan);color:#04141c;border-color:transparent}
.chips{display:flex;gap:6px;flex-wrap:wrap}
a.go,button.go{display:inline-block;background:var(--amber);color:#1a1100;text-decoration:none;font-weight:700;font-size:14px;padding:10px 16px;border-radius:12px;border:0;white-space:nowrap}
button.sv,button.sh{background:rgba(255,255,255,.08);border:1px solid var(--line);color:var(--ink);border-radius:12px;padding:9px 14px;font-weight:600;font-size:14px}
button.sv.on{background:rgba(255,193,94,.18);border-color:var(--amber);color:var(--amber)}
#sheet{position:fixed;z-index:35;left:0;right:0;bottom:0;max-height:62vh;background:rgba(9,13,24,.96);-webkit-backdrop-filter:blur(24px);backdrop-filter:blur(24px);border:1px solid var(--line);border-bottom:0;border-radius:24px 24px 0 0;overflow-y:auto;transform:translateY(106%);transition:transform .38s cubic-bezier(.2,.8,.2,1);overscroll-behavior:contain;padding-bottom:calc(env(safe-area-inset-bottom) + 24px)}
#sheet.open{transform:none}
body[data-view=list] #sheet,body[data-view=swipe] #sheet,body[data-view=layovers] #sheet{max-height:82vh}
.hero{position:relative;height:200px;background:linear-gradient(135deg,#14285a,#0a1330) center/cover no-repeat;border-radius:24px 24px 0 0}
.hero:after{content:"";position:absolute;inset:0;background:linear-gradient(180deg,rgba(5,7,13,.25) 0%,rgba(5,7,13,.1) 35%,rgba(9,13,24,.97) 100%)}
.hero .t{position:absolute;left:18px;right:18px;bottom:14px;z-index:1}
.hero .k{font-size:12.5px;color:#d3dcf0;margin-bottom:4px}
.hero h2{margin:0;font:700 34px/1 var(--disp);letter-spacing:-.8px}
.hero .s{color:#d3dcf0;font-size:14px;margin-top:5px}
.x{position:absolute;right:12px;top:12px;z-index:2;width:36px;height:36px;border-radius:50%;background:rgba(5,7,13,.6);border:1px solid rgba(255,255,255,.2);font-size:18px;line-height:1;padding:0}
.sbody{padding:6px 18px 8px}
.dl{padding:16px 0;border-bottom:1px solid var(--line)}
.dl:last-of-type{border-bottom:0}
.d1{display:flex;justify-content:space-between;align-items:flex-start;gap:12px}
.dt{font:700 19px/1.2 var(--disp);letter-spacing:-.3px}
.nt{color:var(--mut);font-size:13px;margin-top:2px}
.pr{font:700 30px/1 var(--disp);letter-spacing:-.8px;color:var(--amber);font-variant-numeric:tabular-nums;text-align:right}
.pr small{display:block;color:var(--mut);font:500 11.5px var(--disp);letter-spacing:0;margin-top:4px}
.dl .chips{margin:12px 0 0}
.tr{display:flex;align-items:center;gap:10px;margin-top:12px;color:var(--mut);font-size:13px}
.tr b{color:var(--green)}.tr b.up{color:var(--amber)}
.win{color:var(--mut);font-size:12.5px;margin-top:10px}
.acts{display:flex;gap:10px;margin-top:14px}
.acts .go{flex:1;text-align:center}
.sbody h3{font:700 16px var(--disp);margin:20px 0 8px}
.gd{margin-top:14px}
details.g{border-top:1px solid var(--line)}
details.g summary{cursor:pointer;list-style:none;font:700 17px var(--disp);padding:15px 0;display:flex;justify-content:space-between;align-items:center}
details.g summary::-webkit-details-marker{display:none}
details.g summary:after{content:"+";color:var(--mut);font-size:22px;font-weight:400}
details.g[open] summary:after{content:"–"}
details.g.hot summary{color:var(--amber)}
details.g ul{padding-bottom:10px}
.lp{padding:12px 0;border-top:1px solid var(--line)}
.lp:first-of-type{border-top:0}
.lp .n{font:700 16px var(--disp)}
.lp .ar{color:var(--mut);font-size:12.5px;margin-left:6px}
.lp .o{margin-top:4px;font-size:14.5px}
.lp .o b{color:var(--amber);font-weight:600}
.lp .w{color:var(--mut);font-size:13.5px;margin-top:3px;max-width:60ch}
.lp .by{color:var(--mut);font-size:12px;margin-top:5px}
.lp .lk{display:flex;gap:8px;margin-top:8px;flex-wrap:wrap}
.lp .lk a{border:1px solid var(--line);border-radius:99px;padding:6px 12px;font-size:13px;font-weight:600;color:var(--ink);text-decoration:none}
.lnote{color:var(--mut);font-size:12.5px;padding:2px 0 8px;max-width:60ch}
.lsrc{color:var(--mut);font-size:12px;padding:6px 0 4px}
.lsrc a{color:var(--cyan)}
.when{border-top:1px solid var(--line);padding:14px 0 6px;color:#cfd8ec;font-size:14px}
.when b{color:var(--ink)}
.sbody ul{margin:0;padding-left:20px;color:#cfd8ec;line-height:1.5}
.sbody li{margin:6px 0}
.deck{position:relative;width:min(380px,100%);height:min(560px,calc(100vh - 330px));min-height:340px;margin:6px auto 0}
.sc{position:absolute;inset:0;border-radius:26px;overflow:hidden;background:linear-gradient(135deg,#14285a,#0a1330) center/cover no-repeat;border:1px solid var(--line);box-shadow:0 20px 50px #0009;touch-action:none;transition:transform .3s cubic-bezier(.2,.8,.2,1);user-select:none;-webkit-user-select:none}
.sc:after{content:"";position:absolute;inset:0;background:linear-gradient(180deg,rgba(5,7,13,0) 38%,rgba(5,7,13,.92) 82%)}
.sc .in2{position:absolute;left:18px;right:18px;bottom:18px;z-index:1;pointer-events:none}
.sc .city{font:700 32px/1 var(--disp);letter-spacing:-.8px}
.sc .ctry{color:#d3dcf0;font-size:14px;margin:4px 0 10px}
.sc .sp{font:700 38px/1 var(--disp);letter-spacing:-1px;color:var(--amber);position:absolute;right:0;top:-54px}
.sc .sd{font:600 15px var(--disp);margin-bottom:10px;color:#e6ecf8}
.sc .tip{color:#cfd8ec;font-size:13px;margin-top:11px}
.stamp{position:absolute;top:26px;z-index:2;font:800 24px var(--disp);padding:6px 14px;border:3px solid;border-radius:12px;opacity:0;pointer-events:none;letter-spacing:.5px}
.stamp.yes{left:20px;color:var(--green);transform:rotate(-12deg)}
.stamp.no{right:20px;color:var(--coral);transform:rotate(12deg)}
.sw{display:flex;justify-content:center;align-items:center;gap:18px;margin:20px 0 0}
.sw button{width:62px;height:62px;border-radius:50%;background:var(--glass);border:1px solid var(--line);font-size:26px;display:grid;place-items:center;padding:0}
.sw button.u{width:46px;height:46px;font-size:18px;color:var(--mut)}
.sw .no{color:var(--coral)}.sw .yes{color:var(--green)}
.cnt{text-align:center;color:var(--mut);font-size:13px;margin-top:12px}
.done{position:absolute;inset:0;display:grid;place-content:center;text-align:center;gap:14px;color:var(--mut);padding:20px}
.done b{font:700 22px var(--disp);color:var(--ink)}
.sort{display:flex;align-items:center;gap:10px;margin:0 0 14px}
.sort label{color:var(--mut);font-size:13px}
.sort select{width:auto;min-width:150px;padding:8px 12px}
.row{display:flex;gap:14px;align-items:center;padding:12px;margin:0 -12px;border-radius:18px;cursor:pointer}
.row:hover{background:rgba(255,255,255,.05)}
.row+.row{border-top:1px solid var(--line);border-radius:0}
.bdg{position:absolute;left:6px;top:6px;background:var(--coral);color:#fff;font:800 12px var(--disp);padding:3px 7px;border-radius:99px;box-shadow:0 2px 8px rgba(0,0,0,.4)}
.th{position:relative;flex:none;width:76px;height:76px;border-radius:16px;background:linear-gradient(135deg,#14285a,#0a1330) center/cover no-repeat}
.rm{flex:1;min-width:0}
.rt{font:700 17px/1.2 var(--disp);letter-spacing:-.2px}
.rt span{color:var(--mut);font:500 13px var(--disp);margin-left:6px}
.rd{color:var(--mut);font-size:13px;margin:3px 0 8px}
.rm .chip{font-size:11.5px;padding:3px 8px}
.rp{flex:none;text-align:right;display:flex;flex-direction:column;align-items:flex-end;gap:8px}
.rp b{font:700 22px/1 var(--disp);letter-spacing:-.5px;color:var(--amber);font-variant-numeric:tabular-nums}
.rp button{background:none;border:0;font-size:22px;line-height:1;color:var(--mut);padding:4px}
.rp button.on{color:var(--amber)}
.empty{color:var(--mut);text-align:center;padding:44px 12px}
.tblwrap{overflow-x:auto;border:1px solid var(--line);border-radius:18px;background:rgba(255,255,255,.03)}
table.m{border-collapse:collapse;font-size:13.5px;min-width:100%}
table.m th,table.m td{padding:10px 11px;text-align:center;white-space:nowrap;border-bottom:1px solid var(--line);font-variant-numeric:tabular-nums}
table.m th:first-child,table.m td:first-child{text-align:left;position:sticky;left:0;background:#0b1020;font-weight:600;border-right:1px solid var(--line)}
table.m th{color:var(--mut);font-weight:600}table.m td{color:var(--mut)}
table.m td.v{color:var(--ink);font-weight:600}table.m td.low{color:var(--green);font-weight:700}
tr.rg td{background:rgba(255,255,255,.05);color:var(--amber);font:700 13px var(--disp);text-align:left;position:static}
@media(min-width:900px){
 #sheet{left:auto;right:16px;top:16px;bottom:16px;width:420px;max-height:none!important;border-radius:24px;border-bottom:1px solid var(--line);transform:translateX(112%)}
 #sheet.open{transform:none}
 .hero{border-radius:24px 24px 0 0}
 #dock{bottom:30px}
 #nav{bottom:auto;top:calc(env(safe-area-inset-top) + 12px);left:50%}
 #nav button{width:80px;flex-direction:row;justify-content:center;gap:7px;padding:9px 0}
 #nav svg{width:19px;height:19px}
 #chips{top:calc(env(safe-area-inset-top) + 74px);justify-content:center}#mrow{top:calc(env(safe-area-inset-top) + 118px);justify-content:center}
 #mpop{top:calc(env(safe-area-inset-top) + 124px)}
 #modes,#hint{top:calc(env(safe-area-inset-top) + 172px)}
 .pane{padding-top:calc(env(safe-area-inset-top) + 176px);padding-bottom:60px}
 .pane#v-months,.pane#v-layovers{padding-top:calc(env(safe-area-inset-top) + 90px)}
 .deck{height:min(560px,calc(100vh - 340px))}
}
@media(prefers-reduced-motion:reduce){*{transition-duration:.01ms!important}}

.tb{flex:1}#sbtn{flex:1;min-width:0;padding:12px 16px;gap:10px;align-items:center;justify-content:flex-start;font-size:15px;font-weight:500;color:var(--mut);background:rgba(255,255,255,.09);border-color:rgba(255,255,255,.18);box-shadow:0 6px 22px rgba(0,0,0,.35)}
#sbtn span{overflow:hidden;white-space:nowrap;text-overflow:ellipsis}#sbtn svg{flex:none;color:var(--ink)}
#fbtn{display:flex;gap:7px;align-items:center;padding:12px 15px;font-weight:600;flex:none}
#top{padding-bottom:4px}
#chips{top:calc(env(safe-area-inset-top) + 66px)}
#mrow{position:fixed;left:0;right:0;top:calc(env(safe-area-inset-top) + 108px);z-index:19;display:flex;gap:6px;overflow-x:auto;padding:2px 16px 6px;scrollbar-width:none}
#mrow::-webkit-scrollbar{display:none}
#mrow button{flex:none;background:rgba(255,255,255,.06);border:1px solid var(--line);color:var(--ink);border-radius:12px;padding:6px 11px;font:600 12.5px var(--disp);display:flex;flex-direction:column;align-items:center;gap:1px;line-height:1.15}
#mrow button i{font-style:normal;color:var(--amber);font-weight:700}#mrow button.on{background:var(--ink);color:#0a0f1c}#mrow button.on i{color:#8a5a00}
#mrow button.any{justify-content:center}
#hint,#modes{top:calc(env(safe-area-inset-top) + 160px)}
body:not([data-view=explore]):not([data-view=list]):not([data-view=swipe]) #mrow,body[data-view=months] #mrow,body[data-view=layovers] #mrow{display:none}
#fpanel,#mpop{top:calc(env(safe-area-inset-top) + 64px)}
.pane{padding-top:calc(env(safe-area-inset-top) + 160px)}
.pane#v-months,.pane#v-layovers{padding-top:calc(env(safe-area-inset-top) + 80px)}

#rows .row{position:relative;display:block;padding:0;margin:0 0 16px;border:1px solid var(--line)!important;border-radius:22px!important;overflow:hidden;background:rgba(255,255,255,.04);box-shadow:0 10px 30px rgba(0,0,0,.35)}
#rows .row+.row{border-top:1px solid var(--line)}
#rows .row .th{width:100%;height:176px;border-radius:0}
#rows .row .th::after{content:'';position:absolute;inset:0;background:linear-gradient(180deg,rgba(0,0,0,0) 45%,rgba(5,8,16,.82))}
#rows .row .bdg{left:12px;top:12px;z-index:2;font-size:13px;padding:4px 9px}
#rows .row .rm{padding:12px 14px 14px;padding-right:96px}
#rows .row .rt{font-size:19px}
#rows .row .rp{position:absolute;right:12px;top:128px;z-index:2;align-items:flex-end;gap:0}
#rows .row .rp b{font-size:28px;text-shadow:0 2px 12px rgba(0,0,0,.7)}
#rows .row .rp button{position:absolute;right:0;top:-116px;width:38px;height:38px;border-radius:50%;background:rgba(5,8,16,.55);-webkit-backdrop-filter:blur(8px);backdrop-filter:blur(8px);color:#fff;font-size:20px;padding:0}
#rows .row .rp button.on{color:var(--amber)}
#rows .row .rp a.go{margin-top:6px}
.tb{min-width:0;width:100%}

#tripbar{display:none;width:100%;box-sizing:border-box;margin:0 0 9px;padding:10px 13px;border-radius:14px;background:linear-gradient(90deg,rgba(255,176,60,.20),rgba(255,176,60,.06));border:1px solid rgba(255,176,60,.45);color:var(--ink);font:600 14px var(--disp);text-align:left;align-items:center;gap:9px}
#tripbar.on{display:flex}#tripbar span{flex:1;min-width:0;overflow:hidden;white-space:nowrap;text-overflow:ellipsis}#tripbar b{color:var(--amber)}#tripbar i{font-style:normal;color:var(--mut)}
#tov{position:fixed;inset:0;z-index:60;background:rgba(5,7,13,.94);-webkit-backdrop-filter:blur(18px);backdrop-filter:blur(18px);display:none;overflow-y:auto}#tov.open{display:block}
.tin{max-width:560px;margin:0 auto;padding:calc(env(safe-area-inset-top) + 16px) 16px 40px}
.tcard{border:1px solid rgba(255,176,60,.45);border-radius:22px;padding:16px;background:linear-gradient(180deg,rgba(255,176,60,.12),rgba(255,255,255,.03))}
.tcard h3{font:700 22px/1.1 var(--disp);margin:0 0 4px;letter-spacing:-.4px}.tcard .ts{color:var(--mut);font-size:13px;margin-bottom:12px}
.tr{display:flex;justify-content:space-between;align-items:center;gap:12px;padding:12px 2px;border-top:1px solid var(--line);cursor:pointer}
.tr b{font:700 17px var(--disp);color:var(--ink)}.tr b small{color:var(--mut);font:500 13px var(--disp);margin-left:6px}.tr span{display:block;color:var(--mut);font-size:13px;margin-top:3px}.tr em{font:700 22px var(--disp);color:var(--amber);font-style:normal}
.tr .alt{color:var(--green)}.tcard .none{color:var(--mut);padding:8px 0}
</style></head><body data-view=explore>
<canvas id=cv aria-label="Globe of flight deals from Salt Lake City. Use the List tab for a text view."></canvas>
<div id=top><div class=tb><button class=pill id=sbtn aria-label=Search><svg width=18 height=18 viewBox='0 0 24 24' fill=none stroke=currentColor stroke-width=2.4 stroke-linecap=round><circle cx=11 cy=11 r=7></circle><path d='M20 20l-4-4'></path></svg><span>Search any place or vibe</span></button><button class=pill id=fbtn><svg width=17 height=17 viewBox='0 0 24 24' fill=none stroke=currentColor stroke-width=2.2 stroke-linecap=round><path d='M4 6h16M7 12h10M10 18h4'></path></svg>Filters<i id=fn></i></button></div></div>
<div id=tov><div class=tin><div class=srow><div style='flex:1'></div><button class=pill id=tx>Close</button></div><div id=tcard></div></div></div>
<div id=sov><div class=sin><div class=srow><input id=q type=search placeholder='Search a place, country or vibe' autocomplete=off><button class=pill id=sx>Cancel</button></div><div id=sres></div></div></div>
<div id=chips></div><div id=mrow></div><div id=mpop></div>
<div id=fpanel><label>Quick picks</label><div class=qp id=qp></div><label>When the deals are (at your price)</label><div class=mb id=mbar></div><details id=fmore><summary>More options</summary><label for=fregion>Where</label><select id=fregion><option value=all>All places</option>%%REGIONS%%</select>
<label for=fvibe>Vibe</label><select id=fvibe><option value=all>Any vibe</option><option value=beach>Beach</option><option value=city>Big city</option><option value=food>Food trip</option><option value=history>History &amp; culture</option><option value=nature>Nature &amp; hikes</option><option value=nightlife>Nightlife</option></select>
<label for=fmon>Leaving in</label><select id=fmon><option value=''>Any month</option></select>
<label for=ffrom>Or pick dates: leave on or after</label><input type=date id=ffrom>
<label for=fto>and back by</label><input type=date id=fto>
</details><button class=pill id=fclear>Clear filters</button></div>
<div id=hint><b>SLC Flight Deals</b>Updated %%UPDATED%% · drag to spin, tap a city</div>
<div id=modes><button data-m=globe class=on>Globe</button><button data-m=map>Map</button></div>
<div id=dock><button id=tripbar></button><div class=drow><span id=dlab>Any price</span><span id=dcnt></span></div><div id=dwhen></div>
<div class=drow2><input type=range id=rng aria-label="Maximum price"><button class=pill id=surp>Surprise me</button></div>
<div class=legend><span><i style="background:var(--coral)"></i>Big deal</span><span><i style="background:var(--amber)"></i>Good price</span><span><i style="background:var(--cyan)"></i>Regular</span></div></div>
<section class=pane id=v-swipe><div class=in><div class=deck id=deck></div>
<div class=sw><button class=u id=sundo aria-label=Undo>&#8630;</button><button class=no id=sno aria-label=Skip>&#10005;</button><button class=yes id=syes aria-label=Save>&#9829;</button></div>
<div class=cnt id=scnt></div></div></section>
<section class=pane id=v-list><div class=in><div class=sort id=sort></div><div id=rows></div></div></section>
<section class=pane id=v-months><div class=in><h2 class=pt>By month</h2>
<p class=lead>Cheapest fare found for each month (fast routes only). A dot means nonstop. Green is the cheapest month for that place. It fills in as more searches run.</p>
%%MONTHS%%</div></section>
<section class=pane id=v-layovers><div class=in><h2 class=pt>Layover trips</h2>
<p class=lead>Long layovers (about 6 to 30 hours) on the way to far-away places, so you can see a city for a day and then fly on. Sorted by how little extra they cost. Some airlines also run official stopover programs (TAP Air Portugal and Icelandair, for example), so check their sites for free or cheap stopovers.</p>
<div id=lays></div>
<p class=note>Check passport and visa rules before booking international trips. Photos from Wikipedia. Prices come from Google Flights and can change quickly.</p></div></section>
<aside id=sheet aria-live=polite></aside>
<nav id=nav>
<button data-v=explore class=on><svg viewBox="0 0 24 24"><circle cx=12 cy=12 r=9 /><path d="M3 12h18M12 3c3 3.2 3 14.8 0 18M12 3c-3 3.2-3 14.8 0 18"/></svg>Explore</button>
<button data-v=swipe><svg viewBox="0 0 24 24"><rect x=6 y=4 width=12 height=16 rx=3 /><path d="M3 8v8M21 8v8"/></svg>Swipe</button>
<button data-v=list><svg viewBox="0 0 24 24"><path d="M8 6h13M8 12h13M8 18h13M3 6h.01M3 12h.01M3 18h.01"/></svg>List</button>
<button data-v=months><svg viewBox="0 0 24 24"><rect x=3 y=5 width=18 height=16 rx=3 /><path d="M3 10h18M8 3v4M16 3v4"/></svg>Months</button>
<button data-v=layovers><svg viewBox="0 0 24 24"><circle cx=12 cy=13 r=8 /><path d="M12 9v4l3 2M9 2h6"/></svg>Layovers</button>
</nav>
<script>%%ASSETS%%</script>
<script>
const DATA=%%DATA%%;
(function(){
'use strict';
const G=window.G,D=DATA,$=s=>document.querySelector(s),$$=s=>[...document.querySelectorAll(s)];
const reduce=matchMedia('(prefers-reduced-motion: reduce)').matches;
const ls={get(k){try{return localStorage.getItem(k)}catch(e){return null}},set(k,v){try{localStorage.setItem(k,v)}catch(e){}}};
const esc=s=>String(s).replace(/[&<>"']/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
const money=n=>'$'+Math.round(n).toLocaleString('en-US');
const clamp=(v,a,b)=>Math.max(a,Math.min(b,v));
let favs=new Set(JSON.parse(ls.get('slcfav')||'[]'));
const S={from:0,to:0,dmax:0,view:'explore',mode:'globe',filt:'all',vibe:'all',region:'all',budget:Infinity,sort:'best',sel:null};
const dests=D.dests;
function pass(x){const d=dests[x.dest];if(!d)return false;const f=S.filt;
 if(x.lay&&!x.good&&f!=='lay')return false;
 if(f==='lay'&&!x.via)return false;if(f==='wkd'&&!(x.nn>=3&&x.nn<=4))return false;if(f==='ten'&&!(x.nn>=9&&x.nn<=11))return false;if(f==='long'&&!(x.nn>=17))return false;
 if(f==='ns'&&!x.ns)return false;if(f==='deal'&&!x.good)return false;if(f==='wow'&&!x.wow)return false;
 if(f==='roots'&&d.region!=='Mexico')return false;if(f==='dream'&&!d.dream)return false;
 if(f==='watch'&&!x.watch)return false;if(f==='trk'&&!x.trk)return false;if(f==='fav'&&!favs.has(x.key))return false;
 if(S.vibe!=='all'&&!d.vibes.includes(S.vibe))return false;
 if(S.region!=='all'&&d.region!==S.region)return false;
 if(S.from&&x.dep<S.from)return false;
 if(S.dmax&&x.dep>S.dmax)return false;
 if(S.to&&x.dep+(x.nn||0)>S.to)return false;
 return x.price<=S.budget}
let vis=[],pins=[];
function refilter(){
 vis=D.deals.filter(pass);const m={};vis.forEach(x=>{(m[x.dest]=m[x.dest]||[]).push(x)});
 pins=Object.keys(m).filter(c=>dests[c].lat!=null).map(c=>{const a=m[c];
  return{code:c,d:dests[c],min:Math.min(...a.map(x=>x.price)),wow:a.some(x=>x.wow),good:a.some(x=>x.good),sx:0,sy:0,on:false,a:1}});
 const places=Object.keys(m).length;let npend=0;
 if(S.budget===Infinity)(D.pending||[]).forEach(c=>{const d=dests[c];if(m[c]||!d||d.lat==null)return;
  if(S.filt!=='all'&&S.filt!=='dream'&&!(S.filt==='roots'&&d.region==='Mexico'))return;
  if(S.filt==='dream'&&!d.dream)return;if(S.vibe!=='all'&&!d.vibes.includes(S.vibe))return;if(S.region!=='all'&&d.region!==S.region)return;
  npend++;pins.push({code:c,d:d,min:1e9,wow:false,good:false,pending:true,sx:0,sy:0,on:false,a:1})});
 $('#dcnt').textContent=(vis.length?vis.length+(vis.length===1?' trip':' trips')+' · '+places+(places===1?' place':' places'):'No trips match yet')+(npend?' · '+npend+' still searching':'');
 const n=(S.vibe!=='all')+(S.region!=='all')+(S.from||S.to?1:0);const fn=$('#fn');fn.style.display=n?'block':'none';fn.textContent=n}
// ---------- filter chips ----------
const MAIN=[['all','All']].concat(D.trip?[['trk','Tracked']]:[],[['deal','Best deals'],['ns','Nonstop'],['fav','★<span class=sx> Saved</span>']]);
const MORE=[['Special',[['wow','Wow deals'],['lay','Cool layovers'],['watch','Watching']]],['Trip length',[['wkd','Thu–Mon'],['ten','10 days'],['long','3+ weeks']]],['From your list',[['dream','Dream list'],['roots','Roots']]]];
const MN={};MORE.forEach(g=>g[1].forEach(c=>MN[c[0]]=c[1]));
function drawChips(){$('#chips').innerHTML=MAIN.map(c=>'<button class="pill'+(S.filt===c[0]?' on':'')+'" data-f="'+c[0]+'">'+c[1]+'</button>').join('')+'<button class="pill'+(MN[S.filt]?' on':'')+'" id=mbtn>'+(MN[S.filt]||'More')+' ▾</button>';
 $('#mpop').innerHTML=MORE.map(g=>'<label>'+g[0]+'</label><div class=mg>'+g[1].map(c=>'<button class="pill'+(S.filt===c[0]?' on':'')+'" data-f="'+c[0]+'">'+c[1]+'</button>').join('')+'</div>').join('')}
function setFilt(f){S.filt=f;$('#mpop').classList.remove('open');drawChips();changed()}
$('#chips').onclick=e=>{const b=e.target.closest('button');if(!b)return;if(b.id==='mbtn'){$('#mpop').classList.toggle('open');return}setFilt(b.dataset.f)};
$('#mpop').onclick=e=>{const b=e.target.closest('button');if(b)setFilt(b.dataset.f)};
document.addEventListener('click',e=>{if(!e.target.closest('#mpop,#mbtn'))$('#mpop').classList.remove('open')});
drawChips();
$('#fbtn').onclick=()=>$('#fpanel').classList.toggle('open');
$('#fregion').onchange=e=>{S.region=e.target.value;changed()};
$('#fvibe').onchange=e=>{S.vibe=e.target.value;changed()};
function hay(c){const d=dests[c];return(d.short+' '+d.sub+' '+d.region+' '+(d.vibes||[]).join(' ')+' '+c).toLowerCase()}
function drawSearch(){const q=$('#q').value.trim().toLowerCase();const ws=q.split(/\s+/).filter(Boolean);
 const codes=Object.keys(dests).filter(c=>!ws.length||ws.every(w=>hay(c).includes(w)));
 const best=c=>{const a=D.deals.filter(x=>x.dest===c);return a.length?Math.min(...a.map(x=>x.price)):null};
 codes.sort((a,b)=>(best(a)==null)-(best(b)==null)||(best(a)||0)-(best(b)||0));
 $('#sres').innerHTML=codes.length?codes.slice(0,40).map(c=>{const d=dests[c],p=best(c);return'<div class=sr data-c="'+esc(c)+'"><div><b>'+esc(d.short)+'</b><span>'+esc(d.sub)+'</span></div>'+(p!=null?'<em>from '+money(p)+'</em>':'<em class=no>still searching</em>')+'</div>'}).join(''):'<div class=empty>No place matches that. Try a country, a city or a word like beach or food.</div>'}
function openSearch(){$('#sov').classList.add('open');$('#q').value='';drawSearch();setTimeout(()=>$('#q').focus(),50)}
function closeSearch(){$('#sov').classList.remove('open');$('#q').blur()}
function tripH(){const T=D.trip;if(!T)return'';
 const st=x=>x.stops===0?'Nonstop':x.stops+' stop'+(x.stops>1?'s':'');
 return'<div class=tcard><h3>'+esc(T.name)+'</h3><div class=ts>'+esc(T.dates)+' · from Salt Lake City'+(T.checked?' · checked '+esc(T.checked):'')+'</div>'+
 (T.items.length?T.items.map(x=>'<div class=tr data-c="'+esc(x.dest)+'"><div><b>'+esc(x.short)+'<small>'+esc(x.sub)+'</small></b><span>'+x.nights+' nights · back '+esc(x.back)+' · '+st(x)+(x.hrs?' · '+esc(x.hrs):'')+(x.dream?' · Dream list':'')+'</span>'+
  (x.alt?'<span class=alt>'+(x.alt.stops===0?'Nonstop':'Fastest')+': '+money(x.alt.price)+' · '+x.alt.nn+' nights'+(x.alt.hrs?' · '+esc(x.alt.hrs):'')+'</span>':'')+'</div><em>'+money(x.price)+'</em></div>').join(''):'<div class=none>No prices yet. The first check runs with the next daily update.</div>')+'</div>'}
function drawTrip(){const T=D.trip,b=$('#tripbar');if(!T){b.classList.remove('on');return}
 b.classList.add('on');const f=T.items[0];b.innerHTML='<span>\u2708 <b>'+esc(T.name)+'</b></span><i>'+(f?'from '+money(f.price):'checking soon')+' \u203A</i>'}
function openTrip(){$('#tcard').innerHTML=tripH();$('#tov').classList.add('open')}
function closeTrip(){$('#tov').classList.remove('open')}
$('#tripbar').onclick=openTrip;$('#tx').onclick=closeTrip;
$('#tcard').onclick=e=>{const r=e.target.closest('.tr');if(!r)return;closeTrip();openDest(r.dataset.c)};
drawTrip();
$('#sbtn').onclick=openSearch;$('#sx').onclick=closeSearch;$('#q').oninput=drawSearch;
$('#sres').onclick=e=>{const r=e.target.closest('.sr');if(!r)return;closeSearch();openDest(r.dataset.c)};
addEventListener('keydown',e=>{if(e.key==='Escape'&&$('#sov').classList.contains('open'))closeSearch()});
const ORD0=719163,toOrd=v=>v?Math.round(Date.parse(v+'T00:00:00Z')/864e5)+ORD0:0,isoOf=o=>new Date((o-ORD0)*864e5).toISOString().slice(0,10);
const MN2=['January','February','March','April','May','June','July','August','September','October','November','December'];
(function(){const seen={};D.deals.forEach(x=>{const iso=isoOf(x.dep),k=iso.slice(0,7);seen[k]=1});
 $('#fmon').innerHTML+=Object.keys(seen).sort().map(k=>'<option value="'+k+'">'+MN2[+k.slice(5)-1]+' '+k.slice(0,4)+'</option>').join('')})();
function presetClear(){$('#fmon').value=$('#ffrom').value=$('#fto').value=''}
const QP=[['30','Next 30 days'],['nm','Next month'],['500','Under $500'],['1000','Under $1,000']];
$('#qp').innerHTML=QP.map(q=>'<button class=pill data-q="'+q[0]+'">'+q[1]+'</button>').join('');
$('#qp').onclick=e=>{const b=e.target.closest('[data-q]');if(!b)return;const k=b.dataset.q;presetClear();
 if(k==='30'){const t=Math.floor(Date.now()/864e5)+ORD0;S.from=t;S.to=0;S.dmax=t+30;changed()}
 else if(k==='nm'){const n=new Date(),y=n.getFullYear(),m=n.getMonth()+1,a=new Date(Date.UTC(y,m,1)),z=new Date(Date.UTC(y,m+1,0));S.from=Math.round(a/864e5)+ORD0;S.to=0;S.dmax=Math.round(z/864e5)+ORD0;changed()}
 else{const v=+k;rng.value=Math.min(Math.max(v,+rng.min),+rng.max);slide()}
 $('#fpanel').classList.remove('open')};
function gfUrl(){const a=S.from?isoOf(S.from):'',b=S.to?isoOf(S.to):(S.dmax?isoOf(S.dmax):'');return'https://www.google.com/travel/flights?q='+encodeURIComponent('Flights from SLC'+(a?' on '+a:'')+(b&&b!==a?' through '+b:''))}
function setDates(a,b){S.from=a;S.to=b;S.dmax=0;changed()}
$('#fmon').onchange=e=>{const v=e.target.value;if(!v){$('#ffrom').value=$('#fto').value='';setDates(0,0);return}
 const y=+v.slice(0,4),m=+v.slice(5)-1,a=v+'-01',z=new Date(Date.UTC(y,m+1,0)).toISOString().slice(0,10);
 $('#ffrom').value=a;$('#fto').value='';S.from=toOrd(a);S.to=0;
 S.from=toOrd(a);S.to=0;S.dmax=toOrd(z);changed()};
$('#ffrom').onchange=e=>{$('#fmon').value='';setDates(toOrd(e.target.value),S.to)};
$('#fto').onchange=e=>{$('#fmon').value='';setDates(S.from,toOrd(e.target.value))};
$('#fclear').onclick=()=>{S.region=S.vibe='all';S.from=S.to=S.dmax=0;$('#fregion').value=$('#fvibe').value='all';$('#fmon').value=$('#ffrom').value=$('#fto').value='';changed()};
// ---------- budget slider ----------
const rng=$('#rng'),pr=D.deals.map(x=>x.price);
const lo=pr.length?Math.max(50,Math.floor(Math.min(...pr)/50)*50):100,hi=pr.length?Math.ceil(Math.max(...pr)/100)*100:2000;
rng.min=lo;rng.max=hi+50;rng.step=50;rng.value=hi+50;
function slide(){const v=+rng.value;S.budget=v>hi?Infinity:v;$('#dlab').textContent=v>hi?'Any price':'Up to '+money(v);
 rng.style.setProperty('--p',((v-lo)/(hi+50-lo)*100)+'%');changed()}
rng.oninput=slide;
function drawWhen(){const sv=[S.from,S.to,S.dmax];S.from=S.to=S.dmax=0;const a=D.deals.filter(pass);[S.from,S.to,S.dmax]=sv;
 const MS=['Jan','Feb','Mar','Apr','May','Jun','Jul','Aug','Sep','Oct','Nov','Dec'],iso=o=>new Date((o-719163)*864e5).toISOString().slice(0,10);
 const m={};let first=1e9;a.forEach(x=>{const k=iso(x.dep).slice(0,7);const e=m[k]=m[k]||{n:0,min:1e9};e.n++;e.min=Math.min(e.min,x.price);first=Math.min(first,x.dep)});
 const keys=Object.keys(m).sort();
 if(!keys.length){$('#mrow').innerHTML='';$('#dwhen').textContent='';$('#mbar').innerHTML='<div class=nt>No deals at this price yet. Try a higher price.</div>';return}
 const f=iso(first),cheap=keys.reduce((b,k)=>m[k].min<m[b].min?k:b,keys[0]);
 $('#dwhen').innerHTML='Deals at this price start <b>'+MS[+f.slice(5,7)-1]+' '+(+f.slice(8))+'</b> · cheapest in <b>'+MS[+cheap.slice(5)-1]+'</b> from '+money(m[cheap].min);
 const mh=keys.map(k=>'<button data-m="'+k+'" class="'+(S.from&&iso(S.from).slice(0,7)===k&&S.dmax?'on':'')+'"><b>'+MS[+k.slice(5)-1]+(k.slice(0,4)!==keys[0].slice(0,4)?' \u2019'+k.slice(2,4):'')+'</b>'+m[k].n+(m[k].n===1?' trip':' trips')+'<i>'+money(m[k].min)+'</i></button>').join('');$('#mbar').innerHTML=mh;
 $('#mrow').innerHTML='<button class="any'+(S.from||S.to||S.dmax?'':' on')+'" data-any=1><b>Any date</b></button>'+keys.map(k=>'<button data-m="'+k+'" class="'+(S.from&&iso(S.from).slice(0,7)===k&&S.dmax?'on':'')+'"><b>'+MS[+k.slice(5)-1]+(k.slice(0,4)!==keys[0].slice(0,4)?' \u2019'+k.slice(2,4):'')+'</b><i>'+money(m[k].min)+'</i></button>').join('')}
$('#mrow').onclick=e=>{if(e.target.closest('[data-any]')){S.from=S.to=S.dmax=0;const fm=$('#fmon');if(fm)fm.value='';$('#ffrom').value=$('#fto').value='';changed();return}$('#mbar').onclick(e)};
$('#mbar').onclick=e=>{const b=e.target.closest('[data-m]');if(!b)return;const k=b.dataset.m,y=+k.slice(0,4),mo=+k.slice(5)-1,ORD=719163;
 S.from=Math.round(Date.UTC(y,mo,1)/864e5)+ORD;S.to=0;S.dmax=Math.round(Date.UTC(y,mo+1,0)/864e5)+ORD;const fm=$('#fmon');if(fm)fm.value=k;$('#ffrom').value=$('#fto').value='';changed()};
function changed(){refilter();drawWhen();
 if(S.view==='swipe')buildDeck();if(S.view==='list')renderList()}
// ---------- photos ----------
async function photo(w){if(!w)return null;const c=ls.get('slcp:'+w);if(c)return c;
 try{const r=await fetch('https://en.wikipedia.org/api/rest_v1/page/summary/'+w);const j=await r.json();
  const u=j.thumbnail&&j.thumbnail.source;if(u){ls.set('slcp:'+w,u);return u}}catch(e){}return null}
function setBg(el,u,big){if(!u)return;const set=x=>{el.style.backgroundImage='url("'+x+'")'};
 if(!big){set(u);return}const b=u.replace(/\/\d+px-/,'/960px-');
 if(b===u){set(u);return}const im=new Image();im.onload=()=>set(b);im.onerror=()=>set(u);im.src=b;set(u)}
const io='IntersectionObserver' in window?new IntersectionObserver(es=>es.forEach(async e=>{if(!e.isIntersecting)return;io.unobserve(e.target);
 setBg(e.target,await photo(e.target.dataset.wiki))}),{rootMargin:'300px'}):null;
function lazy(root){$$(root+' .th').forEach(p=>io?io.observe(p):photo(p.dataset.wiki).then(u=>setBg(p,u)))}
// ---------- shared bits ----------
function rowInfo(x){const dur=x.chips.find(c=>/each way/.test(c[0])),stop=x.chips.find(c=>/^Nonstop|stop/.test(c[0])&&c[1]!=='watch'),pc=x.chips.find(c=>c[1]==='wow'||c[1]==='deal'||c[1]==='ok'),dr=x.chips.find(c=>c[1]==='dream'||c[1]==='watch'),tg=(x.tags||[]).find(t=>t[1]==='hol'||t[1]==='ev'||t[1]==='car')||(x.tags||[])[0];
 const m=pc&&pc[0].match(/^(\d+)%/),pct=m&&+m[1]>=20?+m[1]:0,st=stop?[stop[0]+(dur?' · '+dur[0].replace(' each way',''):''),stop[1]]:null;return{sub:'',chips:[st,pct?null:(pc&&pc[1]!=='ok'?pc:null),dr,tg].filter(Boolean).slice(0,3),pct:pct}}
const chipsH=a=>a.map(c=>'<span class="chip '+c[1]+'">'+esc(c[0])+'</span>').join('');
function spark(v,w=84,h=24){if(!v||v.length<2)return'';const a=Math.min(...v),b=Math.max(...v),s=(b-a)||1;
 const pts=v.map((y,i)=>(i*w/(v.length-1)).toFixed(1)+','+(h-3-(y-a)/s*(h-6)).toFixed(1)).join(' ');
 return'<svg width='+w+' height='+h+' viewBox="0 0 '+w+' '+h+'"><polyline points="'+pts+'" fill=none stroke="'+(v[v.length-1]<=v[0]?'#5ee6a8':'#ffc15e')+'" stroke-width=2 stroke-linecap=round stroke-linejoin=round /></svg>'}
function saveFavs(){ls.set('slcfav',JSON.stringify([...favs]))}
function toggleFav(k){favs.has(k)?favs.delete(k):favs.add(k);saveFavs();if(S.filt==='fav')changed()}
// ---------- camera + drawing ----------
const cv=$('#cv'),ctx=cv.getContext('2d');
let W=0,H=0,dpr=1,R0=160,MS=100,lastInt=0,drag=null,pinch=null,iv={x:0,y:0},moved=0,t0=performance.now(),running=false;
const cam={lon:-100,lat:28,k:1,cx:0,cy:0},tg={lon:-100,lat:28,k:1,cx:0,cy:0};
const origin=[D.origin.lon,D.origin.lat];
const pG=G.geoOrthographic().clipAngle(90),pM=G.geoNaturalEarth1();
const grat=G.geoGraticule10(),sphere={type:'Sphere'};
const stars=Array.from({length:150},()=>({x:Math.random(),y:Math.random(),r:Math.random()*1.1+.2,a:Math.random()*.55+.15}));
function resize(){dpr=Math.min(window.devicePixelRatio||1,2);W=innerWidth;H=innerHeight;cv.width=W*dpr;cv.height=H*dpr;ctx.setTransform(dpr,0,0,dpr,0,0);
 R0=Math.min(W*.46,H*.36);if(W>=900)R0=Math.min(W*.3,H*.36);MS=clamp(Math.max(W*1.1/5.5,H*.38/2.9),50,300);
 const first=!cam.cx;setTarget();if(first){cam.cx=tg.cx;cam.cy=tg.cy;cam.k=tg.k}}
function setTarget(){const wide=W>=900,open=!!S.sel&&document.body.classList.contains('sheet');
 let cx=W/2,cy=H*.5-(wide?0:24);
 if(open){if(wide){cx=(W-452)/2;cy=H/2+10}else{cy=(118+H*.42)/2}}
 tg.cx=cx;tg.cy=cy;
 if(S.mode==='globe'){if(open){const av=wide?Math.min(cx-30,H/2-80):(H*.42-118)/2;tg.k=clamp(av*.92/R0,.5,1.6)}else if(tg.k<.9||tg.k>1.05&&!userZoom)tg.k=1}
 else{tg.k=open?Math.max(tg.k,1.8):(userZoom?tg.k:1)}}
let userZoom=false;
function proj(){if(S.mode==='globe'){pG.translate([cam.cx,cam.cy]).scale(R0*cam.k).rotate([-cam.lon,-cam.lat]);return pG}
 pM.scale(MS*cam.k).translate([0,0]);const p=pM([cam.lon,cam.lat]);pM.translate([cam.cx-p[0],cam.cy-p[1]]);return pM}
function panBy(dx,dy){let dl,da;
 if(S.mode==='globe'){const R=R0*cam.k;dl=-dx/R*57.2958;da=dy/R*57.2958}
 else{const s=MS*cam.k;dl=-dx/(.87*s)*57.2958;da=dy/s*57.2958}
 const lim=S.mode==='globe'?75:70;
 tg.lon+=dl;cam.lon+=dl;tg.lat=clamp(tg.lat+da,-lim,lim);cam.lat=clamp(cam.lat+da,-lim,lim);
 if(S.mode==='map'){tg.lon=clamp(tg.lon,-175,175);cam.lon=clamp(cam.lon,-175,175)}
 else{if(cam.lon>180){cam.lon-=360;tg.lon-=360}if(cam.lon<-180){cam.lon+=360;tg.lon+=360}}}
function col(p){return p.pending?'176,190,222':p.wow?'255,106,85':p.good?'255,193,94':'127,220,255'}
function rr(x,y,w,h,r){ctx.beginPath();ctx.moveTo(x+r,y);ctx.arcTo(x+w,y,x+w,y+h,r);ctx.arcTo(x+w,y+h,x,y+h,r);ctx.arcTo(x,y+h,x,y,r);ctx.arcTo(x,y,x+w,y,r);ctx.closePath()}
function sunPoint(){const n=new Date(),doy=(Date.UTC(n.getUTCFullYear(),n.getUTCMonth(),n.getUTCDate())-Date.UTC(n.getUTCFullYear(),0,0))/864e5,dec=23.44*Math.sin(2*Math.PI*(doy-81)/365),h=n.getUTCHours()+n.getUTCMinutes()/60;return[(12-h)*15,dec]}
function ring(c,r){const lo=c[0]*Math.PI/180,la=c[1]*Math.PI/180,d=r*Math.PI/180,pts=[];for(let a=0;a<=360;a+=6){const b=a*Math.PI/180,la2=Math.asin(Math.sin(la)*Math.cos(d)+Math.cos(la)*Math.sin(d)*Math.cos(b)),lo2=lo+Math.atan2(Math.sin(b)*Math.sin(d)*Math.cos(la),Math.cos(d)-Math.sin(la)*Math.sin(la2));pts.push([((lo2*180/Math.PI+540)%360)-180,la2*180/Math.PI])}return{type:'Polygon',coordinates:[pts]}}
let _sun=null,_sunAt=0;
function nightShade(ctx,path,cam,R){const t=Date.now();if(!_sun||t-_sunAt>6e4){const s=sunPoint(),anti=[((s[0]+180+540)%360)-180,-s[1]];_sun=[ring(anti,90),ring(anti,102),ring(anti,78)];_sunAt=t}
 ctx.save();ctx.beginPath();ctx.arc(cam.cx,cam.cy,R,0,6.2832);ctx.clip();
 for(const [g,a] of [[_sun[1],.2],[_sun[0],.3],[_sun[2],.34]]){ctx.beginPath();path(g);ctx.fillStyle='rgba(2,4,18,'+a+')';ctx.fill()}
 ctx.restore()}
function draw(now){
 const e=reduce?1:.13;
 cam.k+=(tg.k-cam.k)*e;cam.cx+=(tg.cx-cam.cx)*e;cam.cy+=(tg.cy-cam.cy)*e;
 cam.lon+=(((tg.lon-cam.lon+540)%360)-180)*e;cam.lat+=(tg.lat-cam.lat)*e;
 if(!drag&&(Math.abs(iv.x)>.05||Math.abs(iv.y)>.05)){panBy(iv.x,iv.y);iv.x*=.93;iv.y*=.93}
 if(!reduce&&S.mode==='globe'&&!S.sel&&!drag&&!pinch&&now-lastInt>2600){tg.lon+=.09;cam.lon+=.09}
 ctx.clearRect(0,0,W,H);
 const bg=ctx.createRadialGradient(W*.5,H*.4,0,W*.5,H*.4,Math.max(W,H)*.8);bg.addColorStop(0,'#101b3b');bg.addColorStop(.55,'#070b17');bg.addColorStop(1,'#04060c');
 ctx.fillStyle=bg;ctx.fillRect(0,0,W,H);
 for(const s of stars){ctx.globalAlpha=s.a*(.7+.3*Math.sin(now/900+s.x*40));ctx.fillStyle='#cfe0ff';ctx.fillRect(s.x*W,s.y*H,s.r,s.r)}
 ctx.globalAlpha=1;
 const P=proj(),path=G.geoPath(P,ctx),globe=S.mode==='globe',R=P.scale();
 if(globe){
  let g=ctx.createRadialGradient(cam.cx,cam.cy,R*.97,cam.cx,cam.cy,R*1.3);g.addColorStop(0,'rgba(90,150,255,.38)');g.addColorStop(1,'rgba(90,150,255,0)');
  ctx.fillStyle=g;ctx.beginPath();ctx.arc(cam.cx,cam.cy,R*1.3,0,6.2832);ctx.fill();
  g=ctx.createRadialGradient(cam.cx-R*.35,cam.cy-R*.4,R*.05,cam.cx,cam.cy,R);g.addColorStop(0,'#17285a');g.addColorStop(1,'#070c1d');
  ctx.fillStyle=g;ctx.beginPath();ctx.arc(cam.cx,cam.cy,R,0,6.2832);ctx.fill();
 }else{ctx.fillStyle='#0a1330';ctx.beginPath();path(sphere);ctx.fill()}
 ctx.beginPath();path(grat);ctx.strokeStyle='rgba(140,170,255,.09)';ctx.lineWidth=1;ctx.stroke();
 ctx.beginPath();path(G.land);ctx.fillStyle=globe?'#1d3060':'#18284f';ctx.fill();ctx.strokeStyle='rgba(130,170,255,.32)';ctx.lineWidth=.7;ctx.stroke();
 if(globe){const g=ctx.createRadialGradient(cam.cx-R*.2,cam.cy-R*.25,R*.45,cam.cx,cam.cy,R);g.addColorStop(0,'rgba(0,0,12,0)');g.addColorStop(1,'rgba(0,0,14,.62)');
  ctx.fillStyle=g;ctx.beginPath();ctx.arc(cam.cx,cam.cy,R,0,6.2832);ctx.fill()}
 if(globe)nightShade(ctx,path,cam,R);
 // projected pins
 const vf=globe?[cam.lon,cam.lat]:null;
 for(const p of pins){const q=P([p.d.lon,p.d.lat]);p.sx=q[0];p.sy=q[1];
  if(globe){const dd=G.geoDistance([p.d.lon,p.d.lat],vf);p.a=clamp((1.52-dd)/.3,0,1);p.on=p.a>.05}
  else{p.a=1;p.on=q[0]>-30&&q[0]<W+30&&q[1]>-30&&q[1]<H+30}}
 // flight paths
 ctx.lineCap='round';ctx.setLineDash([]);
 for(const [flt,col,lw] of [[p=>!p.good&&!p.wow,'rgba(127,220,255,.16)',1],[p=>p.good&&!p.wow,'rgba(255,193,94,.42)',1.3],[p=>p.wow,'rgba(255,106,85,.7)',1.7]]){
  ctx.strokeStyle=col;ctx.lineWidth=lw;ctx.beginPath();for(const p of pins){if(p.code!==S.sel&&flt(p))path({type:'LineString',coordinates:[origin,[p.d.lon,p.d.lat]]})}ctx.stroke()}
 if(!reduce){for(const p of pins){if(!(p.wow||p.good)||p.code===S.sel||!p.on)continue;
  const t=((now/(p.wow?2600:4200))+(p.sx*.0137%1+1)%1)%1,ip=G.geoInterpolate(origin,[p.d.lon,p.d.lat])(t),q=P(ip);
  if(globe&&G.geoDistance(ip,vf)>1.5)continue;
  ctx.save();ctx.shadowColor=p.wow?'#ff6a55':'#ffc15e';ctx.shadowBlur=10;ctx.fillStyle=p.wow?'#ffd1c9':'#ffe7b8';ctx.beginPath();ctx.arc(q[0],q[1],p.wow?2.6:2,0,6.2832);ctx.fill();ctx.restore()}}
 const sp=pins.find(p=>p.code===S.sel);
 if(sp){ctx.save();ctx.shadowColor='rgba(255,193,94,.9)';ctx.shadowBlur=12;ctx.strokeStyle='#ffc15e';ctx.lineWidth=2.2;ctx.setLineDash([7,7]);ctx.lineDashOffset=-now/45;
  ctx.beginPath();path({type:'LineString',coordinates:[origin,[sp.d.lon,sp.d.lat]]});ctx.stroke();ctx.restore();ctx.setLineDash([])}
 // origin
 const o=P(origin),od=globe?G.geoDistance(origin,vf):0;
 if(od<1.5){const pu=reduce?0:(now/1100)%1;ctx.globalAlpha=globe?clamp((1.52-od)/.3,0,1):1;
  ctx.strokeStyle='rgba(255,255,255,'+(.5*(1-pu))+')';ctx.lineWidth=1.5;ctx.beginPath();ctx.arc(o[0],o[1],5+pu*16,0,6.2832);ctx.stroke();
  ctx.fillStyle='#fff';ctx.beginPath();ctx.arc(o[0],o[1],4.5,0,6.2832);ctx.fill();
  ctx.font='700 11px -apple-system,Segoe UI,sans-serif';ctx.fillStyle='#fff';ctx.textBaseline='middle';ctx.fillText('SLC',o[0]+9,o[1]-9);ctx.globalAlpha=1}
 // pins
 const ord=pins.filter(p=>p.on).sort((a,b)=>(a.code===S.sel)-(b.code===S.sel)||(a.wow-b.wow)||(b.min-a.min));
 for(const p of ord){const c=col(p),pu=reduce?0:((now/1300+p.sx*.01)%1);ctx.globalAlpha=p.a;
  const gr=ctx.createRadialGradient(p.sx,p.sy,0,p.sx,p.sy,18);gr.addColorStop(0,'rgba('+c+',.6)');gr.addColorStop(1,'rgba('+c+',0)');
  ctx.fillStyle=gr;ctx.beginPath();ctx.arc(p.sx,p.sy,18,0,6.2832);ctx.fill();
  if(p.wow||p.code===S.sel){ctx.strokeStyle='rgba('+c+','+(.7*(1-pu))+')';ctx.lineWidth=1.6;ctx.beginPath();ctx.arc(p.sx,p.sy,5+pu*15,0,6.2832);ctx.stroke()}
  ctx.fillStyle=p.pending?'#0a1226':'rgb('+c+')';ctx.beginPath();ctx.arc(p.sx,p.sy,p.code===S.sel?6.5:4.6,0,6.2832);ctx.fill();
  ctx.strokeStyle=p.pending?'rgb('+c+')':'#fff';ctx.lineWidth=p.pending?2:1.5;ctx.stroke()}
 // price labels without overlaps
 ctx.globalAlpha=1;ctx.font='700 12px -apple-system,Segoe UI,sans-serif';ctx.textBaseline='middle';
 const placed=od<1.5?[{x:o[0]+6,y:o[1]-20,w:36,h:16}]:[],lab=ord.slice().reverse(),zoomed=cam.k>1.9;
 let nL=0;const maxL=zoomed?40:(W>700?14:7);for(const p of lab){if(p.a<.6)continue;if(!zoomed&&p.code!==S.sel&&(p.pending||nL>=maxL))continue;const t=p.pending?p.d.short:money(p.min),w=ctx.measureText(t).width+14,h=20,c=col(p);
  const tries=[[10,-h/2],[-w-10,-h/2],[-w/2,-h-9],[-w/2,9]];let spot=null;
  for(const tr of tries){const r={x:p.sx+tr[0],y:p.sy+tr[1],w:w,h:h};
   if(r.x<4||r.x+r.w>W-4||r.y<90||r.y+r.h>H-10)continue;
   if(!placed.some(q=>r.x<q.x+q.w+3&&r.x+r.w+3>q.x&&r.y<q.y+q.h+3&&r.y+r.h+3>q.y)){spot=r;break}}
  if(!spot&&!(p.code===S.sel))continue;if(!spot)spot={x:p.sx+10,y:p.sy-h/2,w:w,h:h};
  placed.push(spot);nL++;ctx.globalAlpha=p.a;rr(spot.x,spot.y,spot.w,spot.h,10);ctx.fillStyle='rgba(6,10,22,.82)';ctx.fill();
  ctx.strokeStyle='rgba('+c+',.75)';ctx.lineWidth=1;ctx.stroke();ctx.fillStyle=p.pending?'#c4cfe8':'#fff';ctx.fillText(t,spot.x+7,spot.y+h/2+.5)}
 ctx.globalAlpha=1}
function loop(now){if(S.view!=='explore'){running=false;return}draw(now);requestAnimationFrame(loop)}
function start(){if(!running){running=true;requestAnimationFrame(loop)}}
// ---------- input ----------
const ptrs=new Map(),dist=()=>{const a=[...ptrs.values()];return Math.hypot(a[0].x-a[1].x,a[0].y-a[1].y)};
function hideHint(){$('#hint').style.opacity=0}
cv.addEventListener('pointerdown',e=>{cv.setPointerCapture(e.pointerId);ptrs.set(e.pointerId,{x:e.clientX,y:e.clientY});lastInt=performance.now();hideHint();
 if(ptrs.size===1){drag={x:e.clientX,y:e.clientY};moved=0;iv.x=iv.y=0}else if(ptrs.size===2){pinch={d:dist(),k:tg.k};drag=null}});
cv.addEventListener('pointermove',e=>{const p=ptrs.get(e.pointerId);if(!p)return;p.x=e.clientX;p.y=e.clientY;lastInt=performance.now();
 if(ptrs.size===2&&pinch){const k=clamp(pinch.k*dist()/pinch.d,.6,7);tg.k=cam.k=k;userZoom=true;return}
 if(drag){const dx=e.clientX-drag.x,dy=e.clientY-drag.y;drag.x=e.clientX;drag.y=e.clientY;moved+=Math.abs(dx)+Math.abs(dy);panBy(dx,dy);iv.x=dx;iv.y=dy}});
function up(e){if(!ptrs.has(e.pointerId))return;ptrs.delete(e.pointerId);
 if(ptrs.size===0){if(drag&&moved<8)tap(e.clientX,e.clientY);if(moved<8){iv.x=iv.y=0}drag=null}
 if(ptrs.size<2)pinch=null}
cv.addEventListener('pointerup',up);cv.addEventListener('pointercancel',up);
cv.addEventListener('wheel',e=>{e.preventDefault();hideHint();userZoom=true;tg.k=clamp(tg.k*Math.exp(-e.deltaY*.0015),.6,7);lastInt=performance.now()},{passive:false});
function tap(x,y){let best=null,bd=30;for(const p of pins){if(!p.on||p.a<.5)continue;const d=Math.hypot(p.sx-x,p.sy-y);if(d<bd){bd=d;best=p}}
 if(best)openDest(best.code);else if(S.sel)closeSheet()}
// ---------- sheet ----------
const sheet=$('#sheet');
function trendTxt(t){return t?'<div class=tr>'+spark(t.h)+'<span><b class="'+(t.c==='up'?'up':'')+'">'+esc(t.w)+'</b> '+esc(t.rest)+'</span></div>':''}
function liH(a,split){return a.map(t=>{const i=split?t.indexOf(': '):-1;return i>0?'<li><b>'+esc(t.slice(0,i))+':</b> '+esc(t.slice(i+2))+'</li>':'<li>'+esc(t)+'</li>'}).join('')}
function altH(x){const a=x.alt;return a?'<div class=alt><b>Cheaper from '+esc(a.name)+':</b> '+money(a.price)+' there, plus about '+money(a.extra)+' to get to '+esc(a.name)+' (about '+a.hours+' hours by car, or a cheap flight) = <b>'+money(a.total)+'</b>. Saves about '+money(a.save)+'. These are separate tickets, so leave a long gap or stay the night before the long flight.</div>':''}
function extraH(x){let o='';if(x.flex)o+='<div class=fx><b>Flexible dates:</b> leaving '+esc(x.flex.label)+' is '+money(x.flex.price)+', about '+money(x.flex.save)+' less.</div>';if(x.biz)o+='<div class=fx><b>Business class:</b> from '+money(x.biz.price)+(x.biz.low?'. Google says that is a low price for business.':(x.biz.lo?' (Google usually shows '+money(x.biz.lo)+' to '+money(x.biz.hi)+').':'.'))+'</div>';return o}
function budH(x){return x.est?'<div class=bud>Rough trip cost: <b>about '+money(x.est)+'</b> per person (flight plus about '+money(x.daily)+' a day for hotel, food and getting around). A rough guess, not a quote.</div>':''}
function planH(d,x){const g=d.guide||{};const see=(g.see&&g.see.length?g.see:(d.tips||[])).map(t=>t.split(': ')[0]);const eat=((d.picks&&d.picks.list)||[]).map(p=>p.n+' ('+p.o.toLowerCase()+')');
 const eat2=(g.eat||[]).map(t=>t.split(': ')[0]);const n=Math.min(Math.max(x.nn||3,2),8);if(!see.length&&!eat.length&&!eat2.length)return'';
 let h='';for(let i=1;i<=n;i++){let t;
  if(i===1)t='Arrive, settle in, easy walk and an early dinner'+(eat[0]?' at '+eat[0]:'')+'.';
  else if(i===n)t='Last morning: '+(see[(i-2)%Math.max(see.length,1)]||'one more look around')+', then head to the airport.';
  else{const a=see[(i-2)%Math.max(see.length,1)],b=eat[(i-1)%Math.max(eat.length,1)]||eat2[(i-2)%Math.max(eat2.length,1)];t=(a?'Go to '+a+'. ':'')+(b?'Eat: '+b+'.':'')}
  h+='<li><span class=dy>Day '+i+':</span> '+esc(t)+'</li>'}
 return'<details class=g><summary>Plan my trip ('+(n)+' days)</summary><ul class=plan>'+h+'</ul><div class=lsrc>A starting outline built from the picks below. Swap anything you like.</div></details>'}
function shareTxt(d,x){return d.short+' from Salt Lake City: '+money(x.price)+(x.rt?' round trip':' one way')+', '+x.dates+(x.nights?' ('+x.nights+')':'')+(x.est?'. About '+money(x.est)+' all in.':'.')+' '+x.url}
function guideH(d){const g=d.guide;
 if(!g)return d.tips&&d.tips.length?'<h3>Things to do in '+esc(d.short)+'</h3><ul>'+liH(d.tips,0)+'</ul>':'';
 const sec=(t,a,open,split)=>a&&a.length?'<details class=g'+(open?' open':'')+'><summary>'+t+'</summary><ul>'+liH(a,split)+'</ul></details>':'';
 return'<div class=gd>'+sec('What to eat',g.eat,1,1)+sec('See and do nearby',g.see,1,1)+sec('Day trips',g.trips,0,1)+sec('Know before you go',g.know,0,0)+sec('Car culture',g.cars,0,1)+(g.when?'<div class=when><b>Best time to go:</b> '+esc(g.when)+'</div>':'')+'</div>'}
function localsH(d){const L=d.picks;if(!L||!L.list||!L.list.length)return'';
 const mp=(n)=>'https://www.google.com/maps/search/?api=1&query='+encodeURIComponent(n+' '+L.city);
 const rows=L.list.map(p=>'<div class=lp><div><span class=n>'+esc(p.n)+'</span><span class=ar>'+esc(p.a)+'</span></div><div class=o><b>Order:</b> '+esc(p.o)+'</div><div class=w>'+esc(p.w)+'</div><div class=by>Recommended by '+esc(p.s.join(', '))+'</div><div class=lk><a target=_blank rel=noopener href="'+esc(p.u||mp(p.n))+'">'+(p.u?'Website':'Website and map')+'</a>'+(p.u?'<a target=_blank rel=noopener href="'+esc(mp(p.n))+'">Map</a>':'')+'</div></div>').join('');
 const q=encodeURIComponent('best local restaurants '+L.city);
 return'<details class=g open><summary>Where locals eat</summary>'+(L.note?'<div class=lnote>'+esc(L.note)+'</div>':'')+rows+'<div class=lsrc>From local guides and food writers, checked '+esc(L.checked)+'. Hours and prices change, so confirm before you go. Sources: '+L.src.map(s=>'<a target=_blank rel=noopener href="'+esc(s[1])+'">'+esc(s[0])+'</a>').join(', ')+'. <a target=_blank rel=noopener href="https://www.reddit.com/search/?q='+q+'">Search Reddit for more</a></div></details>'}
function tryH(d){const g=d.guide;if(g&&g.eat&&g.eat.length)return'<div class=tip>Must try: '+esc(g.eat.slice(0,2).map(t=>t.split(': ')[0]).join(', '))+'</div>';return d.tips&&d.tips[0]?'<div class=tip>'+esc(d.tips[0])+'</div>':''}
function moreH(d,hot){if(!d.more||!d.more.length)return'';
 return'<details class="g'+(hot?' hot':'')+'"'+(hot?' open':'')+'><summary>'+(hot?'Good deal. Explore more of '+esc(d.sub):'Explore more of '+esc(d.sub))+'</summary><ul>'+liH(d.more,1)+'</ul></details>'}
function openDest(code){const d=dests[code];if(!d)return;S.sel=code;
 const list=D.deals.filter(x=>x.dest===code).sort((a,b)=>a.rank-b.rank).slice(0,6);
 const best=list.length?Math.min(...list.map(x=>x.price)):null;
 sheet.innerHTML='<div class=hero id=hero><button class=x aria-label=Close>&#10005;</button><div class=t><div class=k>from Salt Lake City</div><h2>'+esc(d.short)+'</h2><div class=s>'+esc(d.sub)+' · '+esc(code)+'</div></div></div><div class=sbody>'+
  (list.length?list.map(x=>'<div class=dl data-key="'+esc(x.key)+'"><div class=d1><div><div class=dt>'+esc(x.dates)+'</div><div class=nt>'+esc(x.nights)+'</div></div><div class=pr>'+money(x.price)+'<small>'+(x.rt?'round trip':'one way')+'</small></div></div><div class=chips>'+chipsH(x.chips)+'</div>'+(x.tags&&x.tags.length?'<div class=chips>'+chipsH(x.tags)+'</div>':'')+budH(x)+altH(x)+extraH(x)+trendTxt(x.trend)+
   '<div class=win>'+esc(x.win)+' · '+esc(x.seen)+'</div><div class=acts><button class="sv'+(favs.has(x.key)?' on':'')+'">'+(favs.has(x.key)?'★ Saved':'☆ Save')+'</button><button class=sh>Share</button><a class=go target=_blank rel=noopener href="'+esc(x.url)+'">Book flight</a></div></div>').join(''):'<div class=empty style="padding:26px 0">No good fare found yet. We check this place often and it will show up here when one appears.<div class=acts style="margin-top:16px"><a class=go target=_blank rel=noopener href="'+esc(d.url||'#')+'">Search it on Google Flights</a></div></div>')+
  (list.some(x=>x.good)?'<div class=gd>'+moreH(d,1)+'</div>':'')+(list.length&&list[0].rt?'<div class=gd>'+planH(d,list[0])+'</div>':'')+localsH(d)+guideH(d)+(list.some(x=>x.good)?'':'<div class=gd>'+moreH(d,0)+'</div>')+'</div>';
 sheet.scrollTop=0;document.body.classList.add('sheet');sheet.classList.add('open');
 if(S.view==='explore'){tg.lon=d.lon;tg.lat=d.lat;if(S.mode==='globe')userZoom=false;setTarget()}
 photo(d.wiki).then(u=>setBg($('#hero'),u,true))}
function closeSheet(){S.sel=null;sheet.classList.remove('open');document.body.classList.remove('sheet');userZoom=false;setTarget()}
sheet.addEventListener('click',e=>{if(e.target.closest('.x')){closeSheet();return}
 const sh=e.target.closest('.sh');if(sh){const k=sh.closest('.dl').dataset.key,x=D.deals.find(z=>z.key===k),d=dests[x.dest],t=shareTxt(d,x);
  if(navigator.share){navigator.share({title:d.short+' flight deal',text:t}).catch(()=>{})}else{(navigator.clipboard?navigator.clipboard.writeText(t):Promise.reject()).then(()=>{sh.textContent='Copied'},()=>{prompt('Copy this',t)});setTimeout(()=>{sh.textContent='Share'},1800)}return}
 const b=e.target.closest('.sv');if(b){const k=b.closest('.dl').dataset.key;toggleFav(k);const on=favs.has(k);b.classList.toggle('on',on);b.textContent=on?'★ Saved':'☆ Save'}});
addEventListener('keydown',e=>{if(e.key==='Escape'){if(sheet.classList.contains('open'))closeSheet();else $('#fpanel').classList.remove('open')}});
// ---------- surprise me ----------
$('#surp').onclick=()=>{if(!pins.length)return;const pool=[];pins.forEach(p=>{for(let i=0;i<(p.wow?4:p.good?2:1);i++)pool.push(p)});
 openDest(pool[Math.floor(Math.random()*pool.length)].code)};
// ---------- map/globe toggle ----------
$('#modes').onclick=e=>{const b=e.target.closest('button');if(!b||b.dataset.m===S.mode)return;S.mode=b.dataset.m;
 $$('#modes button').forEach(x=>x.classList.toggle('on',x===b));userZoom=false;tg.k=cam.k=1;
 if(S.mode==='map'){tg.lat=cam.lat=24;tg.lon=cam.lon=-15}
 setTarget()};
// ---------- swipe ----------
let deck=[],skipped=new Set(),undo=[];
function buildDeck(){deck=vis.filter(x=>!favs.has(x.key)&&!skipped.has(x.key)).sort((a,b)=>a.rank-b.rank);renderDeck()}
function cardEl(x,depth){const d=dests[x.dest],c=document.createElement('div');c.className='sc';
 c.style.transform='translateY('+depth*12+'px) scale('+(1-depth*.05)+')';c.style.zIndex=10-depth;if(depth)c.style.filter='brightness('+(1-depth*.25)+')';
 c.innerHTML='<div class="stamp yes">SAVED</div><div class="stamp no">SKIP</div><div class=in2><div class=sp>'+money(x.price)+'</div><div class=city>'+esc(d.short)+'</div><div class=ctry>'+esc(d.sub)+'</div><div class=sd>'+esc(x.dates)+' · '+esc(x.nights)+'</div><div class=chips>'+chipsH(x.chips.slice(0,4))+'</div>'+tryH(d)+'</div>';
 photo(d.wiki).then(u=>setBg(c,u,true));if(!depth)attach(c,x);return c}
function renderDeck(){const el=$('#deck');el.innerHTML='';
 if(!deck.length){el.innerHTML='<div class=done><b>That&#39;s everything for now</b><span>'+(favs.size?'You saved '+favs.size+' trip'+(favs.size===1?'':'s')+'.':'Try loosening the filters.')+'</span>'+(favs.size?'<button class="pill on" id=sgo>See saved trips</button>':'')+'</div>';
  const g=$('#sgo');if(g)g.onclick=()=>{S.filt='fav';drawChips();refilter();go('list')};
  $('#scnt').textContent='';return}
 deck.slice(0,3).reverse().forEach((x,i,a)=>el.appendChild(cardEl(x,a.length-1-i)));
 $('#scnt').textContent=deck.length+(deck.length===1?' trip':' trips')+' left · swipe right to save, left to skip'}
function fling(dir){const c=$('#deck .sc:last-child');if(!c||!deck.length)return;const x=deck[0];
 c.style.transition='transform .3s ease-in';c.style.transform='translate('+dir*520+'px,-30px) rotate('+dir*22+'deg)';
 if(dir>0){favs.add(x.key);saveFavs()}else skipped.add(x.key);undo.push({k:x.key,dir:dir});
 setTimeout(()=>{refilter();buildDeck()},280)}
function attach(c,x){let sx=0,sy=0,dx=0,dy=0,down=false,st=0;
 c.onpointerdown=e=>{down=true;sx=e.clientX;sy=e.clientY;dx=dy=0;st=performance.now();c.setPointerCapture(e.pointerId);c.style.transition='none'};
 c.onpointermove=e=>{if(!down)return;dx=e.clientX-sx;dy=e.clientY-sy;c.style.transform='translate('+dx+'px,'+dy*.25+'px) rotate('+dx/22+'deg)';
  c.querySelector('.stamp.yes').style.opacity=clamp(dx/110,0,1);c.querySelector('.stamp.no').style.opacity=clamp(-dx/110,0,1)};
 const end=()=>{if(!down)return;down=false;const v=dx/Math.max(1,performance.now()-st);
  if(Math.abs(dx)<6&&Math.abs(dy)<6){c.style.transition='';c.style.transform='';openDest(x.dest);return}
  if(Math.abs(dx)>100||Math.abs(v)>.7)fling(dx>0?1:-1);
  else{c.style.transition='';c.style.transform='';c.querySelectorAll('.stamp').forEach(s=>s.style.opacity=0)}};
 c.onpointerup=end;c.onpointercancel=end}
$('#sno').onclick=()=>fling(-1);$('#syes').onclick=()=>fling(1);
$('#sundo').onclick=()=>{const u=undo.pop();if(!u)return;favs.delete(u.k);skipped.delete(u.k);saveFavs();refilter();buildDeck()};
// ---------- list ----------
const SORTS={best:(a,b)=>a.rank-b.rank,cheap:(a,b)=>a.price-b.price,fast:(a,b)=>(a.hrsn||999)-(b.hrsn||999),soon:(a,b)=>a.dep-b.dep};
$('#sort').innerHTML='<label for=ssel>Sort by</label><select id=ssel>'+[['best','Best match'],['cheap','Cheapest'],['fast','Fastest'],['soon','Soonest']].map(x=>'<option value="'+x[0]+'">'+x[1]+'</option>').join('')+'</select>';
$('#ssel').onchange=e=>{S.sort=e.target.value;renderList()};
function renderList(){const a=vis.slice().sort(SORTS[S.sort]).slice(0,120);
 $('#rows').innerHTML=(D.trip&&S.filt==='all'?'<div id=ltrip style="margin-bottom:16px">'+tripH()+'</div>':'')+(a.length?a.map(x=>{const d=dests[x.dest],ri=rowInfo(x);return'<div class=row data-dest="'+esc(x.dest)+'" data-key="'+esc(x.key)+'"><div class=th data-wiki="'+esc(d.wiki)+'">'+(ri.pct?'<span class=bdg>−'+ri.pct+'%</span>':'')+'</div><div class=rm><div class=rt>'+esc(d.short)+'<span>'+esc(d.sub)+'</span></div><div class=rd>'+esc(x.dates)+' · '+esc(x.nights)+esc(ri.sub)+'</div><div class=chips>'+chipsH(ri.chips)+'</div></div><div class=rp><b>'+money(x.price)+'</b><button class="fv'+(favs.has(x.key)?' on':'')+'" aria-label="Save this flight">'+(favs.has(x.key)?'★':'☆')+'</button></div></div>'}).join(''):(S.from||S.to||S.dmax?'<div class="empty emptyd">No fares found for those dates yet. We only check a handful of trips a day, so some dates have not come up. <a target=_blank rel=noopener href="'+esc(gfUrl())+'">Search these dates on Google Flights</a></div>':'<div class=empty>Nothing matches those filters yet.</div>'));
 lazy('#rows')}
$('#rows').onclick=e=>{const t=e.target.closest('.tr');if(t){openDest(t.dataset.c);return}const r=e.target.closest('.row');if(!r)return;
 if(e.target.closest('.fv')){const b=e.target.closest('.fv');toggleFav(r.dataset.key);const on=favs.has(r.dataset.key);b.classList.toggle('on',on);b.textContent=on?'★':'☆';return}
 openDest(r.dataset.dest)};
// ---------- layovers ----------
$('#lays').innerHTML=D.layovers.length?D.layovers.map(x=>{const d=dests[x.dest]||{short:x.dest,sub:'',wiki:''};
 return'<div class=row data-dest="'+esc(x.dest)+'" style="cursor:default"><div class=th data-wiki="'+esc(d.wiki)+'"></div><div class=rm><div class=rt>'+esc(d.short)+'<span>stop in '+esc(x.city)+'</span></div><div class=rd>'+esc(x.dates)+'</div><div class=chips>'+chipsH(x.chips)+'</div><div class=win style="margin-top:8px">Pick the option with the '+esc(x.city)+' layover on Google Flights.</div></div><div class=rp><b>'+money(x.price)+'</b><a class=go target=_blank rel=noopener href="'+esc(x.url)+'" style="padding:8px 12px;font-size:13px">Book</a></div></div>'}).join(''):'<div class=empty>No long-layover trips found yet. They show up as far-away routes get searched.</div>';
lazy('#lays');
// ---------- navigation ----------
function go(v){if(v!==S.view&&sheet.classList.contains('open'))closeSheet();S.view=v;document.body.dataset.view=v;
 $$('#nav button').forEach(b=>b.classList.toggle('on',b.dataset.v===v));$('#fpanel').classList.remove('open');$('#mpop').classList.remove('open');
 if(v==='swipe')buildDeck();if(v==='list')renderList();if(v==='explore'){lastInt=performance.now();start()}}
$('#nav').onclick=e=>{const b=e.target.closest('button');if(b)go(b.dataset.v)};
addEventListener('resize',resize);
resize();slide();go('explore');
})();
</script></body></html>
"""

# The globe drawing code (d3-geo + world outline), compressed. Safe to ignore.
GLOBE_B64 = """
eNq0vQtz09YWNvxXSofD+CKB9tY9iZLpoZTeoBRoS5vJ6XEdJzE4dnCchAB5f/v3rNuWHJKW8877MYMjy9LWvqy9rs9a6vX6zfaH
g7P5eDVdzL946nrzaNX/sJyszpbzL+ZNMz+bzT5+XMnBztPR04351mondhvz7dUOfTarnWQD56/aRub/3Mhqa06NrLbnO/TZzK83
8s735v0Ps8nqi1W0jCab8/uzyfxwdXSnafxOb9U8ddGy6Y2jI/Sfet0b93EcTewcnYiP+hu4FB3A5R8/8t/5znzj7Rz3znHtvL8Z
HjilG6NRk0RnzVgf1v8wPeiNts7476p3hJbx/KSvIzvb3F9wF2fNaHi2vb3tNpe98e5sD9dtJTujZjZ0G2fN7OriaDqbcENXeuuo
Heni//GDm89+8sGNT5Z2dTqis9j1N/XW2fbo3r0JPSh29KjteGJP3cGpjZk+A00crDam0XgyX02WGwfRcnp4tNpYXLWPfjvvBQJJ
2tPv57TqLeG0BDOcX52Pll888w0o46nrRy/T5pm/zy1Hb/iYnho9TumC9/P+fXn6Jt31Tdo8972vfD/6iY8edhf+ue880872mOqa
JS/AnV5v2QyX/W2sQH91tFxcfDGfXHzxfDQ/nDxaLhfL3pfT+floNt3/Yvnuy/6m3DJphpPPuuUSt2DSP+yPViPM2sV0f3W0sYiO
JjxrB1fNSltcNE9Gq6P7B7MF7l/0P6dxbix06aDbwAEo6nyBa5Kdg42pLv+Dz2tW+qbtLj5+vHOA/8t79+5MjERXNKQvxg1OzntL
7M1mQkeTPuhtev90Nh1PeoGwxvfuHe30DhxobhRNo0V00I/42xTf22/ht7HDlgi/8bebf+tvjLXdW1pa+62/cXTvXu/zG49WHYo+
YNZJVBNN+x8OMFs0AQtsroNmMphuLrYONvtCV4toMWwmkeu3d4//8e7J5nC46DRwEE069z+cB3bZfEUErVPb4xa5u+Dz062txkcL
/jzgz5VcMEzQYkIjtBMOJ1z3BO7D/86JFCdSnOjMwVct0+5S2pzpZEXb2cjjR+ovkwg4cbzCVvOD+dBZr7nHkXBy3YHjuAHHaTDt
cg3fPGpWg8XuwR4Y2NFgFc2as+HRps3eaXMQnTQHw7PN062TzdMh7h8Nm8Uu9+x4CgkRnfb3rl0+xsXNbVcPz/p70XT3dK/pjYbL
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
sgV636TgFb1BAB/0NgAuPEwfTaes6qP1sqoaYENI6stTyR+gyC2aX/xFYSgKg4OlcClg6BVfflpt+csdTSH4pID3l5HV6d5YdSov
rycytF7ruzRKOJD7Vxt3ZcBtp++uM6L7032Cod3/66/FO0IyUIiK6hejdTWyPlxtdM9i2Z/IuEPQy0JwE7tjbRRfRu3NeNWNFRLH
q4E2brthuk/JurfddePV1P+Nya03dRTCtVKvtAGEZkERx32mBmCnTrvviOIU/JkSCSUbcrGjzba44WT3DEU9/s/ZxhmlZVLislkQ
mydbh5CZJ30tOrXsne6e4CJI0jN6hQPIcYbKDd006DYDGDUI18uatGRL1ajgRgGAtS1+SC88GcLFgw7jbSUdLd26vuW585weyTGU
2bWKKG3r9LDNcF+22e/e1+6rbqmKNo2LqXLcX6tiYEnLZ0z+0emmQoBmAvy5aTNsdLNqZlFL9Rtn17fACEYON8MF47/cOG0wj93q
5wp7k4va0vJ05dp13Npi7epOOtAG51ozfXza4Pp1cpXsz7VrLTsI1xzd2lbnok5DR3ahwZmMnxNqZ32yuqlHpyGOMOopKPqFtzy9
lwv48BeHl19GyqQ2Pszw6grbYzcsS3chdrsJZyHviToMrwzV9Eb0z/Gn58+UPzP+zPmz4M+SPyv+rOUuvVnudnK7k/udNOCkBUTH
nNzp5FYvt3p9sNzq5VYvt3q51cvTvTzeSyteWkmllVRaSbX/0koqraTSSiqtpNJKKq2k0komrWTSSiatZDoN0komrWTSSiatZNJK
Jq3k0koureTSSi6t5Dqb0koureTSSi6t5NJKIa0U0kohrRTSSiGtFLoo0kohrRTSSiGtlNJKKa2U0koprZTSSimtlLq20koprZTS
SiWtVNJKJa1U0kolrVTSSiWtVEoi0kolrdTSSi2t1D5yoAkk9iiB1PpHGqqloVoaqpXYjNqU3BKlt0QJLlGKS5TkEqW5pNC/pf5V
Cky0vUC+2p4RsFGw0/ud3m8UrCTslIadN/rX+5WMndKxU0J2SslOSdkpLTsi5r0ryhi0TZmmWe6j1GPuUOCu8lGcJo4PXRR7rDwO
c5yu+GThcTalSY3TrIqg5OMwidANnIE+HzmseQRiynEznczrOsL9OPJJGfmMzrkMRwmfqypcp/Sfl2UepYXjB+VpisQsPkxhrcvl
sStSHNZ86CLpB6VtOVAv2i3qyHsaR+5KZH/Rs3yJI1fRlR7vuYnl7rKQsck+zfIyyrKCnpBmdE3OVOMTGipdTn3xecakFOYnSxNq
mSeIphDD5ynMPR2ntU1cTItLU5dX2uO0yHXmslqnJK9THYRPa/0RUxnpU32hA3NFpRNAw7bpdASoAFPJIlpwOsKkh7UvUvS0dNwS
xqMTk6ZYrCSTdaNVkBn2haORyMRXRZSVfLasdAmQdSy9o/vjsA9yUCSeUdD4Mll8JwuWKXHQk5kO0KyzsSZeeyzLpEzSI1qUIxWv
olGlOBRCSJMsKnjooII4lbn0WOmM5zdNS6U5kGZqT6WV1isrTLEshcsKmzvMscxCmhvBZQmOlP2mSV2hK0VeGhnIjsDC2RCZlnhx
4hTrZERLlKKPIwJmqnYpnpt6ubRsL03skEhUdhBmTrtIEyCPckj8LnlOaBfyAEFfQo50uWOaozVj+sWqYt1ocvMiqm3jaV+L3I6Y
zn1BA6y90blsECGgJIKdLo+IeR9l2KYZXZUnzjYXqMFTP0AoGV1cY63oO9Y690ySkS/kL5VdhlQl6uHZpofyEqbYRXKEBU4zvrvQ
5fHUYZdWPIvocOkCndcFP7c2umXmI70CPw6bsUoCn3BVWJyiqO3iMs108svSdiPIXeYQna2NlKsanE82uE+zyOgA00J8VnY1kwnE
hdEZaFeJJM/1HGjM62N44ZWxEV+RDhXgh0K8BdgSryDPlvEOPK/kk+Bf0rj3qW7PGH3Ux9DO08dkSWX0lZfGQHNMTKVM1/Yocxcl
arq9CptN+URVRkXplaaVweeJTSX1iM9lWG9u2/vKGCud4x/TMtHtz7KEu5i6wBtd6IyzvtQ2UCygdIR7xxTCXEGIgTiQiH7aKUIV
cDrhYfzUPJLtDCKXZfQQUrJ0xESUI7lKJ5+2XZwVymGFFZWJMD8cEjfjc0X4EcuWl3q9zA2xUp8ac3GyI+jIaRP8I7MoXh7qR829
zZSV0zlnvAorJsN3ZSDfOjBxTmqWSSQBay162/HcwZaR6MRj8/Nw09xYYkZTwB1jNlpZX3XkLMbzLMhgoTvmcULJtDbCm5kXyRIW
gbDQ4SxjqnXGemkOY+1Frd3xQZRXNGGliOHaBttyeLol9FF2N4lzHqjcy4tNa8e9Ikmb5UKcmXF2mRGZZRClEDbTLvPttDDFhsVN
UQdJyORDRKNcNTFBTbLT7q6U8qU7vKpMXSpS0bPc1CKlQqIIoV88T0aHhZLn5kpwvjQxSntAVBL0U9eGODNza9qzyquIOYgcas+V
LqhWhZ7zpV5GLNfGZSpLFjgfcbQ8t2elxhWUB7JSmJrGIo3UiXaTGZb8Sg2L4pUbW2TpLCtUlCIR+BTfiq2um5zWR1aZ9AnWwhwY
kD4BS9JqDarZuCTwirhDVjHLQplKkFchWxC7xnTYWFZLeX/SKn3MBbWRtDLdwAVxyzLLdki3DVK3bI+k7SXcV2G6NGLlnHGWWYO1
Ks4q1FXDZakqLI2UXRWCxIVkWYrE7ifFtF1bnYuqZRFoPs9EBNs5H26pyqD90IWpC+q/9kkHIINhZikCxrFqaLp8HS5hQW7yhi6v
UzMxbDl4n8sui4lq7ElQ3E3ty6AD6FEWphV6PWvH0mdmvLTbdYu7wP9kmqVrrJHp9Gdl0FvrsiWgsh2qC9ubWJXMZDvRrFeqVULW
Do+MRG7gu5U9K08KsygKohGmvqIKXczKQKls4CiLJxVHlBSmQn1sWup2JlmsekJlewemlm4U1iJE1amdCMiisvXKi0CpvHmZCEmU
SXslq+90XW6CnIwfWSR6BDdSuCBPSLPR/VIXrSFXqzALkoH0EF1TUlOUGkCPvJJxaVoAMfBMdFjTvVjMs5pIC68cn4R6EKty5HOn
7Csl2SXUABKrTNFmw4d6rGK7Uu6bmRXBbUn70ND1iOamMiVZ1wdbXOarMu4Ye+iSckdQ03Cb3UrcXx4RGmY5oFZs2eWxZWl8r0hV
R1CthTlSa6rxMIIm5TJvPD4Y6KVriYda4SkpwuRkykdJQ5MfxXIIRopQPvc0yfVCmTOnCib/JhOFU0zePkt05cS0NU+BbjSaC7mV
zQQeLfF2teNTsg94qogCZFr4IUUQ1jIZSdVyMXMS0MhlRF6VM1oWVcmIA4iKRFtVhtvycNGwhKSSYEGSuMx04Ik24pyqADIKPEAk
VWbbjslDTBx0XMS/CwKQXTOZWnOtSic7gkSmsizSZYzzV6p10R6zn5mz5OtrQKTHO5oUd+uCOR+Iq8jieZtikqSqlXjbWp1zJMl4
Oqm5VhFtRykzS/Mv9+bm1iEjSi/zRvo0ZaL1wXgVdS0z3dDDblKTgwSB3lqa7Upza+tUVIHP0ibguaedZjexwNQemh7JOol0IjMf
i/TfB34ri9gOmc5JL8GcjMxisD6TEMr3xIUg+kVRhNNsbLSSV8UJkY9vNQovrouwS7HezvZfR9yzBitGhzfSIt1CGoDyqBwgN47C
KpXYvWHhSLWvav1RGmOHhI6wMJ4kdJiawlj5joanu4yUU6E8WmZxyOZmprKeJqSXqInLrqBgUMpBaSpvYrzHJ+ZEIlaW6n4I1CBT
Uxp1xaoo0pRnpeqTrWEgKydL3B0z35oG36Guf67cjDgDN5Hnxt5qFZzMzGWAWC9hjI7kqzBpsNJMpGppd8gDpO9VUJJIxVcfJJMY
d492hPGv0g6qsLekDdKwhT85FWHEVTumrbLNLHhwmF0oCbHLKRgneRKsHDFFSC0LhkpmTWozrRzLzdCCrNVRVuFOzLbub51F2rW5
uataAlDqwBCDESj2lyvC7OvFTh4HKS7ebJJ2wctnOlRtlh47uzKxJnPT24RYgvgSu5LctV67o2dEEyFGFGx/NQudOQt0PsWBHvR2
MdjL1CRvKw5tcovWtUB2em0yTd223FdvzFV4ddYytJYPyNmgALUsQViW6IrKaIo1s0Fpz5keznzEW49lBlJV/ZgsmARaNyavciuM
jNTq3EYep77D0MrWJGDzQDys4s6or/E59qWqPsg2hmnsRWu4SSvaeh0U8di33sqYl1ybLDuXVPb8oEiLc/ya9cSqgDyaNXHZ9CyO
c/WpBbVVzA3pWu7NoxILb0lbb7K6GTuWUMddKw6nOmxZIVyW+uL2TUlGqLpXBcITB6k4E9OwvR0HOSpziqpVRXZKxoRDypJjH3JZ
lMq89XZZmjpnO1nDlzCiiBSrshCNkTVQsRTo6VlnUdTi5t1SmzjTJeT9aF5VtolkwTGTKjBJyy3lELxU+pLSnkwTM+RTJ8YiDouO
hBe1jGghrWUD88SJ+ABDYW8yKf1JrgxIOQNRoSgNpEF5cT7RrGcatMLWYodXytPp2UYWAq6YOtV2ZdIPE6GnfVqEq6lR9UBBR0hF
keE5z0Q5Jq1f4681WVnoPfvPQV+gErZ4YvhIXKbOdu1/5Lxr/YQi59AxHghvTa8WFTpiQdSUnEIFDF++mnVMUSLMlwuSd2zzO1aa
+DrWl7mxmsWXEDnNVFmo61ad0K4mSpMHQ/zrRi1JTtpRnuSq96QSl3TYeznL8FJXi334Gvquq4TcikXG/WS2EJbPq/OfztVsZOqB
OIG8On7I9ZFpQJG3h4Qa+JIqEx0NVFsG8vSyjdlFX8nKkl2Si0PD8zYupG2m5kIoOyefc+syFYcRCDsT/zxFcURtgBKfVuoAzqtU
19CJDk3+X8+kSlPkEqWQNBFTKIVZ7JRoHQ8WFCG7hLiwZyZM+9QrhABBLvTB1xDjZmsVni17bIlUI5AYg9MITiZCnzlbLcIIYxRK
ZVdvYFQy7IJmxosTkjW4PES7hP6oIaU3U+NjVk2Exh3rfUofNJ2y0rImXpkoNJBcmTvseGZ0oIpMeRYmwAv3qclLxO4uTLbpkp6n
Dgw30zawCSuhTDoU91gImKap+VRJ8ck1/E2hSFdptEd0ANJ8UnUNs7qfSowMs6HwA4R20LUyUxqigTohBtaSC3WXGHegaYrM4QZ/
TqYhRrKdnXnGWb7nbP3xOeZKCXvB2N4pzKmdiouW3YoK3QBzp1lIJL7KOkzplDZBqSKkSBdVjx46KTKdrN9CWCW5ngLVCCAA6lul
0cQsKWtqpq4rDpVn6uYsjVHHaQh3p8bAQF9pKsKnSsnJkllrsO1L3dcKA2lPUmBMOHDW7mMKHutYISOwVwCGdiaBRAqDQ3nWuskE
yyXQQhSoAWosGpY9wzkmmjwwOVyk0bWKH8JeQ9X6KTCbi7nEzl3D29RELD6XgCYFZniLi1OvCEqJ9J2DQfIEeBJSEa3sN2ZxzSJc
RAFHNHJzl4FihbyI8hLdUmSgVrqlWIfJwto6pxoISb3Kt77bQgOBzA4yEbtZGh5FG049pFhAbC+nHUhln/NmySz4I3SFpjIv7k8c
CAOjncZsxayolFiaWF/YLKXgKWCiKuIC57yurXitIW1S9e7hN/GHEV/ijZGbUEzIVVXqDimVeaVpqXpDyvybDA51ZJPDRNxolUag
ifwz5lEFhLaaFcL368DJxIHvZBvEqaKUEEXGxEA7FLaZsN2QKZ8X6SLx+MRoRl3unkWLKaS5MC66klUbUhR5MjgKKXKUNQQeKIcy
E/FrMZSFiZwc214NV+61ai20xjxeQo2kMmBSDgsxXmFfOREqjkmA9Wa4bZiS6TJZTWo9LYQfsHJbqA6BXVMpOxTIAl2ohEoPLGTd
yNkjmgUjEMzXH2Q3D5S3eSFbVEJSUIyES9KGz3VXJKyFKm2TyM9tv+O0NwRUblKH5kVkNE1rJnyZtLJMyIbElgl/1pPygP3wQpDs
q1R+zi4q1XuLKsg5T05mVY3KJPjKI2O2uQ96Gu+1TIMg5DlV8QCyrTPrhjyNFDfl3CwyRBdBW5loPwTMqSvb/V73MrlFWBeGRJSB
4YyyFCcD14cTcQj1QDCkAjvCPlS9w9xHGK/dzjwjVwEqwRYfeExWJgFgwCTXCrmS2GNt9pDnnUsRQiEUbDpsPI3NESDChqHdz0iD
zwsLR8fKktI2fhITtETtDvL/pqq6svqRBg6bJh2lUWeL9fM2SJfrGhXKVVhsx6oE1uyQkrVnZSZXkJ1XSBJHhEpTL4yufGJQJtqa
8tg68EBSE0UTxywoOEZdzRlFJ+TRxIgFSwBepcPHpAUbMxc6IFhPKtwwUsOUtngqLL8MwCRPPRJCh3pYpEaBmfSeDBmeCVE7RJ2q
iTFL/0rTKNhAkpXFk2XWqftZkatcUHuT/C+luBiUwEiLFsgQWHKdK1dMRedymQoU8nVkwj5JXCei9pBnzoJl0lEG34ja7dXZTDJT
nDSu7kDvCuW1jrtNbkLzrsaiSdYh2E3xJd7UhLMRBwihmhLh5qqBkvUjASc0JRKPCFP4D6lyzgl/QidYPa6MsHlyNeSV6Z4mTuGZ
+7K1KMFhYihMD5Gg8/hG1soxEbIkOCPqMlqqJI5ObFIFHMdQxHVFzIcPSttThNLwuUno0pQ+F8LVYv470nHT9SgPm1niv2THsDNC
kF1EYZVavBWV2Pqk7qo7wTH7z3zw2LF0BZsTBZRVmEogoRRKEU2OxIQTaIRar8yQ62CBpIoO5NELR5AQiuDbzNDgiLgQHe1vmXF2
iKhizTq/eEVZQNTqZlA7mv1QMqUQfTzJ7KrjzmWpeT4Y8SZauyMdJJFIq7o4yEVR6KaWCBEMK+WitAPF1E9MBKS0pQX9AmJRXVGV
vMyc8WRB8sRw1EkEsiuqAF/zKqw1MhB0gtLweCz3hBRFu0h0FypYkzyE3sDYeZKSMEqrwppVFoC9kJlgUL2BQyW83GzVGDw8B0PA
aMT9wztH2VtB2rmEeWsLEGbswEpEOdQjjuM7xcPXGUW+oWaqx4rdYJmJZZG0uao3HITNdWnE0Vc7s19kNRVlntWOGq1FbmbexCbj
S/LWC8KKZS1+ZVEGZTfxnAYkfA6iwIirjpsstcASLwF7l8wQTAuJwOTaWXLaireGrBJhEIRqVHyEeLeI+pXTM8ClUOcaOzdFkrN8
ElpjN0yWGW6/JL9FXorSzr5FtZ6w1JUqwF7RxYy0UpueFLCyNpHGlieBTC1QlQu39QqnrzKXts9hR4EY2TikBS0qA5LwHJL8k51J
AbU2ICDRZNo34i+v+TpZtSyhBxQKvw4dZYCXQkByr3KV3PUBtKgsyFdGsYIeY5WcMayauVADbUDxEXE0xTnrriJfXZDc4B8G8onq
2naCmgQcVqyVMhKeYuCUZW+TyluLk0ccFTk7vKss7E3mMTJd4u7nWcxb7UgcTNjEFNyTdc8ZiiLkQOA9EdMkYUTBIrek3EXsO6/N
GaP0RPgWQ+1UBk+j+I066+D3KwylYaHYLGCpaABZbhFSTahAvjJZ8IVuL+aymUoQ43S8rsw7SPQk6iF0ShoYijoDUvIMYQrVaq50
ChkU5i204NWcJMknugW6I3DSxMxwllMKGSDpqfanM3Yep+qFkSwVhrADfJwaNF0caQz2cur0YRtAJpzlplOVPBMBEnPgXLV9QgoU
4hyMVJSQ36AyNF6mSowXEiCLXePn4j1mXS4XpixSh5QAU5zhblePdCGxL6Jc2Ye5yT22p1JNLKpy6GXY/bmqlEkWoHeO1CVZudxy
HTypxLWyCldb0g+p4/CRiWKZsGLnAwBbKZHkSR08sWltj/Aq9UWmpQRczCyY7MztBcueXBK1ODsqlguleRdkQcjjoJYI6Th10Hy9
9iVJAoA8Mss56AWMLVFzuTTmIOxdPQCFKQtpKva6UDiFSmHG8P4nqqwFtFHxJpE4AcLjAhEmpp8LdKGMnDqIY3FuMgjEayCPI8AC
CvNmzuaO8yq4MzUnAsnic7SmVOUkFX8yQTDEQC9aBCBHbgtJAKIFENqj36uAS5aOkp2qLiZn3gzPoU3ZIbyFxNfN4QRZV9liznyf
cSY5SZBleWoCsVD+hFiFcuwiWEvk3fHq4wd/0lgR+irOPtyfB0+9k4ibAIvJrVa0QA1VVLAr6tq4ofI98p2qj6zypr4zKatQ4p1c
mU0iTpeSwEDiZsBKqreA1HrZJkSZ6rUjt5TwJ2LduUAcGbZp/uPS7FBKlVKFNlKPDhs6tUEGvCjBQgrqPXOi1meJUA/530FQateS
V642VctLaJiwIyqhMFzWpQWRmcmhBDBFaJeYphxRgTpgOHMzcmsjR7bdBa0Bd1hqcUJ2fMi8SvStNNLKxclEmKNC4rHmCo/Z/iy9
CVUxJh3ro5rWlOVmgkpUTHd8YmvMjLOQOIA3Mmaua5Fshi2LM4gWTF3MZWvaEnVqYBTcozI+IbYq+pKLk5cdbxoCycwxS3ujUnQw
I/BzCxErALNWdyfp8HkZ1GAJtBQaziTJKSGqjBSOWv3qFSuyueEPPVkGigEoA7iNpqLyylnEqAaxij+GZ0E96VVeZqzOGgMmW6s0
kZwH3VewLIxIVpdwaa5U8nFRIEQpumQuR+Cv0nBLIqcoiCuO3MJ8Lhw0Uh20rMF3yLcsDriUtfggKjKNuFG7Ft6pzYHkSVPXsAYJ
A5HItGkqhYRn1EKqRmCuOkdCCogQHAWjleBAWuKaZeq2EDX8r4VtJ3MGsO1j+FjS+ZgGyFkm4E5WfBLzNmuuFNNrIUoSmyC8hKz9
SOSLRGQtXhD2PCXmz4ll4B2HpSrq4jTSyCw7bVNxBtg0qzYT/KGlWnUEdVCrjiwADzooJG+SNGdlUin5fqUXHP/VABG5ZnPb9xbW
Y7RKHfhZLfyWotrimGXAisXDiEPJ9BMrU8WZ7BtpIWWohunp5NbMQ8A3DfB+Yc4g1bIOfihn4dusE48WqobAVXcW+w69TZOoS2T2
S+ASZCaMW3w5XsP7CnhldbNUp1iqiS2JujjJuZgKcMuZ387xBha9AfshuBXENEjNc882qamALiAPGK2r0XZ289cSdInNVct+jyQo
kZSDG9ZfrMCsagOFCJqRko9/gvkhge81TTCVx5DKk2fB216ow5dWJA3hSI26l7Xhezk3UtVhSifkyYK492ayF3bImH4NH6aaQyXD
0P2WFZ3skqyugrC14KzGWRj2sw69xf6VOA7nmeQafsjyUp2IsfSBMxEEhcV0plntnqDzeeZFQ/GismtHvflpIFwq8ZaAgdXCGVnv
EvJg8IT4LsjHVYgwp6YKF+LcrFcIECWB1IHFaqoQXadYpIjPVa6NRKp3EJ3kKWeMk7PNnGUmsTNKCCyKXEVd0Ih45lORgKwql7lB
NzJWEQjWKaDyRI0RMhyE2PNUEw8Z0FtX6nBU+cVRAq1CUMG3Bi2nSCoNCxNUvbBMWvXwkDCVhaJQRQhJiGpB8tsYfcWB37y1sjRp
v4KHuyA5LOgJ9jUp4EK1INZA1QBsHRgskp1lh8JBq+Ip5IdHZlpWACGQpC8L83UV6lUhTsEkxQjE2tRp4zxMNpZloqF+7ITUHpDm
lvUlGLyY3HSZZddochsPKFWndtDGYJVSjqZ2lsMXGvUiSV8HJIwYuQp5UcHgtWwBGsHsFy5X2KwzNZcwoHmqklkxzqIVqmvHgnPs
Uq5DqrgZhmzGs2JUMLzQWZ6TurBTzYOmU+r5YfvVO3PEaRCsDhog2QEh8pcqaCbmnAdVVChMbT4J0jbLIAjEajNDszJMXMxQ+sJi
gl4DVsTMs8QklqiUjnwbhTJu3UToXM3kWNMGzbWAQawFRkBYNLVibnE/BcnD6kTW4h+dZezlas1rXh1Nh3nZWXqzJar8Ce5hMpWc
xrfIlqpVcSNOZJFE0bjIOy/dIwbItnSmXnFHmz9vs9BE6Q9QoVgwn1p4BcANCFowJoH7GkCSmk8MViZ9Zj8Zd5oSsXMTU4kFOcRc
YSyE4AUynQgBtep6diJ1LrW0JI3C5or3kHM8NRqyIyNZZoX84qJdE1M23duZikVrokFXws+rNxSEn7Tg/MyFvZgG0WeYJordVaLs
wXJKDPlciQqR6JYmruu0mAJBbMS6V4gVMV7JoyksA4jtVgUXARaHh0BwuNwixgEFQw4jQViScVmrFiK5CZzTojKyVid44S10H0tg
TzgYJ+yq6l2UnPVfafDHGVEVJOcEP1XkAeYmTvlISkbArW5xf3XXgyNbDM9ZTFm9A8TU8wCXqS11SRawDH5U0fyFZ9YMpJZaNrgL
TghRNUhDUY8koeMtiVX8PeASkvAhJjcnShVClHGdGJZIK9+g2SIqECU22tTAKK2yqPGR5suXYX0KwuQXqSFDLbeBZqGydHengdZW
DnjFlAihpAr+rBQgLJVUUmo314BsatmrdcC7ZEKQZpsx6/UqhrRiEQDJEKjAVKrPitUbMT0S8bKw5yCVRIk8gMnKtFNOogrb2TDY
FuUWbTMzWleMBEcW1LdJSEHVK1jRqy2OrgYFR/ZLBa2k+rMjhpEF1IMF8dRrVBQhsp2HaiEcIxIHEDF0g6D5SJfS/BHs5c8qM/DT
gMxTbI2AysWQSFp3LUnOQpkHtprFomTzEWzVhaipOLrJkaIJV4lcT+uQaz5SLEEFir6FtCuvZYqwtwtyIBXCARljUqu1lpoenulk
FIm6sivLXSDRLsKYXSQm42HLERlkwfkQq4eLhpHJFk8N5kFCKddkFMNsMcsVVs0ItlRlIll8dWbFthSzraoeMW8VRLVWNiHmKe2x
d5CJXiCVKtKwN9BAHSyVTLNJsfOYyUSG4fCUui6rI9hyLzVQ1NlcppxZI+i+NO84/Iq288T01UblmK3IjJI9pIVFxkQbIjHj1JMq
zjQ2rySyympFZXaWFe3J6wJfqaCOboDK1E5hiE4Gr9TICUNZSERXfFzGiHFBUInDBBtCPf7i8iGFXlJnKAtfeQfqFFEssSgtF18V
U3akZpaeKduVWbLBHUpjVWYOZAnj02gSI4GYpGSXi0D3kYGP84wAU2Vq6BdBwuVWLEaEFAMqFZlD8AkfsuEKTbov1Z9CiD/NxyQv
lMQUMrmMfCGhalqONhGv1MIJZBCIZ5IcjKXaDNiVyo1cJzufkl1z9T5g2KlOt7rOBS1k6FUL3dYkSmEXqnpOiy2eLbapNR7CUFJF
9OZ5SArJKjYKpHPkYje2WLSBqUjRaZlUukiCz0WAIzHPhnjUu1h3djsmSeCYGowga1WDHZDeucoeKphSBlC0JktwyQmvKAYBBMA0
Viw6wZfE1ZMzjfFm4/i7ODkoJy7JQ1am54Yo2ToXPsRgcstDLL1J6kIMPmduEwoSSCCJCbaSheTkgwC7R8ROuADMZ62fhx0PwG6u
Xtua8YBFiO94U3DERs2twpLgMxUuDvrWOE1dUxeLoqxDslPAP0rEllSoolBfVkj3Y6+iecIzsmutKhddrrKOdBkjTrmUPZSiItWF
YKMp5sGcvyKPZKLJu+ot8ELA6izwlEcGC6OyMlyiRxFcUWMGaQe4mHjLMKFqBor1Jce2eFRoO1QmQHxlj6igAZdwa3ijp4DOsOof
BChQYFNdSOyOc7ZFynoWTMzxK4lSS6mxAguFOJ3yu8w81LR2kZfgTZVZdQGKEahmSMmEhTLMFqKXGAaLtHDR9wTJUZtJK5k9nOur
GA1LiGGjWNxAbFu32YSp8nEEG/GAKsl1m1aZOcZZPIjjjj0ovpP1ZgE8SwglXT3L2mp2Xv37IBfDcIgJReaPxOLo11QZKkPKNNrG
nqvgDxFBwlkSmSK1y9xC+eio5tkVkaLUrOCARGk07FpboSSu2+DMkypCgNTBkN3nFLBKnngNU2LstWBGS0Mdes4JywJeOGRQGtqV
I4qllQAliVd5ccZTt7Jg0hbCjDJv+GI235zpHuYTJ4SlOe0TNclihu8J7A+nKgvgq5DEZocrGcsqgctKUjZFwaFH1MEdBrtRFo7I
R+xGktsa6+IihkWbgKTxJ6eRv5ScRmaTFKlq6pnAHMlXnZgfQFUuwu9Vuo99GSJ4mrcGhYy3KSspzF9rdrbVwefuLDiT11Z31HHN
K+WLWR0iwBTejTTpDQaVBXtwKJRIntsiVS1WMhk8p81Y+DlVpZhddAJiJ4pW3DTZBLlWrYRzhEaWmsySLO7KEgFTkU6EehNoAxU5
4xWoVLRKLVI8tMrUASj71Qcvl3gb2GcnMorBPYlCDesgoLI2fl+lHZta67nWZOtUuWonLOiKUL8jFDGMUw31xhpt4sppAmOTsL4k
vVOIRb3CiWrDTFKFBf9iceMyXkbDp5xVqj5J9jq3KLJUkwHoYer+griOZGG5tEwRnBRWKJExupqGkpeaiMnCzXwBFBXmPU+MrlBO
WmumOcszsRBIaEq4imR+FSoGSVYXHVRtybRM1FTDxNQhrMZFV0Q+Ev5E842cuupJhLvW7jbVh33ItW1wrZdIaaWiDpFXS5i4D7nM
hGy2ir0JZZPVGqblcjTedqy5cqjUTCGVPoI3i0wK3fsyW2JU1ySly1RlfFKFtaDtqdAj0cZ5jwc8vaLVGFGaKujSysGCfVFRgrLQ
mkyeJVBhhXZUQQ3cl9D5TBZczE0g1hJ4lOqbINuq0uAHOx7FQkW3ZIysSQr7Jhe4qlipQd054Ki+FDo2x1sShC7H3VNbRbGISo7F
SBVmgujghSzMwHJOUzQIrWiFUqM0t+0k5lnKVQ3EoZZbPosPmXh13Vb8kopZ6mnGKlq+ndUsiz1newn4kzVu0WZjBiWKRsYY6FLl
i4CIGQ6vDu5czHRGKikhwaajqHuVpcFxpqH1zOKhMWdPZ+pdTlpfI7MZnT1SkURbpIK5kidADgkvPteCijcwY864ArKC9kPdR3Za
l5qzKeB+SkGU3ScRZHayEdTNu1CCkLd+RrEbiRRzR7WWdlVTACsRF3TMUd/UdEQFC7tKE7K4WoYPMAMpiEFLHAoDWLhGS+xIRl/t
hHNzOSyZoNJzMYmQ7qbhJdamMjOBBapQkvrAV+asbGuMrGyTnTIyt2QCeWGr4O1VIAHjHFsUjSIeOclG4DY+oGyoLor8TKqgMg5S
KHj92OWjoenUsug4U9JKAORVm5mLbV3VvBGojIcW94b+BNUAMXflHGU31Zz8O3VIuCk0cJ0oaXPhoSogf2UXs7FSVCH6xYMTCJbV
VQ4cjOo2VSx2avoXYvZSmsXimpq9UtfkbfVZee3W1GrJsFUQ6ppqjnQWyuGydZqp1ZCqDZywhSTV2yuSzogcyTyQiiWFM5wqH1ye
ItVocciO9JKHJ6U/KevQimhp4gUcuZkUE8sUc5oxFEeKNHLEN7XyfrUGnUvL6eG6H6lrw0JVZdXLTO/jCg21DpFYexUKBlhKEimJ
4jPhdAOtQMcCyjCkAeMo3ivN52G0nRZ+tER/8Nok2MKc+Feo8kXyJzOMKbmkTIES1z2bC7lmrXIGnBQzJZlfWvELJaJWo2JeK7JX
KviJlsyGk6AHOZ9QMJhWyinm+i/i2GJjPaRKFJp2nlnwl6OmgjXICZgfVM/a3OcwiLmljKivLJTJZlp8KKRBEYtTVb2qNQGHAJAK
HIYJC4lXm+2iQBWovbW608xizMoQ8mKSFbnA1e6knkRl0F+uLy5qTRWwZ1lt0Ga2DWqrTlNqxmtmVWAYuJ1Vul80rxw7ViBFZFyK
pu8lUZLJlZwOpdT+JhotDcHnLXuDS4uIDi2qoVTPY+VRRXMdslhYLde0jkKzpbktrzWGaLmyUB3T3HRMEIkyWoVvM1myM1k1UNJx
Nakos1hMZmg21osVTcFCSt30DE614sYuOO5S0b5yBdIIejUj1yiXPyQHidRTpjhTbdVy1HfsBb1aqgVR8BrXDIworMKJRMiJkCsr
V6ZOKRqSt5KJsVclgrEOmlHJDgLNkmYRJNtYSgdpkQKK91vxMJlwcuxllSLDGS4gu7nWfF/eabWa5Mx3isBDvZZLqNMWq8F70Iqo
YOo15KX+A8ahiN7HsFzLsZMQkPgYA8jSILNcma6wFEZF3THKWtVdrluuCbA+YDsFo+TMdHNaScySXqWMTFm2VQLYIyRil6WU5Gl7
S7AskkAfnmu555qTYGZe4RRCQaZIpoUCMFw2sFsBGOiXc1803pOX5riNKdcmE36lOQdcVtFrOXqQWGLZo5IGKWnUuQVuFRSdmjLK
aDjJGayV2H2ovkJe6bxugSdZGqDHYUkZ05aFejKxJQm0IAfOPNCQDQtsM8RCBrgErpU8GYfhDCcmXLP2llfOcXeteGFigDErWiWg
NnhPzBwiqISx4vWqIJ/I26hVJjIDY7O9oME6SlI1JxLhWrwioSQ1hNKnRAwThMO37wWog5FlwtZJnRtRUnRFU5MRnMXrVL/nai8B
061mAY1DY/okaHny8jZNI4RhOGruQu5wGQAJhtLO2pRuqmpUmQ5hQHrOjQx81Ko3MFomYFktUOq7ZR9Epc3beryVgcENMJl2s9cl
3MYXJhr4c6pKuRZP7kLoztgTuSZ0TksDELJbjjdMFdQe8rtLjr0A9jN794BmGidtAiUroXkwcr1CvC1vleZezddKE44YyifdJkxg
ppmvUl2GEs+lGHwV6k9bhRgfJDfjbMW5WSiynhmANwI2uKjELS2IHEtmHedDKTi1zXUmCldAMBU1EmLNK33fgemRHCVSolHHJosg
zd4I+mFbqKpNZPeG+eQ6BxqKYhBLOCnI3jpYjeRAq5RLlrlxFq0DJOy5FNSBtwQkcobV5oUVHZAc0YW0W2hCIRMVMUjeiuyaSxS4
k0nCau4sBlxZToAzBUgcKGzqpSG1h0depp0AiapUsXg/vHVfX6zS1hJgrK9sFvYcSwwpgIna13cESITUG0pVcNtUhmqpHKZhfkS3
sErA6pIPtTB8+04KTXtPWsBxICXJ85GAvaBLWJBlVqlXk4FqK19ODiVeTK5pUISwoiX0S+85OVu6IjWtva25OItY9IpWInnFvH3A
QIWgCH0j5re4S3NTNRj7JT5j2mLi9NHUSc6Ayaz2q9cIEKWTekWq+vA6gtTQMjavWZA+oUKgwNiYJ3OJhCLoIRasT01j5vFoAgPh
LCuJqYn5RvEQCzRkCjxIM2MLXLuFtdXaCsNLnFlNtlyLJlWJYYcluzIPSSAauFSSCtW9OKymGf+5Bg8yLbpFSp9WS4TN0FaMKA0E
KTaSuB1bJEztQlGhVKszuVDu16pxpybS2UMnbhwOkYccXsnlYzeo6O5JAPyL40HqBibqlCOvnqACGNaTK/GJA0GwCfKyBraJ61r9
9RIipKJilt6baoIXq31ahKC2vdMWEGHLkzlhFWC0WW3eVSZxyR/jEhRWCU03lqafuZCUoLGXkIGYeotK51limiwWW6t5SxqEvESB
xlj4kK2vFQlKBSc5KRppCXySgMilsOzdJGS2WDUOb0tB8RXidz4orYWGHglfqIE1Rns6S4KR6IYXgGBphZtqtZQSKRxEdF6Z358l
sgaBOKhfqg5VSoybtfMgU2Kphp1bxTkNeLDV3nHrF2n7+iIr1lm2BVpSrtJaGMBP6szxfGiczoUaeKxzKESmzgP2WjJyEiseRdRU
VGaDWwoAi4u86AC3VQXi7C2NBXC6og+FfTTZjmuuFSEfUR2L3Lja8kWtBWukzJBW2k2tllIsBeaqAGZrZY9lShBySZPFOJKvZSfz
nCO5qanXvIlY6c8tz1+LCLFXW3Xjoi2AyiFvTTejCKUVpKiCv7s2qIATxd8wD0Ki8vq20vKqQ5CKeWgRkuUFCSGKjOZzszkWMhy1
CEeVSKFLiWtotFnexORCeYzcgg6VuRHEd1voyzPYQrd89hBOqkJ5bCcVAb2FqjVTKlPDn3MftEYc+ycUZs3uotwHXVztbML/1Uoe
lQo6Yg8KzqFsBYGMlFYvRoJC+sIJClGIckxvHxL0FqWT6VqTFCy9TkIueHhk5osbv63G7vhVUIr0IayB3F5xUZkqmH+pgMkrA8WD
Q+eqKlkiVG35gZ7AcYUGHxWGAn+q1CeASVaLKoExV/qmPlL4cgWDVFYErxTZhq1ZSiElCvWJO4pidrwryCMpCg7p+bWQDfTXStOl
eOZ0kSKFiOSkO2i9W8gPha0QR7UwL3iveC84JyfUTyrVxuK4Wet+cWbvEzxOMR2Un5iHlF7N5gwVPusk8p2ErUJBEJokwjUWUw3n
KlKKHPF5CE3FvgzRZbFAqciQ7hmYn6zLUGTMwpWFYV/SyuZKdA2u26jQn0QL/VAxNXW7EyLKYjKC+6K8cmeAkhBhtnprheUqEAxH
nOGckp5q1CE3i7MtumMl/iih0pnTUiedKvY4TTSRFB1Ch2ZWSM+gC2kAazPauy1SoTXOJI9BS4k5TQdgY1ArbLDjXaioDFEQBuuU
nSQwhWqmuW2/WAy62N5GRc/0BsHLFNBr5eAFjepMn/TqJNfMbxIE6qSipZScfyo4YEBqRclxsr63ZF6NfGM7qk/Akm05LCt+j0rq
Bpj9ldmG04zBqn3ToaLIvMZkuHJlqRJfAMCZhejqUO+K37YkY6b6HUnI67Xi1fRagkILYtWmkAgWw0nEmKuhytUQKbkyxFCzkSKo
tYEt8wBeVpcF41RL5T9WVDtrZ67U1xmylLZ7+FWWmblOCnPcmKeeo1GGzGavQCuZtJQuQ7mslFthCEs2910IwSmqhc5qfWjiEMpE
Ukm5EpJW4iZF1F4AmdnsUyaLwn8oE97KE0G6alIbMQHmVlS4TEtOayEpWjExGBWlxNVC1UFklXYosUDlO6k4ludeWf4me51SVQnJ
NpFVI4qVeJMPjDNr/T8E6a2sooDKNq4UXJlLNdWFIQqqzPWmkCa+MtMK3upEyw1AyjVwQ4BDQVcuD8VLOZOfiYe1/sqADZmU2wzV
1Fm/Ff9SFqrKMwJL3r1n0fpMnA2MqGb+yd6A3Jxnir3hqlxM/+x15J/Z9GEGzREnfSUMaTLOUiUlN4mdjkUorqnSIbh3BRenftFM
oNGUB5eq+5FerZmWlq+v3nTBCnGHII3MDZn6NstIHap1wKTQmLU6bNLmJjjFYPOipjp1UQdAaLLCq6shkBiXt/NmORvcheJBRahQ
aIUKyFnaAnZVUyNlKAkxdssL4HfEqqlh/nyqrZgYm9AUCQpm5ZZUUOubgLUEGaWZR7nGIMBuKuu7EbA3V0NMWe1ZbVnVlqJJosCc
UpllgEe5aLT0XpvcDOE814pl9IpPdX+VWsGzssz7yqBvFI0Q2EISSiEzjDCX9JcqFL7IrHxHHao5pFpjJ09LxdlJPWar9E+gttxY
Ta6vi8JqeKs0oOVhSPMoNTZQWE3LIjIoECFrNSGFY/SVigkpe072ZpQZQABzYu6rUgHq9MozvdIHDQtVGSiH0F43o3w0I1eJYnGr
XCH6lKdv3JVy5rXTrNWKDyuvLATAEsIQwZyQ0Ha8DS+0qNYsFA3y9LKOxBDbyqsLS6uR151Yog+bvFlIJJBsDi8V2ctgtFigh0OM
7duKKf3CbGwFxmSMjUtC/rLCLVIxkX3ILsotKUhz6MW2tpoiLEW17hj78DSckArOjQBJinakPS5IF4pHi/pB+MjCcu3kzVlVruoP
q721pkaJIcHKaqW11A13yS4CieXTW150K4tplFvmiXBNVr06Rcq0mK2+krKwOjemzKeWKBpSYutQcqFwbYkWjpiEdxma8gR2GYqy
myu0Uv5C0l/8aiRupbaKOZy4NKqE+715DznUnduLcSwHxAfMLvnaNMEgt7IqnPlYWoVUUwdZrmioknQ5tVZJnqhyn7T6H5f1U1J0
ypbptRFCWAWp+Ap5lZcKypuZxHnKyRjmc0k11tLGAzkNoA6lLmx7EQq8MoeZuDwJZCu+OVqJUmMSQvOe6yA4JS8peOOtFCRnOYiM
pgoKzqBdWpaQ51RfysmvuGJfZWGvdInlLTD2/lxVxPmlZGzy8ETK2wPTTEMR8k4Ee3epvns3VJxgcIfEyFwoh5eloZw51xSUgAzX
5BLkZWFeVPaseg3Si8QnlJYWLWVnsb6vxF75RxisMpSvYsnIsAKB1hJYS+qosIMns6p38laVxN6mLNXnMntRpOTDFLK95PUqqSWi
0juZ5CUNjBc0YI4zWFCehLdGlbm+u9uzjyFVtqAVvNgfZ7WkUq0wyLsv8fpyF33xmq6GvHpBQsRlbZYWIQjkvYV1WGpGigmeNg9e
Eq+1GLhKmOhjnfJ0rGrVWgBBku/1RWuKVDMRT/VWVMnhlDrpWST1Iij5SIRcSo4mcaVLANYA4nFRtIBMAV/Iiy21SAHYJ+UH4FIX
YtrCeAp631Rpr1xUVxqZAqLZeIk0ZJYJLzKH7Sa1vcmVn9hr5aqAZa3DW0G9vqCL3+Wcq5s6c6LYFmsrbBlWLmRFZ7kF0aS6jw/J
xspZSWtQdwnVgC2SAO8Srpz7VuRUEttJDd5nEWhCFOqTyU7TEkSkdRvzoTSgSl1sUtSErJjE3iIsWj4hhLT1PLWdxBgcrSmRMhzH
Ej5lAEVm2YVUjlxzk7LK8uI81+sX5m7VosvMdGsv0ELF8CV1SW9+q/NgLZmnO+OC1anYF5WUG/MKHGT/dJoo/pQSz0EmssHygGT3
nPlr6oFi7yiUoYBA0tKsxqWCXbzl49JbeGp78ZGyklqc2PxM+FAJcFYlViU6TvXth1SySgKF5h5jRUHQ5lIFSyLA5HxTb6JNUsGV
jUSTYENHXIuFQQCpjKeUlvSsH0mNDE75l7Ptu2u4QpQiXXMOLDEZF6K6Ffoidk0VlFRNzQkPwELBXIkKRseF+RG9udXp4twq29UB
bpgbjMwzjigTUGZpxTgExZ6X4TU+lXlA4kyDBHkobl/UpVaWpoyTWGoVsOiQVFyOmif6+g0rrA36LcxHxq/C5Z7zO4jUC56Z4p0x
XrrQ5PdSodep8gJRdiTHlTypaW5vuWVuBSGsrzfyqlJTjlRtr05V5y29sLYIeApviAF7LtW7saq9xA30nZD0ho8i4OVNt6qtup2T
l4EEI8SAxgl7thR0YG9/pzroVhAxNSQykZC3ktFZFIwnTfeFqBGEYWVR1NJZWR8u8Mr4dUkZIIWizvTFcWlbCRmzIW928MFlxpq1
1h4V4Gpm8IVcLeo8QCMZCWuvDA7VZentyJKRlGsSdl5YwXbZzFWhEohmWN+2UdErBCstPcS14WXua0X3kA/Ahd0Y3gCfGRBYFDkp
N65MICMnQ51qkhZHTu0lEZzQYKidnPU5078pPKDJ3GT7FIJhqtVvkadt8YCMC+kZoMzJeyxZMhaUa4fcZS0bybLHqpGUBqEqyGqQ
cm6p1iv1XHWy1jQ79ROwHlPIdfqeRXnZtZdMk1r9EZySJFvEywvI6wDjNF8w4/PVEBXIc2Zv3ZJsrhpKJB6S1VlbBlrjQxm5ypRh
WY0qMltrbzpkJRnJZWcNgOMGwBP8KTh9jXay4GrntKHcqsnre9ZqK/sgb7CRyI2Ee0t7Exq+0tvWwt4z2B2srlQzZTkTwtlrRwiW
YIF3yWpL2fAWSEumMpcyriUqLdunoGnPa9mV7Lcq5SUYlvPuxNeWBASt1o+q9cUfuaKeZO9YAQIrV8a5L5W+D9Cr/LfXGtOrb2S8
sNxJHc6LpH2doUtUTVS0vNMRtLgCeZG7ggdr8uEKcqlMAiiQqj0F3TNXSsw7XJGDlcqJKBAlE8fRr9Les1lISeJQj0ByEeUl5lUA
UBPd5oJZ4KLFuWGyWUjxNrY3L+WUilX7tAh+OK2cinXQGgpUc7zwxmGV9ZE3Q3wR5FBW6y5RxxUHwrROASWXCwkTCKpSe1xckoUP
W5NiPVKXnt5NwROe0XXCDTKVMFwi3Vt8tbRUJ+B2s5CFUHEtAUsPTkMEXbDzpWbkEUspAjhPqoBysaLKsksKettqIaayhOtFN7ea
wpyMJNyGwVfeKoRa2WsBNyVaIFYphpEPieod+s5JSv8SuIuzyiZ1eLleEd7QKu9XcXmQ3fZCTYJviFgp69IoL2c2pXDSOrLoTaVV
lmJ2x5jn0hI4yNiS9c251IAp5Ba1M10u5+xZ3TBliSsoxyULuIG882K6pHUl6XtOJF/CG7PTDpNqJBOSlVbIgQahRdoJo1Zrup6y
JmilRBhZLS+nZChGKJIS+yo41Gsr9mQF4oiHyVl58WrZVvpnjS3ktPAb/dJQa1TDevKmJOGfuUHOSFG3hMDIWKGP1FqiMmZVKMHG
JibXCcwtI55pRopc29u9XWZuAWfFKSkgmJvabq8UCu/+4LekCUCBY/yGa9YsdXrrSKbFlEPyFpWrV+8Z+SUN4J2ZBlar5GGxJ+hm
p15/TiooTHYI1DWoeyQE1HMor8uwYLdKdRF5ysHz8H5SYfL6Xh5OUdJkoLIwPA+lJWsSjBS8E7s3YQRdeMtF6q7njlGmlhZXI605
PJ10VEGeSVJwHkqh6EtmAhQsbfcip4Rapnql78KBjssSKiCm9c2P7EpSfYDkcax+caY4jewTz5bCjfD3ZPYaNC7CYe/l7bwui5K7
VNgkoSQzI9ry0qBjXt+qXBhclKMwlU15FWogsEgXpcy1yOmMqydoILqtt8LamK4hGWeFuEvEdtKakFzvpLS2Kx0sua3UwKR37IiX
l4sgCHJQXcbkhJH+suLMT8r4rTaCjqs73pgqDcZNbC/fK23hIEsJ1qblgUAppYipkvlPop5xYitSd46D8YXmMXIxYK0qnWhSpLcs
uZj9SUlQ7wStCC9r8ETXrk0yqblkqLP6oYW8kTozN6C+Tpcr7iVBvxQgKb18QPgM5ymwxOdsMI2+2TvhOI1UEyM44U35CjNN1YlY
c8zzUPAtqUMKb6H0U2ah0DfnO5mzndG+Wai1Fwf0jsYgOB3QIoHdEkGF+hYc2ziJa18JrDExi1xo+aikLUSYtzkC9nba3JgBA+CU
rddBvwrFXhlnLJyAt7nqtwzHKq26aKU5t4W61ZIWnOflZXMam/ehvK5UKAjvDpN3w3orkU3Wn1aZSSzfnyIDGoajWHenPIFGoSqn
OGJSnuw9xF7sLdKTan2RgrAqkI69QVcr/fB7tTRUa9UDIagMA+RMXUsFKOeC1WpVhpk2BUNKRkF4cackqlBSZarNZqVhcMS/ovTD
edsaEBMUrjNrKrze2pvfhQtkSu4muyS56Vqqjmm1ADGQyfuYaR2F0tJmJAcvN6ylC0a7xagET6Ol9dkfVIeAtdpg8vZ2RbUyjjAk
9+YCXOJyzGqOt6YOq16FoftNSGRBA+UkocryHQKak1R6zbNm+ZS1gFQDfeVV2K8pv3dRdXh2tWpCmvv/6rqWHUmu47r3l4hA1yDv
M+9twjsJgje2YS0NL5qjsUhjNCMMm5AMgf/ujPOILC2shTBsTrOqsu4j4sR5NNXuDzlbVpNlZMMw7pDGtm4vLfCUVe/FWajNBvRr
iM5DeHqmMX9sZtWIUEEp9jM+lZM048eavUIBz2u5IDC5yRzx+nzVl7VCLKEJOUea4R3iG9JAbadjc5NpOWW8xcf39TSSyCgaBMzM
mwM0u6aTcey0JMOY7HKVThbJ2vXigbgj7YrmCIgIWZF8E1xqC/ymXhJxAOyXNgxaaioel8E8hVsgdNPKMRkEj8QFkX9JJj8AXxwU
02MlrK6migsJ49PG4uLUbBcPNRklCAbAgQIC+0zKvBJD79E0EkkdeNmcT4l5xbSboW7/IEq1J5pCkqZ4BIYjIQeKQdTSQyoZFxRI
zL6ZDfamz+Ba2mBYJkYqM3yyN7m8w24USmYIPuOws3qTMfN14iW51jYVMWuy59XZM/dCgsTypDSHRUGXi3DYYDeHALMdiDrEYOJF
OsjMa94d0T/ZJKolYe50ikIwRaXimH6iUX+LjwRDwZ5E7Wbnjp6+4unquTKsrjiwKrgRt4p92APIqqA4zE6PQWTiECtIJSpNpPrO
Aq75vEFo+chYknbeXhEmnd6xItg5IruOp6ABnsYWqNJDG6cd13w8c30XlHWl6M5WfKytspLhfwFzE703ZE7O885TqDct88y1bYb0
VcgrwyIQ6MEjMibSDl1bhvFnNMzbvEzfueFeVG6aoMTq11fOTRp+kRL4aOLQAXBpNcUiOuyqesrSvon0GmEfiiUI5srwSdbchgXs
Xm/SUFcnXe2D+QB4ID4LZBdiCzQ7YTRoKFPXqXVaQkM8Uq2sAx7ggoI7IOCWRDqszXZmC7nNn05IBM/bndkR3norQXrdxNHk64/H
neYcjlFMYljJVMEIC8c4bmRSu3GUkRaHa6M5sEPxM/vIJKmZvVrNmNuW5x/UdpTvncZxsK20M65zDjXHOVT1nJNVFW1XNSkR3jjT
kgAyZ2OD1fE18n4oJ2FldBqqIJbvikDzDzsTNfonntPx24cRS+d3UrPX+32BLs/0RW4YdiWRQK5bwkRyAGoX5X4PR0afw/5AYAuK
DJ79I0PzjNzcwWy0Atu3p+eRvauoxysZwj3ZjGAimQwilgM2ab3TkeuTvHZZTyNhKmYKmeJO6D1n1pJMzKSVjaeEId2AFGuY+OmG
gmYKiohIxhOtDXdiVvYDA5RUzpsjXrVb25M9vdbUeT6xh5rPxvNIG6iSIkE2VBmWqUsVNvzW4q8cCInBXQV/mz7I4I+uz9Tlcn+I
chWXzbafgYIEnoySHH+e2qGAeWV7WD1fjK7Nh32wtLZDTExlvN5cV/tzYRo77R/HtNGRMl1qRjGHz/IYNwO8uOaSBdF2iGtJO/AQ
vIsdmWT3uA41KoiSWZzDKP38huANQCmu0nvtaBQXOj+gjC0eZ2pc6avQp3llyiefI9kJmDIZ0X/RSirw3TOHWkLikiU5Oie5vUBL
R/LukfIBoDwabodoSP1Jvuq24U1j0Lsd4kv+NtkfXGOHIMnH1LwHIcQz8/d6uh7L7BW+n8vxGUOpftW7MoYUagjYWzRHyzwYVb2y
QC0thY53xgiaeNNH1x0LuN1zwYyUmSo9LUZZJq30IPWMZBSRiQindCtS429RJbPTJ3cp93WT3IESYalRJfunGR8NhAAhAzezYnis
X7IdJW+7e9HMp8NoilN9Qn0+sulYKnDbaZsfqg2XLmDoInmHcxRq29jtkoh8jpMA47xjxWa7xQ5gp3NVA0fsdxClxqxH2i7T6sOR
lMowfDyldvDsPOvKqKORNJ8yb09yElsfTmi5E4dzRANElvg9P1vLASRtgYbRAaTyDIlg4xb07bpr8yxu3x5XwjahsLVD2Gl/fgny
NP8oN5uWnbYV5nmvIo/ZVur0gmlWpKlxgNaHfDo8M7pwmgXoauABu/6dRgc4nmfOEFDZ+6tBBVMy8TA5xbg37WSbe/Sm6QF/ONIQ
ruQt022InXEzAGlmklitxoRRXNaH5vTh8R2Z95nuQ1EsTnU4ZPPdjYPAbY5MDQcVX304C2ZG9ahabOs28rwWgu+kubJGiCy/2xtN
80DspZ3KghTUoPrryWzlA923eudJMmfZKQbleKiWR4b55pZk052XiPgQSajgj0tFtbs9dsNFf6a1Se8pZhVeGuI11lnTMV9w11I0
j3vYUMrcS7o6J7dnOx6+TodvqCZMI1oJewb57UZRRoxtiZJxfWnCvobyZxHGUwUL6bTfIpRAY0jqplGD+D6auyGR6iEiWfpcXBJl
6BJfqRCKWsAsfT1hKZA6bSKUgikTef53e8/0likrljXcz0V5IYeoWFMcGbltCZsPsidO1fdBVNNJVwnpX0+D/uTImcsUdNHxoPbi
foBTpkNwQNhOJQqDwgUKhDqy3gdKS1y5pElrUyZg8YAh8AO9IvbRSklEHgfaWZj+SWGAIYJW2EhPUDblBn9DE6dmDVW3Tzeb3SKK
Mn3zrXbbd9h5JZ3+1EFRjCM+hnekhu8B/el+irtNRWnBYNKSSH2TR2r9Ykm3tNoRjNGyfEX2tAHz5ZY5CWjhRFksgLTiITWOV+27
n3R66QvOOxo6Ijby2/G77jRWWvlObaNmvjlFvTMLdIm24ustNgPh6G+mzCVUBkWgJWdHodZVxX28jNVyLk+KuEnzp1M0yEIdLlu7
sg/lV3KYUBXG0LrAHPsdHvMlufZ4bHHcKFye5cwUbx4YH7Hb2LLELM4gDduTQ27GQ/SxYAcp1DJ27FgKZlZeKLLoh94hvaxiYRQb
7MmNMp4KazdkpXel20z8vVg+bKeRnaPIO+eChNkpGfvLigcMi6Z80bkIY+rBCxdDLA5/Q/+0yDspAkLC2U7KE2t2o8KsMt85X4ZR
XpnJxjUxTGVvmYFwOg6JpNaYgnMD0eii3bxuzfldGeyZNq5t2hnyGbqEH07NEEwiFYeZSKjm6cpb0wAvVjwfVhQCnJ2jIqRHTjtM
tuOxUUj9y4Ru2upt1/JSgba0j7+KGcKz65T6ErubCsUIQzosFVBvMvKlMZcS6ULCC0z9nQjIMxx2s4e+sbRgzsAVGDXtTCBdzpeh
RCmOUG6WwMfJyhz+PNOsLAz95PRSnKUVgBNBhuscEfEnwmQUREVAIK4T+a/7L8NbfLsnhrq9ED6qBnL4wOZ9r8fySWm9/SPnTuyn
ZeYeJCBO2sNKnym/KTniyxSPbLNgrVlMK5BAHhwKu3mPFOwehuUDte/uYuKcb+JGkWwWJHgSZKLa6PQI2AKcomzV0DVCJuSkLEI6
uWvFjESVitHL0hatuWcOgw0JhKrlQ1DuC38P1dby/adrDt5yxdI6ZzXJa1u20hxABL9mOzHWxnlA5QkP2tzgkYQPdOPCsOBgdKd2
CQTALEzVKrZ4Pdw08RtGEUzW1+rW+4/bHvR4Fj6ct0tI3L1YQTF18TS3S78DSwsblWgcH8tWxF/4fW8HS2kdjmQPA5ptN9z84O07
7SGmIBNpy7qwNYZYtxu511KDgzfrvm0PmwacdJk7pHnjuAFYJBY77W1l3gfng8XEfE6Vm7GhMpUzx+TplJmKysFc2ZahScakryd5
5IibNzQYAM15NWKotCdrHuiIOJVmRlHG2snE03gNniuZQjSmqeleOQ0rXC9XMhnldG1ry51wb+fZGpXizly/zOto1miXrO0CjVNq
a3midG17S0s+51yiABY1x56S5MTV56/VU+YwDxWLLRaddhr+2NxVF1u1pE5gptXHqZSvx0hDh1NUa0gUxTyKTAHcS8GUY7kAo4Zp
YkTNIHvYe6vkynOcBAtyXYs5TMyI23mbs0eAspfgYJz0zTeNINXFtFChbvyUtAGjaVlbRgBRLPN6Jm6WEuFEiqurT2x+hQ4d7t+R
+udBIf7GPaIzhQSjO5aoPNGiaSryU08SbshNqx6p7ZUi6CjnTIJXQy+liXjN+hvD82VOkbCB+F7lpx0TxaZDMPKFM95PPW60bE8Q
0UqnDVU0RE/kewFuQBNCnQowTM3sX1SNJ5QE2zDTMyjVxu1UWZ+m26Ci3MM+cTMYNaFOYx430H+kYTjwV7toYUYutzBkavHlh8ED
zCiOfdvnqMdpCnLCSVoy+8OOQWO/7KdJpbCDa+uJsBlHom5UW2VE1y4oufYXeWyeCjqOpoh2fpGMKQ6SCtDh7jsCr0c2rkLt64t9
AF4S3eo6eUJp1CX3SAvNYId0l4Eq0mJaT6Nx24uhi8NeDRsgzw1WZKMcHg5K6hn6UjFPqoduCMci/DfvS2eFu/Q2FZdAxYyGDK3O
slVBXCiSkKMJO1UcawgXSkeOO5YlzfJeJnLHtRT3TBO/y+f8crMWraKLspa+KcVV0lUd0IE/5i/DBeO59OpNqaGECiokFDbr1O1D
fn/VPXkHtVP5QfyWK22Z61XpDjA4qRQu3/OSBSel2VVSgobMvipweSLvKgn2DN6ma2KgXmcXyVmxKaHLPjL2S1rgYm4oinOcTE3k
tZDyqSaKu2XTnFMu87FjFJs3DbhXyJNYGVU5aY/m/vsJB6g5qYyitKSQn9z7sJPBM4p3TEnUYVoTgwfEktVxEVilqCnjSP1nXzer
omNRCBqYZgKCrcyzLy4qq3WDU92tpRTNuOqzXum0L6SEITNZCpvlfdpWchM6riKdxuBRFUXX2kcaOkYlfA3yYZMz/qBrGXqervja
cdsG0v1xJnDl7Fl0j08EMzFfgm2r0gQw8LwtMKo9SuzMEd64ajOuo2m1TLLVYRbH/rWee9JMvUjDEELc4x0pvjoACufhQZWhXOSE
xTj6qUh55owofJHwMCcsZGXPOAQcnsHSoU9yVPTS1J+q0kOlQ0x14ESfIh3zSlh49mIdY1Q1VtJzT2cfcIzYRzpknjNtpyLp0UaY
lZOHIjstX2nMQxKr45Z8lGhUuvPP7czdaXwtTOoqimnkuDxrYcJMYlYrPb559RUgtli0Z3VPEqxsJ/fCcY4mXfG1L1sscBiJO5ST
w5mj1ThPFfEa29r8Rys5QZJnxY8F1DQMiAMOR0v10oQNo6ySQrRd5VPTcKFcW0xQ44Zt9SljXzvqQ6My7EFLCjc8aw4e7IXatQ4A
DX0Een0G3gakbfNpm2DA0ZCZarf9SKMlhOCy5Mkjjlk7MEyUNLfPeO04FxYtnXTYQCw33V5yBV5vjYEbmDHQrDuMHgo9hdP3Go9R
uzkuxy7+SPMJvvLIwFBwHdtZGJYigDnIyg0pLUvqgSXgC4y+woZ/ash6WjkUK9PA5HSEYUBJwrCjMZU08nRkx3U5y0KhwegImw+w
98rYomIk0Y/fn5JEIIKE+2lMFyxBbtlgFDVL7OiQX24LVThrypNtRWI5QIiuwmESD0NdXV/MevAXGiedzHjDS2XKX5dPIuSNzPJ0
xXHWrRT3mvD/BAKM+gjl5iGWN/9evHUiQlGpSTw/E1GAaQT5dhNg15Eolm0f5GYZ1SU9W6axRXnNpS2QiBM0KjqF5R9PlrKprw7b
HrLKOt4z7a+Haev0/eW6i7prkFvR2d6taL233KpEnimIvyBAF7gSviOatfN3G5Oa4Tqf4/kM9pvDXkdMUGHBTM9iw4MsNzvc2mgE
EuRmWrm0RBXiaGKRBeHoSkrQUBrr6YyocSTRAi7WTRlcp+O4yg38R9Yv4VXUl+ZqpVICKTjsUsPRgVgO0sqorofB7JS3Dd8dglNV
kd+isFhL5HTVplN9geaEX7qObJacJ4A1wiiXWhgKobEsHw5z7qmMKAyGNODBWtfcjXy5EbyDO973yOZ1Kpt2h63GpQekhRhdb87j
jgUtsm4hNhuKSNaHWCLVXM4iPe7FyLye/56aY0KZIxSub5uqBQpqaCrYiDw9YdueiT2s2CGfCYEm32qsgks+6A58U1wuQTMW5Itc
eobDB5mp6Agcu7RcZ02Ml+aUK9ZzaBpS7ZflUIbb8tbBHYoSkZE7TuySchLlfMYSRue0r2iRmdb7qk9Hs4I/8KatiJdNkBnDDduu
DTs9Xd8tOdoD1plYylCOl5ESbIV6XjkXYUIzl1k6cH+hfBVCYWyP6jEQKpgl+w/RgdDVxNbEt3oVV1cTfE553o8Uds+9b4kvdNyi
8gMntLNjTe5wQza9IKtY6uUfkkuj3k0juGB/CQKLvEtslTNSYsXMr+aRRtxhwu+H47jroS4CJQ8+xsWauhbQlTfLW2DcCU90xGY/
GGUB38KlelMKPLw9xNdewhPom0YjSFvPQi9ofLhoEZ6QqspLYPY4wC4dt3j7cesrGBaBNR6gW8mBXI2V9IruQkxWqXAVIo2lCiAK
y+elgCDFjQZy3025YrIUsAxxPOI62fyqr3JvxuBVAOPEwxBvLw15w8u+OvUpYIeWlj44iEJiTFbpjNkdL3akzvJSgWuqBlCbdtw0
qLnMk2KZ0XwFuKCWDTpiSVWjMBAlvm/bdIbjkcbKIRqS76fhFeQoSV2w5KKBwsg85+kJDoxRq+Bn1eTXaSIUHzSAISSD4AcEIpI5
LYu8cTPxYqlVPvjI1qZz0KYU4ewObx37VIOA91fsMZDdxARZy3+u6WZeAcKzSgnmAmd6t9c/m19bQkMly813+roT0bVqiF4Uidqe
ko7iIXPECi609CH1KcSk18zb5HY3O55CtikbeErt4RTQNKGQPrcncnhNzaf32ioZOhgK+lOArflEUKWwLOtmlwaoT1YGiKT5mAWj
xhptZnTl1CWYnzXjR/lLOzXXuyaxNSJBGTwzHPON73d2JZE63yXypUkOOtOKOhzO0pLRE2dscLk1wzm5ykeOqwf/duu0olndsSUx
ZkDboQm5CghkTxQXQkx821KdLBAp7CPK0iPGbQCDJtjiS1W07QIuvA8Ldlclo5+OM+E+dA7DMWs68HZY7Cd0z5UTng98Ey1n2wPZ
5SVrLjnfH4kdn2E9xAlc+NrwO1pMAulCwhzDWnjN1DvyTDPXxQE1KnS4pqw8V7vz4LolpmDrLueNNAfudt35uK4fdD9kg1I0ik5t
7z5lEIhKQRFgM3pV2glToeooN6coYGSvhmGJHosgSiXbJvY9btNqcghGmvnRZbCBUcr2GeEzsjFH+Vdut0s9hm7kDYGOR7lN3eT/
gr3jA0EEHuZecrfSvIVPGiviyNNV6Qz4PHo52JrwUeLMk1UXjpj6hCv5GrzxLU5vyODqqc8nPVERg8BW5NYVa2GmUcLDHLM4ClSb
4pE3xYIcJsGPwKqM27U7D8FWJNdFdLZ8aSenLFsxtJivdksynP6eOT/BfJgMywmKj0yfjWyHXa4YxYRSbnsgRwYHuUzpjEX0h0ex
R2S02exTQ6aaHlP2IInWwvFwxlUoElMPhTnzKVNGSzbnTkeDUNS7gRgm8zUYmOEUMkvr7Jk5HR1iFxOw+Sue9F1w4Kt8g3sAL6d7
cIl2hgyu4uhdtqKeGE3SEkiHwrXUi3xYrzHH0r0A6zLRu4cBkShNSYTagWQQmT2UK4WBF3mCc9hieQ33xYMaFjIv8BJnc37fnNmr
w6moT8EZno7NoHoWCX94au0AxvknQAJUPXUNa3fASPTQLDSqu87kH374+rdX5ZWs8eHCUI8LYLse+Q6kLn682ofL3uXCc/S/68Xf
v719+fm/v3778+vff/749vnT639+OI7rgPqH/ztfrh9e3/d1VV62E9cBeF1WcQjglz+/vX/6f1/2v3799fu//vTlj1//+uH3//z3
P336+m/f3n/8+qdvb3/58aePr//x5eX60b++vf/y7e3z796uf1Ve/4af/fvb+4+v/4s//v7b2/tPH3/5/Kkcr1/xk9/+9PP725eP
n16/4R//5cv7p29/+Yr38cuXl89vX/74+rv6mz/Ulz/UD19/+J9PH99//hA//e7X73/97jffff9P/wfDmwUs
"""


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


def stopover_json(cfg, r):
    city = clean_airport(r["city"])
    n = ""
    dates = nice_dates(r["depart"], r["ret"]).replace(" (one-way)", "")
    if r["ret"]:
        nn = (date.fromisoformat(r["ret"]) - date.fromisoformat(r["depart"])).days
        dates += f" · {nn} nights"
    delta = None if r["base"] is None else r["price"] - r["base"]
    chips = [[f"{nice_duration(r['layover_hours'])} in {city}", "ns"]]
    if r["overnight"]:
        chips.append(["Overnight", "dream"])
    if delta is not None:
        chips.append(["No extra cost", "deal"] if delta <= 0 else [f"+${delta:.0f} vs fastest option", ""])
    chips.append([str(r["airline"]), ""])
    if r["hours"]:
        chips.append([f"{nice_duration(r['hours'])} total travel", ""])
    return dict(dest=r["dest"], city=city, price=round(r["price"]), dates=dates, chips=chips,
                url=gflights_url(cfg["origin"], r["dest"], r["depart"], r["ret"]))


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


# ---------- trip extras: weather badge, rough budget, holidays, festivals and car events ----------
# SEASON: one letter per month, Jan to Dec. g = great weather, o = okay, p = rough (very hot, cold, or rainy).
SEASON = {
    "MEX": "ggggooooooGG", "GDL": "ggggooooooGG", "CUN": "ggggooooppog", "MTY": "ggggopppoggg", "SJD": "gggggooppogg",
    "TYO": "oogggoppoggo", "KIX": "oogggoppoggo", "ICN": "ppogggppggop", "BKK": "ggoppoooppgg", "DPS": "ppooggggg oop".replace(" ", ""),
    "CGK": "pppooggggoop", "BOG": "gggoooggooog", "MDE": "ggooogggooog", "GRU": "ooogggggggoo", "GIG": "ooogggggggoo",
    "RUH": "gggopppppogg", "JED": "gggopppppogg", "LIS": "ooogggggggoo", "WAW": "ppoogggggoop", "BEG": "ppoogggggoop",
    "VNO": "pppoogggoopo", "RIX": "pppoogggoopo", "TLL": "pppoogggoopo", "KIV": "ppoogggggoop", "LHR": "ppoogggggooo",
    "CDG": "ppoogggggooo", "MAD": "ooogggppggoo", "BCN": "ooogggooggoo", "FCO": "poogggppggoo", "AMS": "ppogggggoopo",
    "LAS": "oogggpppoggo", "LAX": "ooggoogggggo", "SEA": "pppooggggopp", "DEN": "ooooggggggoo", "PHX": "ggggoppppggg",
    "SAN": "ggggoogggggg", "SFO": "oooggoooggoo", "PDX": "pppooggggopp", "ORD": "pppooggggopp", "DFW": "oogggoppoggo",
    "IAH": "oogggppppggo", "ATL": "oogggoppgggo", "JFK": "ppooggooggoo", "BOS": "ppooggooggoo", "MCO": "ggggoppppogg",
    "MIA": "ggggoppppogg", "HNL": "ooogggggggoo", "OGG": "ooogggggggoo",
}
SEASON = {k: v.lower() for k, v in SEASON.items()}
WX = {"g": "Great weather", "o": "OK weather", "p": "Rough weather"}

# DAILY: rough dollars per person per day for a mid-range shared hotel room, food, and getting around. Not flights.
DAILY = {
    "MEX": 85, "GDL": 80, "MTY": 85, "CUN": 160, "SJD": 170, "TYO": 150, "KIX": 140, "ICN": 125, "BKK": 80, "DPS": 85,
    "CGK": 70, "BOG": 80, "MDE": 75, "GRU": 100, "GIG": 105, "RUH": 140, "JED": 140, "LIS": 130, "WAW": 100, "BEG": 85,
    "VNO": 100, "RIX": 100, "TLL": 105, "KIV": 70, "LHR": 250, "CDG": 230, "MAD": 160, "BCN": 180, "FCO": 190, "AMS": 220,
    "LAS": 170, "LAX": 200, "SEA": 210, "DEN": 180, "PHX": 160, "SAN": 200, "SFO": 260, "PDX": 170, "ORD": 210,
    "DFW": 170, "IAH": 160, "ATL": 180, "JFK": 280, "BOS": 250, "MCO": 190, "MIA": 230, "HNL": 280, "OGG": 300,
}


SEASON.update({
    "DUB": "ppoogggggoop", "KEF": "ppoogggggopp", "ATH": "ooogggppggoo", "IST": "ppooggooggoo", "LIM": "ggggooooooog",
    "SCL": "gggoopppoggg", "EZE": "oogggooogggo", "SJO": "ggggopppppog", "PTY": "ggggopppppog", "SJU": "ggggoooppoog",
    "PUJ": "ggggoooppoog", "SGN": "ggggopppppog", "SIN": "oogggggooooo", "DEL": "oggppppppggo", "CPT": "gggooppooggg",
    "CMN": "oogggooogggo", "SYD": "gggggooogggg",
})
DAILY.update({"DUB": 220, "KEF": 260, "ATH": 150, "IST": 110, "LIM": 90, "SCL": 105, "EZE": 95, "SJO": 130, "PTY": 120,
              "SJU": 190, "PUJ": 160, "SGN": 70, "SIN": 170, "DEL": 70, "CPT": 90, "CMN": 80, "SYD": 210})


SEASON.update({
    "JTR": "ppooggooggop", "HER": "ppooggooggop", "SAL": "ggggopooppgg", "GUA": "ggggopooppgg", "BZE": "ggggopppppog",
    "SPU": "ppoogggggoop", "DBV": "ppoogggggoop", "PRG": "ppoggggggopp", "BUD": "ppoggggggopp", "VCE": "ppooggooggop",
    "NAP": "ooogggooggoo", "TBS": "ppogggooggop", "RAK": "oogggpppoggo", "TPE": "ooogoppppggg", "HKT": "ggggopppppgg",
    "CTG": "gggooooopppg", "PVR": "gggggoppppog", "OAX": "ggggoooooogg", "CUZ": "pppogggggoop", "AUA": "gggggggggoog",
})
DAILY.update({"JTR": 230, "HER": 130, "SAL": 90, "GUA": 80, "BZE": 140, "SPU": 140, "DBV": 190, "PRG": 100, "BUD": 100, "VCE": 200,
              "NAP": 140, "TBS": 70, "RAK": 80, "TPE": 110, "HKT": 75, "CTG": 95, "PVR": 150, "OAX": 80, "CUZ": 85, "AUA": 210})


def _easter(y):
    a, b, c = y % 19, y // 100, y % 100
    d, e = b // 4, b % 4
    f = (b + 8) // 25
    g = (b - f + 1) // 3
    h = (19 * a + b - d - g + 15) % 30
    i, k = c // 4, c % 4
    l = (32 + 2 * e + 2 * i - h - k) % 7
    m = (a + 11 * h + 22 * l) // 451
    mo, da = divmod(h + l - 7 * m + 114, 31)
    return date(y, mo, da + 1)


def _nth(y, mo, wd, n):
    """n-th weekday (Mon=0) of a month; n=-1 means the last one."""
    if n > 0:
        d = date(y, mo, 1)
        d += timedelta(days=(wd - d.weekday()) % 7 + 7 * (n - 1))
        return d
    d = date(y + (mo == 12), mo % 12 + 1, 1) - timedelta(days=1)
    return d - timedelta(days=(d.weekday() - wd) % 7)


def _holidays(y):
    """(date, name, is_monday_long_weekend). US holidays plus Easter."""
    return [
        (date(y, 1, 1), "New Year's", False), (_nth(y, 1, 0, 3), "MLK weekend", True),
        (_nth(y, 2, 0, 3), "Presidents' Day weekend", True), (_easter(y), "Easter", False),
        (_nth(y, 5, 0, -1), "Memorial Day weekend", True), (date(y, 6, 19), "Juneteenth", False),
        (date(y, 7, 4), "the 4th of July", False), (_nth(y, 9, 0, 1), "Labor Day weekend", True),
        (_nth(y, 10, 0, 2), "Columbus Day weekend", True), (date(y, 11, 11), "Veterans Day", False),
        (_nth(y, 11, 3, 4), "Thanksgiving", False), (date(y, 12, 25), "Christmas", False),
    ]


def holiday_tag(dep, ret, nn):
    for y in {dep.year, ret.year}:
        for dt, name, mon in _holidays(y):
            if dep - timedelta(days=1) <= dt <= ret + timedelta(days=1):
                if mon:
                    return f"Long weekend: {name.replace(' weekend', '')}" if nn <= 5 else f"Over {name.replace(' weekend', '')}"
                return f"Over {name}"
    return None


# Festivals and car events that usually fall in these windows. Dates move a little every year, so the page says "usually".
# (airport codes, start month/day, end month/day, label, kind)  kind: fest or car
EVENTS = [
    (("TYO",), (3, 22, 4, 8), "Cherry blossoms (usually late Mar to early Apr)", "fest"),
    (("TYO",), (1, 8, 1, 14), "Tokyo Auto Salon (usually mid-Jan)", "car"),
    (("KIX",), (3, 25, 4, 10), "Cherry blossoms (usually late Mar to early Apr)", "fest"),
    (("KIX",), (7, 1, 7, 31), "Gion Matsuri in Kyoto (July)", "fest"),
    (("KIX",), (11, 15, 12, 5), "Fall leaves in Kyoto (usually late Nov)", "fest"),
    (("ICN",), (3, 30, 4, 12), "Cherry blossoms (usually early Apr)", "fest"),
    (("ICN",), (10, 20, 11, 10), "Fall colors (usually late Oct)", "fest"),
    (("BKK",), (4, 12, 4, 16), "Songkran water festival (Apr 13 to 15)", "fest"),
    (("BKK",), (11, 1, 11, 30), "Loy Krathong lantern festival (usually Nov)", "fest"),
    (("MEX",), (10, 28, 11, 2), "Day of the Dead (Nov 1 and 2)", "fest"),
    (("MEX",), (9, 14, 9, 16), "Independence Day celebrations (Sep 15 and 16)", "fest"),
    (("MEX",), (10, 22, 11, 3), "Mexican Grand Prix (usually late Oct)", "car"),
    (("GDL",), (8, 25, 9, 7), "International Mariachi Festival (usually late Aug)", "fest"),
    (("GDL",), (11, 28, 12, 6), "Guadalajara Book Fair (usually late Nov)", "fest"),
    (("GDL", "MEX"), (12, 16, 12, 24), "Las Posadas Christmas season", "fest"),
    (("SJD",), (12, 15, 12, 31), "Whale season starts (Dec to Apr)", "fest"),
    (("SJD",), (1, 1, 4, 15), "Whale season (Dec to Apr)", "fest"),
    (("MDE",), (8, 1, 8, 10), "Feria de las Flores (early Aug)", "fest"),
    (("MDE",), (12, 1, 12, 31), "Christmas lights season", "fest"),
    (("GIG",), (12, 30, 12, 31), "New Year's Eve on Copacabana", "fest"),
    (("LIS",), (6, 10, 6, 14), "Lisbon's June street festivals (Santo Antonio, June 12 and 13)", "fest"),
    (("LHR",), (6, 29, 7, 12), "Wimbledon (usually late June to mid-July)", "fest"),
    (("LHR",), (7, 9, 7, 13), "Goodwood Festival of Speed (usually mid-July)", "car"),
    (("LHR",), (7, 2, 7, 6), "British Grand Prix at Silverstone (usually early July)", "car"),
    (("LHR",), (8, 23, 8, 25), "Notting Hill Carnival (late Aug)", "fest"),
    (("LHR",), (11, 20, 12, 24), "Christmas market season", "fest"),
    (("CDG",), (7, 13, 7, 14), "Bastille Day (July 14)", "fest"),
    (("CDG",), (6, 20, 6, 21), "Fete de la Musique (June 21)", "fest"),
    (("MAD",), (5, 8, 5, 15), "San Isidro festival (mid-May)", "fest"),
    (("MAD",), (7, 1, 7, 5), "Madrid Pride (early July)", "fest"),
    (("BCN",), (9, 18, 9, 25), "La Merce festival (usually late Sep)", "fest"),
    (("BCN",), (6, 23, 6, 24), "Sant Joan bonfire night (June 23)", "fest"),
    (("FCO",), (4, 20, 4, 22), "Rome's birthday (Apr 21)", "fest"),
    (("AMS",), (3, 20, 5, 10), "Tulip season (late Mar to early May)", "fest"),
    (("AMS",), (4, 25, 4, 27), "King's Day (Apr 27)", "fest"),
    (("AMS",), (10, 14, 10, 26), "Amsterdam Dance Event (usually mid to late Oct)", "fest"),
    (("VNO",), (3, 1, 3, 8), "Kaziukas craft fair (early March)", "fest"),
    (("RIX", "TLL", "VNO"), (11, 25, 12, 31), "Christmas market season", "fest"),
    (("TLL",), (1, 1, 1, 6), "Christmas market season", "fest"),
    (("KIV",), (10, 1, 10, 12), "National Wine Day (early Oct)", "fest"),
    (("RUH",), (10, 15, 12, 31), "Riyadh Season entertainment festival (Oct to Mar)", "fest"),
    (("RUH",), (1, 1, 3, 15), "Riyadh Season entertainment festival (Oct to Mar)", "fest"),
    (("LAS",), (1, 6, 1, 10), "CES tech show (early Jan)", "fest"),
    (("LAS",), (12, 3, 12, 13), "National Finals Rodeo (early Dec)", "fest"),
    (("LAS",), (11, 2, 11, 8), "SEMA car show (usually first week of Nov)", "car"),
    (("LAS",), (11, 17, 11, 23), "Las Vegas Grand Prix (usually mid to late Nov)", "car"),
    (("LAX",), (11, 20, 11, 30), "LA Auto Show (usually late Nov)", "car"),
    (("LAX",), (4, 9, 4, 20), "Coachella (mid-April, about 2.5 hours from LA)", "fest"),
    (("SAN",), (7, 22, 7, 27), "Comic-Con (late July)", "fest"),
    (("PHX",), (1, 12, 1, 26), "Barrett-Jackson car auction in Scottsdale (mid to late Jan)", "car"),
    (("PHX",), (2, 2, 2, 9), "Phoenix Open golf (early Feb)", "fest"),
    (("PHX",), (2, 20, 3, 25), "MLB spring training (late Feb to Mar)", "fest"),
    (("DEN",), (1, 9, 1, 25), "National Western Stock Show (Jan)", "fest"),
    (("DEN",), (9, 17, 9, 27), "Great American Beer Festival (usually late Sep)", "fest"),
    (("SFO",), (8, 5, 8, 11), "Outside Lands music festival (early Aug)", "fest"),
    (("PDX",), (5, 28, 6, 14), "Portland Rose Festival (late May to mid-June)", "fest"),
    (("ORD",), (7, 28, 8, 3), "Lollapalooza (usually late July to early Aug)", "fest"),
    (("ORD",), (2, 6, 2, 16), "Chicago Auto Show (mid-Feb)", "car"),
    (("ORD",), (3, 14, 3, 17), "Chicago River dyed green (St. Patrick's weekend)", "fest"),
    (("DFW",), (9, 25, 10, 19), "State Fair of Texas (late Sep to mid-Oct)", "fest"),
    (("IAH",), (3, 2, 3, 22), "Houston Livestock Show and Rodeo (March)", "fest"),
    (("IAH",), (4, 10, 4, 20), "Houston Art Car Parade (usually mid-April)", "car"),
    (("ATL",), (8, 31, 9, 8), "Dragon Con (Labor Day weekend)", "fest"),
    (("JFK",), (8, 24, 9, 13), "US Open tennis (late Aug to mid-Sep)", "fest"),
    (("JFK",), (10, 30, 11, 2), "NYC Marathon (first Sunday of Nov)", "fest"),
    (("JFK",), (11, 28, 12, 31), "Holiday lights and windows", "fest"),
    (("BOS",), (4, 16, 4, 21), "Boston Marathon (third Monday of April)", "fest"),
    (("MCO",), (2, 12, 2, 16), "Daytona 500 (mid-Feb, about 1 hour away)", "car"),
    (("MIA",), (4, 30, 5, 4), "Miami Grand Prix (usually early May)", "car"),
    (("MIA",), (12, 3, 12, 8), "Art Basel Miami Beach (early Dec)", "fest"),
    (("MIA",), (3, 24, 3, 30), "Ultra Music Festival (late March)", "fest"),
    (("HNL",), (11, 15, 12, 31), "North Shore big-wave surf season (Nov to Feb)", "fest"),
    (("HNL",), (1, 1, 2, 28), "North Shore big-wave surf season (Nov to Feb)", "fest"),
    (("HNL",), (12, 10, 12, 14), "Honolulu Marathon (second Sunday of Dec)", "fest"),
    (("OGG", "HNL"), (12, 15, 12, 31), "Humpback whale season (Dec to Apr)", "fest"),
    (("OGG", "HNL"), (1, 1, 4, 15), "Humpback whale season (Dec to Apr)", "fest"),
]


EVENTS.extend([
    (("KEF",), (9, 15, 12, 31), "Northern lights season (Sep to Mar)", "fest"),
    (("KEF",), (1, 1, 4, 5), "Northern lights season (Sep to Mar)", "fest"),
    (("DUB",), (3, 15, 3, 18), "St. Patrick's Day (Mar 17)", "fest"),
    (("SYD",), (5, 25, 6, 15), "Vivid Sydney light festival (usually late May to mid-June)", "fest"),
    (("SYD",), (12, 30, 12, 31), "New Year's Eve fireworks over the harbour", "fest"),
    (("SIN",), (9, 15, 10, 15), "Singapore Grand Prix (usually late Sep or Oct)", "car"),
])


EVENTS.extend([
    (("VCE",), (1, 25, 2, 25), "Carnival of Venice (usually February)", "fest"),
    (("OAX",), (10, 28, 11, 2), "Day of the Dead (Nov 1 and 2)", "fest"),
    (("OAX",), (7, 20, 7, 31), "Guelaguetza festival (usually late July)", "fest"),
    (("CUZ",), (6, 22, 6, 25), "Inti Raymi sun festival (June 24)", "fest"),
    (("PVR",), (12, 1, 3, 31), "Whale season (Dec to Mar)", "fest"),
    (("HKT",), (4, 12, 4, 16), "Songkran water festival (Apr 13 to 15)", "fest"),
    (("PRG", "BUD"), (11, 28, 12, 31), "Christmas market season", "fest"),
])


def event_tags(code, dep, ret):
    out, seen = [], set()
    for codes, (m1, d1, m2, d2), label, kind in EVENTS:
        if code not in codes:
            continue
        for y in (dep.year - 1, dep.year, ret.year):
            s = date(y, m1, d1)
            e = date(y + (1 if (m2, d2) < (m1, d1) else 0), m2, d2)
            if s <= ret and e >= dep and label not in seen:
                seen.add(label)
                out.append([label, kind])
                break
    if code == "GIG":  # Rio Carnival moves with Easter
        for y in (dep.year, ret.year):
            tue = _easter(y) - timedelta(days=47)
            if tue - timedelta(days=4) <= ret and tue + timedelta(days=1) >= dep:
                out.append(["Rio Carnival (the days before Ash Wednesday)", "fest"])
                break
    return out


def trip_extras(code, dep, ret, nn, price):
    tags = []
    mid = dep + timedelta(days=nn // 2)
    s = SEASON.get(code)
    if s:
        k = s[mid.month - 1]
        tags.append([WX[k], "wx" + k])
    h = holiday_tag(dep, ret, nn)
    if h:
        tags.append([h, "hol"])
    for t in event_tags(code, dep, ret)[:2]:
        tags.append([t[0], "ev" if t[1] == "fest" else "car"])
    daily = DAILY.get(code, 150)
    est = round(price + max(nn, 2) * daily) if nn else None
    return tags, est, daily




def deal_json(con, cfg, d, rank):
    spec = d.get("watch")
    nonstop = d["stops"] == 0
    nights, nn = "", 0
    if d["ret"]:
        nn = (date.fromisoformat(d["ret"]) - date.fromisoformat(d["depart"])).days
        nights = f"{nn} nights"
    chips = []
    if spec:
        chips.append(["Watching", "watch"])
        if spec.get("target"):
            chips.append([f"Target ${float(spec['target']):.0f}", ""])
    if d.get("trk"):
        chips.append([(cfg.get("trip") or {}).get("name", "Tracked"), "watch"])
    if nonstop:
        chips.append(["Nonstop", "ns"])
    else:
        ids = [v for v in (d.get("via") or "").split(",") if v]
        city = LAYOVER_NAMES.get(ids[0], ids[0]) if len(ids) == 1 else None
        label = f"{d['stops']} stop{'s' if d['stops'] > 1 else ''}" + (f" in {city}" if city else "")
        chips.append([label, "via" if d.get("cool") else "st"])
    if d["hours"]:
        chips.append([f"{nice_duration(d['hours'])} each way", ""])
    if d.get("slow"):
        chips.append(["Longer route, great price", "st"])
    chips.append([str(d["airline"]), ""])
    if d["pct"] >= 30:
        chips.append([f"{d['pct']:.0f}% below usual", "wow"])
    elif d["pct"] > 0:
        chips.append([f"{d['pct']:.0f}% below usual", "deal"])
    else:
        chips.append(["Regular price", "ok"])
    info = DEST.get(d["dest"], {})
    if info.get("dream") and not spec:
        chips.append(["Dream list", "dream"])
    hist = price_history(con, d)
    trend = None
    if len(hist) >= 2:
        diff = hist[-1] - hist[0]
        trend = dict(h=hist, c="down" if diff < 0 else "up" if diff > 0 else "flat",
                     w=f"down ${-diff:.0f}" if diff < 0 else f"up ${diff:.0f}" if diff > 0 else "flat",
                     rest=f"since first seen (${hist[0]:.0f} → ${hist[-1]:.0f})")
    elif d.get("prev") and d["price"] < d["prev"]:
        trend = dict(h=[d["prev"], d["price"]], c="down", w=f"down ${d['prev'] - d['price']:.0f}", rest="from last check")
    why = f"vs {d['why']}" if d["pct"] > 0 else ""
    tags, est, daily = [], None, 0
    if d["ret"]:
        tags, est, daily = trip_extras(d["dest"], date.fromisoformat(d["depart"]), date.fromisoformat(d["ret"]), nn, d["price"])
    return dict(
        tags=tags, est=est, daily=daily, biz=biz_for(con, d), flex=flex_for(con, d),
        key=f"{d['dest']}|{d['depart']}|{d['ret']}", dest=d["dest"], rank=rank, price=round(d["price"]),
        rt=bool(d["ret"]), dates=nice_dates(d["depart"], d["ret"]).replace(" (one-way)", ""), nights=nights,
        ns=nonstop, hrsn=d["hours"] or 0, chips=chips, trend=trend,
        win=window_text(con, d["first_seen"], d["last_seen"]), seen=f"Last checked {ago(d['last_seen'])} {why}".strip(),
        url=gflights_url(cfg["origin"], d["dest"], d["depart"], d["ret"]),
        dep=date.fromisoformat(d["depart"]).toordinal(),
        good=d["pct"] >= cfg["alerts"]["min_percent_below_typical"] * 0.8, wow=d["pct"] >= 30, watch=bool(spec), trk=bool(d.get("trk")),
        nn=nn, lay=bool(d.get("lay")), via=bool(d.get("cool")))


# ---------- locals' picks: places residents and local food writers point to ----------
# Compiled Dec 2026 from published local guides (see LOCAL_SRC). Paraphrased, not quoted. Hours and prices change, so the page says to confirm.
def P(n, a, o, w, s, u=""):
    return dict(n=n, a=a, o=o, w=w, s=s, u=u)

LOCALS = {
    "LAS": dict(city="Las Vegas, NV", picks=[
        P("Esther's Kitchen", "Arts District", "Handmade pasta and pizza", "Many locals call it the best restaurant in town. Modern Italian from Chef James Trees.", ["AAA", "Greystar", "Islands"]),
        P("Lotus of Siam", "East Sahara strip mall", "Thai dishes", "A strip-mall Thai place often named among the best Thai restaurants in the country.", ["Visit Las Vegas", "Greystar", "All American Atlas"]),
        P("Tacos El Gordo", "Off the Strip", "Al pastor, shaved from the spit with pineapple", "The tacos locals name first.", ["Visit Las Vegas"]),
        P("Herbs & Rye", "Off the Strip", "A good steak and a cocktail", "A hangout for chefs who cook on the Strip.", ["Visit Las Vegas"]),
        P("Sparrow + Wolf", "Spring Mountain Rd (Chinatown)", "Chef's seasonal menu", "On nearly every off-Strip list for being consistently good.", ["Las Vegas Review-Journal", "Greystar"], "https://sparrowandwolflv.com"),
    ], note="Locals say the best food in Vegas is off the Strip, where parking is free and waits are short.",
       src=[("AAA", "https://mwg.aaa.com/via/eat-drink/best-restaurants-las-vegas"), ("Visit Las Vegas", "https://www.visitlasvegas.com/experience/post/eat-off-vegas-strip/"), ("Greystar", "https://www.greystar.com/blog/2026/10/27/best-restaurants-off-the-strip-las-vegas")]),

    "LAX": dict(city="Los Angeles, CA", picks=[
        P("Burritos La Palma", "Olympic Blvd", "Zacatecan-style birria, chicharron or chile verde burrito", "Handmade flour tortillas and a secret family salsa for almost 50 years.", ["Cathay Pacific local's guide"]),
        P("Langer's Deli", "Across from MacArthur Park", "The #19 hot pastrami on double-baked rye", "Open since 1947 and still an LA institution.", ["Cathay Pacific local's guide"]),
        P("Luv2Eat", "Sunset Blvd strip mall", "Thai dishes", "Hidden in a strip mall, a Michelin Guide pick since 2019.", ["Cathay Pacific local's guide"]),
        P("Guelaguetza", "Koreatown", "Oaxacan moles", "A long-running Oaxacan spot loved for complex moles.", ["OpenTable"]),
        P("Poppy + Rose", "Downtown", "Buttermilk chicken and waffles, or biscuits (brunch)", "Locals know brunch is the time to go.", ["OpenTable"]),
        P("Nijiya Market", "Sawtelle", "Pre-sliced fish, pickles, mochi and red bean cakes", "A Japanese market a local chef calls a hidden gem.", ["Tasting Table"], "https://nijiya.com"),
    ], note="LA's best food is often in strip malls and family counters, spread across neighborhoods.",
       src=[("Cathay Pacific", "https://www.cathaypacific.com/cx/en_HK/inspiration/dining/best-places-to-eat-los-angeles.html"), ("Time Out", "https://www.timeout.com/los-angeles/restaurants/best-hidden-gem-restaurants-in-los-angeles"), ("Tasting Table", "https://www.tastingtable.com/2015071/best-hidden-gem-restaurants-los-angeles")]),

    "SAN": dict(city="San Diego, CA", picks=[
        P("Fish Guts", "Barrio Logan", "Fish tacos", "A tiny place opened in 2023 that wins best-fish-taco votes by word of mouth.", ["San Diego Magazine"]),
        P("Oscar's Mexican Seafood", "Turquoise St", "Fish tacos and ceviche", "A local fish-taco favorite.", ["The Blonde Abroad"]),
        P("Lola 55 Tacos & Cocktails", "Downtown", "Fish tacos", "Recommended by San Diego locals and food experts.", ["USA Today"]),
        P("Hidden Fish", "Convoy St strip mall", "Seasonal omakase", "A 13-seat omakase counter in a strip mall most visitors skip.", ["MapQuest", "Emerald Palate"]),
        P("Pomegranate", "Hillcrest / El Cajon Blvd", "Russian-Georgian dishes", "A hidden gem few people talk about.", ["Emerald Palate", "Moms Koop"]),
    ], note="Try a California burrito, the one with fries inside. It was born here.",
       src=[("National Geographic", "https://www.nationalgeographic.com/travel/article/best-restaurants-san-diego-california"), ("San Diego Magazine", "https://sandiegomagazine.com/features/hidden-gem-san-diego-restaurants/"), ("Emerald Palate", "https://emeraldpalate.com/?p=26668")]),

    "PHX": dict(city="Phoenix, AZ", picks=[
        P("Pizzeria Bianco", "Downtown", "Wood-fired pizza", "A longtime Phoenix resident's favorite for over a decade.", ["Insider (local writer)"]),
        P("Glai Baan", "Phoenix", "Thai dishes", "A James Beard semifinalist and a USA Today 2024 restaurant of the year.", ["Visit Phoenix"]),
        P("Dick's Hideaway", "Central Phoenix", "Steak, fresh tortillas and Mexican plates", "A dimly lit hidden gem with an unassuming front.", ["Travel Lemming"]),
        P("Tacos Chiwas", "Phoenix", "Tacos", "Highlighted by Visit Phoenix as an eat-like-a-local stop.", ["Visit Phoenix"]),
        P("Steak 44", "Central Phoenix", "Steakhouse cuts", "A splurge a local says is worth it.", ["Insider (local writer)"]),
    ], note="South Phoenix is known for homestyle Mexican breakfasts and hidden strip-mall spots.",
       src=[("Visit Phoenix", "https://www.visitphoenix.com/stories/post/eat-like-a-local-in-phoenix/"), ("Phoenix New Times", "https://www.phoenixnewtimes.com/?p=40581381"), ("Phoenix Magazine", "https://www.phoenixmag.com/2025/12/25/hole-in-the-wall-wonders")]),

    "SEA": dict(city="Seattle, WA", picks=[
        P("Kathmandu MoMoCha", "Pike Pl", "Momo dumplings and handmade noodles", "A Nepalese spot a local writer calls the best momo in the city.", ["Tasting Table"]),
        P("MedMix Jackson", "Central District", "Falafel", "Family-run and a favorite with locals.", ["Tasting Table"]),
        P("Dick's Drive-In", "Citywide", "A deluxe burger", "Open since 1954, with a memory for nearly every Seattleite.", ["Spotted by Locals", "Food Network"]),
        P("Delancey", "Ballard", "Neighborhood pizza", "A cozy local favorite in Ballard.", ["Spotted by Locals", "Fodor's"]),
        P("Maneki", "Chinatown-International District", "Japanese comfort dishes", "The oldest Japanese restaurant in Seattle.", ["Fodor's"]),
    ], note="Seattle has some of the best Asian food in the country, much of it in small neighborhood spots.",
       src=[("Tasting Table", "https://www.tastingtable.com/2114185/best-hole-in-the-wall-restaurants-seattle-local"), ("Spotted by Locals", "https://www.spottedbylocals.com/seattle/restaurants-seattle-2/"), ("Fodor's", "https://www.fodors.com/world/north-america/usa/washington/seattle/restaurants/page-4")]),

    "DEN": dict(city="Denver, CO", picks=[
        P("Biker Jim's Gourmet Dogs", "Downtown", "Elk-jalapeno cheddar dog with caramelized onions", "A long-time local favorite.", ["Hotels.com"]),
        P("Pete's Kitchen", "Colfax", "Big diner platters", "Family-owned and loved for generous plates at a fair price.", ["Hotels.com"]),
        P("Cherry Cricket", "Cherry Creek and Ballpark", "A burger built your way", "A Denver burger-and-beer classic.", ["Hotels.com", "All American Atlas"]),
        P("Kiké's", "Denver", "Birria with consome for dipping", "Started as a food truck in 2020 and became a local favorite.", ["5280"]),
        P("El Taco de Mexico", "Denver", "Pork burrito smothered in green chile", "A local favorite for green chile.", ["Hotels.com"]),
        P("Blue Pan Pizza", "Denver", "Detroit-style pizza", "Small, regulars-only and known for its pizza.", ["Only In Your State"]),
    ], note="Denver's oldest restaurant, the Buckhorn Exchange, has served steak since 1893.",
       src=[("Hotels.com", "https://nz.hotels.com/see/go/usa/best-local-restaurants-denver"), ("5280", "https://5280.com/best-restaurants-denver-2024/"), ("All American Atlas", "https://www.allamericanatlas.com/?p=55823")]),

    "IAH": dict(city="Houston, TX", picks=[
        P("The Breakfast Klub", "Midtown", "Fried chicken and catfish with grits", "People line up around the block; open since 2001.", ["Lonely Planet", "OpenTable"]),
        P("Burns Original BBQ", "Acres Homes", "East Texas style smoked pork", "The local go-to for pork smoked low and slow.", ["Atlas Obscura"]),
        P("Rakkan", "Houston", "Ramen", "Reviewers call it a hidden gem for the best ramen in town.", ["Islands / Tasting Table"]),
        P("Tacos A Go Go", "Houston", "Breakfast tacos", "A breakfast habit for residents in the know.", ["Hotels.com"]),
        P("Central Texas Style BBQ", "Greater Houston", "Barbecue", "Locals say it is worth seeking out.", ["Islands / Tasting Table"]),
    ], note="Strip malls hold some of Houston's best immigrant food, from Vietnamese to West African.",
       src=[("Atlas Obscura", "https://atlasobscura.com/articles/where-to-eat-houston-texas"), ("Lonely Planet", "https://www.lonelyplanet.com/articles/what-to-eat-and-drink-in-houston"), ("OpenTable", "https://www.opentable.com/blog/?p=57670")]),

    "TYO": dict(city="Tokyo, Japan", picks=[
        P("Maisen", "Omotesando", "Tonkatsu set: breaded pork cutlet with cabbage, miso soup and rice", "A long line that moves fast.", ["Fodor's"]),
        P("Kichijojikko Izakaya Toriton", "Kichijoji", "Grilled chicken and pork skewers with beer or sake", "Popular with locals at reasonable prices. Friday night is lively.", ["Hotels.com"]),
        P("Tsujita Tsukemen Ramen", "Iidabashi", "Tsukemen: noodles you dip in a thick broth", "Steady crowds and a wait for a seat.", ["Hotels.com"]),
        P("Kushiwakamaru", "Tokyo", "Yakitori with a beer", "Locals and visitors shoulder to shoulder.", ["The Infatuation"]),
        P("Rengatei", "Ginza", "Tonkatsu and omelet rice", "A century-old restaurant credited with the invention of tonkatsu.", ["Hotels.com"]),
        P("Ginza Kyubey", "Ginza", "Sushi, or the chef's course", "Prices are reasonable for what it is. Closed Sun and Mon.", ["Hotels.com"]),
    ], note="Check the Tabelog site: a score over 4 usually means excellent. Lunch often costs half of dinner.",
       src=[("Hotels.com", "https://www.hotels.com/go/japan/jp-best-tokyo-restaurants"), ("Fodor's", "https://www.fodors.com/world/asia/japan/tokyo/experiences/news/photos/the-25-best-restaurants-in-tokyo-japan"), ("The Infatuation", "https://www.theinfatuation.com/tokyo/guides/best-tokyo-restaurants")]),

    "MEX": dict(city="Mexico City, Mexico", picks=[
        P("Taquería Los Cocuyos", "Centro", "Tacos from the bubbling cauldron, including eye tacos", "Michelin lists it among the best taquerias. Best late at night.", ["Michelin Guide", "Hotels.com", "Fodor's"]),
        P("El Bajío", "Several locations", "Carnitas and grandma's flan", "Locals return for daily-made Michoacán carnitas.", ["Lonely Planet"]),
        P("El Turix", "Polanco", "Pulled pork tacos", "Expect a queue.", ["National Geographic"]),
        P("Los Parados", "Roma", "Grilled meat tacos", "Named for the best grilled-meat tacos in town.", ["Hotels.com"]),
        P("La Reina de la Roma", "Roma", "Carnitas. Ask for maciza if you want lean.", "A carnitas favorite in the neighborhood.", ["Hotels.com"]),
        P("Los Especiales", "Centro", "Tacos de canasta: soft basket tacos", "Dirt cheap and local.", ["Hotels.com"]),
    ], note="Fondas are small home-style restaurants. At lunch they serve a comida corrida: soup, rice, a main and dessert.",
       src=[("Michelin Guide", "https://guide.michelin.com/us/en/best-of/the-best-taquerias-in-mexico-city"), ("Hotels.com", "https://www.hotels.com/go/mexico/food-guide-mexico-city"), ("Lonely Planet", "https://www.lonelyplanet.com/articles/best-mexican-restaurants-mexico-city")]),

    "GDL": dict(city="Guadalajara, Mexico", picks=[
        P("Birriería Las Nueve Esquinas", "Downtown", "Birria: goat or lamb stew", "A well-known downtown stop for traditional birria.", ["Fodor's", "Hotels.com"]),
        P("Karne Garibaldi", "Santa Tere", "Carne en su jugo: beef in its own broth", "The place locals most love to recommend.", ["Culture Trip", "Fodor's"]),
        P("La Chata", "Downtown", "Torta ahogada, pozole and the platillo jalisciense", "Hefty home-style plates for 80 years. It fills up at lunch.", ["Hotels.com", "Lonely Planet", "Culture Trip"]),
        P("Tortas Toño", "Guadalajara", "Torta ahogada", "Local tips call it a must for this sandwich.", ["Airbnb local tips"]),
        P("Ponte Trucha Negro", "Guadalajara", "Seafood", "Draws locals and visitors in the know.", ["Mexico News Daily"]),
    ], note="Torta ahogada is pork in salty birote bread, 'drowned' in a tomato sauce. Ask for mild if you're not used to heat.",
       src=[("Culture Trip", "https://theculturetrip.com/articles/the-8-best-traditional-mexican-restaurants-in-guadalajara"), ("Fodor's", "https://fodors.fodors.com/world/mexico-and-central-america/mexico/guadalajara/experiences/news/14-things-to-eat-and-drink-in-guadalajara-mexico"), ("Mexico News Daily", "https://mexiconewsdaily.com/lifestyle/food/dining-guide-to-guadalajara-2026-world-cup/")]),

    "MTY": dict(city="Monterrey, Mexico", picks=[
        P("El Rey del Cabrito", "Centro", "Cabrito: kid goat slow-roasted over charcoal", "Built around Monterrey's signature dish.", ["Hotels.com"]),
        P("El Gran Pastor", "Monterrey", "Cabrito", "Locals have eaten here for over 50 years.", ["Marriott Traveler"]),
        P("Gran San Carlos", "Monterrey", "Charcoal-roasted cuts, cabrito al pastor, frijoles con veneno", "Roasted meat over charcoal for about 40 years.", ["Marriott Traveler"]),
        P("Taquería Orinoco", "Monterrey", "Tacos", "Tops one local-restaurant list.", ["Hotels.com"]),
        P("Fonda El Limoncito", "Barrio Antiguo", "Home-style fonda plates", "A neighborhood fonda in the old town.", ["Hotels.com"]),
    ], note="For breakfast, ask for machaca. Regiomontanos grill carne asada very often.",
       src=[("Hotels.com", "https://www.hoteles.com/go/mexico/best-local-restaurants-monterrey"), ("Marriott Traveler", "https://traveler.marriott.com/?p=26736"), ("Marriott Traveler food guide", "https://traveler.marriott.com/monterrey/monterrey-mexican-food/")]),

    "BOG": dict(city="Bogota, Colombia", picks=[
        P("Plaza de mercado La Perseverancia", "La Perseverancia", "Ajiaco: chicken, potato and corn soup", "A historic market known for its ajiaco stalls.", ["InsideHook"]),
        P("Paloquemao Market", "Paloquemao", "Market street food", "A busy market with many food stalls.", ["Culture Trip"]),
        P("Las Cazuelas de la Abuela", "Bogota", "Ajiaco, bandeja paisa, cazuela montanera", "Wide menu of Colombian classics.", ["Will Fly for Food"]),
        P("Doña Elvira", "Bogota", "Traditional Colombian recipes", "Over 80 years of experience, a real local find.", ["Culture Trip"]),
        P("El Envigadeño", "Bogota", "Bandeja paisa", "Named as a place for a bandeja paisa brunch.", ["Marriott Traveler"]),
    ], note="Try chocolate santafereño: hot chocolate that locals eat with cheese.",
       src=[("Bogota city site: ajiaco markets", "https://bogota.gov.co/node/269559"), ("Will Fly for Food", "https://www.willflyforfood.net/bogota-restaurants/"), ("InsideHook", "https://www.insidehook.com/travel/top-foods-eat-bogota-colombia")]),

    "LIS": dict(city="Lisbon, Portugal", picks=[
        P("Ramiro", "Lisbon", "Seafood", "Named best seafood in one local-focused guide.", ["Olive Magazine"]),
        P("O Zé da Mouraria", "Mouraria", "Hearty lunch plates", "Called one of the city's best tascas.", ["Fodor's"]),
        P("Maçã Verde", "Alfama", "Inexpensive Portuguese plates", "Authentic and cheap, one of Alfama's best tascas.", ["LisbonLisboaPortugal.com"]),
        P("Tasca da Esquina", "Campo de Ourique", "Modern tasca cooking", "A chef-run tasca, like a gastropub.", ["Spotted by Locals"]),
        P("A Ginjinha", "Rossio", "A shot of ginja cherry liquor", "A classic local drink stop.", ["Olive Magazine"]),
    ], note="A tasca is a no-frills, working-class restaurant. Lunch is the best time.",
       src=[("Afar: Lisbon's tascas", "https://www.afar.com/travel-tips/lisbons-best-tascas"), ("Fodor's", "https://cdn.fodors.com/world/europe/portugal/lisbon/restaurants/page-7"), ("Olive Magazine", "https://www.olivemagazine.com/travel/europe/lisbon-portugal-best-places-to-eat-drink-on-a-budget")]),

    "ICN": dict(city="Seoul, South Korea", picks=[
        P("Tosokchon", "Seoul", "Samgyetang: whole chicken ginseng soup", "A signature chicken soup, usually eaten in summer.", ["Hotels.com"]),
        P("Imun Seolleongtang", "Seoul", "Seolleongtang: milky beef bone soup", "One of the oldest restaurants in the city, open since 1907.", ["Culture Trip"]),
        P("Jokbal Alley", "Jangchung-dong", "Jokbal: spicy pig trotters", "A whole street of pig trotter restaurants.", ["Hotels.com"]),
        P("Na Jung-soon Halmae Jjukkumi", "Seoul", "Jjukkumi: spicy baby octopus, with soju or beer", "The 35-year-old original.", ["Fodor's", "SCMP"]),
        P("Buchon Yukhoe", "Dongdaemun", "Raw beef bibimbap", "Sixty years of craft.", ["Trip.com"]),
    ], note="Many Korean dishes are made to share, so solo diners may need to order two portions.",
       src=[("Hotels.com", "https://www.hotels.com/go/south-korea/great-seoul-local-restaurants"), ("Culture Trip", "https://theculturetrip.com/asia/south-korea/articles/10-restaurants-in-seoul-that-locals-love"), ("SCMP", "https://amp.scmp.com/magazines/style/leisure/article/3040889/7-top-places-eat-local-seoul-try-stand-bbq-and-korean")]),

    "BKK": dict(city="Bangkok, Thailand", picks=[
        P("Thipsamai Pad Thai", "Old Town", "Pad thai", "Tops one local-restaurant list.", ["Hotels.com"]),
        P("Raan Jay Fai", "Old Town", "Crab omelet", "A street-food stall with a Michelin star. Expect a long queue.", ["Hotels.com", "Time Out"]),
        P("Jeh O Chula", "MBK Center", "Tom yum mama noodles", "A tom yum noodle favorite.", ["Klook"]),
        P("Lek Seafood", "Silom", "Seafood", "A corner spot under the Chong Nonsi BTS station, less touristy than the famous Chinatown seafood places.", ["Hotels.com", "Lady Iron Chef"]),
        P("Krua Apsorn", "Bangkok", "Traditional Thai dishes", "Simple, cheap, and mostly visited by locals.", ["Lady Iron Chef"]),
        P("Krohk Mai Thai-Lao", "Bangkok", "Isaan food", "A chef's pick for pure local Isaan cooking.", ["Gourmet Traveller"]),
    ], note="Locals usually pick open-front shophouse restaurants with a short menu of one specialty.",
       src=[("Hotels.com", "https://www.hotels.com/go/thailand/best-bangkok-local-restaurants"), ("Time Out", "https://www.timeout.com/hong-kong/travel/the-best-bangkok-street-food-stalls"), ("Olive Magazine", "https://release.olivemagazine.com/travel/asia/best-street-food-in-bangkok-10-places-loved-by-locals")]),
}
LOCALS_CHECKED = "Dec 2026"



def picks_json(code):
    x = LOCALS.get(code)
    if not x:
        return None
    return dict(city=x['city'], note=x.get('note', ''), list=x['picks'], src=x['src'], checked=LOCALS_CHECKED)


def dest_json(code, origin="SLC"):
    info = DEST.get(code, {})
    name = place(code)
    short, _, sub = name.partition(", ")
    return dict(short=short, sub=sub or region_of(code), region=region_of(code), lat=info.get("lat"), lon=info.get("lon"),
                dream=bool(info.get("dream")), vibes=info.get("vibes", []), tips=info.get("tips", []), guide=GUIDE.get(code), more=COUNTRY.get(sub), picks=picks_json(code), wiki=info.get("wiki", ""),
                url=f"https://www.google.com/travel/flights?q=Flights%20to%20{code}%20from%20{origin}")


def build_report(con, cfg):
    all_deals = live_deals(con, cfg)
    watched = watch_rows(con, cfg)
    tracked = trip_rows(con, cfg)
    watched_keys = {(w["dest"], w["depart"], w["ret"]) for w in watched + tracked}
    # keep the list varied: at most N cards per destination
    seen, deals = {}, []
    for d in all_deals:
        if (d["dest"], d["depart"], d["ret"]) in watched_keys:
            continue
        seen[d["dest"]] = seen.get(d["dest"], 0) + 1
        if seen[d["dest"]] <= cfg["page_per_dest"]:
            deals.append(d)
    deals = deals[:cfg["page_limit"]]
    items = [deal_json(con, cfg, w, -300 + i) for i, w in enumerate(tracked)]
    items += [deal_json(con, cfg, w, -100 + i) for i, w in enumerate(watched)]
    items += [deal_json(con, cfg, d, i) for i, d in enumerate(deals)]
    regions = sorted({region_of(d["dest"]) for d in deals + watched + tracked},
                     key=lambda r: REGION_ORDER.index(r) if r in REGION_ORDER else 99)
    n = con.execute("SELECT COUNT(*) FROM prices").fetchone()[0]
    stops = stopover_rows(con, cfg)
    today = date.today()
    have = {x["dest"] for x in items}
    pending = [c for c, i in DEST.items() if i.get("dream") and i.get("lat") is not None and c not in have]
    codes = have | {r["dest"] for r in stops} | set(pending) | {c for c, i in DEST.items() if i.get("lat") is not None}  # every place, so search finds it
    o = ORIGIN_COORDS.get(cfg["origin"], ORIGIN_COORDS["SLC"])
    data = dict(origin=dict(code=cfg["origin"], lat=o[0], lon=o[1]), deals=items, trip=trip_json(con, cfg),
                dests={c: dest_json(c, cfg["origin"]) for c in sorted(codes)}, pending=pending, layovers=[stopover_json(cfg, r) for r in stops])
    blob = json.dumps(data, ensure_ascii=False).replace("</", "<\\/").replace("<!--", "<\\!--")
    assets = zlib.decompress(base64.b64decode(GLOBE_B64)).decode("utf-8")
    assert "</script" not in assets.lower()
    page = (PAGE.replace("%%UPDATED%%", f"{today:%b} {today.day}, {today.year}").replace("%%N%%", str(n))
            .replace("%%REGIONS%%", "".join(f"<option>{html.escape(r)}</option>" for r in regions))
            .replace("%%MONTHS%%", month_table(all_deals))
            .replace("%%ASSETS%%", assets).replace("%%DATA%%", blob))
    (HERE / "deals.html").write_text(page, encoding="utf-8")
    print(f"\nWrote {HERE / 'deals.html'} ({len(items)} deals, {len(watched)} watched)")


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
