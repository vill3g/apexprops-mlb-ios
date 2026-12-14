import sqlite3, json

conn = sqlite3.connect(r'C:\Users\Vill3\Desktop\kalshi-ai-trader\backend\data\users.db')
c = conn.cursor()
c.execute("SELECT id, ticker, status, pnl, count, entry_price, exit_price, mode, raw_json FROM trades WHERE user_id = 7 AND status != 'CLOSED' ORDER BY rowid DESC")
rows = c.fetchall()
print(f"User 7 non-closed trades: {len(rows)}")
for r in rows:
    print("ID:", r[0], "Ticker:", r[1], "Status:", r[2], "PnL:", r[3], "Count:", r[4], "Entry:", r[5], "Exit:", r[6], "Mode:", r[7])
    if r[8]:
        rj = json.loads(r[8])
        print("   raw_json:", {k: v for k, v in rj.items() if k in ['pnl', 'live_pnl', 'pnl_dollars', 'status', 'cost', 'trade_size_dollars', 'wager']})

conn.close()
