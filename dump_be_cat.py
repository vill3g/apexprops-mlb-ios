import sqlite3
import json

conn = sqlite3.connect(r'C:\Users\Vill3\Desktop\kalshi-ai-trader\backend\data\users.db')
c = conn.cursor()
c.execute("SELECT raw_json FROM trades WHERE id = 'be82753a-651e-4772-a5a4-d83e8ace15c3'")
row = c.fetchone()
d = json.loads(row[0])
for cat in d.get('catalysts', []):
    print(cat.encode('ascii', errors='backslashreplace').decode('ascii'))
