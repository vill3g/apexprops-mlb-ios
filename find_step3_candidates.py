import sys; sys.path.insert(0, '.')
from backend.sports_engine.ladder_picker import LadderPicker
from datetime import datetime
from zoneinfo import ZoneInfo

now_et = datetime.now(ZoneInfo("America/New_York"))
print("Current time:", now_et.isoformat())

candidates = LadderPicker.extract_high_probability_candidates()
print(f"Total qualified candidates right now: {len(candidates)}")

for i, c in enumerate(candidates):
    print(f"{i+1}. [{c.get('sport')}] {c.get('ticker')}")
    print(f"   Matchup: {c.get('matchup')} | Team: {c.get('team')} | Line: {c.get('line')}")
    print(f"   Price: ${c.get('price')} | Conf: {c.get('confidence')}% | Hist: {c.get('historical_hit_rate')}% | Tier: {c.get('priority_tier')}")
    print(f"   Start: {c.get('start_time_iso')}")
    print()
