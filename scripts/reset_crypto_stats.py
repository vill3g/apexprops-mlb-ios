import os
import sys
import time
import json
import shutil
import sqlite3

APP_DIR = r"C:\Users\Vill3\Desktop\kalshi-ai-trader"
sys.path.insert(0, APP_DIR)

DB_PATH = os.path.join(APP_DIR, "backend", "data", "users.db")
BACKUP_DIR = os.path.join(APP_DIR, "backups")
os.makedirs(BACKUP_DIR, exist_ok=True)

ts_str = time.strftime("%Y%m%d_%H%M%S")
db_backup_path = os.path.join(BACKUP_DIR, f"users_db_backup_{ts_str}.db")

print(f"1. Creating full database backup at: {db_backup_path}")
shutil.copy2(DB_PATH, db_backup_path)

def classify_trade(t):
    tk = str(t.get("ticker") or "").upper()
    st = str(t.get("trading_style") or "").upper()
    rs = str(t.get("reason") or "").upper()
    raw_j = t.get("raw_json")
    d = {}
    if raw_j:
        try:
            d = json.loads(raw_j) if isinstance(raw_j, str) else raw_j
        except Exception:
            d = {}
    asset = str(d.get("asset") or "").upper()

    is_sports = (
        bool(d.get("sport")) or 
        any(sp in tk for sp in ("NBA", "NFL", "MLB", "NHL", "SOC", "WTA", "ATP", "UFC", "MMA", "TEN", "KBO", "NPB", "KXMVECROSSCATEGORY", "KXNCAAF", "KXUCL", "KXMLS", "KXDIMAYOR", "KXBRASILEIRO")) or
        any(s in st for s in ("SPORTS", "PARLAY", "LADDER", "MVE", "SHADOW_INCOME")) or
        "SPORTS" in rs or "PARLAY" in rs or "LADDER" in rs
    )
    if is_sports:
        return "SPORTS"

    is_crypto = (
        any(c in tk for c in ("BTC", "ETH", "SOL", "DOGE")) or 
        asset in ("BTC", "ETH", "SOL", "DOGE") or 
        ("15M" in tk and not any(disc in tk for disc in ("GOLD", "EURUSD", "GBPUSD", "USDJPY", "AUDUSD", "NDQ")))
    )
    if is_crypto:
        return "CRYPTO"

    return "DISCONTINUED"

conn = sqlite3.connect(DB_PATH)
conn.row_factory = sqlite3.Row
c = conn.cursor()

user_id = 7
print(f"2. Inspecting trades for user_id={user_id}...")
c.execute("SELECT * FROM trades WHERE user_id = ?", (user_id,))
all_user_trades = [dict(r) for r in c.fetchall()]

crypto_trade_ids = []
crypto_trades_list = []
sports_count = 0
other_count = 0

for t in all_user_trades:
    u = classify_trade(t)
    if u == "CRYPTO":
        crypto_trade_ids.append(t["id"])
        crypto_trades_list.append(t)
    elif u == "SPORTS":
        sports_count += 1
    else:
        other_count += 1

print(f"Found {len(crypto_trade_ids)} CRYPTO trades to reset/archive.")
print(f"Preserving {sports_count} SPORTS trades and {other_count} OTHER trades.")

# 3. Write JSON archive for user 7
user_dir = os.path.join(APP_DIR, "data", "users", str(user_id))
os.makedirs(user_dir, exist_ok=True)
json_archive_path = os.path.join(user_dir, f"crypto_trades_archive_{ts_str}.json")
with open(json_archive_path, "w", encoding="utf-8") as f:
    json.dump(crypto_trades_list, f, indent=2, default=str)
print(f"3. Saved JSON archive of {len(crypto_trades_list)} crypto trades to: {json_archive_path}")

# 4. Create SQLite trades_archive table and insert records
c.execute("""
    CREATE TABLE IF NOT EXISTS trades_archive (
        archive_id INTEGER PRIMARY KEY AUTOINCREMENT,
        archived_at REAL,
        archive_reason TEXT,
        id TEXT,
        user_id INTEGER,
        ticker TEXT,
        side TEXT,
        entry_price REAL,
        exit_price REAL,
        count INTEGER,
        pnl REAL,
        status TEXT,
        mode TEXT,
        reason TEXT,
        exit_reason TEXT,
        trading_style TEXT,
        signal_source TEXT,
        timestamp REAL,
        settled_at REAL,
        ml_reasoning TEXT,
        catalysts TEXT,
        raw_json TEXT,
        min_seen_bid REAL
    )
""")

now_ts = time.time()
archive_rows = []
for t in crypto_trades_list:
    archive_rows.append((
        now_ts,
        "CRYPTO_STATS_RESET_FRESH_SHADOW_AI",
        t.get("id"),
        t.get("user_id"),
        t.get("ticker"),
        t.get("side"),
        t.get("entry_price"),
        t.get("exit_price"),
        t.get("count"),
        t.get("pnl"),
        t.get("status"),
        t.get("mode"),
        t.get("reason"),
        t.get("exit_reason"),
        t.get("trading_style"),
        t.get("signal_source"),
        t.get("timestamp"),
        t.get("settled_at"),
        t.get("ml_reasoning"),
        t.get("catalysts"),
        t.get("raw_json"),
        t.get("min_seen_bid")
    ))

c.executemany("""
    INSERT INTO trades_archive (
        archived_at, archive_reason, id, user_id, ticker, side, entry_price, exit_price,
        count, pnl, status, mode, reason, exit_reason, trading_style, signal_source,
        timestamp, settled_at, ml_reasoning, catalysts, raw_json, min_seen_bid
    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
""", archive_rows)

print(f"4. Inserted {len(archive_rows)} trades into SQLite trades_archive table.")

# 5. Remove crypto trades from active trades table
if crypto_trade_ids:
    batch_size = 500
    deleted_total = 0
    for i in range(0, len(crypto_trade_ids), batch_size):
        batch = crypto_trade_ids[i:i+batch_size]
        placeholders = ",".join("?" for _ in batch)
        c.execute(f"DELETE FROM trades WHERE user_id = ? AND id IN ({placeholders})", (user_id, *batch))
        deleted_total += c.rowcount
    print(f"5. Deleted {deleted_total} crypto trades from active trades table for user {user_id}.")

# 6. Archive user 7 trades_history.json
hist_path = os.path.join(user_dir, "trades_history.json")
hist_archive_path = os.path.join(user_dir, "trades_history_archive.json")
if os.path.exists(hist_path):
    try:
        with open(hist_path, "r", encoding="utf-8") as f:
            existing_hist = json.load(f)
        if not isinstance(existing_hist, list):
            existing_hist = []
    except Exception:
        existing_hist = []

    if existing_hist:
        existing_arch = []
        if os.path.exists(hist_archive_path):
            try:
                with open(hist_archive_path, "r", encoding="utf-8") as f:
                    existing_arch = json.load(f)
            except Exception:
                existing_arch = []
        existing_arch.extend(existing_hist)
        with open(hist_archive_path, "w", encoding="utf-8") as f:
            json.dump(existing_arch, f, indent=2)
    with open(hist_path, "w", encoding="utf-8") as f:
        json.dump([], f, indent=2)
    print("6. Cleared user trades_history.json and archived legacy items.")

# 7. Update user 7 settings: fresh paper balance $500, Shadow AI
c.execute("""
    UPDATE users
    SET paper_balance = 500.0,
        model_choice = 'shadow-ai',
        trading_style = 'SHADOW_AI',
        signal_source = 'SHADOW_AI',
        pure_ai_mode = 1,
        ai_enabled = 1
    WHERE id = ?
""", (user_id,))
conn.commit()
conn.close()
print("7. Updated user 7 configuration to Shadow AI with $500.00 paper balance.")

# 8. Invalidate SaaS user cache
try:
    from backend.btc.auto_executor import invalidate_saas_users_cache
    invalidate_saas_users_cache(user_id)
    print("8. Successfully invalidated SaaS user cache.")
except Exception as e:
    print(f"8. Cache invalidation note: {e}")

# 9. Verify TradeStore get_equity_curve(7)
from backend.database.trade_store import TradeStore
eq = TradeStore.get_equity_curve(user_id)
print("\n=== VERIFICATION RESULTS ===")
print("Crypto stats:", eq.get("crypto_stats"))
print("Sports stats:", eq.get("sports_stats"))
print("All stats:", eq.get("all_stats"))
print("Total equity points:", len(eq.get("points", [])))
print("============================\n")
