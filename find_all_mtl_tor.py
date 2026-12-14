import sys, json; sys.path.insert(0, '.')
import requests

# Try the Kalshi API through our server to get ALL events and search for MTL/TOR games
# First, let's use the sports events endpoint more broadly
r = requests.get("http://localhost:8058/api/engine/sports/events", params={"sport": "ALL"}, timeout=30)
data = r.json()
events = data if isinstance(data, list) else data.get('events', data.get('data', []))
print(f"Total ALL sport events from API: {len(events)}")

# Filter for anything with MTL, TOR, PIT, Montreal, Toronto, Leafs, Canadiens
keywords = ['MTL', 'TOR', 'PIT', 'PITMTL', 'TORVAN', 'montreal', 'toronto', 'canadiens', 'leafs', 'maple']
matching = []
for ev in events:
    ticker = str(ev.get('ticker', ev.get('event_ticker','')))
    title = str(ev.get('title',''))
    combined = (ticker + ' ' + title).upper()
    if any(kw.upper() in combined for kw in keywords):
        matching.append(ev)

print(f"\nMTL/TOR/PIT matching events: {len(matching)}")
for ev in matching:
    ticker = ev.get('ticker', ev.get('event_ticker','?'))
    title = ev.get('title','?')
    gt = ev.get('game_time','?')
    sport = ev.get('sport','?')
    yes_ask = ev.get('yes_ask', ev.get('yes_price', '?'))
    conf = ev.get('confidence', '?')
    print(f"  [{sport}] {ticker}")
    print(f"    title: {title}")
    print(f"    game_time: {gt} | yes_ask: {yes_ask} | conf: {conf}")
    print()

# Also check if there are specific market tickers for game winner
print("\n=== Searching for KXNHLGAME with OCT31 ===")
nhlgame = [ev for ev in events if 'KXNHLGAME' in str(ev.get('ticker','')) and 'OCT31' in str(ev.get('ticker',''))]
print(f"Found: {len(nhlgame)}")
for ev in nhlgame:
    print(f"  {ev.get('ticker','?')} | {ev.get('title','?')} | {ev.get('game_time','?')}")
