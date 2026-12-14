import sqlite3
import json

db_candidates = [
    r"C:\Users\Vill3\Desktop\kalshi-ai-trader\backend\data\trades.db",
    r"C:\Users\Vill3\Desktop\kalshi-ai-trader\backend\data\kalshi_trades.db",
    r"C:\Users\Vill3\Desktop\kalshi-ai-trader\backend\data\trading_engine.db",
    r"C:\Users\Vill3\Desktop\kalshi-ai-trader\trades.db",
    r"C:\Users\Vill3\Desktop\kalshi-ai-trader\kalshi_trades.db",
    r"C:\Users\Vill3\Desktop\kalshi-ai-trader\data\trades.db"
]

for db in db_candidates:
    try:
        conn = sqlite3.connect(db)
        c = conn.cursor()
        c.execute("SELECT name FROM sqlite_master WHERE type='table'")
        tbls = [r[0] for r in c.fetchall()]
        print(f"DB: {db} -> Tables: {tbls}")
        for t in tbls:
            if 'trade' in t or 'pos' in t:
                c.execute(f"SELECT COUNT(*) FROM {t}")
                cnt = c.fetchone()[0]
                print(f"   Table {t}: count={cnt}")
                if cnt > 0:
                    c.execute(f"PRAGMA table_info({t})")
                    cols = [r[1] for r in c.fetchall()]
                    c.execute(f"SELECT * FROM {t} ORDER BY rowid DESC LIMIT 3")
                    for row in c.fetchall():
                        d = dict(zip(cols, row))
                        print(f"      sample: id={d.get('id') or d.get('trade_id')} ticker={d.get('ticker')} side={d.get('side')} pnl={d.get('pnl') or d.get('realized_pnl')} created={d.get('created_at') or d.get('opened_at') or d.get('timestamp')}")
    except Exception as e:
        print(f"Err {db}: {e}")
