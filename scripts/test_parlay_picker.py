import sys
sys.path.insert(0, r"C:\Users\Vill3\Desktop\kalshi-ai-trader")

import json
from backend.sports_engine.ladder_picker import LadderPicker

cands = LadderPicker.extract_rollover_90_candidates()
parlay = LadderPicker.find_earliest_rollover_90_parlay(cands)

if parlay:
    print(f"Selected {parlay['leg_count']} legs | Combined Price: {parlay['combined_price']} | Profit: {parlay['profit_pct']}%")
    for i, l in enumerate(parlay['legs'], 1):
        print(f"  Leg {i}: [{l['sport']}] {l['ticker']} | {l['side']} @ {l['price']} | {l['line']} | {l['matchup']}")
else:
    print("No parlay assembled!")
