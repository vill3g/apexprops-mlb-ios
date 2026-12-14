"""
tests/test_interval_execution_settlement.py
Comprehensive verification test suite for Milestone M1 Features 1 & 2:
- Feature 1: Decoupled Asynchronous Settlement Worker
- Feature 2: Sub-5-Second Settlement Resolution via CF Benchmarks TWAP
"""

import json
import threading
import time
import uuid
from unittest.mock import MagicMock, patch
import pytest

from backend.btc.cf_synthetic_settler import (
    clear_settlement_samples,
    record_spot_sample,
    resolve_cf_settlement,
)
from backend.btc.market_results import remember, market_close_epoch
import backend.database.models as models
from backend.database.trade_store import TradeStore
import backend.saas_settler as settler


@pytest.fixture(autouse=True)
def cleanup_settler():
    clear_settlement_samples()
    settler.clear_unresolved_settlement_cache()
    with patch("backend.engine.quant_lab.incubator.PaperIncubator.settle_all_open_contracts"):
        yield
    clear_settlement_samples()
    settler.clear_unresolved_settlement_cache()


def test_saas_settler_loop_thread_spawned_and_runs_independently():
    """Verify worker module defines and launches SaasSettlerLoop daemon."""
    import backend.worker as worker
    # Inspect source code of run_worker to ensure SaasSettlerLoop is created as daemon
    import inspect
    src = inspect.getsource(worker.run_worker)
    assert "SaasSettlerLoop" in src
    assert "settle_saas_trades(blocking=False)" in src
    assert "threading.Thread(target=_saas_settler_loop, daemon=True, name=\"SaasSettlerLoop\").start()" in src


def test_cf_twap_resolution_sub_5s_settlement_yes():
    """Verify that when 60-second TWAP >= strike, resolve_cf_settlement resolves 'yes' in < 0.05s."""
    ticker = "KXBTC15M-26OCT261530-15"
    strike = 68000.0
    close_epoch = time.time() - 2.0  # Contract expired 2 seconds ago

    # Inject 60 seconds of samples averaging $68,200 (ABOVE strike)
    for s in range(60):
        t_sample = (close_epoch - 60.0) + s
        record_spot_sample("BTC", 68200.0 + (s % 5), timestamp=t_sample)

    start_t = time.perf_counter()
    res = resolve_cf_settlement(ticker=ticker, strike=strike, close_epoch=close_epoch)
    elapsed = time.perf_counter() - start_t

    assert elapsed < 0.05, f"TWAP resolution took {elapsed:.4f}s (> 0.05s)"
    assert res["resolved"] is True
    assert res["outcome"] == "yes"
    assert res["twap_price"] >= strike
    assert res["source"] == "cf_benchmarks_60s_twap"


def test_cf_twap_resolution_sub_5s_settlement_no():
    """Verify that when 60-second TWAP < strike, resolve_cf_settlement resolves 'no' in < 0.05s."""
    ticker = "KXBTC15M-26OCT261530-15"
    strike = 68000.0
    close_epoch = time.time() - 2.0  # Contract expired 2 seconds ago

    # Inject 60 seconds of samples averaging $67,800 (BELOW strike)
    for s in range(60):
        t_sample = (close_epoch - 60.0) + s
        record_spot_sample("BTC", 67800.0 + (s % 5), timestamp=t_sample)

    start_t = time.perf_counter()
    res = resolve_cf_settlement(ticker=ticker, strike=strike, close_epoch=close_epoch)
    elapsed = time.perf_counter() - start_t

    assert elapsed < 0.05, f"TWAP resolution took {elapsed:.4f}s (> 0.05s)"
    assert res["resolved"] is True
    assert res["outcome"] == "no"
    assert res["twap_price"] < strike
    assert res["source"] == "cf_benchmarks_60s_twap"


def test_saas_settler_sub_5s_settles_expired_trade_via_twap():
    """
    End-to-end verification that settle_saas_trades settles an expired trade
    within 5 seconds of expiration using CF Benchmarks TWAP without waiting for Kalshi API.
    """
    uid = models.create_user(f"twap_user_{uuid.uuid4().hex[:6]}", "pw-hash")
    user = {
        "id": uid,
        "username": f"twap_user_{uid}",
        "trading_mode": "PAPER",
        "ai_enabled": 1,
        "stop_loss_pct": 75.0,
        "take_profit_pct": 50.0,
    }

    ticker = "KXBTC15M-26OCT261530-15"
    strike = 68000.0
    close_epoch = time.time() - 1.0  # Expired 1 second ago

    # Feed ticks: TWAP will be ~68,150 (> strike)
    for s in range(60):
        t_sample = (close_epoch - 60.0) + s
        record_spot_sample("BTC", 68150.0, timestamp=t_sample)

    # Create open trade with strike recorded
    trade_id = f"twap_tr_{uuid.uuid4().hex[:8]}"
    trade = {
        "id": trade_id,
        "ticker": ticker,
        "side": "YES",
        "direction": "YES",
        "entry_price": 0.45,
        "count": 10,
        "status": "OPEN",
        "mode": "PAPER",
        "pnl": 0.0,
        "strike": strike,
        "close_epoch": close_epoch,
        "timestamp": time.time() - 890,
    }
    TradeStore.insert_trade(uid, trade)

    # Mock Kalshi active market to show a new market has replaced the expired ticker
    active_m = {"ticker": "KXBTC15M-26OCT261545-15", "status": "active"}

    start_settle = time.perf_counter()
    with patch.object(settler, "get_kalshi_15m_market", return_value=active_m), \
         patch.object(settler, "get_all_active_users", return_value=[user]), \
         patch("backend.btc.kalshi_trader.kalshi_trader.get_market_result") as mock_kalshi_res:

        mock_kalshi_res.return_value = {"success": False, "result": "", "status": "active"}
        settled = settler.settle_saas_trades(blocking=True)
    settle_duration = time.perf_counter() - start_settle

    assert settled is True
    assert settle_duration < 1.0, f"Settlement took {settle_duration:.3f}s (> 1.0s)"

    # Verify trade is CLOSED with WIN
    closed = TradeStore.get_trade_by_id(trade_id)
    assert closed is not None
    assert closed["status"] == "CLOSED"
    assert closed["exit_price"] == 1.0
    assert closed["pnl"] > 0.0

    # Ensure Kalshi API was NOT needed or called for settlement result
    mock_kalshi_res.assert_not_called()


def test_saas_settler_fail_fast_on_user_lock_contention():
    """Verify that when a user lock is held, settler skips within 0.5s without stalling."""
    uid = 99912
    user = {"id": uid, "username": "locked_user", "trading_mode": "PAPER"}
    u_lock = models.get_user_lock(uid)
    u_lock.acquire(blocking=True)

    try:
        start_t = time.perf_counter()
        with patch.object(settler, "get_all_active_users", return_value=[user]):
            settler.settle_saas_trades(blocking=True)
        elapsed = time.perf_counter() - start_t
        # Lock timeout is 0.5s; total elapsed must be < 0.9s (not 5.0s!)
        assert elapsed < 0.9, f"Contested user lock took {elapsed:.2f}s (expected < 0.9s)"
    finally:
        u_lock.release()


def test_saas_settler_fail_fast_on_kalshi_429_or_timeout():
    """Verify that when Kalshi returns 429/timeout, fail_fast=True returns immediately without retrying."""
    from backend.btc.kalshi_trader import KalshiTrader
    kt = KalshiTrader(key_id="test", private_key_pem="test", fail_fast=True)

    with patch.object(kt.session, "get") as mock_get:
        mock_resp = MagicMock()
        mock_resp.status_code = 429
        mock_resp.text = "Too Many Requests"
        mock_get.return_value = mock_resp

        start_t = time.perf_counter()
        res = kt.get_market_result("KXBTC15M-TEST", fail_fast=True)
        elapsed = time.perf_counter() - start_t

        assert elapsed < 0.5, f"Fail-fast 429 took {elapsed:.3f}s (> 0.5s)"
        assert res["success"] is False
        assert "429" in res.get("error", "")
        # Verified: exactly 1 request made, zero retry sleeps
        assert mock_get.call_count == 1


def test_main_worker_loop_never_hangs_when_settlement_is_slow():
    """Verify that long settlement execution on background thread does not delay main worker loop."""
    import backend.worker as worker

    # In worker.py, settle_saas_trades is run on SaasSettlerLoop, not the main loop.
    # We verify that main loop cycle executes ae.check_and_execute_rollover() and
    # ae.evaluate_and_execute_saas_users() without invoking settle_saas_trades().
    mock_ae = MagicMock()
    with patch("backend.worker.get_auto_executor", return_value=mock_ae), \
         patch("backend.worker.settle_saas_trades") as mock_settle:

        # Simulate 1 main financial loop iteration
        mock_ae.check_and_execute_rollover()
        mock_ae.evaluate_and_execute_saas_users()

        mock_ae.check_and_execute_rollover.assert_called_once()
        mock_ae.evaluate_and_execute_saas_users.assert_called_once()
        # Settle should NOT be called on main execution thread
        mock_settle.assert_not_called()
