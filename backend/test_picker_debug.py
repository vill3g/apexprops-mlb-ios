import sys
from pathlib import Path

# Add backend directory and parent directory to sys.path
backend_dir = Path(r"C:\Users\Vill3\Desktop\kalshi-ai-trader\backend")
root_dir = Path(r"C:\Users\Vill3\Desktop\kalshi-ai-trader")
sys.path.insert(0, str(backend_dir))
sys.path.insert(0, str(root_dir))

from backend.sports_engine.ladder_picker import LadderPicker
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

now_et = datetime.now(ZoneInfo("America/New_York"))
time_floor = now_et + timedelta(minutes=5)
print("Now ET:", now_et)
print("Time floor:", time_floor)

candidates = LadderPicker.extract_high_probability_candidates()
print(f"Total candidates extracted: {len(candidates)}")
for i, c in enumerate(candidates[:10]):
    print(f"  [{i}] {c.get('ticker')} | {c.get('sport')} | {c.get('price')} | start: {c.get('start_dt')}")

slot_start, slot_end = LadderPicker._next_non_overlapping_daily_slot(time_floor)
print("Next slot:", slot_start, "to", slot_end)
max_horizon = max(time_floor + timedelta(hours=4.0), slot_start + timedelta(hours=2, minutes=30))
print("Max horizon:", max_horizon)

window_cands = [c for c in candidates if time_floor <= c["start_dt"] <= max_horizon]
print(f"Window candidates count: {len(window_cands)}")

parlay = LadderPicker.find_earliest_step_parlay(candidates, target_wager=5.0, min_start_dt=time_floor, skip_claude=True)
print("Parlay found from all candidates?", parlay is not None)
if parlay:
    print("Parlay legs:", len(parlay["legs"]))
    for l in parlay["legs"]:
        print("   Leg:", l.get("ticker"), l.get("matchup"), l.get("price"), l.get("start_time"))
