import sys, json; sys.path.insert(0, '.')
import requests

# Check what the raw Kalshi exchange has for these games
# Use our server's internal API or direct Kalshi search
# Let's try to hit the raw Kalshi markets endpoint

# First let's look at what KalshiMapper says
from backend.sports_bridge.kalshi_mapper import KalshiMapper
mapper = KalshiMapper()
print("SPORT_SERIES_MAP:", json.dumps(mapper.SPORT_SERIES_MAP, indent=2) if hasattr(mapper, 'SPORT_SERIES_MAP') else "N/A")

# Check all series tickers for NHL
tickers = mapper.get_series_tickers_for_sport_prop("NHL", "moneyline")
print(f"\nNHL moneyline series tickers: {tickers}")

tickers2 = mapper.get_series_tickers_for_sport_prop("NHL", "game")
print(f"NHL game series tickers: {tickers2}")

# Try the main API to search for more events
r = requests.get("http://localhost:8058/api/engine/sports/markets", 
                  params={"search": "PITMTL"}, timeout=10)
print(f"\nMarkets search PITMTL: status={r.status_code}")
if r.status_code == 200:
    data = r.json()
    print(json.dumps(data, indent=2)[:2000])

# Also try searching for specific tickers  
for ticker in ['KXNHLGAME-26OCT31PITMTL', 'KXNHLGAME-26OCT31TORVAN', 'KXNHLGAME-26OCT31PITMTL-MTL', 'KXNHLGAME-26OCT31PITMTL-PIT']:
    r = requests.get(f"http://localhost:8058/api/engine/sports/market/{ticker}", timeout=5)
    if r.status_code == 200:
        data = r.json()
        print(f"\n{ticker}: FOUND! {json.dumps(data, indent=2)[:500]}")
    else:
        print(f"\n{ticker}: {r.status_code} - not found")
