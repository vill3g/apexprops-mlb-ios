"""
Comprehensive Crypto Universe Deep Audit.
Audits users, trading sizing, trades database, Kalshi 15M live crypto feeds, and paired buffer.
"""

import os
import sys
import sqlite3
import json
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO_ROOT))

def run_audit():
    print("=" * 60)
    print("  CRYPTO UNIVERSE DEEP AUDIT")
    print("=" * 60)

    # 1. Database Users Audit
    print("\n[1/4] AUDITING DATABASE USERS...")
    db_path = REPO_ROOT / "backend" / "data" / "users.db"
    conn = sqlite3.connect(str(db_path))
    conn.row_factory = sqlite3.Row
    users = [dict(u) for u in conn.execute("SELECT id, username, trading_mode, trading_universe, target_asset, pure_ai_mode, trade_size_dollars, paper_trade_size_dollars, model_choice FROM users").fetchall()]
    print(f"Total registered users: {len(users)}")
    
    crypto_users = [u for u in users if 'CRYPTO' in str(u.get('trading_universe') or '').upper() or str(u.get('trading_universe') or '') == '']
    print(f"Crypto universe users: {len(crypto_users)}")
    for cu in crypto_users[:8]:
        print(f"  User #{cu['id']} ({cu['username']}) | Mode: {cu['trading_mode']} | Target: {cu['target_asset']} | PureAI: {cu['pure_ai_mode']} | Live: ${cu['trade_size_dollars']} | Paper: ${cu['paper_trade_size_dollars']} | Model: {cu['model_choice']}")

    invalid_sizing = [u for u in users if (u.get('trade_size_dollars') or 0) <= 0 or (u.get('paper_trade_size_dollars') or 0) <= 0]
    print(f"Users with invalid sizing (<= 0): {len(invalid_sizing)}")
    assert len(invalid_sizing) == 0, f"Found users with invalid sizing: {invalid_sizing}"

    # Check User 7 Specifically
    u7 = next((u for u in users if u['id'] == 7), None)
    assert u7 is not None, "User 7 not found!"
    print(f"\n[User 7 Check]: Live Size: ${u7['trade_size_dollars']}, Paper Size: ${u7['paper_trade_size_dollars']}, PureAI: {u7['pure_ai_mode']}, Model: {u7['model_choice']}")
    assert u7['trade_size_dollars'] == 1.5, f"User 7 trade_size_dollars unexpected: {u7['trade_size_dollars']}"
    assert u7['paper_trade_size_dollars'] == 25.0, f"User 7 paper_trade_size_dollars unexpected: {u7['paper_trade_size_dollars']}"
    assert u7['pure_ai_mode'] == 1, f"User 7 pure_ai_mode unexpected: {u7['pure_ai_mode']}"

    # 2. Trades Table Audit
    print("\n[2/4] AUDITING TRADES TABLE INTEGRITY...")
    total_trades = conn.execute("SELECT COUNT(*) FROM trades").fetchone()[0]
    open_trades = conn.execute("SELECT COUNT(*) FROM trades WHERE status = 'OPEN'").fetchone()[0]
    corrupt_trades = conn.execute("SELECT COUNT(*) FROM trades WHERE ticker IS NULL OR ticker = ''").fetchone()[0]
    print(f"Total trades recorded: {total_trades}")
    print(f"Currently open positions: {open_trades}")
    print(f"Corrupt rows (null/empty ticker): {corrupt_trades}")
    assert corrupt_trades == 0, f"Found {corrupt_trades} corrupt trade records!"
    conn.close()

    # 3. Live Kalshi 15M Feeds
    print("\n[3/4] AUDITING LIVE KALSHI 15M CRYPTO MARKETS...")
    from backend.btc.kalshi_client import get_kalshi_15m_market
    for asset in ["BTC", "ETH", "SOL", "DOGE"]:
        m = get_kalshi_15m_market(asset)
        t = m.get("ticker", "UNKNOWN")
        strike = m.get("strike_price", 0)
        yes_ask = m.get("yes_ask", 0)
        no_ask = m.get("no_ask", 0)
        is_synth = "_SYNTH" in t or m.get("is_synthetic", False)
        print(f"  {asset:<4} -> {t:<28} | Strike: ${strike:>10,.2f} | YesAsk: ${yes_ask:.2f} | NoAsk: ${no_ask:.2f} | Synth: {is_synth}")
        assert not is_synth, f"{asset} resolved to synthetic fallback market!"
        assert t.startswith(f"KX{asset}15M"), f"{asset} ticker unexpected format: {t}"

    # 4. Paired Rollout Buffer & Drift Monitor
    print("\n[4/4] AUDITING PAIRED ROLLOUT BUFFER & SWARM ALIGNMENT...")
    from backend.btc.paired_rollout_logger import PAIRED_ROLLOUTS_PATH
    from backend.btc.swarm_drift_monitor import get_swarm_drift_metrics
    assert PAIRED_ROLLOUTS_PATH.exists(), f"Paired rollouts file does not exist at {PAIRED_ROLLOUTS_PATH}"
    with open(PAIRED_ROLLOUTS_PATH, "r", encoding="utf-8") as f:
        lines = f.readlines()
    print(f"Paired rollouts recorded: {len(lines)} lines")
    drift = get_swarm_drift_metrics()
    print(f"Swarm Drift Status: {drift['status']} (Grade: {drift['grade']}) | Consensus: {drift['consensus_agreement_pct']}% | Fidelity: {drift['teacher_fidelity_pct']}%")

    print("\n" + "=" * 60)
    print("  AUDIT VERDICT: 100% HEALTHY - NO ERRORS DETECTED")
    print("=" * 60)

if __name__ == "__main__":
    run_audit()
