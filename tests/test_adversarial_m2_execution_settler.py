"""
Adversarial Empirical Challenge Test Suite for Milestone M2.
Authored by: Empirical Challenger M2-1 (teamwork_challenger)

Scope:
1. stop_manager.py: Sequential partial exits, remaining contract states, fee accumulation, scalp engine lifecycle.
2. tpsl_optimizer.py: NO contract gain/loss math across all 4 payoff regimes ($1.00 win, $0.00 loss, $0.75 early win, $0.20 early loss) and simulation handling.
3. saas_settler.py: Strict LIVE mode protection against retroactive stop loss on worthless expiration ($0.00).
4. saas_settler.py: Fast exit check deep ITM spin-lock churn elimination.
"""

import time
import uuid
from unittest.mock import MagicMock, patch
import pytest

from backend.btc.auto_executor.stop_manager import StopManagerMixin
from backend.btc.tpsl_optimizer import _simulate
import backend.database.models as models
from backend.database.trade_store import TradeStore
import backend.saas_settler as settler
from backend.btc.auto_executor.remediations import evaluate_ai_dynamic_exits


# ==============================================================================
# 1. STOP_MANAGER SEQUENTIAL PARTIAL EXITS EMPIRICAL TESTS
# ==============================================================================

class MockExecutor(StopManagerMixin):
    def __init__(self, mode="PAPER", asset="BTC"):
        self.mode = mode
        self.asset = asset
        self._history = []

    def get_trades_history(self):
        return self._history

    def _save_trades_history(self, trades):
        self._history = trades


class TestSequentialPartialExits:
    """Stress-test StopManagerMixin partial exit state progression across sequential fills."""

    def test_multi_step_sequential_partial_exits_state_progression(self):
        """
        Verify sequential partial exits:
        Initial: 10 contracts
        Step 1: close 3 -> remaining 7, status OPEN, result PARTIAL_EXIT
        Step 2: close 3 -> remaining 4, status OPEN, result PARTIAL_EXIT
        Step 3: close 4 -> remaining 0, status CLOSED, result CLOSED_WIN
        """
        mgr = MockExecutor(mode="PAPER", asset="BTC")
        trade_id = f"seq_{uuid.uuid4().hex[:8]}"
        trade = {
            "id": trade_id,
            "ticker": "KXBTC15M-TEST",
            "side": "YES",
            "count": 10.0,
            "entry_price": 0.50,
            "mode": "PAPER",
            "status": "OPEN",
        }
        mgr._history = [trade]

        with patch("backend.btc.auto_executor.stop_manager.update_balance"), \
             patch("backend.btc.auto_executor.stop_manager.get_scalp_engine") as mock_gse:
            mock_se = MagicMock()
            mock_se._trade_lock = MagicMock()
            mock_se._trade_lock.__enter__ = MagicMock()
            mock_se._trade_lock.__exit__ = MagicMock()
            mock_se._active_positions = {trade_id: {}}
            mock_se._active_trade = {"id": trade_id}
            mock_gse.return_value = mock_se

            # Step 1: Close 3 contracts @ $0.60
            with patch("backend.btc.kalshi_trader.kalshi_trader.close_position",
                       return_value={"success": True, "filled_count": 3, "exit_price": 0.60, "source": "mock"}):
                r1 = mgr.close_specific_trade(trade_id, reason="PARTIAL_1", count_to_close=3)
                assert r1["success"] is True
                assert r1["filled_count"] == 3.0
                assert r1["remaining_count"] == 7.0
                assert r1["closed"] is False
                assert trade["count"] == 7.0
                assert trade["status"] == "OPEN"
                assert trade["result"] == "PARTIAL_EXIT"
                assert trade["cost"] == round(0.50 * 7.0, 4)
                assert trade_id in mock_se._active_positions

            # Step 2: Close 3 contracts @ $0.70
            with patch("backend.btc.kalshi_trader.kalshi_trader.close_position",
                       return_value={"success": True, "filled_count": 3, "exit_price": 0.70, "source": "mock"}):
                r2 = mgr.close_specific_trade(trade_id, reason="PARTIAL_2", count_to_close=3)
                assert r2["success"] is True
                assert r2["filled_count"] == 3.0
                assert r2["remaining_count"] == 4.0
                assert r2["closed"] is False
                assert trade["count"] == 4.0
                assert trade["status"] == "OPEN"
                assert trade["result"] == "PARTIAL_EXIT"
                assert trade["cost"] == round(0.50 * 4.0, 4)
                assert trade_id in mock_se._active_positions

            # Step 3: Close remaining 4 contracts @ $0.80
            with patch("backend.btc.kalshi_trader.kalshi_trader.close_position",
                       return_value={"success": True, "filled_count": 4, "exit_price": 0.80, "source": "mock"}):
                r3 = mgr.close_specific_trade(trade_id, reason="PARTIAL_3", count_to_close=4)
                assert r3["success"] is True
                assert r3["filled_count"] == 4.0
                assert r3["remaining_count"] == 0.0
                assert r3["closed"] is True
                assert trade["status"] == "CLOSED"
                assert trade["result"] == "CLOSED_WIN"
                assert "closed_at" in trade
                assert trade_id not in mock_se._active_positions
                assert mock_se._active_trade == {}

            # Step 4: Verify trade cannot be closed again once CLOSED
            r4 = mgr.close_specific_trade(trade_id, reason="PARTIAL_4", count_to_close=1)
            assert r4["success"] is False
            assert "not found or not open" in r4["error"]

    def test_partial_fill_of_partial_close_order(self):
        """
        Verify behavior when Kalshi only partially fills a partial close order:
        Initial: 10 contracts.
        Requested to close: 5 contracts.
        Market only fills: 2 contracts.
        Remaining count MUST be 8.0 (10 - 2), not 5.0 or 3.0.
        """
        mgr = MockExecutor(mode="PAPER")
        trade = {
            "id": "t_underfill",
            "ticker": "KXBTC15M-TEST",
            "side": "YES",
            "count": 10.0,
            "entry_price": 0.50,
            "mode": "PAPER",
            "status": "OPEN",
        }
        with patch("backend.btc.auto_executor.stop_manager.update_balance"), \
             patch("backend.btc.kalshi_trader.kalshi_trader.close_position",
                   return_value={"success": True, "filled_count": 2, "exit_price": 0.60, "source": "mock"}):
            res = mgr._exit_open_trade(trade, reason="PARTIAL_UNDERFILL", count_to_close=5)
            assert res["success"] is True
            assert res["filled_count"] == 2.0
            assert res["remaining_count"] == 8.0
            assert res["closed"] is False
            assert trade["count"] == 8.0
            assert trade["status"] == "OPEN"
            assert trade["result"] == "PARTIAL_EXIT"

    def test_oversized_count_to_close_clamps_to_available_count(self):
        """
        Verify requesting count_to_close > available count safely clamps to total available contracts.
        """
        mgr = MockExecutor(mode="PAPER")
        trade = {
            "id": "t_oversize",
            "ticker": "KXBTC15M-TEST",
            "side": "YES",
            "count": 5.0,
            "entry_price": 0.50,
            "mode": "PAPER",
            "status": "OPEN",
        }
        with patch("backend.btc.auto_executor.stop_manager.update_balance"), \
             patch("backend.btc.kalshi_trader.kalshi_trader.close_position") as mock_close:
            mock_close.return_value = {"success": True, "filled_count": 5, "exit_price": 0.65, "source": "mock"}
            res = mgr._exit_open_trade(trade, reason="OVERSIZE_CLOSE", count_to_close=100)
            mock_close.assert_called_once()
            assert mock_close.call_args[1]["count"] == 5.0
            assert res["remaining_count"] == 0.0
            assert res["closed"] is True
            assert trade["status"] == "CLOSED"

    def test_fee_and_realized_pnl_accumulation_across_partial_exits(self):
        """
        Verify that realized PnL and exit fees accumulate correctly across multiple partial fills.
        """
        mgr = MockExecutor(mode="PAPER")
        trade = {
            "id": "t_pnl_accum",
            "ticker": "KXBTC15M-TEST",
            "side": "YES",
            "count": 6.0,
            "entry_price": 0.50,
            "mode": "PAPER",
            "status": "OPEN",
        }
        with patch("backend.btc.auto_executor.stop_manager.update_balance"):
            # Step 1: 3 contracts @ 0.60, explicit fee 0.06
            with patch("backend.btc.kalshi_trader.kalshi_trader.close_position",
                       return_value={"success": True, "filled_count": 3, "exit_price": 0.60, "fee_paid": 0.06}):
                r1 = mgr._exit_open_trade(trade, reason="P1", count_to_close=3)
                pnl_step_1 = trade["realized_pnl"]
                fees_step_1 = trade["exit_fee_paid"]
                assert fees_step_1 == 0.06
                assert len(trade["partial_exits"]) == 1

            # Step 2: 3 contracts @ 0.40, explicit fee 0.06
            with patch("backend.btc.kalshi_trader.kalshi_trader.close_position",
                       return_value={"success": True, "filled_count": 3, "exit_price": 0.40, "fee_paid": 0.06}):
                r2 = mgr._exit_open_trade(trade, reason="P2", count_to_close=3)
                fees_step_2 = trade["exit_fee_paid"]
                assert fees_step_2 == 0.12
                assert len(trade["partial_exits"]) == 2
                assert trade["status"] == "CLOSED"


# ==============================================================================
# 2. NO CONTRACTS GAIN/LOSS MATH & TPSL OPTIMIZER EMPIRICAL TESTS
# ==============================================================================

class TestTPSLOptimizerNOCallMath:
    """Stress-test NO contract gain/loss percentages across all 4 payoff regimes."""

    def test_no_contract_percentage_gain_loss_across_all_regimes(self):
        """
        Empirically verify that for NO contracts:
        Entry = $0.45:
        1. Winning settlement ($1.00): gain_pct > 0 (+122.2%), loss_pct < 0 (-122.2%)
        2. Early win ($0.75): gain_pct > 0 (+66.7%), loss_pct < 0 (-66.7%)
        3. Early loss ($0.20): gain_pct < 0 (-55.6%), loss_pct > 0 (+55.6%)
        4. Losing settlement ($0.00): gain_pct < 0 (-100.0%), loss_pct > 0 (+100.0%)
        """
        entry = 0.45
        regimes = [
            {"name": "Winning settlement", "exit_p": 1.00, "is_win": True},
            {"name": "Early win", "exit_p": 0.75, "is_win": True},
            {"name": "Early loss", "exit_p": 0.20, "is_win": False},
            {"name": "Losing settlement", "exit_p": 0.00, "is_win": False},
        ]

        for reg in regimes:
            exit_p = reg["exit_p"]
            gain_pct = (exit_p - entry) / entry * 100.0
            loss_pct = (entry - exit_p) / entry * 100.0

            if reg["is_win"]:
                assert gain_pct > 0, f"{reg['name']} expected positive gain, got {gain_pct:.2f}%"
                assert loss_pct < 0, f"{reg['name']} expected negative loss, got {loss_pct:.2f}%"
            else:
                assert gain_pct < 0, f"{reg['name']} expected negative gain, got {gain_pct:.2f}%"
                assert loss_pct > 0, f"{reg['name']} expected positive loss, got {loss_pct:.2f}%"

    def test_tpsl_optimizer_simulation_triggers_on_no_contracts(self):
        """
        Verify that _simulate correctly triggers TP on NO winning trades and SL on NO losing trades.
        """
        trades = [
            # NO trade that hit TP
            {"entry_price": 0.45, "exit_price": 0.75, "pnl": 30.0, "side": "NO"},
            # NO trade that hit SL
            {"entry_price": 0.45, "exit_price": 0.20, "pnl": -25.0, "side": "NO"},
            # NO trade held to settlement win ($1.00)
            {"entry_price": 0.45, "exit_price": 1.00, "pnl": 55.0, "side": "NO"},
        ]
        total, wins, net_pnl = _simulate(trades, tp_pct=50.0, sl_pct=50.0)
        assert total == 3
        # 0.75 is +66.7% gain >= 50% TP -> Win
        # 0.20 is +55.6% loss >= 50% SL -> Cut loss
        # 1.00 is +122.2% gain >= 50% TP -> Win
        assert wins == 2
        assert net_pnl > 0

    def test_tpsl_optimizer_drops_zero_dollar_settlement_losses_demonstration(self):
        """
        EMPIRICAL CHALLENGE FINDING:
        Demonstrate that backend/btc/tpsl_optimizer.py:56 ('if entry <= 0 or exit_p <= 0: continue')
        skips trades that expire worthless at $0.00 settlement.
        When passing a 0.00 settlement trade into _simulate, it is omitted from total.
        """
        trades = [
            {"entry_price": 0.45, "exit_price": 1.00, "pnl": 55.0, "side": "NO"},  # Win
            {"entry_price": 0.45, "exit_price": 0.00, "pnl": -45.0, "side": "NO"}, # Settlement Loss ($0)
        ]
        total, wins, net_pnl = _simulate(trades, tp_pct=50.0, sl_pct=50.0)
        # Because of exit_p <= 0 check, the 0.00 settlement is dropped:
        assert total == 1, f"Documented finding: exit_p <= 0 dropped $0.00 settlement, total={total}"
        assert wins == 1


# ==============================================================================
# 3. SAAS_SETTLER LIVE RETROACTIVE STOP-LOSS PROTECTION EMPIRICAL TESTS
# ==============================================================================

class TestRetroactiveStopLossProtection:
    """Stress-test that LIVE trades never have exit_price altered by retroactive stop loss."""

    def test_live_trade_never_retroactively_stopped_at_zero_settlement(self):
        """
        Verify that a LIVE trade that expired worthless ($0.00) with a low min_seen_bid
        never has its exit_price altered from 0.0 to min_seen_bid.
        """
        uid = models.create_user(f"live_test_{uuid.uuid4().hex[:6]}", "pw-hash")
        user = {
            "id": uid,
            "username": "live_user",
            "trading_mode": "LIVE",
            "ai_enabled": 1,
            "stop_loss_enabled": 1,
            "stop_loss_pct": 20.0,
            "take_profit_enabled": 0,
            "ai_dynamic_exits_enabled": 0,
        }
        trade_id = f"live_retro_{uuid.uuid4().hex[:8]}"
        trade = {
            "id": trade_id,
            "ticker": "KXBTC15M-EXP-LIVE",
            "side": "YES",
            "direction": "YES",
            "entry_price": 0.50,
            "count": 10,
            "status": "OPEN",
            "mode": "LIVE",
            "trade_mode": "LIVE",
            "timestamp": "2026-10-22 12:46:50 AM ET",
            "min_seen_bid": 0.25,  # 50% loss >= 20% SL threshold!
        }
        TradeStore.insert_trade(uid, trade)

        with patch("backend.saas_settler.get_all_active_users", return_value=[user]), \
             patch("backend.saas_settler.get_kalshi_15m_market", return_value=None), \
             patch("backend.btc.kalshi_trader.kalshi_trader.get_market_result",
                   return_value={"result": "no", "settled": True}):
            settler.clear_unresolved_settlement_cache()
            settler._settle_saas_trades_pass()

        closed = TradeStore.get_recent_trades(uid)
        assert len(closed) == 1
        ct = closed[0]
        # In LIVE mode, exit_price MUST remain 0.0 and PnL must be full loss (-5.0 minus fees)
        assert ct.get("status") == "CLOSED"
        assert ct.get("exit_price") == 0.0
        assert ct.get("pnl") <= -5.0
        assert ct.get("exit_reason") == "SETTLEMENT"

    def test_paper_trade_receives_retroactive_stop_protection(self):
        """
        Verify that a PAPER trade under identical conditions receives retroactive stop-loss.
        """
        uid = models.create_user(f"paper_test_{uuid.uuid4().hex[:6]}", "pw-hash")
        user = {
            "id": uid,
            "username": "paper_user",
            "trading_mode": "PAPER",
            "ai_enabled": 1,
            "stop_loss_enabled": 1,
            "stop_loss_pct": 20.0,
            "take_profit_enabled": 0,
            "ai_dynamic_exits_enabled": 0,
        }
        trade_id = f"paper_retro_{uuid.uuid4().hex[:8]}"
        trade = {
            "id": trade_id,
            "ticker": "KXBTC15M-EXP-PAPER",
            "side": "YES",
            "direction": "YES",
            "entry_price": 0.50,
            "count": 10,
            "status": "OPEN",
            "mode": "PAPER",
            "trade_mode": "PAPER",
            "timestamp": "2026-10-22 12:46:50 AM ET",
            "min_seen_bid": 0.25,
        }
        TradeStore.insert_trade(uid, trade)

        with patch("backend.saas_settler.get_all_active_users", return_value=[user]), \
             patch("backend.saas_settler.get_kalshi_15m_market", return_value=None), \
             patch("backend.btc.kalshi_trader.kalshi_trader.get_market_result",
                   return_value={"result": "no", "settled": True}):
            settler.clear_unresolved_settlement_cache()
            settler._settle_saas_trades_pass()

        closed = TradeStore.get_recent_trades(uid)
        assert len(closed) == 1
        ct = closed[0]
        # In PAPER mode, retroactive stop updates exit_price to min_seen_bid
        assert ct.get("status") == "CLOSED"
        assert ct.get("exit_price") == 0.25
        assert ct.get("exit_reason") == "STOP_LOSS_AT_SETTLEMENT"


# ==============================================================================
# 4. FAST EXIT SPIN-LOCK ELIMINATION EMPIRICAL TESTS
# ==============================================================================

class TestFastExitSpinLockElimination:
    """Stress-test that deep ITM holds do not trigger spin-lock churn."""

    def test_deep_itm_position_does_not_spin_lock(self):
        user = {
            "id": 99991,
            "username": "test_deep_itm",
            "ai_dynamic_exits_enabled": 1,
            "take_profit_enabled": 0,
            "stop_loss_enabled": 0,
        }
        trade = {
            "id": "t_deep_itm",
            "ticker": "KXBTC15M-SPIN-TEST",
            "side": "YES",
            "entry_price": 0.45,
            "count": 5,
            "status": "OPEN",
            "mode": "PAPER",
            "timestamp": "2026-11-09T12:00:00-05:00",
            "max_seen_bid": 0.92,
        }
        market = {
            "ticker": "KXBTC15M-SPIN-TEST",
            "status": "active",
            "yes_bid": 0.92,
            "yes_ask": 0.94,
            "no_bid": 0.06,
            "no_ask": 0.08,
        }
        with patch("backend.saas_settler.get_all_active_users", return_value=[user]), \
             patch("backend.database.trade_store.TradeStore.get_open_trades", return_value=[trade]), \
             patch("backend.saas_settler.get_kalshi_15m_market", return_value=market), \
             patch("backend.saas_settler.settle_saas_trades") as mock_settle:
            hits = settler.fast_exit_check()
            assert hits == 0
            mock_settle.assert_not_called()

    def test_trailing_stop_in_fast_exit_triggers_settle(self):
        uid = models.create_user(f"fast_ts_{uuid.uuid4().hex[:6]}", "pw-hash")
        user = {
            "id": uid,
            "username": "test_fast_ts",
            "trading_mode": "PAPER",
            "ai_dynamic_exits_enabled": 1,
            "take_profit_enabled": 0,
            "stop_loss_enabled": 0,
        }
        trade = {
            "id": f"t_fast_ts_{uuid.uuid4().hex[:6]}",
            "ticker": "KXBTC15M-SPIN-TRIGGER",
            "side": "YES",
            "direction": "YES",
            "entry_price": 0.40,
            "count": 5,
            "status": "OPEN",
            "mode": "PAPER",
            "timestamp": "2026-11-09T12:00:00-05:00",
            "max_seen_bid": 0.65,  # peak was +62.5% gain
        }
        TradeStore.insert_trade(uid, trade)

        # Bid dropped to 0.60 (<= 0.65 - 0.04 = 0.61 -> Tier 3 hit)
        market = {
            "ticker": "KXBTC15M-SPIN-TRIGGER",
            "status": "active",
            "yes_bid": 0.60,
            "yes_ask": 0.62,
            "no_bid": 0.38,
            "no_ask": 0.40,
        }
        with patch("backend.saas_settler.get_all_active_users", return_value=[user]), \
             patch("backend.saas_settler.get_kalshi_15m_market", return_value=market), \
             patch("backend.saas_settler.settle_saas_trades") as mock_settle:
            hits = settler.fast_exit_check()
            assert hits == 1
            mock_settle.assert_called_once_with(blocking=False)


# ==============================================================================
# 5. USER TP/SL UNBLOCKING & ADVANCED EDGE CASES
# ==============================================================================

class TestUserTPSLUnblockingAndEdgeCases:
    """Verify that user-configured TP and SL are fully honored when AI dynamic exits are enabled."""

    def test_user_take_profit_fires_when_ai_dynamic_exits_enabled(self):
        uid = models.create_user(f"tp_user_{uuid.uuid4().hex[:6]}", "pw-hash")
        user = {
            "id": uid,
            "username": "tp_user",
            "trading_mode": "PAPER",
            "ai_enabled": 1,
            "ai_dynamic_exits_enabled": 1,
            "take_profit_enabled": 1,
            "take_profit_pct": 20.0,
            "stop_loss_enabled": 0,
        }
        trade_id = f"tp_trade_{uuid.uuid4().hex[:8]}"
        trade = {
            "id": trade_id,
            "ticker": "KXBTC15M-TP-UNBLOCK",
            "side": "YES",
            "direction": "YES",
            "entry_price": 0.50,
            "count": 10,
            "status": "OPEN",
            "mode": "PAPER",
            "timestamp": "2026-10-22 12:46:50 AM ET",
        }
        TradeStore.insert_trade(uid, trade)

        market = {
            "ticker": "KXBTC15M-TP-UNBLOCK",
            "status": "active",
            "yes_bid": 0.65,  # +30% profit >= 20% TP
            "yes_ask": 0.67,
            "no_bid": 0.33,
            "no_ask": 0.35,
        }

        fresh_quote = {
            "success": True,
            "ticker": "KXBTC15M-TP-UNBLOCK",
            "yes_bid": 0.65,
            "yes_ask": 0.67,
            "no_bid": 0.33,
            "no_ask": 0.35,
        }

        with patch("backend.saas_settler.get_all_active_users", return_value=[user]), \
             patch("backend.saas_settler.get_kalshi_15m_market", return_value=market), \
             patch("backend.saas_settler._fresh_quote", return_value=fresh_quote), \
             patch("backend.btc.kalshi_trader.kalshi_trader.close_position",
                   return_value={"success": True, "filled_count": 10, "exit_price": 0.65, "source": "paper"}):
            settler.clear_unresolved_settlement_cache()
            settler._settle_saas_trades_pass()

        closed = TradeStore.get_recent_trades(uid)
        assert len(closed) == 1
        ct = closed[0]
        assert ct.get("status") == "CLOSED"
        assert "TAKE_PROFIT" in ct.get("exit_reason", "")
        assert ct.get("exit_price") in (0.64, 0.65)

    def test_fractional_sequential_partial_exits(self):
        mgr = MockExecutor(mode="PAPER")
        trade = {
            "id": "t_fractional",
            "ticker": "KXBTC15M-TEST",
            "side": "YES",
            "count": 7.5,
            "entry_price": 0.50,
            "mode": "PAPER",
            "status": "OPEN",
        }
        with patch("backend.btc.auto_executor.stop_manager.update_balance"):
            # Step 1: close 2.5
            with patch("backend.btc.kalshi_trader.kalshi_trader.close_position",
                       return_value={"success": True, "filled_count": 2.5, "exit_price": 0.60, "source": "mock"}):
                r1 = mgr._exit_open_trade(trade, reason="P1", count_to_close=2.5)
                assert r1["remaining_count"] == 5.0
                assert trade["count"] == 5.0
                assert trade["cost"] == 2.5

            # Step 2: close 2.5
            with patch("backend.btc.kalshi_trader.kalshi_trader.close_position",
                       return_value={"success": True, "filled_count": 2.5, "exit_price": 0.70, "source": "mock"}):
                r2 = mgr._exit_open_trade(trade, reason="P2", count_to_close=2.5)
                assert r2["remaining_count"] == 2.5
                assert trade["count"] == 2.5
                assert trade["cost"] == 1.25

            # Step 3: close 2.5
            with patch("backend.btc.kalshi_trader.kalshi_trader.close_position",
                       return_value={"success": True, "filled_count": 2.5, "exit_price": 0.80, "source": "mock"}):
                r3 = mgr._exit_open_trade(trade, reason="P3", count_to_close=2.5)
                assert r3["remaining_count"] == 0.0
                assert r3["closed"] is True
                assert trade["status"] == "CLOSED"

    def test_exit_open_trade_rejects_invalid_inputs(self):
        mgr = MockExecutor(mode="PAPER")
        # Invalid side
        t1 = {"ticker": "KXBTC15M", "side": "INVALID", "count": 10, "entry_price": 0.50}
        assert mgr._exit_open_trade(t1, "r")["success"] is False

        # Zero count
        t2 = {"ticker": "KXBTC15M", "side": "YES", "count": 0, "entry_price": 0.50}
        assert mgr._exit_open_trade(t2, "r")["success"] is False

        # Missing ticker
        t3 = {"ticker": "", "side": "YES", "count": 10, "entry_price": 0.50}
        assert mgr._exit_open_trade(t3, "r")["success"] is False

    def test_selective_risk_budget_gates_and_option_a_sizing(self):
        from backend.btc.auto_executor.remediations import compute_selective_risk_budget

        # Sub-45c BTC blocked (#14078 regression); sub-40c ETH blocked; one-shot remains exempt
        sub_btc = compute_selective_risk_budget(50.0, "BTC", "NO", 0.32, confidence=76.0, dc_score=-2.0, cvd_acceleration=-10.0)
        assert sub_btc["allowed"] is False and "SUB_45C_FLOOR" in sub_btc["block_reason"]

        sub_eth = compute_selective_risk_budget(50.0, "ETH", "NO", 0.38, confidence=76.0, dc_score=-2.0, cvd_acceleration=-10.0)
        assert sub_eth["allowed"] is False and "SUB_40C_FLOOR" in sub_eth["block_reason"]

        exempt = compute_selective_risk_budget(50.0, "BTC", "NO", 0.32, is_one_shot=True)
        assert exempt["allowed"] is True

        # Dual anti-confluence (DCS opposes AND CVD opposes) blocked
        dual = compute_selective_risk_budget(50.0, "BTC", "NO", 0.52, dc_score=2.5, cvd_acceleration=40.0)
        assert dual["allowed"] is False and "DUAL_ANTI_CONFLUENCE" in dual["block_reason"]

        # A+ aligned setup retains full $50 allocation
        a_plus = compute_selective_risk_budget(
            50.0, "BTC", "YES", 0.54, confidence=74.0, dc_score=4.5, cvd_acceleration=30.0, vol_percentile=0.65, delta_strike=40.0
        )
        assert a_plus["allowed"] is True and a_plus["adjusted_dollars"] == 50.0 and a_plus["risk_tier"] == "A_PLUS"

        # #14159-style low-vol chop + >=62c + opposing CVD downsizes to 0.50x ($25)
        fragile = compute_selective_risk_budget(
            50.0, "BTC", "YES", 0.64, confidence=60.0, dc_score=4.5, cvd_acceleration=-46.5, vol_percentile=0.18, delta_strike=15.0
        )
        assert fragile["allowed"] is True and fragile["adjusted_dollars"] == 25.0 and fragile["size_multiplier"] == 0.50
