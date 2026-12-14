import sqlite3
import json

db_path = r"C:\Users\Vill3\Desktop\kalshi-ai-trader\backend\data\users.db"
conn = sqlite3.connect(db_path)
c = conn.cursor()

c.execute("SELECT id, ticker, side, entry_price, exit_price, pnl, exit_reason, timestamp, raw_json FROM trades WHERE user_id = 7 ORDER BY rowid DESC LIMIT 8")
rows = c.fetchall()

for r in rows:
    tid, ticker, side, entry, exit_p, pnl, reason, ts, rj_str = r
    print("="*70)
    print(f"Trade {tid} | {ticker} | Side: {side} | Entry: {entry} | Exit: {exit_p} | PnL: {pnl} | Reason: {reason} | Time: {ts}")
    if rj_str:
        try:
            rj = json.loads(rj_str)
            print("Reasoning:")
            print(rj.get('reasoning'))
            print("Model confidence:", rj.get('model_confidence'))
            print("Signal direction:", rj.get('signal_direction'))
            print("Catalyst:", rj.get('catalyst'))
            print("Confluence score:", rj.get('directional_confluence_score'))
            print("Factors:", rj.get('confluence_factors'))
        except Exception as e:
            print("err:", e)
