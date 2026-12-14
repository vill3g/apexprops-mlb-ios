import sys
from datetime import datetime
from zoneinfo import ZoneInfo

et_tz = ZoneInfo('America/New_York')

# Verified Oct 31 candidates in the 7:00 PM - 9:55 PM window:
candidates = [
    {
        "sport": "NCAAF",
        "matchup": "Texas St. vs Boise St.",
        "team": "Boise State Broncos",
        "side": "YES",
        "price": 0.79,
        "conf": 87.0,
        "hist": 83.5,
        "prop_type": "Heavy Moneyline",
        "tier": 3,
        "time": "07:30 PM",
        "ticker": "KXNCAAFGAME-26OCT31TXSTBSU-BSU",
        "game_key": "26OCT31TXSTBSU"
    },
    {
        "sport": "NBA",
        "matchup": "San Antonio vs Minnesota",
        "team": "San Antonio Spurs",
        "side": "YES",
        "price": 0.83,
        "conf": 83.0,
        "hist": 78.5,
        "prop_type": "Heavy Moneyline",
        "tier": 3,
        "time": "08:00 PM",
        "ticker": "KXNBAGAME-26OCT31MINSAS-SAS",
        "game_key": "26OCT31MINSAS"
    },
    {
        "sport": "NBA",
        "matchup": "Sacramento vs Memphis",
        "team": "Memphis Grizzlies",
        "side": "YES",
        "price": 0.79,
        "conf": 79.0,
        "hist": 78.5,
        "prop_type": "Heavy Moneyline",
        "tier": 3,
        "time": "08:00 PM",
        "ticker": "KXNBAGAME-26OCT31SACMEM-MEM",
        "game_key": "26OCT31SACMEM"
    },
    {
        "sport": "NCAAF",
        "matchup": "Stony Brook vs Sacred Heart",
        "team": "Stony Brook",
        "side": "YES",
        "price": 0.78,
        "conf": 78.0,
        "hist": 76.5,
        "prop_type": "Heavy Moneyline",
        "tier": 3,
        "time": "08:00 PM",
        "ticker": "KXNCAAFGAME-26OCT31SHUSTON-STON",
        "game_key": "26OCT31SHUSTON"
    },
    {
        "sport": "NHL",
        "matchup": "Calgary Flames vs Colorado Avalanche",
        "team": "Colorado over 2.5 goals",
        "side": "YES",
        "price": 0.83,
        "conf": 82.1,
        "hist": 87.8,
        "prop_type": "Floor Totals",
        "tier": 1,
        "time": "09:30 PM",
        "ticker": "KXNHLTEAMTOTAL-26OCT31CGYCOL-COL3",
        "game_key": "26OCT31CGYCOL"
    },
    {
        "sport": "NCAAF",
        "matchup": "William & Mary vs Colgate",
        "team": "Colgate",
        "side": "YES",
        "price": 0.80,
        "conf": 80.0,
        "hist": 83.5,
        "prop_type": "Heavy Moneyline",
        "tier": 3,
        "time": "09:30 PM",
        "ticker": "KXNCAAFGAME-26OCT31WMCOLG-COLG",
        "game_key": "26OCT31WMCOLG"
    }
]

print("--- 2-LEG PARLAYS (Target Price <= 0.5714) ---")
two_legs = []
for i in range(len(candidates)):
    for j in range(i + 1, len(candidates)):
        c1, c2 = candidates[i], candidates[j]
        if c1["game_key"] == c2["game_key"]:
            continue
        p = round(c1["price"] * c2["price"], 4)
        if p <= 0.5714:
            profit = round((1.0 / p - 1.0) * 100.0, 1)
            two_legs.append((p, profit, [c1, c2]))

print(f"Valid 2-leg options: {len(two_legs)}")
for p, prof, legs in two_legs:
    print(f"Price: ${p:.4f} ({p*100:.1f}%) | Profit: +{prof}% | Legs: {legs[0]['sport']} {legs[0]['team']} ({legs[0]['time']}) + {legs[1]['sport']} {legs[1]['team']} ({legs[1]['time']})")

print("\n--- 3-LEG PARLAYS (Target Price <= 0.5714) ---")
three_legs = []
for i in range(len(candidates)):
    for j in range(i + 1, len(candidates)):
        for k in range(j + 1, len(candidates)):
            c1, c2, c3 = candidates[i], candidates[j], candidates[k]
            if len({c1["game_key"], c2["game_key"], c3["game_key"]}) < 3:
                continue
            p = round(c1["price"] * c2["price"] * c3["price"], 4)
            if p <= 0.5714:
                profit = round((1.0 / p - 1.0) * 100.0, 1)
                three_legs.append((p, profit, [c1, c2, c3]))

# Sort three-legs by highest joint probability p (closest to 0.5714 cap)
three_legs.sort(key=lambda x: -x[0])
print(f"Valid 3-leg options: {len(three_legs)}")
for p, prof, legs in three_legs[:10]:
    names = " + ".join([f"{l['sport']} {l['team']} (${l['price']})" for l in legs])
    times = " / ".join([l['time'] for l in legs])
    avg_conf = sum([l['conf'] for l in legs]) / len(legs)
    avg_hist = sum([l['hist'] for l in legs]) / len(legs)
    print(f"Price: ${p:.4f} ({p*100:.1f}%) | Profit: +{prof}% | Avg Conf: {avg_conf:.1f}% | Avg Hist: {avg_hist:.1f}%")
    print(f"   Kickoffs: {times}")
    print(f"   Picks: {names}\n")
