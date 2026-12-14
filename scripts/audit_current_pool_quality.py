import sys
sys.path.insert(0, r"C:\Users\Vill3\Desktop\kalshi-ai-trader")

import sqlite3
import json
from datetime import datetime
from zoneinfo import ZoneInfo
from backend.sports_engine.ladder_picker import LadderPicker
from backend.engine.kalshi_market_cache import DB_PATH

cands = LadderPicker.extract_rollover_90_candidates()
print(f"Total candidates: {len(cands)}")

by_type = {}
for c in cands:
    t = c["ticker"]
    if "3P" in t or "1P" in t or "1H" in t:
        cat = "Period_Prop"
    elif "TEAM" in t:
        cat = "Team_Total"
    elif "SPREAD" in t:
        cat = "Game_Spread"
    elif "TOTAL" in t:
        cat = "Game_Total"
    else:
        cat = "Other"
    by_type[cat] = by_type.get(cat, 0) + 1

print("Candidate distribution by market type:")
for k, v in by_type.items():
    print(f"  {k}: {v}")

print("\nSample Period_Prop candidates currently in candidate pool:")
period_cands = [c for c in cands if "3P" in c["ticker"] or "1P" in c["ticker"] or "1H" in c["ticker"]]
for c in period_cands[:8]:
    print(f"  {c['ticker']} | {c['side']} @ {c['price']} | {c['team']} | {c['matchup']}")

print("\nSample Game_Total candidates:")
total_cands = [c for c in cands if "3P" not in c["ticker"] and "1P" not in c["ticker"] and "SPREAD" not in c["ticker"]]
for c in total_cands[:8]:
    print(f"  {c['ticker']} | {c['side']} @ {c['price']} | {c['team']} | {c['matchup']}")
