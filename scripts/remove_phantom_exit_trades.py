"""
Remove phantom "Kalshi Manual Trade" rows created by the old order reconciler.

When the bot closed a NO position (stop-loss / take-profit / close), it placed a
reduce-only bid on the YES book. Kalshi reports that as a YES *buy*, and the old
reconciler in backend/auth/routes.py inserted it as a new losing manual trade.

A row is treated as phantom only if ALL of these hold:
  * trading_style = MANUAL_KALSHI, mode = LIVE
  * same user and same market as one of the bot's own trades
  * the opposite side of that bot trade
  * placed within 60 seconds after that bot trade was closed by a stop / take-profit / close

Usage (from the kalshi-ai-trader folder):
  .venv\\Scripts\\python.exe scripts\\remove_phantom_exit_trades.py          <- dry run, changes nothing
  .venv\\Scripts\\python.exe scripts\\remove_phantom_exit_trades.py --apply  <- backs up users.db, then deletes
"""
import json
import os
import shutil
import sqlite3
import sys
import time
from datetime import datetime, timedelta, timezone

DB_PATH = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "backend", "data", "users.db")
ET = timezone(timedelta(hours=-4))
WINDOW_SECONDS = 60


def to_epoch(v):
    """Timestamps in this table come in several formats (ISO with offset, UTC 'Z',
    '01:13:01 AM ET' strings, epoch floats)."""
    if v is None or v == "":
        return None
    if isinstance(v, (int, float)):
        v = float(v)
        return v / 1000.0 if v > 1e11 else v
    s = str(v).strip()
    try:
        return float(s)
    except ValueError:
        pass
    s = s.replace(" ET", "").replace("Z", "+00:00")
    for fmt in (None, "%Y-%m-%d %I:%M:%S %p", "%Y-%m-%d %H:%M:%S"):
        try:
            d = datetime.fromisoformat(s) if fmt is None else datetime.strptime(s, fmt)
            if d.tzinfo is None:
                d = d.replace(tzinfo=ET)
            return d.timestamp()
        except ValueError:
            continue
    return None


def find_phantoms(conn):
    conn.row_factory = sqlite3.Row
    rows = [dict(r) for r in conn.execute(
        "SELECT id, user_id, ticker, side, entry_price, exit_price, count, pnl, exit_reason, "
        "trading_style, mode, timestamp, settled_at, raw_json FROM trades WHERE mode = 'LIVE'")]
    exits = []
    for r in rows:
        er = str(r["exit_reason"] or "").upper()
        if r["trading_style"] == "MANUAL_KALSHI":
            continue
        if not any(k in er for k in ("STOP", "PROFIT", "TRAILING", "CLOSE")):
            continue
        se = to_epoch(r["settled_at"])
        if se:
            exits.append((r, se))
    phantoms = []
    for m in rows:
        if m["trading_style"] != "MANUAL_KALSHI":
            continue
        created = to_epoch(m["timestamp"])
        if created is None:
            try:
                created = to_epoch(json.loads(m["raw_json"] or "{}").get("created_at"))
            except Exception:
                created = None
        if created is None:
            continue
        for b, se in exits:
            if (b["user_id"] == m["user_id"] and b["ticker"] == m["ticker"]
                    and str(b["side"]).upper() != str(m["side"]).upper()
                    and 0 <= created - se <= WINDOW_SECONDS
                    and abs(float(b["count"] or 0) - float(m["count"] or 0)) < 0.01):
                phantoms.append((m, b, created - se))
                break
    return phantoms


def main():
    apply = "--apply" in sys.argv
    db_path = os.path.abspath(DB_PATH)
    if not os.path.exists(db_path):
        sys.exit(f"users.db not found at {db_path}")
    conn = sqlite3.connect(db_path, timeout=30)
    phantoms = find_phantoms(conn)
    total = 0.0
    print(f"{'user':>5}  {'market':<26} {'side':<4} {'entry':>5} {'pnl':>6}  closes bot trade (exit, seconds later)")
    for m, b, gap in phantoms:
        total += float(m["pnl"] or 0)
        print(f"{m['user_id']:>5}  {m['ticker']:<26} {m['side']:<4} {float(m['entry_price'] or 0):>5.2f} "
              f"{float(m['pnl'] or 0):>6.2f}  {b['id'][:8]} {b['side']} {b['exit_reason']} (+{gap:.0f}s)")
    print(f"\n{len(phantoms)} phantom rows, total fake P&L {total:+.2f}")
    if not phantoms:
        return
    if not apply:
        print("\nDry run - nothing changed. Re-run with --apply to delete them (users.db is backed up first).")
        return
    backup = f"{db_path}.bak_before_phantom_cleanup_{int(time.time())}"
    src = sqlite3.connect(db_path, timeout=30)
    dst = sqlite3.connect(backup)
    with dst:
        src.backup(dst)  # consistent copy even while the app is running
    dst.close()
    src.close()
    print(f"Backup written: {backup}")
    with conn:
        conn.executemany("DELETE FROM trades WHERE id = ? AND trading_style = 'MANUAL_KALSHI'",
                         [(m["id"],) for m, _, _ in phantoms])
    print(f"Deleted {len(phantoms)} rows.")
    conn.close()


if __name__ == "__main__":
    main()
