import sqlite3, os

db_paths = [
    r'C:\Users\Vill3\Desktop\kalshi-ai-trader\backend\data\sports_ladder.db',
    r'C:\Users\Vill3\Desktop\kalshi-ai-trader\data\sports_ladder.db',
    r'C:\Users\Vill3\Desktop\kalshi-ai-trader\trades.db',
    r'C:\Users\Vill3\Desktop\kalshi-ai-trader\backend\data\trades.db',
]

for p in db_paths:
    if os.path.exists(p):
        print("Checking DB:", p)
        conn = sqlite3.connect(p)
        cursor = conn.cursor()
        cursor.execute("SELECT name FROM sqlite_master WHERE type='table';")
        tables = [r[0] for r in cursor.fetchall()]
        print("Tables:", tables)
        for t in tables:
            if 'trade' in t.lower() or 'order' in t.lower() or 'ladder' in t.lower() or 'position' in t.lower():
                cursor.execute(f"PRAGMA table_info({t});")
                cols = [c[1] for c in cursor.fetchall()]
                print(f"Table {t} columns:", cols)
                try:
                    cursor.execute(f"SELECT * FROM {t} WHERE status = 'OPEN' or status = 'open' LIMIT 5;")
                    rows = cursor.fetchall()
                    if rows:
                        print(f"Table {t} OPEN rows count:", len(rows))
                        for row in rows:
                            print("Row:", dict(zip(cols, row)))
                except Exception as e:
                    pass
        conn.close()
