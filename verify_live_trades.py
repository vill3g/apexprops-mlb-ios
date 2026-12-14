import sqlite3
import json

db_path = r'C:\Users\Vill3\Desktop\kalshi-ai-trader\backend\data\users.db'
conn = sqlite3.connect(db_path)
c = conn.cursor()

c.execute("SELECT id, user_id, ticker, side, entry_price, status, raw_json FROM trades WHERE status = 'OPEN'")
open_trades = c.fetchall()
print(f"Open trades: {len(open_trades)}")
for t in open_trades:
    print(t[:6])

c.execute("SELECT id, user_id, ticker, side, entry_price, exit_price, pnl, exit_reason, timestamp, settled_at FROM trades ORDER BY rowid DESC LIMIT 5")
recent = c.fetchall()
print(f"\nMost recent 5 trades:")
for r in recent:
    print(r)
