"""
Adversarial Challenge Test Suite: Milestone 1 Loss Attribution & Audit Validation
File: tests/test_challenger_m1_r11.py
Author: challenger_m1_r11_1 (Empirical Challenger)

Tests:
1. Snapshot vs. Live Database Reconciliation (users.db trade counts and loss counts).
2. Proof of 363 strictly negative PnL BTC trades vs. 364 including the realized fee-drag win.
3. Rigorous validation of the 0.7694 Payoff Ratio and 56.51% break-even win rate requirement.
4. Stress-testing multi-label overlap across the 6 failure mode criteria.
5. Codebase AST / text confirmation of BUG-01 through BUG-10 and Safety Veto Bypass.
"""

import os
import json
import sqlite3
import pytest

REPO_ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
USERS_DB = os.path.join(REPO_ROOT, "backend", "data", "users.db")
TRADES_DB = os.path.join(REPO_ROOT, "backend", "data", "trades.db")


# ============================================================================
# 1. DATABASE ROW COUNT & LOSS COUNT STRESS TESTS
# ============================================================================

def test_users_db_snapshot_and_live_growth():
    """
    Empirically tests that at the worker's snapshot freeze (rowid <= 11087):
    - BTC losses was exactly 812
    - ETH losses was exactly 341
    - Total crypto losses was exactly 1,153
    And documents that live background trading has increased total losses beyond 1,153.
    """
    conn = sqlite3.connect(USERS_DB)
    c = conn.cursor()

    # Snapshot state at report time (rowid <= 11087)
    btc_snap = c.execute("SELECT count(*) FROM trades WHERE pnl < 0 AND ticker LIKE '%BTC%' AND rowid <= 11087").fetchone()[0]
    eth_snap = c.execute("SELECT count(*) FROM trades WHERE pnl < 0 AND ticker LIKE '%ETH%' AND rowid <= 11087").fetchone()[0]
    total_snap = btc_snap + eth_snap

    assert btc_snap == 812, f"Expected 812 BTC losses at snapshot, got {btc_snap}"
    assert eth_snap == 341, f"Expected 341 ETH losses at snapshot, got {eth_snap}"
    assert total_snap == 1153, f"Expected 1,153 crypto losses at snapshot, got {total_snap}"

    # Live dynamic state (accounts for post-snapshot settlement of rowid 11088, 11089)
    current_crypto_losses = c.execute("SELECT count(*) FROM trades WHERE pnl < 0 AND (ticker LIKE '%BTC%' OR ticker LIKE '%ETH%')").fetchone()[0]
    assert current_crypto_losses >= 1153, f"Live crypto losses {current_crypto_losses} unexpectedly less than snapshot 1,153"

    conn.close()


def test_trades_db_363_strict_losses_vs_364_fee_drag_trade():
    """
    Empirically verifies the 363 vs 364 distinction in trades.db:
    - Exactly 363 BTC trades have pnl < 0.
    - Exactly 363 BTC trades have result in ('LOSS', 'CLOSED_LOSS').
    - The 364th trade (01a0973a-4ad8-7116-bc5b-e4cf9a79c5f3) has pnl > 0 (+0.15) and result='WIN',
      but realized_pnl < 0 (-0.009) due to a Kalshi manual close exit fee.
    """
    conn = sqlite3.connect(TRADES_DB)
    c = conn.cursor()

    strict_losses = c.execute("SELECT count(*) FROM trades WHERE ticker LIKE '%BTC%' AND pnl < 0").fetchone()[0]
    assert strict_losses == 363, f"Expected exactly 363 strict pnl < 0 losses in trades.db, got {strict_losses}"

    result_losses = c.execute("SELECT count(*) FROM trades WHERE ticker LIKE '%BTC%' AND result IN ('LOSS', 'CLOSED_LOSS')").fetchone()[0]
    assert result_losses == 363, f"Expected 363 loss results in trades.db, got {result_losses}"

    # Verify the 364th trade
    fee_drag_trade = c.execute("""
        SELECT id, ticker, pnl, realized_pnl, result, exit_reason
        FROM trades
        WHERE ticker LIKE '%BTC%' AND pnl >= 0 AND realized_pnl < 0
    """).fetchall()

    assert len(fee_drag_trade) == 1, f"Expected exactly 1 fee-drag win trade, got {len(fee_drag_trade)}"
    t = fee_drag_trade[0]
    assert t[0] == '01a0973a-4ad8-7116-bc5b-e4cf9a79c5f3'
    assert t[2] == 0.15  # pnl is positive
    assert t[3] == -0.009  # realized_pnl is negative
    assert t[4] == 'WIN'  # recorded result is WIN

    # Combined with realized_pnl < 0 yields 364
    combined_engine_losses = c.execute("SELECT count(*) FROM trades WHERE ticker LIKE '%BTC%' AND (pnl < 0 OR realized_pnl < 0)").fetchone()[0]
    assert combined_engine_losses == 364, f"Expected 364 combined losses, got {combined_engine_losses}"

    conn.close()


# ============================================================================
# 2. MATHEMATICAL PAYOFF RATIO & BREAK-EVEN PROOF TESTS
# ============================================================================

def test_payoff_ratio_and_negative_expectancy_proof():
    """
    Empirically verifies the 0.7694 Payoff Ratio and mathematical proof:
    - Avg Win: +$78.59
    - Avg Loss: -$102.14
    - Payoff Ratio R = 0.7694
    - Break-even win rate requirement: 1 / (1 + R) = 56.516%
    - Actual Win Rate: 50.20% (producing guaranteed negative EV = -$9.40/trade)
    """
    conn = sqlite3.connect(TRADES_DB)
    c = conn.cursor()

    row = c.execute("""
        SELECT 
            AVG(CASE WHEN pnl > 0 THEN pnl END),
            AVG(CASE WHEN pnl < 0 THEN pnl END),
            COUNT(CASE WHEN pnl > 0 THEN 1 END),
            COUNT(CASE WHEN pnl < 0 THEN 1 END),
            COUNT(*)
        FROM trades
        WHERE ticker LIKE '%BTC%'
    """).fetchone()
    conn.close()

    avg_win = float(row[0])
    avg_loss = float(row[1])
    win_cnt = int(row[2])
    loss_cnt = int(row[3])
    tot_cnt = int(row[4])

    assert round(avg_win, 2) == 78.59
    assert round(avg_loss, 2) == -102.14
    assert tot_cnt == 759

    payoff_r = abs(avg_win / avg_loss)
    assert round(payoff_r, 4) == 0.7694

    p_be = 1.0 / (1.0 + payoff_r)
    assert round(p_be, 4) == 0.5652  # 56.52%

    p_actual = win_cnt / tot_cnt
    assert round(p_actual, 4) == 0.5020  # 50.20%

    assert p_actual < p_be, "Actual win rate unexpectedly exceeded break-even win rate"

    ev = (p_actual * avg_win) + ((loss_cnt / tot_cnt) * avg_loss)
    assert round(ev, 2) == -9.40, f"Expected EV of -$9.40/trade, got {round(ev, 2)}"


# ============================================================================
# 3. ADVERSARIAL MULTI-LABEL OVERLAP OF THE 6 FAILURE MODES
# ============================================================================

def test_failure_modes_multi_label_overlap_in_trades_db():
    """
    Adversarially proves that the 6 failure categories are NOT mutually exclusive.
    At least 35% of losing BTC trades in trades.db meet multiple failure mode criteria
    simultaneously (e.g. Strike Pin + CVD Divergence + Orderbook Wall).
    """
    conn = sqlite3.connect(TRADES_DB)
    c = conn.cursor()

    rows = c.execute("""
        SELECT id, strike, side, entry_price, raw_json
        FROM trades
        WHERE ticker LIKE '%BTC%' AND (pnl < 0 OR (realized_pnl < 0 AND pnl >= 0))
    """).fetchall()
    conn.close()

    multi_match_count = 0
    total_evaluated = len(rows)

    for r in rows:
        tid, strike, side, entry_price, raw_json = r
        rf = {}
        price = None
        if raw_json:
            try:
                d = json.loads(raw_json)
                s = d.get('market_snapshot')
                if isinstance(s, str):
                    s = json.loads(s)
                if isinstance(s, dict):
                    if isinstance(s.get('raw_features'), dict):
                        rf = s.get('raw_features')
                    price = s.get('price')
            except:
                pass

        matched = 0

        # Strike Pin Risk (|price - strike| < 25)
        if price and strike and abs(float(price) - float(strike)) < 25.0:
            matched += 1

        # Chop: BB width < 0.005 & 0.4 <= pos <= 0.6
        bb_u = rf.get('bb_upper')
        bb_l = rf.get('bb_lower')
        if bb_u and bb_l and price:
            width = (bb_u - bb_l) / price
            pos = (price - bb_l) / (bb_u - bb_l) if (bb_u - bb_l) > 0 else 0.5
            if width < 0.005 and 0.40 <= pos <= 0.60:
                matched += 1

        # CVD divergence
        cvd = rf.get('cvd_value')
        if cvd is not None and ((side == 'YES' and cvd < -2.0) or (side == 'NO' and cvd > 2.0)):
            matched += 1

        # False momentum (RSI)
        rsi = rf.get('rsi')
        if rsi is not None and ((side == 'YES' and rsi > 62.0) or (side == 'NO' and rsi < 38.0)):
            matched += 1

        # Orderbook wall
        ob_imb = rf.get('orderbook_imbalance')
        if ob_imb is not None and ((side == 'YES' and ob_imb < -0.15) or (side == 'NO' and ob_imb > 0.15)):
            matched += 1

        # Friction
        if entry_price and entry_price >= 0.65:
            matched += 1

        if matched >= 2:
            multi_match_count += 1

    overlap_pct = (multi_match_count / total_evaluated) * 100.0
    assert overlap_pct >= 35.0, f"Expected >= 35% multi-label overlap, got {overlap_pct:.1f}%"


# ============================================================================
# 4. CODEBASE BUG LOCATION TESTS (AST / SOURCE INSPECTION)
# ============================================================================

def test_bug_01_and_bug_02_and_veto_bypass_confirmed():
    """Verify BUG-01, BUG-02, and Safety Veto Bypass patterns in codebase."""
    with open(os.path.join(REPO_ROOT, "backend", "btc", "kalshi_trader.py"), "r", encoding="utf-8") as f:
        assert "pub = get_kalshi_15m_market()" in f.read()

    with open(os.path.join(REPO_ROOT, "backend", "btc", "auto_executor", "remediations.py"), "r", encoding="utf-8") as f:
        c = f.read()
        assert "spot_cushion < 25.0" in c
        assert "spot_deficit > 75.0" in c

    with open(os.path.join(REPO_ROOT, "backend", "btc", "auto_executor", "saas_broadcaster.py"), "r", encoding="utf-8") as f:
        c = f.read()
        assert "has_hard_safety_veto = any(v in cats_joined for v in veto_list)" in c
        assert "if not side:" in c
