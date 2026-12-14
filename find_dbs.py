import sqlite3, glob, os

dbs = glob.glob('C:/Users/Vill3/Desktop/kalshi-ai-trader/**/*.db', recursive=True) + glob.glob('C:/Users/Vill3/.gemini/antigravity/scratch/**/*.db', recursive=True)
for db in dbs:
    try:
        conn = sqlite3.connect(db)
        tables = [t[0] for t in conn.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall()]
        ladder_tbls = [t for t in tables if 'ladder' in t.lower() or 'step' in t.lower()]
        if ladder_tbls:
            print(f"DB: {db} -> {ladder_tbls}")
    except Exception as e:
        pass
