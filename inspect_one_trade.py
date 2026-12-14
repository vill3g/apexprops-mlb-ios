import sqlite3, json

conn = sqlite3.connect(r'C:\Users\Vill3\Desktop\kalshi-ai-trader\backend\data\users.db')
c = conn.cursor()
c.execute("SELECT raw_json FROM trades WHERE id = '01a1c7b3-8f20-7c64-a425-e2c1b41d7c54'")
row = c.fetchone()
if row:
    d = json.loads(row[0])
    for k, v in d.items():
        print(f"{k}: {v}")
conn.close()
