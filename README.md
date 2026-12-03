# SLC Flight Deal Finder

Samples random destinations and dates across your flexible window, stores prices in SQLite,
and flags fares well below what's normal for that route.

## Setup
```
pip install requests pyyaml
export SERPAPI_KEY=your_key      # free at serpapi.com (250 searches/month)
python finder.py run --mock      # try it without a key
python finder.py run             # real searches
python finder.py deals           # best deals in the terminal
python finder.py serve           # browse deals.html at http://localhost:8000/deals.html
```

## Run it daily
```
crontab -e
0 8 * * * cd /path/to/slc-flight-deals && SERPAPI_KEY=xxx python finder.py run
```

## Tuning
Edit `config.yaml`: destinations, date window, trip lengths, price caps, alert thresholds.
For phone alerts, set `ntfy_topic` and subscribe in the ntfy app.

## How scoring works
Each price is compared with the lower of (a) Google's "typical price range" midpoint and
(b) the median of your own history for that route (after 5+ samples). More runs means better baselines.

## Notes
- Amadeus Self-Service and Kiwi Tequila are shut down, hence SerpAPI's Google Flights data.
- Always confirm the fare on the airline or Google Flights before booking.

## Pings
Set `ntfy_topic` in config.yaml to a private made-up name, install the free ntfy app, and subscribe to that name.
Each ping shows the price, dates, and how long the deal has been around plus a rough estimate of how long it lasts.
Tapping it opens Google Flights. You get at most one ping per deal every 3 days.

## "How long do I have?"
The tool re-checks its best deals each run. After it has seen 5+ deals disappear, it uses their real median lifespan.
Until then it shows a rough guess (1-3 days). Treat it as a nudge, not a guarantee.

## Run it free in the cloud (GitHub)
1. New PUBLIC repo under your personal account, upload every file in this folder (including the hidden `.github` folder).
2. Settings > Secrets and variables > Actions > New secret: `SERPAPI_KEY` (your key) and `NTFY_TOPIC` (your private ntfy name).
3. Settings > Pages > Deploy from branch `main`, folder `/ (root)`. Your page will be at https://YOURNAME.github.io/REPO/
4. Actions tab > "Daily flight check" > Run workflow, to test it right away. After that it runs every morning.
