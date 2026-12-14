import sys
sys.path.insert(0, 'C:/Users/Vill3/Desktop/kalshi-ai-trader')
from backend.sports_engine.ladder_picker import LadderPicker
from backend.routes.engine_sports import fetch_sports_events_data
from zoneinfo import ZoneInfo
from datetime import datetime, timedelta

et_tz = ZoneInfo('America/New_York')
candidates = LadderPicker.extract_high_probability_candidates()

print("--- ALL CANDIDATES IN 7:00 PM - 9:55 PM WINDOW (OCT 31) ---")
window_candidates = []
for c in candidates:
    ticker = c.get('ticker', '')
    dt = c.get('start_dt')
    if not dt and c.get('start_time_iso'):
        dt = datetime.fromisoformat(c.get('start_time_iso'))
    if not dt:
        continue
    dt = dt.astimezone(et_tz)
    
    # Must be today Oct 31, between 19:00 (7:00 PM) and 21:55 (9:55 PM)
    if dt.strftime('%Y-%m-%d') == '2026-10-31':
        mins = dt.hour * 60 + dt.minute
        if 1140 <= mins <= 1315:
            # Check ticker is for today or valid
            window_candidates.append(c)
            time_str = dt.strftime('%I:%M %p')
            print(f"Time: {time_str} | Sport: {c.get('sport')} | Matchup: {c.get('matchup')}")
            print(f"   Pick: {c.get('team')} ({c.get('side')}) | Line: {c.get('line')}")
            print(f"   Price: ${c.get('price')} ({c.get('odds_pct')}%) | Conf: {c.get('confidence')}% | Hist Hit: {c.get('historical_hit_rate')}% | Tier {c.get('priority_tier')}: {c.get('prop_type')}")
            print(f"   Ticker: {ticker} | Event: {c.get('event_ticker')}\n")

print(f"\nTotal window candidates: {len(window_candidates)}")

# Now test parlay combinations for Step 2 with bankroll = 8.90
# Try 2-leg and 3-leg combinations from window_candidates
print("\n--- COMBINATION COMBOS FOR STEP 2 (Target combined price <= 0.5714, max profit >= 75%) ---")
combos = []
n = len(window_candidates)
for i in range(n):
    for j in range(i + 1, n):
        c1, c2 = window_candidates[i], window_candidates[j]
        # Skip same game
        if c1.get('game_key') == c2.get('game_key'):
            continue
        p = c1['price'] * c2['price']
        if p <= 0.5714:
            profit = (1.0 / p - 1.0) * 100.0
            combos.append((p, profit, [c1, c2]))

# Also check 3-leg combinations
for i in range(n):
    for j in range(i + 1, n):
        for k in range(j + 1, n):
            c1, c2, c3 = window_candidates[i], window_candidates[j], window_candidates[k]
            if len({c1.get('game_key'), c2.get('game_key'), c3.get('game_key')}) < 3:
                continue
            p = c1['price'] * c2['price'] * c3['price']
            if p <= 0.5714:
                profit = (1.0 / p - 1.0) * 100.0
                combos.append((p, profit, [c1, c2, c3]))

# Sort combos by highest joint probability (p) that is still <= 0.5714
combos.sort(key=lambda x: -x[0])

print(f"Found {len(combos)} valid parlay options:")
for p, prof, legs in combos[:8]:
    names = " + ".join([f"{l.get('sport')} {l.get('team')} (${l.get('price')})" for l in legs])
    times = " / ".join([datetime.fromisoformat(l['start_time_iso']).astimezone(et_tz).strftime('%I:%M %p') for l in legs])
    avg_conf = sum([l['confidence'] for l in legs]) / len(legs)
    avg_hist = sum([l['historical_hit_rate'] for l in legs]) / len(legs)
    print(f"Combined Price: ${p:.4f} ({p*100:.1f}%) | Net Profit: +{prof:.1f}% | Avg Conf: {avg_conf:.1f}% | Avg Hist: {avg_hist:.1f}%")
    print(f"   Times: {times}")
    print(f"   Legs: {names}\n")
