import sqlite3, json

db_path = "backend/data/sports_ladder.db"
conn = sqlite3.connect(db_path)
conn.row_factory = sqlite3.Row

print("=== sports_ladder.db ===")
tables = [t[0] for t in conn.cursor().execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall()]
print("Tables:", tables)

challenges = conn.execute("SELECT * FROM sports_ladder_challenge").fetchall()
print(f"\nChallenges ({len(challenges)}):")
for ch in challenges:
    print(dict(ch))

steps = conn.execute("SELECT * FROM sports_ladder_steps ORDER BY step_number").fetchall()
print(f"\nSteps ({len(steps)}):")
for s in steps:
    sd = dict(s)
    legs = json.loads(sd.get('legs_json') or '[]')
    print(f"Step {sd.get('step_number')}: status={sd.get('status')}, wager={sd.get('wager_amount')}, payout={sd.get('settled_payout')}")
    for leg in legs:
        print(f"   {leg.get('ticker')} | {leg.get('matchup')} | {leg.get('side')} | {leg.get('price')} | status={leg.get('status')} | won={leg.get('hit_label')}")
