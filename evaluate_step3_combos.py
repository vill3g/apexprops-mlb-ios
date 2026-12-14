from backend.sports_engine.ladder_picker import LadderPicker
import json

candidates = LadderPicker.extract_high_probability_candidates()
print(f"Total candidates: {len(candidates)}")

# Test assemble_step_parlay or find_earliest_step_parlay
# Filter for tonight (10:00 PM ET window)
slate_tonight = [c for c in candidates if '2026-10-31' in c.get('start_time_iso', '')]
print(f"Tonight candidates ({len(slate_tonight)}):")
for c in slate_tonight:
    print(f"  {c.get('ticker')} | {c.get('matchup')} | ${c.get('price')} | conf={c.get('confidence')}% | tier={c.get('priority_tier')}")

# Try finding combinations that hit our combined price target <= 0.5714 (or close to it)
from itertools import combinations
print("\n=== Best 2-leg or 3-leg parlays for Tonight ===")
combos = []
for r in [2, 3]:
    for combo in combinations(slate_tonight, r):
        # Must be different games/events
        keys = set(c.get('game_key') or c.get('event_ticker') for c in combo)
        if len(keys) < len(combo):
            continue
        comb_price = 1.0
        for c in combo:
            comb_price *= c.get('price', 0.75)
        profit_pct = ((1.0 / comb_price) - 1.0) * 100.0
        avg_conf = sum(c.get('confidence', 0) for c in combo) / len(combo)
        avg_hist = sum(c.get('historical_hit_rate', 0) for c in combo) / len(combo)
        combos.append({
            'size': r,
            'combined_price': round(comb_price, 4),
            'profit_pct': round(profit_pct, 1),
            'avg_conf': round(avg_conf, 1),
            'avg_hist': round(avg_hist, 1),
            'legs': combo
        })

combos.sort(key=lambda x: (x['combined_price'] <= 0.58, -x['avg_conf'], x['combined_price']))
for i, cb in enumerate(combos[:8]):
    print(f"\nCombo #{i+1} ({cb['size']}-leg) | Combined: ${cb['combined_price']} | Profit: +{cb['profit_pct']}% | Avg Conf: {cb['avg_conf']}% | Avg Hist: {cb['avg_hist']}%")
    for l in cb['legs']:
        print(f"   [{l.get('sport')}] {l.get('ticker')} | {l.get('matchup')} | {l.get('team')} | ${l.get('price')}")
