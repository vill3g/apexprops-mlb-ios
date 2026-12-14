import sqlite3

conn = sqlite3.connect(r'C:\Users\Vill3\Desktop\kalshi-ai-trader\backend\data\sports_ladder.db')
c = conn.cursor()
for table in ['sports_ladder_challenge', 'sports_ladder_steps']:
    c.execute(f"PRAGMA table_info({table})")
    print(f"Table {table}:", [row[1] for row in c.fetchall()])
