import sqlite3, json, time, uuid
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

# 1. Inspect Vill3.G's Step 4-20 and find tonight's 10:30 PM ET (22:30 ET) legs
sconn = sqlite3.connect('C:/Users/Vill3/Desktop/kalshi-ai-trader/backend/data/sports_ladder.db')
sc = sconn.cursor()

sc.execute("SELECT step_number, status, wager, combined_odds, potential_payout, legs_json, start_time FROM sports_ladder_steps WHERE challenge_id = 'lad_1793923022_6ce23e' ORDER BY step_number ASC")
vill3_steps = sc.fetchall()
print("Vill3.G steps count:", len(vill3_steps))
for vs in vill3_steps[:6]:
    legs = json.loads(vs[5]) if vs[5] else []
    print(f"  Vill3 Step {vs[0]} ({vs[1]}): {len(legs)} legs | Start: {vs[6]}")
    for l in legs:
        print(f"     {l.get('price')} ({l.get('side')}) {l.get('sport')} | {l.get('start_time')} | {l.get('matchup')}")
