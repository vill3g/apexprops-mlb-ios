import json
from datetime import datetime

with open("qualified_candidates.json", "r", encoding="utf-8") as f:
    candidates = json.load(f)

for c in candidates:
    c["start_dt"] = datetime.fromisoformat(c["start_dt"])
    c["est_end_dt"] = datetime.fromisoformat(c["est_end_dt"])

# STEP 1: Tonight (11:00 PM -> 01:30 AM)
# Let's pick 3 solid legs from NHL / Midnight MLS:
# Leg 1: NHL Los Angeles over 2.5 ($0.70)
# Leg 2: NHL Carolina over 2.5 ($0.79)
# Leg 3: NHL Florida vs Winnipeg Goal in first 10 min ($0.85) OR Casey DeSmith 25+ saves ($0.86)
c_la = next(c for c in candidates if "Los Angeles over 2.5" in c["team"])
c_car = next(c for c in candidates if "Carolina over 2.5" in c["team"])
c_desmith = next(c for c in candidates if "Casey DeSmith: 25+" in c["team"])
s1_legs = [c_la, c_car, c_desmith]
p1 = round(c_la["price"] * c_car["price"] * c_desmith["price"], 4)

# STEP 2: Tomorrow Daytime (12:00 PM -> 04:30 PM)
# Jiri Lehecka ($0.86) + Jakub Mensik ($0.80) + Udinese over 0.5 ($0.72)
c_leh = next(c for c in candidates if "Jiri Lehecka" in c["team"])
c_men = next(c for c in candidates if "Jakub Mensik" in c["team"])
c_udi = next(c for c in candidates if "Udinese over 0.5" in c["team"])
s2_legs = [c_leh, c_men, c_udi]
p2 = round(c_leh["price"] * c_men["price"] * c_udi["price"], 4)

# STEP 3: Tomorrow 05:30 PM (05:30 PM -> 06:45 PM)
# 1st Half Over 0.5 ($0.72) + 2nd Half Over 0.5 ($0.80) + 2nd Half Over 0.5 ($0.84)
# Let's make sure they are distinct games!
w3_cands = [c for c in candidates if "2026-10-28 17:30" <= c["start_dt"].strftime("%Y-%m-%d %H:%M") <= "2026-10-28 18:45"]
# Distinct games:
seen_gk = set()
s3_legs = []
for c in sorted(w3_cands, key=lambda x: (x["price"], -x["confidence"])):
    if c["game_key"] not in seen_gk and len(s3_legs) < 3:
        s3_legs.append(c)
        seen_gk.add(c["game_key"])
p3 = 1.0
for l in s3_legs: p3 *= l["price"]
p3 = round(p3, 4)

# STEP 4: Tomorrow 07:45 PM (07:45 PM -> 09:30 PM)
w4_cands = [c for c in candidates if "2026-10-28 19:45" <= c["start_dt"].strftime("%Y-%m-%d %H:%M") <= "2026-10-28 20:00"]
seen_gk = set()
s4_legs = []
for c in sorted(w4_cands, key=lambda x: (x["price"], -x["confidence"])):
    if c["game_key"] not in seen_gk and len(s4_legs) < 3:
        s4_legs.append(c)
        seen_gk.add(c["game_key"])
p4 = 1.0
for l in s4_legs: p4 *= l["price"]
p4 = round(p4, 4)

# STEP 5: Tomorrow 10:00 PM - 11:30 PM (10:00 PM -> 01:45 AM)
w5_cands = [c for c in candidates if "2026-10-28 22:00" <= c["start_dt"].strftime("%Y-%m-%d %H:%M")]
seen_gk = set()
s5_legs = []
# Pick 3 or 4 high-accuracy legs:
# E.g. NBA Detroit ($0.70) + NHL Capitals Over 2.5 ($0.74) + MLS Kansas City Over 0.5 ($0.71) + MLS Philadelphia Over 0.5 ($0.73)
for c in sorted(w5_cands, key=lambda x: (x["price"], -x["confidence"])):
    if c["game_key"] not in seen_gk and len(s5_legs) < 3:
        s5_legs.append(c)
        seen_gk.add(c["game_key"])
p5 = 1.0
for l in s5_legs: p5 *= l["price"]
p5 = round(p5, 4)

steps = [
    {"num": 1, "name": "Step 1: Tonight 11:00 PM (NHL Slates)", "legs": s1_legs, "price": p1},
    {"num": 2, "name": "Step 2: Wed 12:00 PM - 04:30 PM (Tennis & Udinese)", "legs": s2_legs, "price": p2},
    {"num": 3, "name": "Step 3: Wed 05:30 PM (European Soccer Slate 1)", "legs": s3_legs, "price": p3},
    {"num": 4, "name": "Step 4: Wed 07:45 PM (European Soccer Slate 2)", "legs": s4_legs, "price": p4},
    {"num": 5, "name": "Step 5: Wed 10:00 PM - 11:30 PM (NBA/NHL/MLS Prime Time)", "legs": s5_legs, "price": p5},
]

print("=== 5-STEP COMPOUNDING TO $1,000+ BY TOMORROW NIGHT ===")
bankroll = 5.0
for s in steps:
    wager = round(bankroll, 2)
    payout = round(wager / s["price"], 2)
    profit = round(payout - wager, 2)
    roi_step = round(((1.0 - s["price"]) / s["price"]) * 100, 1)
    print(f"\n{s['name']}")
    print(f"  Combined Price: ${s['price']} | Step Multiplier: {round(1.0/s['price'], 2)}x (+{roi_step}% profit)")
    print(f"  Wager: ${wager:.2f} -> Potential Payout: ${payout:.2f} (+${profit:.2f})")
    for l in s["legs"]:
        print(f"    • [{l['sport']}] {l['team']} | Odds: {l['odds_pct']}% (${l['price']:.2f}) | Conf: {l['confidence']}%")
    bankroll = payout

print(f"\n>>> FINAL BANKROLL AFTER STEP 5: ${bankroll:.2f} <<<")
print(f"Total Return from $5.00: +{round(((bankroll-5)/5)*100)}% ({round(bankroll/5, 1)}x)")
