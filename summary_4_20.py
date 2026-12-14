import sqlite3, json

conn = sqlite3.connect(r'C:\Users\Vill3\Desktop\kalshi-ai-trader\backend\data\sports_ladder.db')
c = conn.cursor()
c.execute("SELECT step_number, status, wager, potential_payout, legs_json FROM sports_ladder_steps WHERE challenge_id='lad_1793923022_6ce23e' AND step_number >= 4 ORDER BY step_number ASC")
rows = c.fetchall()

print("STEP BREAKDOWN (Steps 4-20):")
print("-" * 80)
for r in rows:
    step_no, status, wager, payout, legs_str = r
    legs = json.loads(legs_str) if legs_str else []
    prices = [round(float(l.get('price', 0)), 2) for l in legs]
    min_p = min(prices) if prices else 0
    max_p = max(prices) if prices else 0
    avg_p = round(sum(prices)/len(prices), 2) if prices else 0
    below = [p for p in prices if p < 0.88]
    sports = set(l.get('sport', '') for l in legs)
    print(f"Step {step_no:2d} | Wager: ${wager:>9.2f} -> Payout: ${payout:>12.2f} | {len(legs)} legs | Avg: {avg_p:.2f} [{min_p:.2f}-{max_p:.2f}] | Below 90%: {len(below)} | Sports: {','.join(sports)}")
