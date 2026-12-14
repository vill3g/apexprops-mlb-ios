import sqlite3
import json

db_path = r"C:\Users\Vill3\Desktop\kalshi-ai-trader\backend\data\users.db"
conn = sqlite3.connect(db_path)
c = conn.cursor()

c.execute("SELECT raw_json FROM trades WHERE id = 'be82753a-651e-4772-a5a4-d83e8ace15c3'")
row = c.fetchone()
print(json.dumps(json.loads(row[0]), indent=2))
