"""
Empirical Boundary & Stress Test Suite for Milestone M2
Authored by Challenger M2-2 (teamwork_challenger)

Tests:
1. Deep ITM threshold boundaries (bid 0.87 vs 0.88, cushion thresholds across BTC, ETH, SOL, YES & NO sides).
2. Peak profit ratchet boundaries (Tier 3 4c trail, Tier 2 6c trail, Tier 1 breakeven).
3. Guaranteed breakeven lock under varying peak and entry levels.
4. Late-interval profit lock boundaries (trade_age 599s vs 600s vs 601s, cushion checks, bid >= 0.72).
5. Structural spot invalidation boundaries (spot_deficit exact threshold, seconds_left 120s vs 121s).
6. Settler fast_exit_check spin-lock evaluation for deep ITM holds across ages (0s - 800s).
"""

import pytest
import time
import json
from unittest.mock import patch, MagicMock

from backend.btc.auto_executor.remediations import evaluate_ai_dynamic_exits
import backend.saas_settler as settler


# ==============================================================================
# 1. Deep ITM Threshold Boundary Tests
# ==============================================================================

class TestDeepITMBoundaries:
    """Stress tests for Rule 1: Deep ITM High Conviction Hold."""

    @pytest.mark.parametrize("asset,cushion_thresh,strike,winning_spot,tight_spot", [
        ("BTC", 30.0, 75000.0, 75020.0, 75010.0),  # Half cushion = 15.0; 75020 has 20cushion >= 15; 75010 has 10 < 15
        ("ETH", 3.0, 3000.0, 3002.0, 3001.0),      # Half cushion = 1.5; 3002 has 2.0 >= 1.5; 3001 has 1.0 < 1.5
        ("SOL", 0.25, 100.0, 100.20, 100.10),     # Half cushion = 0.125; 100.20 has 0.20 >= 0.125; 100.10 has 0.10 < 0.125
    ])
    def test_deep_itm_bid_threshold_yes(self, asset, cushion_thresh, strike, winning_spot, tight_spot):
        """At current_bid = 0.88 and comfortable cushion, hold to settlement.
        At current_bid = 0.8799 or tight cushion, do NOT trigger deep ITM hold."""
        trade = {"entry_price": 0.50, "direction": "YES", "side": "YES", "ticker": f"KX{asset}15M", "asset": asset}

        # Sub-test 1: Bid exactly 0.88 with winning cushion -> MUST HOLD
        res_88 = evaluate_ai_dynamic_exits(
            trade=trade,
            current_bid=0.88,
            current_ask=0.90,
            spot_price=winning_spot,
            strike_price=strike,
            seconds_left=300,
            asset=asset,
            max_seen_bid=0.88,
            trade_age_seconds=300.0
        )
        assert res_88["should_close"] is False
        assert res_88["reason"] == "AI_HOLD_TO_SETTLEMENT_DEEP_ITM"

        # Sub-test 2: Bid 0.8799 with winning cushion -> NOT deep ITM hold
        res_87 = evaluate_ai_dynamic_exits(
            trade=trade,
            current_bid=0.8799,
            current_ask=0.90,
            spot_price=winning_spot,
            strike_price=strike,
            seconds_left=300,
            asset=asset,
            max_seen_bid=0.8799,
            trade_age_seconds=300.0
        )
        assert res_87["reason"] != "AI_HOLD_TO_SETTLEMENT_DEEP_ITM"

        # Sub-test 3: Bid 0.88 but spot cushion below half cushion threshold -> NOT deep ITM hold
        res_tight = evaluate_ai_dynamic_exits(
            trade=trade,
            current_bid=0.88,
            current_ask=0.90,
            spot_price=tight_spot,
            strike_price=strike,
            seconds_left=300,
            asset=asset,
            max_seen_bid=0.88,
            trade_age_seconds=300.0
        )
        assert res_tight["reason"] != "AI_HOLD_TO_SETTLEMENT_DEEP_ITM"

    def test_deep_itm_bid_threshold_no(self):
        """NO contract deep ITM hold when spot is below strike."""
        trade = {"entry_price": 0.45, "direction": "NO", "side": "NO", "ticker": "KXBTC15M", "asset": "BTC"}
        strike = 75000.0
        winning_spot_no = 74970.0  # Spot is 30 below strike -> cushion = +30.0 >= 15.0

        res_no = evaluate_ai_dynamic_exits(
            trade=trade,
            current_bid=0.88,
            current_ask=0.90,
            spot_price=winning_spot_no,
            strike_price=strike,
            seconds_left=300,
            asset="BTC",
            max_seen_bid=0.88,
            trade_age_seconds=300.0
        )
        assert res_no["should_close"] is False
        assert res_no["reason"] == "AI_HOLD_TO_SETTLEMENT_DEEP_ITM"

        # NO contract when spot is only 10 below strike -> cushion = 10.0 < 15.0
        res_no_tight = evaluate_ai_dynamic_exits(
            trade=trade,
            current_bid=0.88,
            current_ask=0.90,
            spot_price=74990.0,
            strike_price=strike,
            seconds_left=300,
            asset="BTC",
            max_seen_bid=0.88,
            trade_age_seconds=300.0
        )
        assert res_no_tight["reason"] != "AI_HOLD_TO_SETTLEMENT_DEEP_ITM"


# ==============================================================================
# 2. Peak Profit Ratchet Boundary Tests
# ==============================================================================

class TestPeakProfitRatchetBoundaries:
    """Stress tests for Rule 2: Multi-tiered Dynamic Peak Profit Ratchet."""

    def test_tier3_ratchet_giveback_boundaries(self):
        """Tier 3 (+50% gain or +25c gain): 4c trailing giveback.
        Giving back 3.9c should NOT trigger (bid = 0.661).
        Giving back 4.1c should trigger (bid = 0.659)."""
        trade = {"entry_price": 0.40, "direction": "YES", "side": "YES", "ticker": "KXBTC15M", "asset": "BTC"}
        max_peak = 0.70  # +75% gain, +30c -> Tier 3
        # Trailing floor = max(0.40 + 0.02, 0.70 - 0.04) = 0.66

        # 1. Give back 3.9c (bid = 0.661) -> should NOT exit
        res_39 = evaluate_ai_dynamic_exits(
            trade=trade,
            current_bid=0.661,
            current_ask=0.68,
            spot_price=75050.0,
            strike_price=75000.0,
            seconds_left=300,
            asset="BTC",
            max_seen_bid=max_peak,
            trade_age_seconds=300.0
        )
        assert res_39["should_close"] is False

        # 2. Give back 4.1c (bid = 0.659) -> should exit
        res_41 = evaluate_ai_dynamic_exits(
            trade=trade,
            current_bid=0.659,
            current_ask=0.68,
            spot_price=75050.0,
            strike_price=75000.0,
            seconds_left=300,
            asset="BTC",
            max_seen_bid=max_peak,
            trade_age_seconds=300.0
        )
        assert res_41["should_close"] is True
        assert "AI_DYNAMIC_PROFIT_HARVEST" in res_41["reason"]

    def test_tier3_ratchet_unrounded_float_precision_defect(self):
        """Verifies IEEE 754 precision remediation: round(max_peak - 0.04, 4) evaluates to 0.66.
        When bid pulls back by exactly 4.0c (bid = 0.660), 0.660 <= trailing_floor evaluates to True,
        properly triggering profit harvest at the exact 4.0c ratchet distance."""
        trade = {"entry_price": 0.40, "direction": "YES", "side": "YES", "ticker": "KXBTC15M", "asset": "BTC"}
        max_peak = 0.70
        res = evaluate_ai_dynamic_exits(
            trade=trade,
            current_bid=0.660,
            current_ask=0.68,
            spot_price=75050.0,
            strike_price=75000.0,
            seconds_left=300,
            asset="BTC",
            max_seen_bid=max_peak,
            trade_age_seconds=300.0
        )
        # Remediated: should_close is True because 0.70 - 0.04 was rounded to 0.66!
        assert res["should_close"] is True
        assert "AI_DYNAMIC_PROFIT_HARVEST" in res["reason"]


    def test_tier2_ratchet_giveback_boundaries(self):
        """Tier 2 (+25% gain or +12c gain): 6c trailing giveback.
        Giving back 5.9c should NOT trigger.
        Giving back 6.0c should trigger.
        Giving back 6.1c should trigger."""
        trade = {"entry_price": 0.50, "direction": "YES", "side": "YES", "ticker": "KXBTC15M", "asset": "BTC"}
        max_peak = 0.65  # +30% gain, +15c -> Tier 2
        # Trailing floor = max(0.50 + 0.02, 0.65 - 0.06) = 0.59

        # Give back 5.9c (bid = 0.591)
        res_59 = evaluate_ai_dynamic_exits(
            trade=trade,
            current_bid=0.591,
            current_ask=0.61,
            spot_price=75050.0,
            strike_price=75000.0,
            seconds_left=300,
            asset="BTC",
            max_seen_bid=max_peak,
            trade_age_seconds=300.0
        )
        assert res_59["should_close"] is False

        # Give back 6.0c (bid = 0.590)
        res_60 = evaluate_ai_dynamic_exits(
            trade=trade,
            current_bid=0.590,
            current_ask=0.61,
            spot_price=75050.0,
            strike_price=75000.0,
            seconds_left=300,
            asset="BTC",
            max_seen_bid=max_peak,
            trade_age_seconds=300.0
        )
        assert res_60["should_close"] is True
        assert "AI_DYNAMIC_PROFIT_HARVEST" in res_60["reason"]

        # Give back 6.1c (bid = 0.589)
        res_61 = evaluate_ai_dynamic_exits(
            trade=trade,
            current_bid=0.589,
            current_ask=0.61,
            spot_price=75050.0,
            strike_price=75000.0,
            seconds_left=300,
            asset="BTC",
            max_seen_bid=max_peak,
            trade_age_seconds=300.0
        )
        assert res_61["should_close"] is True
        assert "AI_DYNAMIC_PROFIT_HARVEST" in res_61["reason"]

    def test_tier1_ratchet_breakeven_floor(self):
        """Tier 1 (+15% gain or +7c gain): floor at entry + 0.01."""
        trade = {"entry_price": 0.50, "direction": "YES", "side": "YES", "ticker": "KXBTC15M", "asset": "BTC"}
        max_peak = 0.58  # +16% gain, +8c -> Tier 1
        # Trailing floor = 0.50 + 0.01 = 0.51

        # At bid 0.52 -> hold
        res_52 = evaluate_ai_dynamic_exits(
            trade=trade,
            current_bid=0.52,
            current_ask=0.54,
            spot_price=75050.0,
            strike_price=75000.0,
            seconds_left=300,
            asset="BTC",
            max_seen_bid=max_peak,
            trade_age_seconds=300.0
        )
        assert res_52["should_close"] is False

        # At bid 0.51 -> exit at breakeven lock
        res_51 = evaluate_ai_dynamic_exits(
            trade=trade,
            current_bid=0.51,
            current_ask=0.53,
            spot_price=75050.0,
            strike_price=75000.0,
            seconds_left=300,
            asset="BTC",
            max_seen_bid=max_peak,
            trade_age_seconds=300.0
        )
        assert res_51["should_close"] is True
        assert "breakeven lock" in res_51["reason"]


# ==============================================================================
# 3. Guaranteed Breakeven Lock Tests
# ==============================================================================

class TestGuaranteedBreakevenLock:
    """Stress tests verifying trailing_floor = max(entry + 0.02, max_peak - trail)."""

    def test_breakeven_floor_dominates_when_peak_is_low(self):
        """When peak is near threshold, 6c trail would fall below entry + 2c.
        Guaranteed floor must hold at entry + 0.02."""
        trade = {"entry_price": 0.20, "direction": "YES", "side": "YES", "ticker": "KXBTC15M", "asset": "BTC"}
        # Peak at 0.26 (+30% gain -> Tier 2).
        # max_peak - 0.06 = 0.26 - 0.06 = 0.20.
        # entry + 0.02 = 0.22.
        # Trailing floor is max(0.22, 0.20) = 0.22!
        max_peak = 0.26

        # Bid at 0.23 (> 0.22) -> Hold
        res_23 = evaluate_ai_dynamic_exits(
            trade=trade,
            current_bid=0.23,
            current_ask=0.25,
            spot_price=75050.0,
            strike_price=75000.0,
            seconds_left=300,
            asset="BTC",
            max_seen_bid=max_peak,
            trade_age_seconds=300.0
        )
        assert res_23["should_close"] is False

        # Bid at 0.22 (<= 0.22 and > 0.20) -> Exit with +2c profit
        res_22 = evaluate_ai_dynamic_exits(
            trade=trade,
            current_bid=0.22,
            current_ask=0.24,
            spot_price=75050.0,
            strike_price=75000.0,
            seconds_left=300,
            asset="BTC",
            max_seen_bid=max_peak,
            trade_age_seconds=300.0
        )
        assert res_22["should_close"] is True
        assert "AI_DYNAMIC_PROFIT_HARVEST" in res_22["reason"]


# ==============================================================================
# 4. Late-Interval Profit Lock Boundary Tests
# ==============================================================================

class TestLateIntervalProfitLockBoundaries:
    """Stress tests for Rule 3: Late-Interval Profit Lock (T >= 600s, bid >= entry + 8c)."""

    def test_trade_age_exact_boundary(self):
        """At trade_age = 599.9s, late lock must NOT trigger.
        At trade_age = 600.0s and 600.1s, late lock MUST trigger."""
        trade = {"entry_price": 0.50, "direction": "YES", "side": "YES", "ticker": "KXBTC15M", "asset": "BTC"}
        # Bid = 0.59 (entry + 0.09 >= 0.08), spot cushion tight = 10.0 (< 30.0)

        # 599.9s: Hold
        res_599 = evaluate_ai_dynamic_exits(
            trade=trade,
            current_bid=0.59,
            current_ask=0.61,
            spot_price=75010.0,
            strike_price=75000.0,
            seconds_left=300,
            asset="BTC",
            max_seen_bid=0.59,
            trade_age_seconds=599.9
        )
        assert res_599["should_close"] is False

        # 600.0s: Trigger
        res_600 = evaluate_ai_dynamic_exits(
            trade=trade,
            current_bid=0.59,
            current_ask=0.61,
            spot_price=75010.0,
            strike_price=75000.0,
            seconds_left=300,
            asset="BTC",
            max_seen_bid=0.59,
            trade_age_seconds=600.0
        )
        assert res_600["should_close"] is True
        assert "AI_LATE_INTERVAL_PROFIT_LOCK" in res_600["reason"]

        # 600.1s: Trigger
        res_601 = evaluate_ai_dynamic_exits(
            trade=trade,
            current_bid=0.59,
            current_ask=0.61,
            spot_price=75010.0,
            strike_price=75000.0,
            seconds_left=299,
            asset="BTC",
            max_seen_bid=0.59,
            trade_age_seconds=601.0
        )
        assert res_601["should_close"] is True
        assert "AI_LATE_INTERVAL_PROFIT_LOCK" in res_601["reason"]

    def test_late_interval_profit_lock_bid_boundary(self):
        """At trade_age = 650s, bid must be >= entry + 0.08 (0.58).
        Bid 0.579 -> Hold.
        Bid 0.580 -> Trigger."""
        trade = {"entry_price": 0.50, "direction": "YES", "side": "YES", "ticker": "KXBTC15M", "asset": "BTC"}

        # 0.579 (< 0.58) -> Hold
        res_579 = evaluate_ai_dynamic_exits(
            trade=trade,
            current_bid=0.579,
            current_ask=0.60,
            spot_price=75010.0,
            strike_price=75000.0,
            seconds_left=250,
            asset="BTC",
            max_seen_bid=0.579,
            trade_age_seconds=650.0
        )
        assert res_579["should_close"] is False

        # 0.580 (== 0.50 + 0.08) -> Trigger
        res_580 = evaluate_ai_dynamic_exits(
            trade=trade,
            current_bid=0.580,
            current_ask=0.60,
            spot_price=75010.0,
            strike_price=75000.0,
            seconds_left=250,
            asset="BTC",
            max_seen_bid=0.580,
            trade_age_seconds=650.0
        )
        assert res_580["should_close"] is True
        assert "AI_LATE_INTERVAL_PROFIT_LOCK" in res_580["reason"]


# ==============================================================================
# 5. Structural Spot Invalidation Boundary Tests
# ==============================================================================

class TestStructuralSpotInvalidationBoundaries:
    """Stress tests for Rule 4: Structural Spot Invalidation Stop."""

    @pytest.mark.parametrize("asset,strike,disaster_thresh,side,safe_spot,exact_spot,breach_spot", [
        ("BTC", 70000.0, 65.0, "YES", 69935.01, 69935.00, 69934.00),
        ("BTC", 70000.0, 65.0, "NO", 70064.99, 70065.00, 70066.00),
        ("ETH", 3000.0, 6.5, "YES", 2993.51, 2993.50, 2992.00),
        ("ETH", 3000.0, 6.5, "NO", 3006.49, 3006.50, 3008.00),
        ("SOL", 100.0, 0.65, "YES", 99.351, 99.350, 99.00),
        ("SOL", 100.0, 0.65, "NO", 100.649, 100.650, 101.00),
    ])
    def test_structural_spot_invalidation_exact_threshold(self, asset, strike, disaster_thresh, side, safe_spot, exact_spot, breach_spot):
        """Spot deficit < disaster_thresh -> Hold.
        Spot deficit >= disaster_thresh and seconds_left > 120 -> Trigger structural stop."""
        trade = {"entry_price": 0.50, "direction": side, "side": side, "ticker": f"KX{asset}15M", "asset": asset}

        # 1. Safe spot (deficit < disaster_thresh by 0.01) -> Hold
        res_safe = evaluate_ai_dynamic_exits(
            trade=trade,
            current_bid=0.25,
            current_ask=0.27,
            spot_price=safe_spot,
            strike_price=strike,
            seconds_left=300,
            asset=asset,
            max_seen_bid=0.50,
            trade_age_seconds=400.0
        )
        assert res_safe["should_close"] is False

        # 2. Exact spot (deficit == disaster_thresh) -> Trigger
        res_exact = evaluate_ai_dynamic_exits(
            trade=trade,
            current_bid=0.25,
            current_ask=0.27,
            spot_price=exact_spot,
            strike_price=strike,
            seconds_left=300,
            asset=asset,
            max_seen_bid=0.50,
            trade_age_seconds=400.0
        )
        assert res_exact["should_close"] is True
        assert "AI_STRUCTURAL_SPOT_STOP" in res_exact["reason"]

        # 3. Breach spot (deficit > disaster_thresh) -> Trigger
        res_breach = evaluate_ai_dynamic_exits(
            trade=trade,
            current_bid=0.25,
            current_ask=0.27,
            spot_price=breach_spot,
            strike_price=strike,
            seconds_left=300,
            asset=asset,
            max_seen_bid=0.50,
            trade_age_seconds=400.0
        )
        assert res_breach["should_close"] is True
        assert "AI_STRUCTURAL_SPOT_STOP" in res_breach["reason"]

    def test_structural_spot_invalidation_time_boundary(self):
        """Structural stop requires seconds_left > 120.
        At seconds_left = 120 -> Hold (let it go to pre-settlement salvage/expiry).
        At seconds_left = 121 -> Trigger."""
        trade = {"entry_price": 0.50, "direction": "YES", "side": "YES", "ticker": "KXBTC15M", "asset": "BTC"}
        strike = 70000.0
        spot = 69900.0  # deficit = 100 > 65

        # seconds_left = 120: Not structural stop (falls to salvage/hold)
        res_120 = evaluate_ai_dynamic_exits(
            trade=trade,
            current_bid=0.25,
            current_ask=0.27,
            spot_price=spot,
            strike_price=strike,
            seconds_left=120,
            asset="BTC",
            max_seen_bid=0.50,
            trade_age_seconds=780.0
        )
        assert "AI_STRUCTURAL_SPOT_STOP" not in res_120["reason"]

        # seconds_left = 121: Trigger
        res_121 = evaluate_ai_dynamic_exits(
            trade=trade,
            current_bid=0.25,
            current_ask=0.27,
            spot_price=spot,
            strike_price=strike,
            seconds_left=121,
            asset="BTC",
            max_seen_bid=0.50,
            trade_age_seconds=779.0
        )
        assert res_121["should_close"] is True
        assert "AI_STRUCTURAL_SPOT_STOP" in res_121["reason"]


# ==============================================================================
# 6. Settler Fast Exit Spin-Lock Stress Tests
# ==============================================================================

class TestSettlerFastExitSpinLock:
    """Stress tests verifying fast_exit_check behavior across trades and age spectrum."""

    def test_fast_exit_check_deep_itm_hold_no_spin_lock_at_normal_age(self):
        """At bid = 0.90 (deep ITM hold) and normal age (e.g. 300s, 500s), fast_exit_check returns 0 hits."""
        user = {
            "id": 9999,
            "username": "test_deep",
            "ai_dynamic_exits_enabled": 1,
            "take_profit_enabled": 0,
            "stop_loss_enabled": 0
        }
        trade = {
            "id": "t_deep",
            "ticker": "KXBTC15M-TEST",
            "side": "YES",
            "entry_price": 0.45,
            "count": 5,
            "status": "OPEN",
            "mode": "PAPER",
            "timestamp": "2026-11-09T12:00:00-05:00",
            "max_seen_bid": 0.90
        }
        market = {
            "ticker": "KXBTC15M-TEST",
            "status": "active",
            "yes_bid": 0.90,
            "yes_ask": 0.92,
            "no_bid": 0.08,
            "no_ask": 0.10
        }

        mock_cursor = MagicMock()
        mock_cursor.fetchall.return_value = [(9999, json.dumps(trade))]
        mock_conn = MagicMock()
        mock_conn.execute.return_value = mock_cursor

        with patch("backend.database.models.get_db_connection", return_value=mock_conn), \
             patch("backend.saas_settler.get_all_active_users", return_value=[user]), \
             patch("backend.saas_settler.get_kalshi_15m_market", return_value=market), \
             patch("backend.saas_settler._is_bot_market", return_value=True), \
             patch("backend.saas_settler._trade_epoch", return_value=1000.0), \
             patch("time.time", return_value=1300.0), \
             patch("backend.saas_settler.settle_saas_trades") as mock_settle:
            hits = settler.fast_exit_check()
            assert hits == 0
            mock_settle.assert_not_called()

    def test_fast_exit_check_deep_itm_hold_spin_lock_at_age_720s(self):
        """At T >= 720s (age >= 720s), fast_exit_check does NOT trigger drift_lock_hit because
        drift_lock_hit guards with 'and bid < 0.88'.
        Deep ITM positions (bid >= 0.88) are held to settlement without spin-lock churn."""
        import json
        user = {
            "id": 9999,
            "username": "test_deep",
            "ai_dynamic_exits_enabled": 1,
            "take_profit_enabled": 0,
            "stop_loss_enabled": 0
        }
        trade = {
            "id": "t_deep",
            "ticker": "KXBTC15M-TEST",
            "side": "YES",
            "direction": "YES",
            "entry_price": 0.50,
            "count": 5,
            "status": "OPEN",
            "mode": "PAPER",
            "timestamp": "2026-11-09T12:00:00-05:00",
            "max_seen_bid": 0.90
        }
        market = {
            "ticker": "KXBTC15M-TEST",
            "status": "active",
            "yes_bid": 0.90,
            "yes_ask": 0.92,
            "no_bid": 0.08,
            "no_ask": 0.10,
            "strike_price": 75000.0
        }

        mock_cursor = MagicMock()
        mock_cursor.fetchall.return_value = [(9999, json.dumps(trade))]
        mock_conn = MagicMock()
        mock_conn.execute.return_value = mock_cursor

        # 1. fast_exit_check runs at age = 730s (T+12m10s)
        with patch("backend.database.models.get_db_connection", return_value=mock_conn), \
             patch("backend.saas_settler.get_all_active_users", return_value=[user]), \
             patch("backend.saas_settler.get_kalshi_15m_market", return_value=market), \
             patch("backend.saas_settler._is_bot_market", return_value=True), \
             patch("backend.saas_settler._trade_epoch", return_value=1000.0), \
             patch("time.time", return_value=1730.0), \
             patch("backend.saas_settler.settle_saas_trades") as mock_settle:
            hits = settler.fast_exit_check()
            # Remediated: fast_exit_check returns 0 hits and does NOT trigger settle_saas_trades spin-lock!
            assert hits == 0
            mock_settle.assert_not_called()

        # 2. When evaluated, evaluate_ai_dynamic_exits holds position to settlement
        res = evaluate_ai_dynamic_exits(
            trade=trade,
            current_bid=0.90,
            current_ask=0.92,
            spot_price=75050.0,
            strike_price=75000.0,
            seconds_left=170,
            asset="BTC",
            max_seen_bid=0.90,
            trade_age_seconds=730.0
        )
        # Remediated: evaluate_ai_dynamic_exits holds position to settlement cleanly!
        assert res["should_close"] is False
        assert res["reason"] == "AI_HOLD_TO_SETTLEMENT_DEEP_ITM"

