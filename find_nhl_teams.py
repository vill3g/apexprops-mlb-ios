import sys
sys.path.insert(0, 'C:/Users/Vill3/Desktop/kalshi-ai-trader')
from backend.routes.engine_sports import fetch_sports_events_data
from zoneinfo import ZoneInfo
from datetime import datetime

events = fetch_sports_events_data('ALL', None, strategy='POWER_COMBO')
et_tz = ZoneInfo('America/New_York')

print('--- SEARCHING FOR CANADIENS AND MAPLE LEAFS ---')
for ev in events:
    ticker = ev.get('ticker', '')
    title = ev.get('title', '')
    matchup = ev.get('matchup', '')
    team = ev.get('predicted_team', '')
    combined = (ticker + title + matchup + team).upper()
    
    if any(k in combined for k in ['MTL', 'MONTREAL', 'CANADIEN', 'TOR', 'TORONTO', 'MAPLE', 'LEAFS']):
        sport = ev.get('sport')
        gt = ev.get('game_time')
        price = ev.get('yes_ask') or ev.get('price')
        no_price = ev.get('no_ask')
        conf = ev.get('confidence_pct') or ev.get('confidence')
        pick = ev.get('predicted_team') or ev.get('ai_pick')
        side = ev.get('pick_side')
        print(f"Ticker: {ticker}")
        print(f"  Title: {title}")
        print(f"  Sport: {sport} | Game Time: {gt}")
        print(f"  Pick: {pick} | Side: {side}")
        print(f"  YES Ask: {price} | NO Ask: {no_price} | Conf: {conf}")
        
        markets = ev.get('markets', [])
        for m in markets[:3]:
            mt = m.get('ticker')
            ya = m.get('yes_ask') or m.get('yes_ask_dollars')
            na = m.get('no_ask') or m.get('no_ask_dollars')
            ms = m.get('side')
            print(f"  Market: {mt} | YES: {ya} | NO: {na} | Side: {ms}")
        print()
