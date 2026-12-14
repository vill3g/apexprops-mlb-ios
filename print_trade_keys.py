import sqlite3, json

conn = sqlite3.connect('C:/Users/Vill3/Desktop/kalshi-ai-trader/backend/data/trades.db')
c = conn.cursor()
c.execute("SELECT raw_json FROM trades WHERE asset IN ('BTC', 'ETH') AND raw_json IS NOT NULL ORDER BY timestamp DESC LIMIT 1")
row = c.fetchone()
if row:
    d = json.loads(row[0])
    for k, v in d.items():
        s = f"  {k}: {str(v)[:80]}"
        print(s.encode('ascii', 'ignore').decode('ascii'))
