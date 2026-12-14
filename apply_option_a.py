import sys, json, sqlite3
from datetime import datetime
from zoneinfo import ZoneInfo
sys.path.insert(0, 'C:/Users/Vill3/Desktop/kalshi-ai-trader')

from backend.sports_engine.ladder_manager import LadderManager, _get_connection

with open("qualified_candidates.json", "r", encoding="utf-8") as f:
    candidates = json.load(f)

# Step 1 legs (4 legs):
c_la = next(c for c in candidates if "Los Angeles over 2.5" in c["team"])
c_goal10 = next(c for c in candidates if "Goal in first 10 min" in c["team"])
c_car = next(c for c in candidates if "Carolina over 2.5" in c["team"])
c_desmith = next(c for c in candidates if "Casey DeSmith: 25+" in c["team"])

s1_legs = [c_la, c_goal10, c_car, c_desmith]
p1 = 0.3567
wager1 = 3.00
payout1 = 8.41
now_iso = datetime.now(ZoneInfo("America/New_York")).isoformat()

# Get or create active SPEEDRUN_3H challenge for user 7
challenge = LadderManager.get_active_challenge(7, "SPEEDRUN_3H")
if not challenge:
    challenge = LadderManager.get_or_create_active_challenge(7, "SPEEDRUN_3H", starting_stake=3.00)

chal_id = challenge["challenge_id"]

with _get_connection() as conn:
    conn.execute(
        """
        UPDATE sports_ladder_challenge
        SET starting_stake = 3.00, current_bankroll = 3.00, target_payout = 572.33,
            current_step = 1, status = 'ACTIVE', is_enabled = 1, updated_at = ?
        WHERE challenge_id = ?
        """,
        (now_iso, chal_id),
    )
    conn.commit()

# Save Step 1
LadderManager.save_step(
    challenge_id=chal_id,
    step_number=1,
    wager=wager1,
    combined_odds=p1,
    potential_payout=payout1,
    legs=s1_legs,
    status="PENDING",
    start_time=c_la["start_dt"]
)

print(f"Option A successfully applied to SPEEDRUN_3H Challenge {chal_id}!")
print(f"Step 1: Wager ${wager1:.2f} -> Payout ${payout1:.2f} (+180% profit) with 4 high-accuracy legs.")
