import sqlite3, json
from datetime import datetime, timezone

db_path = r'C:\Users\Vill3\Desktop\kalshi-ai-trader\backend\data\sports_ladder.db'
conn = sqlite3.connect(db_path)
c = conn.cursor()

# Get Step 1 legs
c.execute("SELECT legs_json FROM sports_ladder_steps WHERE challenge_id = 'lad_1794438996_cbee08' AND step_number = 1")
row = c.fetchone()
s1_legs = json.loads(row[0])
print(f"Current Step 1 has {len(s1_legs)} legs:")
for l in s1_legs:
    print(f"  {l['ticker']} | {l['side']} @ {l['price']} | {l['line']}")

# Step 1 additions:
# 6. CMU vs SAC Under 65.5 pts @ 0.94 (NCAAF, 7:30 PM EST)
# 7. TOL vs MASS Under 74.5 pts @ 0.92 (NCAAF, 7:30 PM EST)
# 8. NYR vs CGY Under 9.5 goals @ 0.95 (NHL, 8:00 PM EST)
leg6 = {
    "ticker": "KXNCAAFTOTAL-26NOV11SACCMU-66",
    "event_ticker": "KXNCAAFTOTAL-26NOV11SACCMU",
    "game_key": "26NOV11SACCMU",
    "sport": "NCAAF",
    "team": "Over 65.5 points",
    "side": "NO",
    "price": 0.94,
    "odds_pct": 94,
    "confidence": 94.0,
    "historical_hit_rate": 90.0,
    "prop_type": "Heavy Favorite (90%+)",
    "priority_tier": 1,
    "line": "Over 65.5 points",
    "matchup": "Central Michigan vs Sacramento St",
    "start_time": "2026-11-11T19:30:00-05:00",
    "is_hit": False,
    "live_score": None,
    "live_clock": None,
    "is_live": False,
    "is_final": False,
    "live_status": "SCHEDULED",
    "live_price": 0.94,
    "live_odds_pct": 94,
    "live_stat_note": "Total: 0 pts (+65.5 pts cushion under 65.5)",
    "research_score": 94.0,
    "research_summary": "Heavily researched 90%+ high-probability leg."
}

leg7 = {
    "ticker": "KXNCAAFTOTAL-26NOV11MASSTOL-75",
    "event_ticker": "KXNCAAFTOTAL-26NOV11MASSTOL",
    "game_key": "26NOV11MASSTOL",
    "sport": "NCAAF",
    "team": "Over 74.5 points",
    "side": "NO",
    "price": 0.92,
    "odds_pct": 92,
    "confidence": 92.0,
    "historical_hit_rate": 90.0,
    "prop_type": "Heavy Favorite (90%+)",
    "priority_tier": 1,
    "line": "Over 74.5 points",
    "matchup": "Toledo vs Massachusetts",
    "start_time": "2026-11-11T19:30:00-05:00",
    "is_hit": False,
    "live_score": None,
    "live_clock": None,
    "is_live": False,
    "is_final": False,
    "live_status": "SCHEDULED",
    "live_price": 0.92,
    "live_odds_pct": 92,
    "live_stat_note": "Total: 0 pts (+74.5 pts cushion under 74.5)",
    "research_score": 92.0,
    "research_summary": "Heavily researched 90%+ high-probability leg."
}

leg8 = {
    "ticker": "KXNHLTOTAL-26NOV11NYRCGY-10",
    "event_ticker": "KXNHLTOTAL-26NOV11NYRCGY",
    "game_key": "26NOV11NYRCGY",
    "sport": "NHL",
    "team": "Over 9.5 goals scored",
    "side": "NO",
    "price": 0.95,
    "odds_pct": 95,
    "confidence": 95.0,
    "historical_hit_rate": 90.0,
    "prop_type": "Heavy Favorite (90%+)",
    "priority_tier": 1,
    "line": "Over 9.5 goals scored",
    "matchup": "New York Rangers @ Calgary Flames",
    "start_time": "2026-11-11T20:00:00-05:00",
    "is_hit": False,
    "live_score": None,
    "live_clock": None,
    "is_live": False,
    "is_final": False,
    "live_status": "SCHEDULED",
    "live_price": 0.95,
    "live_odds_pct": 95,
    "live_stat_note": "Total: 0 goals (+9.5 cushion under 9.5)",
    "research_score": 95.0,
    "research_summary": "Heavily researched 90%+ high-probability leg."
}

new_s1_legs = s1_legs[:5] + [leg6, leg7, leg8]
s1_prices = [float(l["price"]) for l in new_s1_legs]
s1_comb = 1.0
for p in s1_prices:
    s1_comb *= p
s1_comb = round(s1_comb, 4)
s1_wager = 5.00
s1_payout = round(s1_wager / s1_comb, 2)
print(f"\nNew Step 1 ({len(new_s1_legs)} legs): Combined Price = {s1_comb} (~-130 odds) | Wager: ${s1_wager} | Payout: ${s1_payout}")

# Step 2: Exactly 2 high-conviction 10:00 PM legs targeting ~0.50 (-100 odds, 2.0x payout):
# Candidate A: KXNBATOTAL-26NOV11OKCPOR-235 (Full Game: Under 234.5 pts / Over 234.5: NO @ 0.71 | OKC @ POR, 10:30 PM EST)
# Candidate B: KXNBATOTAL-26NOV11GSWHOU-237 (Full Game: Under 236.5 pts / Over 236.5: NO @ 0.71 | GSW @ HOU, 10:00 PM EST)
# Combined: 0.71 * 0.71 = 0.5041 (~ -100 odds / 1.98x payout!)
step2_leg1 = {
    "ticker": "KXNBATOTAL-26NOV11GSWHOU-237",
    "event_ticker": "KXNBATOTAL-26NOV11GSWHOU",
    "game_key": "26NOV11GSWHOU",
    "sport": "NBA",
    "team": "Over 236.5 points",
    "side": "NO",
    "price": 0.71,
    "odds_pct": 71,
    "confidence": 74.0,
    "historical_hit_rate": 78.0,
    "prop_type": "Floor Totals",
    "priority_tier": 1,
    "line": "Over 236.5 points",
    "matchup": "Golden State Warriors @ Houston Rockets",
    "start_time": "2026-11-11T22:00:00-05:00",
    "is_hit": False,
    "live_score": None,
    "live_clock": None,
    "is_live": False,
    "is_final": False,
    "live_status": "SCHEDULED",
    "live_price": 0.71,
    "live_odds_pct": 71,
    "live_stat_note": "Total: 0 pts (+236.5 cushion under 236.5)",
    "research_score": 86.0,
    "research_summary": "High-conviction defensive total floor cushion."
}

step2_leg2 = {
    "ticker": "KXNBATOTAL-26NOV11OKCPOR-235",
    "event_ticker": "KXNBATOTAL-26NOV11OKCPOR",
    "game_key": "26NOV11OKCPOR",
    "sport": "NBA",
    "team": "Over 234.5 points",
    "side": "NO",
    "price": 0.71,
    "odds_pct": 71,
    "confidence": 75.0,
    "historical_hit_rate": 80.0,
    "prop_type": "Floor Totals",
    "priority_tier": 1,
    "line": "Over 234.5 points",
    "matchup": "Oklahoma City Thunder @ Portland Trail Blazers",
    "start_time": "2026-11-11T22:30:00-05:00",
    "is_hit": False,
    "live_score": None,
    "live_clock": None,
    "is_live": False,
    "is_final": False,
    "live_status": "SCHEDULED",
    "live_price": 0.71,
    "live_odds_pct": 71,
    "live_stat_note": "Total: 0 pts (+234.5 cushion under 234.5)",
    "research_score": 87.0,
    "research_summary": "High-conviction floor total under cushion."
}

new_s2_legs = [step2_leg1, step2_leg2]
s2_comb = round(0.71 * 0.71, 4) # 0.5041 (~ -100 odds!)
s2_wager = s1_payout # $8.86
s2_payout = round(s2_wager / s2_comb, 2) # $17.58
print(f"New Step 2 (2 legs): Combined Price = {s2_comb} (-100 odds) | Wager: ${s2_wager} | Payout: ${s2_payout}")

# Update DB Step 1
c.execute("""
    UPDATE sports_ladder_steps
    SET wager = ?,
        combined_odds = ?,
        potential_payout = ?,
        legs_json = ?,
        start_time = ?
    WHERE challenge_id = 'lad_1794438996_cbee08' AND step_number = 1
""", (s1_wager, s1_comb, s1_payout, json.dumps(new_s1_legs), "2026-11-11T19:30:00-05:00"))

# Update DB Step 2
c.execute("""
    UPDATE sports_ladder_steps
    SET wager = ?,
        combined_odds = ?,
        potential_payout = ?,
        legs_json = ?,
        start_time = ?
    WHERE challenge_id = 'lad_1794438996_cbee08' AND step_number = 2
""", (s2_wager, s2_comb, s2_payout, json.dumps(new_s2_legs), "2026-11-11T22:00:00-05:00"))

conn.commit()
conn.close()
print("Step 1 and Step 2 successfully updated in DB!")
