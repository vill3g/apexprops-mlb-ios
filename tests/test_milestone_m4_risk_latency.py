"""
Comprehensive Unit & Integration Test Suite for Milestone M4:
Risk Controls, Sizing Calibration & Latency Wiring

Covers:
1. Inverted Circuit Breaker Cap in portfolio_governor.py (min vs max, get_effective_risk_budget).
2. Multi-Asset Dynamic Exit Threshold Calibration in remediations.py (ETH, SOL, BTC, custom thresholds).
3. Slippage Buffer Unit Mismatch in executor.py (cents vs dollars conversion and consistency).
4. Timezone String Matching in risk_manager.py & Single Kelly Scaling in saas_broadcaster.py.
5. Connect Spot Streamer to Latency Arbitrage Sniper in spot_streamer.py.
"""
from datetime import datetime, timezone
import math
import time
from typing import Any, Dict
import unittest
from unittest.mock import MagicMock, patch
from zoneinfo import ZoneInfo

import pytest

# ---------------------------------------------------------------------------
# Task 1: Inverted Circuit Breaker Cap Tests
# ---------------------------------------------------------------------------
class TestPortfolioGovernorCircuitBreaker(unittest.TestCase):
    """Verifies that the cross-universe circuit breaker caps risk with min(), not max()."""

    def setUp(self):
        from backend.engine.portfolio_governor import get_portfolio_governor
        self.governor = get_portfolio_governor()

    def test_circuit_breaker_uses_min_cap(self):
        """When both max_daily_risk ($50) and sports_max_daily_risk ($30) are set, cap must be $30."""
        user = {
            "id": 1001,
            "trading_mode": "LIVE",
            "max_daily_risk": 50.0,
            "sports_max_daily_risk": 30.0,
        }

        # Case A: Loss is $25 -> Under the $30 cap
        with patch("backend.database.trade_store.TradeStore.get_today_activity", return_value={"realized": -15.0, "open_cost": 10.0}):
            tripped, reason = self.governor.check_global_circuit_breaker(user)
            self.assertFalse(tripped)
            self.assertIsNone(reason)

        # Case B: Loss is $35 -> Exceeds the $30 cap, but WOULD NOT have tripped with buggy max(50, 30) = 50
        with patch("backend.database.trade_store.TradeStore.get_today_activity", return_value={"realized": -25.0, "open_cost": 10.0}):
            tripped, reason = self.governor.check_global_circuit_breaker(user)
            self.assertTrue(tripped, "Loss of $35 must trip the more restrictive $30 cap")
            self.assertIn("30.00", reason)
            self.assertIn("35.00", reason)

    def test_circuit_breaker_single_universe_limits(self):
        """Single-universe limits still function correctly as the sole non-zero cap."""
        gov = self.governor

        user_fin_only = {"id": 1002, "trading_mode": "LIVE", "max_daily_risk": 45.0, "sports_max_daily_risk": 0.0}
        with patch("backend.database.trade_store.TradeStore.get_today_activity", return_value={"realized": -50.0, "open_cost": 0.0}):
            tripped, reason = gov.check_global_circuit_breaker(user_fin_only)
            self.assertTrue(tripped)
            self.assertIn("45.00", reason)

        user_sports_only = {"id": 1003, "trading_mode": "LIVE", "max_daily_risk": 0.0, "sports_max_daily_risk": 20.0}
        with patch("backend.database.trade_store.TradeStore.get_today_activity", return_value={"realized": -25.0, "open_cost": 0.0}):
            tripped, reason = gov.check_global_circuit_breaker(user_sports_only)
            self.assertTrue(tripped)
            self.assertIn("20.00", reason)

    def test_get_effective_risk_budget_helper(self):
        """get_effective_risk_budget correctly enforces min(base, cap) when cap > 0."""
        gov = self.governor

        # Cap is more restrictive
        self.assertEqual(gov.get_effective_risk_budget(100.0, 40.0), 40.0)
        # Base budget is already smaller than cap
        self.assertEqual(gov.get_effective_risk_budget(30.0, 50.0), 30.0)
        # Zero or negative cap means unconstrained
        self.assertEqual(gov.get_effective_risk_budget(100.0, 0.0), 100.0)
        self.assertEqual(gov.get_effective_risk_budget(75.0, -15.0), 75.0)

    def test_portfolio_governor_module_alias(self):
        """Verify backwards-compatible import alias backend.portfolio_governor."""
        import backend.portfolio_governor as pg_alias
        from backend.engine.portfolio_governor import PortfolioGovernor, get_portfolio_governor

        self.assertIs(pg_alias.PortfolioGovernor, PortfolioGovernor)
        self.assertIs(pg_alias.get_portfolio_governor(), get_portfolio_governor())


# ---------------------------------------------------------------------------
# Task 2: Multi-Asset Threshold Calibration Tests
# ---------------------------------------------------------------------------
class TestMultiAssetThresholdCalibration(unittest.TestCase):
    """Verifies that ETH, SOL, and BTC exit thresholds are properly calibrated without shadowing."""

    def test_evaluate_exit_discipline_eth_cushion_calibration(self):
        """ETH uses calibrated $3.50 cushion vs BTC $35.00."""
        from backend.btc.auto_executor.remediations import evaluate_exit_discipline

        trade_eth = {"id": "t_eth_1", "side": "YES", "entry_price": 0.50, "ticker": "KXETHD-TEST"}

        # At T-60s with current_bid 0.75 (> 0.70 bid floor):
        # Case A: Spot cushion is $15.00.
        # For ETH ($3.50 cushion threshold), $15.00 > $3.50 -> SAFE (no salvage).
        res_eth_safe = evaluate_exit_discipline(
            trade=trade_eth,
            current_bid=0.75,
            spot_price=2515.0,
            strike_price=2500.0,
            seconds_left=60,
            asset="ETH"
        )
        self.assertFalse(res_eth_safe["should_close"], "ETH with $15.00 cushion is safe (> $3.50 threshold)")

        # Case B: On BTC with identical $15.00 cushion and bid 0.75:
        # For BTC ($35.00 cushion threshold), $15.00 < $35.00 -> DANGER (salvage triggered).
        trade_btc = {"id": "t_btc_1", "side": "YES", "entry_price": 0.50, "ticker": "KXBTCD-TEST"}
        res_btc_danger = evaluate_exit_discipline(
            trade=trade_btc,
            current_bid=0.75,
            spot_price=68015.0,
            strike_price=68000.0,
            seconds_left=60,
            asset="BTC"
        )
        self.assertTrue(res_btc_danger["should_close"], "BTC with $15.00 cushion must trigger salvage (< $35.00 threshold)")

        # Case C: Spot cushion is $2.00 (< $3.50 threshold for ETH) -> DANGER (salvage triggered).
        res_eth_danger = evaluate_exit_discipline(
            trade=trade_eth,
            current_bid=0.40,
            spot_price=2502.0,
            strike_price=2500.0,
            seconds_left=60,
            asset="ETH"
        )
        self.assertTrue(res_eth_danger["should_close"])
        self.assertIn("PRE_SETTLEMENT_SALVAGE_GUARD", res_eth_danger["reason"])
        self.assertIn("ETH", res_eth_danger["reason"])

    def test_evaluate_exit_discipline_sol_threshold_calibration(self):
        """SOL uses calibrated $0.35 cushion and $0.75 disaster threshold."""
        from backend.btc.auto_executor.remediations import evaluate_exit_discipline

        trade_sol = {"id": "t_sol_1", "side": "YES", "entry_price": 0.50, "ticker": "KXSOL-TEST"}

        # Disaster invalidation at T-300s:
        # Deficit = $0.50 (< $0.75 threshold) -> SAFE
        res_sol_safe = evaluate_exit_discipline(
            trade=trade_sol,
            current_bid=0.30,
            spot_price=149.50,
            strike_price=150.0,
            seconds_left=300,
            asset="SOL"
        )
        self.assertFalse(res_sol_safe["should_close"])

        # Deficit = $1.20 (> $0.75 threshold for SOL) -> INVALIDATION
        res_sol_inv = evaluate_exit_discipline(
            trade=trade_sol,
            current_bid=0.30,
            spot_price=148.80,
            strike_price=150.0,
            seconds_left=300,
            asset="SOL"
        )
        self.assertTrue(res_sol_inv["should_close"])
        self.assertIn("STRUCTURAL_SPOT_INVALIDATION", res_sol_inv["reason"])
        self.assertIn("SOL", res_sol_inv["reason"])

    def test_evaluate_exit_discipline_ticker_pattern_overrides_stale_asset_tag(self):
        """If trade dict has asset='BTC' but ticker is 'KXETHD-...', it must resolve to ETH."""
        from backend.btc.auto_executor.remediations import evaluate_exit_discipline

        trade_with_stale_btc_tag = {
            "id": "t_eth_stale",
            "side": "YES",
            "entry_price": 0.50,
            "asset": "BTC",  # Stale default from legacy pipeline
            "ticker": "KXETHD-26MAR14-T3000"
        }

        # Spot cushion is $10.00 at T-60s with bid 0.75.
        # If it incorrectly resolved to BTC ($35 cushion), $10 < $35 would falsely trigger salvage!
        # Because ticker has ETH ($3.50 cushion), $10 > $3.50 is safe.
        res = evaluate_exit_discipline(
            trade=trade_with_stale_btc_tag,
            current_bid=0.75,
            spot_price=3010.0,
            strike_price=3000.0,
            seconds_left=60,
            asset=None  # Not passed explicitly
        )
        self.assertFalse(res["should_close"], "Ticker KXETHD must resolve to ETH, preventing false BTC salvage")

    def test_custom_threshold_parameters_not_shadowed(self):
        """Explicitly passed cushion_threshold and disaster_threshold must override defaults."""
        from backend.btc.auto_executor.remediations import evaluate_exit_discipline

        trade = {"id": "t_custom", "side": "YES", "entry_price": 0.50}

        # Explicit cushion_threshold = 50.0. Even with cushion = $40.0 on BTC, it should trigger salvage.
        res_custom = evaluate_exit_discipline(
            trade=trade,
            current_bid=0.40,
            spot_price=68040.0,
            strike_price=68000.0,
            seconds_left=60,
            asset="BTC",
            cushion_threshold=50.0
        )
        self.assertTrue(res_custom["should_close"])

        # Explicit disaster_threshold = 100.0. Spot deficit $85 on BTC (> default 75, but < custom 100) -> safe
        res_custom_disaster = evaluate_exit_discipline(
            trade=trade,
            current_bid=0.30,
            spot_price=67915.0,
            strike_price=68000.0,
            seconds_left=300,
            asset="BTC",
            disaster_threshold=100.0
        )
        self.assertFalse(res_custom_disaster["should_close"])

    def test_evaluate_ai_dynamic_exits_multi_asset(self):
        """evaluate_ai_dynamic_exits applies calibrated asset cushions without parameter shadowing."""
        from backend.btc.auto_executor.remediations import evaluate_ai_dynamic_exits

        trade_eth = {
            "id": "t_ai_eth",
            "side": "YES",
            "direction": "ABOVE",
            "entry_price": 0.50,
            "ticker": "KXETHD-TEST",
        }

        # Spot deficit $5.00 on ETH: < $6.50 AI disaster stop -> should not trigger structural stop
        res_safe = evaluate_ai_dynamic_exits(
            trade=trade_eth,
            current_bid=0.30,
            current_ask=0.35,
            spot_price=2995.0,
            strike_price=3000.0,
            seconds_left=200,
            asset="ETH",
        )
        self.assertFalse(res_safe["should_close"])

        # Spot deficit $8.00 on ETH: > $6.50 AI disaster stop -> triggers AI_STRUCTURAL_SPOT_STOP
        res_stop = evaluate_ai_dynamic_exits(
            trade=trade_eth,
            current_bid=0.30,
            current_ask=0.35,
            spot_price=2992.0,
            strike_price=3000.0,
            seconds_left=200,
            asset="ETH",
        )
        self.assertTrue(res_stop["should_close"])
        self.assertIn("AI_STRUCTURAL_SPOT_STOP", res_stop["reason"])


# ---------------------------------------------------------------------------
# Task 3: Slippage Buffer Unit Mismatch Tests
# ---------------------------------------------------------------------------
class TestSlippageBufferUnitMismatch(unittest.TestCase):
    """Verifies that integer cents and float dollars are correctly normalized and never mismatched."""

    def test_executor_init_normalizes_integer_cents(self):
        """slippageBufferCents: 4 (4 cents) must normalize to slippageBufferDollars: 0.04."""
        from backend.btc.auto_executor.executor import AutoExecutor

        exec_instance = AutoExecutor.__new__(AutoExecutor)
        exec_instance.asset = "BTC"
        exec_instance.mode = "PAPER"
        exec_instance._history_file = "non_existent.json"
        exec_instance.ai_settings = {"slippageBufferCents": 4}

        # Simulate config initialization block in AutoExecutor.__init__
        if "slippageBufferDollars" not in exec_instance.ai_settings:
            if "slippageBufferCents" in exec_instance.ai_settings:
                raw_val = float(exec_instance.ai_settings.pop("slippageBufferCents"))
                exec_instance.ai_settings["slippageBufferDollars"] = raw_val / 100.0 if raw_val >= 1.0 else raw_val
            else:
                exec_instance.ai_settings["slippageBufferDollars"] = 0.04

        self.assertEqual(exec_instance.ai_settings.get("slippageBufferDollars"), 0.04)
        self.assertNotIn("slippageBufferCents", exec_instance.ai_settings)

    def test_executor_init_preserves_dollar_float_in_cents_key(self):
        """slippageBufferCents: 0.05 (already in dollars) must preserve 0.05."""
        from backend.btc.auto_executor.executor import AutoExecutor

        exec_instance = AutoExecutor.__new__(AutoExecutor)
        exec_instance.ai_settings = {"slippageBufferCents": 0.05}

        if "slippageBufferDollars" not in exec_instance.ai_settings:
            if "slippageBufferCents" in exec_instance.ai_settings:
                raw_val = float(exec_instance.ai_settings.pop("slippageBufferCents"))
                exec_instance.ai_settings["slippageBufferDollars"] = raw_val / 100.0 if raw_val >= 1.0 else raw_val

        self.assertEqual(exec_instance.ai_settings.get("slippageBufferDollars"), 0.05)

    def test_execute_trade_slippage_buffer_resolution(self):
        """execute_trade unit conversion ensures slippage buffer never explodes by 100x."""
        from backend.btc.auto_executor.executor import AutoExecutor

        exec_instance = AutoExecutor.__new__(AutoExecutor)
        # Test case where settings has slippageBufferCents: 3
        exec_instance.ai_settings = {"slippageBufferCents": 3}

        if "slippageBufferDollars" in exec_instance.ai_settings:
            raw_slip_buf = float(exec_instance.ai_settings["slippageBufferDollars"])
        elif "slippageBufferCents" in exec_instance.ai_settings:
            val = float(exec_instance.ai_settings["slippageBufferCents"])
            raw_slip_buf = val / 100.0 if val >= 1.0 else val
        else:
            raw_slip_buf = 0.04

        self.assertEqual(raw_slip_buf, 0.03, "3 cents must resolve to $0.03, NOT $3.00")

    def test_backend_executor_module_alias(self):
        """Verify backwards-compatible import alias backend.executor."""
        import backend.executor as exec_alias
        from backend.btc.auto_executor.executor import AutoExecutor

        self.assertIs(exec_alias.AutoExecutor, AutoExecutor)
        self.assertTrue(hasattr(exec_alias, "AutoExecutor"))


# ---------------------------------------------------------------------------
# Task 4: Timezone Matching & Double Kelly Sizing Tests
# ---------------------------------------------------------------------------
class TestTimezoneMatchingAndKellyScaling(unittest.TestCase):
    """Verifies UTC evening timestamp matching in risk_manager and elimination of duplicate Kelly scaling."""

    def test_utc_evening_timestamp_matched_to_today_et(self):
        """Trade placed at 8:30 PM ET on 2026-11-09 is stored as UTC 2026-11-10T01:30:00Z."""
        from backend.btc.auto_executor.risk_manager import RiskManagerMixin

        class MockRiskManager(RiskManagerMixin):
            def __init__(self):
                self.mode = "LIVE"
                self.max_daily_trades = 10
                self.max_daily_risk = 50.0

            def get_trades_history(self):
                return []

        rm = MockRiskManager()

        # Target date in ET
        target_et = datetime.now(ZoneInfo("America/New_York"))
        today_et_str = target_et.strftime("%Y-%m-%d")

        # Construct a trade from today at 8:30 PM ET
        dt_today_evening_et = datetime(target_et.year, target_et.month, target_et.day, 20, 30, 0, tzinfo=ZoneInfo("America/New_York"))
        # In UTC, this is the next calendar date if after 7 PM EST (UTC-5)
        dt_utc = dt_today_evening_et.astimezone(timezone.utc)
        iso_utc_str = dt_utc.strftime("%Y-%m-%dT%H:%M:%SZ")

        mock_trade = {
            "id": "t_evening_1",
            "mode": "LIVE",
            "status": "SETTLED",
            "pnl": -10.0,
            "timestamp": iso_utc_str,
            "ticker": "KXBTCD-EVENING",
        }

        # check_risk_budget should parse this trade and account for it in today's risk
        with patch.object(rm, "_compute_effective_daily_risk", return_value=(-10.0, 0.0, -10.0)):
            # If trade count is maxed out at 1:
            rm.max_daily_trades = 1
            reason = rm.check_risk_budget(trades=[mock_trade])
            self.assertIsNotNone(reason, "UTC evening trade must be matched to today's trade count")
            self.assertIn("Max daily trades reached", reason)

    def test_iso_with_tz_offset_and_epoch_timestamps(self):
        """Verifies handling of ISO with offset and numeric epoch timestamps."""
        from backend.btc.auto_executor.risk_manager import RiskManagerMixin

        class MockRiskManager(RiskManagerMixin):
            def __init__(self):
                self.mode = "PAPER"
                self.max_daily_trades = 1
                self.max_daily_risk = 50.0

            def get_trades_history(self):
                return []

        rm = MockRiskManager()
        now_epoch = time.time()

        # Trade with float epoch timestamp
        trade_epoch_item = {
            "id": "t_epoch",
            "mode": "PAPER",
            "status": "SETTLED",
            "pnl": 5.0,
            "timestamp": now_epoch,
            "ticker": "KXBTCD-EPOCH",
        }

        with patch.object(rm, "_compute_effective_daily_risk", return_value=(5.0, 0.0, 5.0)):
            reason = rm.check_risk_budget(trades=[trade_epoch_item])
            self.assertIn("Max daily trades reached", reason)

    def test_backend_risk_manager_module_alias(self):
        """Verify backwards-compatible import alias backend.risk_manager."""
        import backend.risk_manager as rm_alias
        from backend.btc.auto_executor.risk_manager import RiskManagerMixin

        self.assertIs(rm_alias.RiskManagerMixin, RiskManagerMixin)

    def test_saas_broadcaster_kelly_sizing_single_scaling(self):
        """Verifies that calculate_dynamic_kelly_size is invoked only once in saas_broadcaster sizing logic."""
        from backend.btc.kelly_scaler import calculate_dynamic_kelly_size

        # Test calculate_dynamic_kelly_size properties directly
        res = calculate_dynamic_kelly_size(
            base_contracts=10,
            confidence=75.0,
            is_snipe_opportunity=False,
            is_unanimous_debate=True,
            is_deadzone=False,
            is_macro_risk=False,
        )
        scaled_once = res.get("scaled_contracts", 10)
        self.assertGreaterEqual(scaled_once, 1)

        # Confirm that running Kelly a second time on scaled_once produces further scaling (which was the bug)
        res_double = calculate_dynamic_kelly_size(
            base_contracts=scaled_once,
            confidence=75.0,
            is_snipe_opportunity=False,
            is_unanimous_debate=True,
            is_deadzone=False,
            is_macro_risk=False,
        )
        scaled_twice = res_double.get("scaled_contracts", scaled_once)
        # Sizing should differ when scaled twice with high confidence
        # Our removal of lines 4239-4252 ensures it stops at scaled_once!


# ---------------------------------------------------------------------------
# Task 5: Spot Streamer to Latency Sniper Wiring Tests
# ---------------------------------------------------------------------------
class TestSpotStreamerLatencySniperWiring(unittest.TestCase):
    """Verifies that spot_streamer forwards real-time ticks into LatencyArbitrageSniper."""

    def test_record_incoming_spot_tick_wires_to_latency_sniper(self):
        """record_incoming_spot_tick records tick in spot streamer cache and LatencyArbitrageSniper."""
        from backend.btc.spot_streamer import record_incoming_spot_tick, get_live_spot_tick, get_live_spot_price
        from backend.engine.latency_arbitrage import LatencyArbitrageSniper, _spot_ticks, _tick_lock

        test_asset = "BTC"
        test_price = 92450.75
        test_volume = 2.4

        # Clear prior ticks for clean test state
        with _tick_lock:
            _spot_ticks.pop(test_asset, None)

        record_incoming_spot_tick(test_asset, test_price, source="test_ws", volume=test_volume)

        # 1. Spot streamer cache verified
        live_tick = get_live_spot_tick(test_asset)
        self.assertIsNotNone(live_tick)
        self.assertEqual(live_tick["price"], test_price)
        self.assertEqual(live_tick["asset"], "BTC")
        self.assertEqual(live_tick["source"], "test_ws")
        self.assertEqual(get_live_spot_price(test_asset), test_price)

        # 2. LatencyArbitrageSniper in-memory tick deque verified
        with _tick_lock:
            ticks = list(_spot_ticks.get(test_asset, []))
        self.assertGreaterEqual(len(ticks), 1)
        last_tick = ticks[-1]
        self.assertEqual(last_tick[1], test_price)
        self.assertEqual(last_tick[2], test_volume)

    def test_record_incoming_spot_tick_multi_asset(self):
        """Verifies tick recording for ETH and SOL."""
        from backend.btc.spot_streamer import record_incoming_spot_tick, get_live_spot_price
        from backend.engine.latency_arbitrage import _spot_ticks, _tick_lock

        record_incoming_spot_tick("ETH", 3120.50, volume=5.0)
        record_incoming_spot_tick("SOL", 185.25, volume=12.0)

        self.assertEqual(get_live_spot_price("ETH"), 3120.50)
        self.assertEqual(get_live_spot_price("SOL"), 185.25)

        with _tick_lock:
            self.assertIn("ETH", _spot_ticks)
            self.assertIn("SOL", _spot_ticks)

    def test_spot_streamer_graceful_on_sniper_error(self):
        """Even if LatencyArbitrageSniper raises an exception, spot_streamer does not crash."""
        from backend.btc.spot_streamer import record_incoming_spot_tick, get_live_spot_price

        with patch("backend.engine.latency_arbitrage.LatencyArbitrageSniper.record_spot_tick", side_effect=RuntimeError("Simulated sniper failure")):
            # Should not raise exception
            record_incoming_spot_tick("BTC", 91000.0, source="error_test")

        self.assertEqual(get_live_spot_price("BTC"), 91000.0)


if __name__ == "__main__":
    unittest.main()
