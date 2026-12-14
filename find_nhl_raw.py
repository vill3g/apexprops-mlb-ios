import sys; sys.path.insert(0, '.')
from backend.sports_bridge.kalshi_mapper import KalshiMapper

mapper = KalshiMapper()
methods = [x for x in dir(mapper) if not x.startswith('_')]
print("KalshiMapper methods:", methods)

# Try to get raw events
try:
    from backend.kalshi_client import KalshiClient
    client = KalshiClient()
    # Search for NHL events
    events = client.get_events(series_ticker="KXNHLGAME", status="open", limit=50)
    print(f"\nKXNHLGAME events: {len(events) if events else 0}")
    if events:
        for ev in events[:20]:
            print(f"  {ev.get('event_ticker','?')} | {ev.get('title','?')} | {ev.get('category','?')}")
except Exception as e:
    print(f"KalshiClient error: {e}")

# Try the API directly
try:
    import requests
    r = requests.get("http://localhost:8058/api/engine/sports/events", params={"sport": "NHL"}, timeout=10)
    data = r.json()
    events = data if isinstance(data, list) else data.get('events', data.get('data', []))
    print(f"\nAPI NHL events: {len(events)}")
    for ev in events[:20]:
        ticker = ev.get('ticker', ev.get('event_ticker','?'))
        title = ev.get('title','?')
        gt = ev.get('game_time','?')
        print(f"  {ticker} | {title} | {gt}")
except Exception as e:
    print(f"API error: {e}")
