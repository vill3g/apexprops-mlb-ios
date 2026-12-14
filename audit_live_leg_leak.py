import sys, os, sqlite3, json
sys.path.insert(0, os.path.abspath("C:/Users/Vill3/Desktop/kalshi-ai-trader"))
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo
from backend.engine.kalshi_market_cache import DB_PATH

# 1. Check if any order was placed on Kalshi or trades.db for Step 3 of STANDARD (`lad_1794040321_a17e20`)
sconn = sqlite3.connect('C:/Users/Vill3/Desktop/kalshi-ai-trader/backend/data/sports_ladder.db')
sc = sconn.cursor()
sc.execute("SELECT step_number, status, executed_order_id, legs_json FROM sports_ladder_steps WHERE challenge_id = 'lad_1794040321_a17e20' AND step_number = 3")
print("Standard Step 3 DB row:", sc.fetchone()[:3])

# 2. Check ROLLOVER_90 Step 4 (for Vill3.G) and Step 1 (for Users 2,4,5,205,222,293)
sc.execute("SELECT user_id, challenge_id, current_step FROM sports_ladder_challenge WHERE ladder_type = 'ROLLOVER_90' AND status = 'ACTIVE'")
for uid, cid, cstep in sc.fetchall():
    sc.execute("SELECT status, executed_order_id, legs_json FROM sports_ladder_steps WHERE challenge_id = ? AND step_number = ?", (cid, cstep))
    st, oid, ljson = sc.fetchone()
    legs = json.loads(ljson) if ljson else []
    print(f"ROLLOVER_90 User {uid:3d} ({cid}) Step {cstep}: status={st} | order={oid}")
    for l in legs:
        if 'SASPOR' in l.get('ticker', '') or 'WYOUNLV' in l.get('ticker', ''):
            print(f"   [LIVE/LOSING LEG DETECTED] {l.get('ticker')} | {l.get('side')} | {l.get('matchup')}")
