import sys
sys.path.insert(0, r"C:\Users\Vill3\Desktop\kalshi-ai-trader")

import sqlite3
from backend.database.models import DB_PATH

conn = sqlite3.connect(DB_PATH)
conn.row_factory = sqlite3.Row

# Get real historical trades (excluding stress-test / synthetic orphan cleanup rows)
rows = conn.execute("""
    SELECT id, user_id, ticker, side, count, entry_price, exit_price, pnl, status, exit_reason, mode
    FROM trades
    WHERE ticker LIKE 'KXBTC%' AND exit_reason NOT LIKE '%ORPHAN%' AND exit_reason NOT LIKE '%STRESS%'
    ORDER BY id DESC
    LIMIT 100
""").fetchall()

print(f"Total non-stress BTC trades found: {len(rows)}")
wins = [r for r in rows if float(r['pnl'] or 0) > 0]
losses = [r for r in rows if float(r['pnl'] or 0) < 0]
total_pnl = sum(float(r['pnl'] or 0) for r in rows)

print(f"Stats: {len(wins)}W - {len(losses)}L ({len(wins)/(len(wins)+len(losses))*100 if (len(wins)+len(losses))>0 else 0:.1f}% WR) | Total PnL: ${total_pnl:.2f}")
for r in rows[:10]:
    print(f"  {r['id']} | {r['ticker']} | {r['side']} | PnL: ${float(r['pnl'] or 0):.2f} | Exit: {r['exit_reason']}")
conn.close()
