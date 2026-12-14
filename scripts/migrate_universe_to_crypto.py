"""One-off migration: stored trading_universe FINANCIAL (and its legacy spellings) -> CRYPTO.

Usage: python -I scripts/migrate_universe_to_crypto.py [--apply]   (dry run unless --apply)
Back up backend/data/users.db first.
"""
import os
import sqlite3
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DB = os.path.join(ROOT, "backend", "data", "users.db")
LEGACY = ("FINANCIAL", "CRYPTO/FOREX", "CRYPTO_FOREX", "FOREX")
apply = "--apply" in sys.argv

con = sqlite3.connect(DB)
before = con.execute("SELECT trading_universe, COUNT(*) FROM users GROUP BY trading_universe").fetchall()
print("before:", before)
placeholders = ",".join("?" * len(LEGACY))
rows = con.execute(f"SELECT COUNT(*) FROM users WHERE UPPER(trading_universe) IN ({placeholders})", LEGACY).fetchone()[0]
print(f"rows to migrate: {rows}")
if apply:
    con.execute(f"UPDATE users SET trading_universe = 'CRYPTO' WHERE UPPER(trading_universe) IN ({placeholders})", LEGACY)
    con.commit()
    print("after:", con.execute("SELECT trading_universe, COUNT(*) FROM users GROUP BY trading_universe").fetchall())
else:
    print("dry run: pass --apply to write")
con.close()
