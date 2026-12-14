import sqlite3
import json

db_path = r"C:\Users\Vill3\Desktop\kalshi-ai-trader\backend\data\trades.db"
conn = sqlite3.connect(db_path)
c = conn.cursor()

c.execute("PRAGMA table_info(trades)")
cols = [r[1] for r in c.fetchall()]

c.execute("SELECT * FROM trades ORDER BY rowid DESC LIMIT 15")
rows = c.fetchall()

print(f"Total columns: {cols}")
for r in rows:
    d = dict(zip(cols, r))
    print("="*60)
    print(f"ID: {d.get('id')} | Ticker: {d.get('ticker')} | Side: {d.get('side')} | Entry: {d.get('entry_price')} | Exit: {d.get('exit_price')} | PnL: {d.get('pnl')}")
    print(f"Status: {d.get('status')} | Exit Reason: {d.get('exit_reason')} | Timestamp: {d.get('timestamp')}")
    print(f"User: {d.get('user_id')} | Trading Style: {d.get('trading_style')}")
    
    # Check ml_reasoning, catalysts, raw_json
    print(f"Catalysts: {d.get('catalysts')}")
    ml = str(d.get('ml_reasoning'))
    print(f"ML Reasoning (first 300 chars): {ml[:300]}")
    
    rj_str = d.get('raw_json')
    if rj_str:
        try:
            rj = json.loads(rj_str)
            print("Raw JSON keys:", list(rj.keys()))
            if 'decision' in rj:
                print("Decision:", rj['decision'])
            if 'confluence' in rj:
                print("Confluence:", rj['confluence'])
            if 'reversal' in rj:
                print("Reversal:", rj['reversal'])
            if 'council' in rj:
                print("Council:", rj['council'])
        except Exception as e:
            print("Raw json parse err:", e)
