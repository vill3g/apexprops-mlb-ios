import sqlite3, json

conn = sqlite3.connect("backend/data/sports_ladder.db")
conn.row_factory = sqlite3.Row

step = conn.execute("""
    SELECT * FROM sports_ladder_steps 
    WHERE challenge_id = 'lad_1793474618_43fb65'
    ORDER BY step_number
""").fetchall()

print(f"Steps for active challenge ({len(step)}):")
for s in step:
    sd = dict(s)
    print(f"Step {sd.get('step_number')}: id={sd.get('step_id')}, status={sd.get('status')}, order_id={sd.get('order_id')}")
    print(f"Legs: {sd.get('legs_json')}")
