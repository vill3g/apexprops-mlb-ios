import sys
sys.path.insert(0, 'C:/Users/Vill3/Desktop/kalshi-ai-trader')
from backend.routes.engine_sports import fetch_sports_events_data
from zoneinfo import ZoneInfo
from datetime import datetime

events = fetch_sports_events_data('ALL', None, strategy='POWER_COMBO')
et_tz = ZoneInfo('America/New_York')

print('--- ALL 26OCT31 EVENTS WITH KICKOFF BETWEEN 19:00 AND 21:55 ---')
for ev in events:
    ticker = ev.get('ticker', '')
    if '26OCT31' not in ticker:
        continue
    ts = ev.get('commence_time') or ev.get('start_time') or ev.get('expected_expiration_time')
    if not ts:
        continue
    try:
        dt = datetime.fromisoformat(ts).astimezone(et_tz)
    except:
        continue
    
    if dt.strftime('%Y-%m-%d') == '2026-10-31' and 1140 <= dt.hour * 60 + dt.minute <= 1315:
        p = ev.get('price') or ev.get('yes_ask') or 0
        conf = ev.get('confidence') or ev.get('confidence_pct') or 0
        sport = ev.get('sport')
        title = ev.get('title')
        pick = ev.get('predicted_team')
        print(f"{dt.strftime('%I:%M %p')} | {sport} | {title} | Pick: {pick} | Price: {p} | Conf: {conf} | {ticker}")
