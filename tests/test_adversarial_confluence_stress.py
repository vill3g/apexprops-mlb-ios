"""
Adversarial Stress Test Suite for evaluate_multi_confluence
Focus: Boundary conditions, degenerate inputs, NaN/Inf resilience, missing keys,
exact corridor edges (0.40, 0.48, 0.52, 0.58), and strike pin thresholds.
"""

import math
import numpy as np
import pandas as pd
import pytest
from backend.btc.analyzer.confluence import evaluate_multi_confluence


class TestDegenerateDataFrames:
    def test_none_dataframe(self):
        """None df should not throw and should return valid structure."""
        res = evaluate_multi_confluence(
            df=None,
            contract_price=0.52,
            spot_price=68100.0,
            strike_price=68000.0,
            direction="YES",
            is_grade_a=True,
        )
        assert isinstance(res, dict)
        assert "passed" in res
        assert isinstance(res["passed"], bool)

    def test_empty_dataframe(self):
        """Empty df should not throw and should handle empty checks gracefully."""
        res = evaluate_multi_confluence(
            df=pd.DataFrame(),
            contract_price=0.52,
            spot_price=68100.0,
            strike_price=68000.0,
            direction="YES",
            is_grade_a=True,
        )
        assert isinstance(res, dict)
        assert "passed" in res
        assert isinstance(res["passed"], bool)

    def test_single_candle_dataframe(self):
        """Single candle df (len < 3) should not trigger IndexError or rolling error."""
        df = pd.DataFrame([{
            "open": 68000.0,
            "high": 68050.0,
            "low": 67950.0,
            "close": 68020.0,
            "volume": 100.0,
        }])
        res = evaluate_multi_confluence(
            df=df,
            contract_price=0.52,
            spot_price=68020.0,
            strike_price=67900.0,
            direction="YES",
            is_grade_a=True,
        )
        assert isinstance(res, dict)
        assert res["cvd_slope"] == 0.0

    def test_two_candles_dataframe(self):
        """Two candles (len < 3) should still be handled safely."""
        df = pd.DataFrame([
            {"open": 68000.0, "high": 68050.0, "low": 67950.0, "close": 68020.0, "volume": 100.0},
            {"open": 68020.0, "high": 68070.0, "low": 68010.0, "close": 68060.0, "volume": 150.0},
        ])
        res = evaluate_multi_confluence(
            df=df,
            contract_price=0.52,
            spot_price=68060.0,
            strike_price=67900.0,
            direction="YES",
            is_grade_a=True,
        )
        assert isinstance(res, dict)
        assert res["cvd_slope"] == 0.0

    def test_flat_zero_range_candles(self):
        """Candles where high == low (zero range) must not raise ZeroDivisionError."""
        df = pd.DataFrame([
            {"open": 68000.0, "high": 68000.0, "low": 68000.0, "close": 68000.0, "volume": 100.0},
            {"open": 68000.0, "high": 68000.0, "low": 68000.0, "close": 68000.0, "volume": 100.0},
            {"open": 68000.0, "high": 68000.0, "low": 68000.0, "close": 68000.0, "volume": 100.0},
        ])
        res = evaluate_multi_confluence(
            df=df,
            contract_price=0.52,
            spot_price=68000.0,
            strike_price=67900.0,
            direction="YES",
            is_grade_a=True,
        )
        assert isinstance(res, dict)
        assert not math.isnan(res["cvd_slope"])

    def test_nan_and_inf_in_dataframe(self):
        """NaN and Inf values in DataFrame should not crash evaluation."""
        df = pd.DataFrame([
            {"open": np.nan, "high": np.inf, "low": -np.inf, "close": np.nan, "volume": np.nan},
            {"open": 68000.0, "high": 68050.0, "low": 67950.0, "close": 68020.0, "volume": 100.0},
            {"open": 68020.0, "high": 68070.0, "low": 68010.0, "close": 68060.0, "volume": 150.0},
        ])
        res = evaluate_multi_confluence(
            df=df,
            contract_price=0.52,
            spot_price=68060.0,
            strike_price=67900.0,
            direction="YES",
            is_grade_a=True,
        )
        assert isinstance(res, dict)
        assert isinstance(res["passed"], bool)


class TestCorruptedOrderbook:
    def test_none_orderbook(self):
        """None orderbook snapshot should default to neutral without error."""
        res = evaluate_multi_confluence(
            orderbook_snapshot=None,
            contract_price=0.52,
            spot_price=68100.0,
            strike_price=68000.0,
            direction="YES",
            is_grade_a=True,
        )
        assert isinstance(res, dict)
        assert res["orderbook_skew"] == 1.0

    def test_missing_keys_orderbook(self):
        """Orderbook with unexpected or missing keys."""
        res = evaluate_multi_confluence(
            orderbook_snapshot={"unknown_metric": 1234},
            contract_price=0.52,
            spot_price=68100.0,
            strike_price=68000.0,
            direction="YES",
            is_grade_a=True,
        )
        assert isinstance(res, dict)
        assert res["orderbook_skew"] == 1.0

    def test_nan_inf_values_in_orderbook(self):
        """NaN and Inf values in orderbook volume."""
        res = evaluate_multi_confluence(
            orderbook_snapshot={
                "bid_vol_top": float("nan"),
                "ask_vol_top": float("inf"),
                "imbalance_ratio": float("-inf"),
            },
            contract_price=0.52,
            spot_price=68100.0,
            strike_price=68000.0,
            direction="YES",
            is_grade_a=True,
        )
        assert isinstance(res, dict)
        assert isinstance(res["passed"], bool)

    def test_zero_volumes_in_orderbook(self):
        """Both bid and ask zero volume should yield skew = 1.0, not zero division."""
        res = evaluate_multi_confluence(
            orderbook_snapshot={"bid_vol_top": 0.0, "ask_vol_top": 0.0},
            contract_price=0.52,
            spot_price=68100.0,
            strike_price=68000.0,
            direction="YES",
            is_grade_a=True,
        )
        assert res["orderbook_skew"] == 1.0

    def test_zero_ask_positive_bid_in_orderbook(self):
        """Ask volume 0 and bid volume > 0 should not raise ZeroDivisionError."""
        res = evaluate_multi_confluence(
            orderbook_snapshot={"bid_vol_top": 50.0, "ask_vol_top": 0.0},
            contract_price=0.52,
            spot_price=68100.0,
            strike_price=68000.0,
            direction="YES",
            is_grade_a=True,
        )
        assert res["orderbook_skew"] == 99.0


class TestExactCorridorBoundaries:
    @pytest.mark.parametrize("price,expected_corridor_flag", [
        (0.3999, False),
        (0.40, True),
        (0.48, True),
        (0.50, True),
        (0.52, True),
        (0.58, True),
        (0.5801, False),
        (0.0, False),
        (1.0, False),
        (-0.50, False),
    ])
    def test_corridor_flag_boundary(self, price, expected_corridor_flag):
        """Verify strict corridor flag adherence across the [0.40, 0.58] limits."""
        res = evaluate_multi_confluence(
            contract_price=price,
            spot_price=68100.0,
            strike_price=68000.0,
            direction="YES",
            is_grade_a=True,
        )
        assert res["corridor_flag"] == expected_corridor_flag

    def test_corridor_at_0_40_without_grade_a(self):
        """At price=0.40, it is within corridor and below chop gate (0.44-0.56), so passes even without Grade A."""
        res = evaluate_multi_confluence(
            contract_price=0.40,
            spot_price=68100.0,
            strike_price=68000.0,
            direction="YES",
            is_grade_a=False,
        )
        assert res["corridor_flag"] is True
        assert res["passed"] is True

    def test_corridor_at_0_48_requires_grade_a(self):
        """Price 0.48 is in binary chop zone (0.44-0.56); requires Grade A+."""
        res_no_a = evaluate_multi_confluence(
            contract_price=0.48,
            spot_price=68100.0,
            strike_price=68000.0,
            direction="YES",
            is_grade_a=False,
        )
        assert res_no_a["passed"] is False
        assert "CHOP_GATE" in str(res_no_a["veto_reason"]).upper()

        res_a = evaluate_multi_confluence(
            contract_price=0.48,
            spot_price=68100.0,
            strike_price=68000.0,
            direction="YES",
            is_grade_a=True,
        )
        assert res_a["passed"] is True

    def test_corridor_at_0_52_requires_grade_a(self):
        """Price 0.52 is in binary chop zone (0.44-0.56); requires Grade A+."""
        res_no_a = evaluate_multi_confluence(
            contract_price=0.52,
            spot_price=68100.0,
            strike_price=68000.0,
            direction="YES",
            is_grade_a=False,
        )
        assert res_no_a["passed"] is False
        assert "CHOP_GATE" in str(res_no_a["veto_reason"]).upper()

        res_a = evaluate_multi_confluence(
            contract_price=0.52,
            spot_price=68100.0,
            strike_price=68000.0,
            direction="YES",
            is_grade_a=True,
        )
        assert res_a["passed"] is True

    def test_corridor_at_0_58_without_grade_a(self):
        """At price=0.58, it is within corridor and above chop gate (0.44-0.56), so passes even without Grade A."""
        res = evaluate_multi_confluence(
            contract_price=0.58,
            spot_price=68100.0,
            strike_price=68000.0,
            direction="YES",
            is_grade_a=False,
        )
        assert res["corridor_flag"] is True
        assert res["passed"] is True


class TestStrikePinExactBoundaries:
    def test_btc_pin_exact_threshold(self):
        """BTC threshold is $35.00."""
        # Exactly $35.00 distance: not < 35.00, so pin_risk_flag is False
        res_exact = evaluate_multi_confluence(
            spot_price=68035.00,
            strike_price=68000.00,
            asset="BTC",
            is_grade_a=True,
        )
        assert res_exact["pin_risk_flag"] is False

        # $34.999 distance: < 35.00, so pin_risk_flag is True
        res_inside = evaluate_multi_confluence(
            spot_price=68034.999,
            strike_price=68000.00,
            asset="BTC",
            is_grade_a=True,
        )
        assert res_inside["pin_risk_flag"] is True

    def test_eth_pin_exact_threshold(self):
        """ETH threshold is $3.50."""
        res_exact = evaluate_multi_confluence(
            spot_price=2503.50,
            strike_price=2500.00,
            asset="ETH",
            is_grade_a=True,
        )
        assert res_exact["pin_risk_flag"] is False

        res_inside = evaluate_multi_confluence(
            spot_price=2503.499,
            strike_price=2500.00,
            asset="ETH",
            is_grade_a=True,
        )
        assert res_inside["pin_risk_flag"] is True


class TestDirectionAliasesAndWeirdInputs:
    @pytest.mark.parametrize("direction", ["YES", "yes", "YES ", "ABOVE", "above", "BUY", "buy"])
    def test_all_yes_aliases(self, direction):
        res = evaluate_multi_confluence(
            contract_price=0.52,
            spot_price=68100.0,
            strike_price=68000.0,
            direction=direction,
            is_grade_a=True,
        )
        assert res["passed"] is True

    @pytest.mark.parametrize("direction", ["NO", "no", "NO ", "BELOW", "below", "SELL", "sell"])
    def test_all_no_aliases(self, direction):
        res = evaluate_multi_confluence(
            contract_price=0.52,
            spot_price=67900.0,
            strike_price=68000.0,
            direction=direction,
            is_grade_a=True,
        )
        assert res["passed"] is True

    def test_nan_contract_price(self):
        """NaN contract price should trigger corridor violation, not crash."""
        res = evaluate_multi_confluence(
            contract_price=float("nan"),
            spot_price=68100.0,
            strike_price=68000.0,
            direction="YES",
            is_grade_a=True,
        )
        assert res["passed"] is False
        assert res["corridor_flag"] is False
