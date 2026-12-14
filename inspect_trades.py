import sqlite3
import json

db_path = r"C:\Users\Vill3\Desktop\kalshi-ai-trader\backend\data\users.db"
conn = sqlite3.connect(db_path)
c = conn.cursor()

c.execute("SELECT name FROM sqlite_master WHERE type='table'")
tables = [r[0] for r in c.fetchall()]
print("Tables:", tables)

for tbl in ['trades', 'paper_positions', 'positions']:
    if tbl in tables:
        print(f"\n--- Checking table {tbl} ---")
        c.execute(f"PRAGMA table_info({tbl})")
        cols = [r[1] for r in c.fetchall()]
        print("Columns:", cols)
        
        c.execute(f"SELECT * FROM {tbl} ORDER BY id DESC LIMIT 8")
        rows = c.fetchall()
        for row in rows:
            d = dict(zip(cols, row))
            rj = {}
            if 'raw_json' in d and d['raw_json']:
                try:
                    rj = json.loads(d['raw_json'])
                except:
                    pass
            print(f"ID={d.get('id')} Ticker={d.get('ticker')} Side={d.get('side')} Entry={d.get('entry_price')} Exit={d.get('exit_price')} PnL={d.get('pnl') or d.get('realized_pnl')} Reason={d.get('exit_reason') or d.get('reason')} Opened={d.get('opened_at') or d.get('created_at')} Closed={d.get('closed_at')}")
            if rj:
                print(f"  Catalyst: {rj.get('catalyst')}")
                print(f"  Signal Direction: {rj.get('signal_direction')}")
                print(f"  Reasoning: {str(rj.get('reasoning'))[:250]}")
