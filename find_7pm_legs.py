import sys
sys.path.insert(0, 'C:/Users/Vill3/Desktop/kalshi-ai-trader')
from backend.sports_engine.ladder_picker import LadderPicker
from backend.routes.engine_sports import fetch_sports_events_data
from zoneinfo import ZoneInfo
from datetime import datetime

et_tz = ZoneInfo('America/New_York')
candidates = LadderPicker.extract_high_probability_candidates()

print('--- FILTERED CANDIDATES WITH 26OCT31 TICKER ---')
for c in candidates:
    ticker = c.get('ticker', '')
    if '26OCT31' in ticker:
        dt = c.get('start_dt')
        if not dt and c.get('start_time_iso'):
            dt = datetime.fromisoformat(c.get('start_time_iso'))
        if dt:
            dt = dt.astimezone(et_tz)
            time_str = dt.strftime('%I:%M %p')
            sport = c.get('sport')
            matchup = c.get('matchup')
            team = c.get('team')
            side = c.get('side')
            line = c.get('line')
            price = c.get('price')
            odds = c.get('odds_pct')
            conf = c.get('confidence')
            hist = c.get('historical_hit_rate')
            tier = c.get('priority_tier')
            prop = c.get('prop_type')
            print(f"{time_str} | {sport} | {matchup} | Pick: {team} ({side}) | Line: {line} | ${price} ({odds}%) | Conf: {conf}% | Hist: {hist}% | Tier {tier}: {prop} | {ticker}")
