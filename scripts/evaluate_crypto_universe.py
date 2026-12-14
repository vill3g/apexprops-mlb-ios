import sys
sys.path.insert(0, r"C:\Users\Vill3\Desktop\kalshi-ai-trader")

import sqlite3
from backend.database.models import DB_PATH, get_all_active_users
from backend.btc.gemini_15m_gate import resolve_5_tier_authority

print("=== 1. Active Users & Universe State ===")
users = get_all_active_users()
print(f"Total active users: {len(users)}")
for u in users:
    print(f"  User {u['id']} ({u['username']}): universe={u.get('trading_universe')}, mode={u.get('trading_mode')}, AI={u.get('ai_enabled')}, EIT={u.get('gemini_every_interval_enabled')}, style={u.get('trading_style')}")

print("\n=== 2. Trade Database Audit (Last 20 Trades) ===")
conn = sqlite3.connect(DB_PATH)
conn.row_factory = sqlite3.Row
trades = conn.execute("SELECT * FROM trades ORDER BY id DESC LIMIT 20").fetchall()
wins = 0
losses = 0
open_trades = 0
total_pnl = 0.0

for t in trades:
    d = dict(t)
    pnl = float(d.get("pnl") or 0.0)
    st = str(d.get("status")).upper()
    if st == "CLOSED":
        if pnl > 0:
            wins += 1
        else:
            losses += 1
        total_pnl += pnl
    elif st == "OPEN":
        open_trades += 1
    print(f"  Trade #{d.get('id')} (UID {d.get('user_id')}): {d.get('ticker')} | {d.get('side')} {d.get('count')}x @ {d.get('entry_price')} | Status: {st} | Exit: {d.get('exit_reason')} | PnL: ${pnl:.2f} | Mode: {d.get('mode')}")

closed = wins + losses
wr = (wins / closed * 100.0) if closed > 0 else 0.0
print(f"\nRecent Closed Stats: {wins}W - {losses}L ({wr:.1f}% WR) | Net PnL: ${total_pnl:.2f} | Open: {open_trades}")

print("\n=== 3. Singularity Pro & EIT Authority Execution Smoke Test ===")
sample_dossier = {
    "asset": "BTC",
    "contract": {
        "current_spot": 96620.0,
        "strike": 96550.0,
        "seconds_elapsed_in_15m_candle": 145.0
    },
    "kalshi_orderbook": {
        "yes_ask": 0.54,
        "no_ask": 0.48
    }
}
res = resolve_5_tier_authority(
    dossier=sample_dossier,
    spot=96620.0,
    strike=96550.0,
    sec_elapsed=145.0,
    asset="BTC"
)
print(f"Authority Tier: {res.get('tier')} - {res.get('tier_name')}")
print(f"Selected Direction: {res.get('direction')} ({res.get('confidence')}%)")
print(f"Reason: {res.get('reason')}")
print(f"Playbook: {res.get('playbook')}")
conn.close()
