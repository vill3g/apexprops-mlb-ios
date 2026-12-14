import json, time
from datetime import datetime
from zoneinfo import ZoneInfo

with open('C:/Users/Vill3/Desktop/kalshi-ai-trader/backend/data/gemini_calls.json', 'r') as f:
    calls = json.load(f)

print(f"Total calls: {len(calls)}")
for c in calls[-5:]:
    ts = c.get('ts', 0)
    dt = datetime.fromtimestamp(ts, tz=ZoneInfo('America/New_York')) if ts else 'N/A'
    print(f"  {dt} | Asset: {c.get('asset')} | Ticker: {c.get('ticker')} | Dir: {c.get('direction')} | Conf: {c.get('confidence')}")
