import json
from datetime import datetime

with open("qualified_candidates.json", "r", encoding="utf-8") as f:
    candidates = json.load(f)

for c in candidates:
    c["start_dt"] = datetime.fromisoformat(c["start_dt"])
    c["est_end_dt"] = datetime.fromisoformat(c["est_end_dt"])

# STEP 1 (Tonight 11:00 PM): 4 legs
c_la = next(c for c in candidates if "Los Angeles over 2.5" in c["team"])
c_goal10 = next(c for c in candidates if "Goal in first 10 min" in c["team"])
c_car = next(c for c in candidates if "Carolina over 2.5" in c["team"])
c_desmith = next(c for c in candidates if "Casey DeSmith: 25+" in c["team"])
s1_legs = [c_la, c_goal10, c_car, c_desmith]
p1 = round(c_la["price"] * c_goal10["price"] * c_car["price"] * c_desmith["price"], 4)

# STEP 2 (Wed 12:00 PM - 04:30 PM): 3 legs
c_leh = next(c for c in candidates if "Jiri Lehecka" in c["team"])
c_men = next(c for c in candidates if "Jakub Mensik" in c["team"])
c_udi = next(c for c in candidates if "Udinese over 0.5" in c["team"])
s2_legs = [c_leh, c_men, c_udi]
p2 = round(c_leh["price"] * c_men["price"] * c_udi["price"], 4)

# STEP 3 (Wed 05:30 PM): 4 legs
w3_cands = [c for c in candidates if "2026-10-28 17:30" <= c["start_dt"].strftime("%Y-%m-%d %H:%M") <= "2026-10-28 18:45"]
seen_gk = set()
s3_legs = []
for c in sorted(w3_cands, key=lambda x: (x["price"], -x["confidence"])):
    if c["game_key"] not in seen_gk and len(s3_legs) < 4:
        s3_legs.append(c)
        seen_gk.add(c["game_key"])
p3 = 1.0
for l in s3_legs: p3 *= l["price"]
p3 = round(p3, 4)

# STEP 4 (Wed 07:45 PM): 4 legs (3 soccer props + NBA Detroit)
w4_cands = [c for c in candidates if "2026-10-28 19:45" <= c["start_dt"].strftime("%Y-%m-%d %H:%M") <= "2026-10-28 20:00"]
c_det = next(c for c in candidates if "Detroit" in c["team"])
seen_gk = set([c_det["game_key"]])
s4_legs = [c_det]
for c in sorted(w4_cands, key=lambda x: (x["price"], -x["confidence"])):
    if c["game_key"] not in seen_gk and len(s4_legs) < 4:
        s4_legs.append(c)
        seen_gk.add(c["game_key"])
p4 = 1.0
for l in s4_legs: p4 *= l["price"]
p4 = round(p4, 4)

# STEP 5 (Wed 10:30 PM): 4 legs (NHL Caps + NBA Rockets + MLS Kansas City + MLS Philadelphia)
c_wsh = next(c for c in candidates if "Washington over 2.5" in c["team"])
c_hou = next(c for c in candidates if "Houston" in c["team"])
c_kc = next(c for c in candidates if "Kansas City over 0.5" in c["team"])
c_phi = next(c for c in candidates if "Philadelphia over 0.5" in c["team"])
s5_legs = [c_wsh, c_hou, c_kc, c_phi]
p5 = round(c_wsh["price"] * c_hou["price"] * c_kc["price"] * c_phi["price"], 4)

steps_def = [
    {"step_number": 1, "legs": s1_legs, "price": p1, "start": s1_legs[0]["start_dt"].isoformat()},
    {"step_number": 2, "legs": s2_legs, "price": p2, "start": s2_legs[0]["start_dt"].isoformat()},
    {"step_number": 3, "legs": s3_legs, "price": p3, "start": s3_legs[0]["start_dt"].isoformat()},
    {"step_number": 4, "legs": s4_legs, "price": p4, "start": s4_legs[0]["start_dt"].isoformat()},
    {"step_number": 5, "legs": s5_legs, "price": p5, "start": s5_legs[0]["start_dt"].isoformat()},
]

bankroll = 3.0
for s in steps_def:
    wager = round(bankroll, 2)
    payout = round(wager / s["price"], 2)
    profit = round(payout - wager, 2)
    s["wager"] = wager
    s["projected_payout"] = payout
    s["projected_profit"] = profit
    s["profit_pct"] = round(((1.0 - s["price"]) / s["price"]) * 100, 1)
    bankroll = payout

with open("option_a_steps.json", "w", encoding="utf-8") as f:
    json.dump(steps_def, f, indent=2, default=str)

print("Saved option_a_steps.json successfully!")
print("Final payout on Step 5 from $3.00:", bankroll)
