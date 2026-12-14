import sys
import os
sys.path.insert(0, r"C:\Users\Vill3\Desktop\kalshi-ai-trader")

import sqlite3
import json
from backend.sports_engine.ladder_picker import LadderPicker

cands = LadderPicker.extract_rollover_90_candidates()
print(f"Total candidates extracted: {len(cands)}")
for i, c in enumerate(cands[:25], 1):
    print(f"{i}. [{c['sport']}] {c['ticker']} | {c['side']} @ {c['price']} | {c['team']} | {c['matchup'][:45]} | Start: {c['start_time_iso']}")
