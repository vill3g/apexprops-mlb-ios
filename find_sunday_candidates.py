import sys; sys.path.insert(0, '.')
from backend.sports_engine.ladder_picker import LadderPicker
from datetime import datetime
from zoneinfo import ZoneInfo

now = datetime.now(ZoneInfo('America/New_York'))
print('Current time:', now.isoformat())

candidates = LadderPicker.extract_high_probability_candidates()
print(f"Total candidates: {len(candidates)}")

today_candidates = [c for c in candidates if '2026-11-01' in str(c.get('start_time_iso', ''))]
print(f"Today (Nov 01) candidates: {len(today_candidates)}")

for i, c in enumerate(today_candidates):
    print(f"\n{i+1}. [{c.get('sport')}] {c.get('ticker')}")
    print(f"   Matchup: {c.get('matchup')} | Selection: {c.get('team')} | Line: {c.get('line')}")
    print(f"   Price: ${c.get('price')} | Conf: {c.get('confidence')}% | Hist: {c.get('historical_hit_rate')}% | Tier: {c.get('priority_tier')}")
    print(f"   Start: {c.get('start_time_iso')}")
