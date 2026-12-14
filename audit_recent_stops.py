import sqlite3

conn = sqlite3.connect('backend/data/users.db')
conn.row_factory = sqlite3.Row

trades = conn.execute("""
    SELECT id, user_id, ticker, side, entry_price, exit_price, pnl, exit_reason, status, timestamp 
    FROM trades 
    WHERE status = 'CLOSED' AND exit_reason LIKE '%STOP%'
    ORDER BY rowid DESC LIMIT 10
""").fetchall()

print(f"Recent STOP-triggered trades in users.db: {len(trades)}")
for t in trades:
    print(f"User {t['user_id']} | {t['ticker']} ({t['side']}) | Entry: ${t['entry_price']} -> Exit: ${t['exit_price']} | PnL: ${t['pnl']} | Reason: {t['exit_reason']} | Time: {t['timestamp']}")
