import sqlite3, json

sconn = sqlite3.connect('C:/Users/Vill3/Desktop/kalshi-ai-trader/backend/data/sports_ladder.db')
sc = sconn.cursor()

sc.execute("SELECT legs_json FROM sports_ladder_steps WHERE challenge_id = 'lad_1794040321_a17e20' AND step_number = 2")
legs = json.loads(sc.fetchone()[0])
for l in legs:
    print(l)
