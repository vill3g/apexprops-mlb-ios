import sqlite3, json

conn = sqlite3.connect('backend/data/sports_ladder.db')
conn.row_factory = sqlite3.Row
step = conn.execute("SELECT * FROM sports_ladder_steps WHERE challenge_id = 'lad_1793474618_43fb65' AND step_number = 1").fetchone()
if step:
    legs = json.loads(step['legs_json'])
    for l in legs:
        if 'UTEP' in l.get('matchup', ''):
            print(json.dumps(l, indent=2))
