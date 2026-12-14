import sqlite3
import json

db_path = r"C:\Users\Vill3\Desktop\kalshi-ai-trader\backend\data\users.db"
conn = sqlite3.connect(db_path)
c = conn.cursor()

c.execute("PRAGMA table_info(trades)")
cols = [r[1] for r in c.fetchall()]

c.execute("SELECT * FROM trades WHERE user_id = 7 ORDER BY rowid DESC LIMIT 10")
rows = c.fetchall()
print(f"Total rows found for user 7: {len(rows)}")
for r in rows:
    d = dict(zip(cols, r))
    print("="*60)
    print(f"ID: {d.get('id')} | Ticker: {d.get('ticker')} | Side: {d.get('side')} | Entry: {d.get('entry_price')} | Exit: {d.get('exit_price')} | PnL: {d.get('pnl')}")
    print(f"Status: {d.get('status')} | Exit Reason: {d.get('exit_reason')} | Timestamp: {d.get('timestamp')}")
    print(f"Mode: {d.get('mode')} | Trading Style: {d.get('trading_style')}")
    rj_str = d.get('raw_json')
    if rj_str:
        try:
            rj = json.loads(rj_str)
            print("Raw JSON snippet:")
            for k in ['catalyst', 'signal_direction', 'reasoning', 'reversal_mandate', 'reversal_reason', 'confluence_score', 'veto_reason']:
                if k in rj:
                    print(f"  {k}: {rj[k]}")
            # Also print arbiter or council if present
            for k, v in rj.items():
                if any(x in k.lower() for x in ['arbiter', 'council', 'confluence', 'trend', 'mandate', 'realign', 'sniper']):
                    print(f"  {k}: {v}")
        except Exception as e:
            print("raw_json err:", e)
