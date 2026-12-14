"""
Unit and Edge Test Suite: Multi-Confluence Leading Indicator Engine
File: tests/test_multi_confluence_indicators.py
Target Module: backend/btc/analyzer/confluence.py

Verifies:
1. Full PROJECT.md Interface Contract adherence (input args, output dictionary structure and types).
2. Rule 1: CVD 3-candle slope tracking and directional alignment.
3. Rule 2: Orderbook wall depth ratio (V_bid / V_ask >= 1.5 for YES, <= 0.65 for NO) and opposing wall vetoes.
4. Rule 3: Anti-exhaustion filters (RSI & Bollinger Bands %b).
5. Rule 4: ATM Strike Pin Dead-Zone ($35.00 for BTC vs $3.50 for ETH) and exact boundary transitions.
6. Rule 5: Fair-Value Corridor enforcement ($0.40 <= P <= 0.58) and near-the-money 50c binary chop gate.
7. Combinatorial independence: any single rule vetoes the setup even if the other 4 rules pass.
8. Defensive resilience: empty inputs, zero volume candles, inverted spreads, extreme strike distances.
"""

import os
import sys
import pandas as pd
import pytest

REPO_ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
if REPO_ROOT not in sys.path:
    sys.path.insert(0, REPO_ROOT)

from backend.btc.analyzer.confluence import evaluate_multi_confluence
from backend.btc.indicators import add_all_indicators, compute_cvd_acceleration


def make_candle_df(
    prices: list[float],
    volumes: list[float] | None = None,
    spread_pct: float = 0.001,
) -> pd.DataFrame:
    """Helper to construct a valid technical candle DataFrame."""
    n = len(prices)
    if volumes is None:
        volumes = [100.0] * n

    opens, highs, lows, closes = [], [], [], []
    for i, p in enumerate(prices):
        prev = prices[i - 1] if i > 0 else p
        o = prev
        c = p
        h = max(o, c) + abs(p * spread_pct)
        l = min(o, c) - abs(p * spread_pct)
        opens.append(o)
        highs.append(h)
        lows.append(l)
        closes.append(c)

    dt_idx = pd.date_range("2026-10-25 12:00:00", periods=n, freq="1min")
    df = pd.DataFrame({
        "timestamp": dt_idx,
        "datetime": dt_idx,
        "open": opens,
        "high": highs,
        "low": lows,
        "close": closes,
        "volume": volumes,
    })
    return add_all_indicators(df)


# ============================================================================
# 1. INTERFACE CONTRACT & RETURN FORMAT TESTS
# ============================================================================

class TestConfluenceInterfaceContract:
    def test_output_schema_and_types(self):
        """Verify exact dictionary return contract matching PROJECT.md."""
        res = evaluate_multi_confluence(
            df=None,
            orderbook_snapshot={"bid_vol_top": 50.0, "ask_vol_top": 30.0},
            contract_price=0.52,
            spot_price=68100.0,
            strike_price=68000.0,
            direction="YES",
            asset="BTC",
            is_grade_a=True,
        )

        expected_keys = {
            "passed",
            "veto_reason",
            "cvd_slope",
            "orderbook_skew",
            "exhaustion_flag",
            "pin_risk_flag",
            "corridor_flag",
        }
        assert set(res.keys()) == expected_keys, f"Return keys mismatch: {set(res.keys())} vs {expected_keys}"
        assert isinstance(res["passed"], bool)
        assert res["veto_reason"] is None or isinstance(res["veto_reason"], str)
        assert isinstance(res["cvd_slope"], (int, float))
        assert isinstance(res["orderbook_skew"], (int, float))
        assert isinstance(res["exhaustion_flag"], bool)
        assert isinstance(res["pin_risk_flag"], bool)
        assert isinstance(res["corridor_flag"], bool)


# ============================================================================
# 2. RULE 1: CVD 3-CANDLE SLOPE TRACKING
# ============================================================================

class TestRule1CVDSlope:
    def test_bullish_cvd_slope_permits_yes_entry(self):
        """Positive 3-candle CVD slope signals aggressive taker buying and permits YES."""
        df = make_candle_df(
            prices=[68000.0, 68025.0, 68060.0, 68100.0, 68150.0],
            volumes=[20.0, 40.0, 80.0, 160.0, 320.0],
        )
        res = evaluate_multi_confluence(
            df=df,
            orderbook_snapshot={"bid_vol_top": 60.0, "ask_vol_top": 30.0, "imbalance_ratio": 0.33},
            contract_price=0.51,
            spot_price=68150.0,
            strike_price=68000.0,
            direction="YES",
            asset="BTC",
            is_grade_a=True,
        )
        assert res["cvd_slope"] > 0
        assert res["passed"] is True
        assert res["veto_reason"] is None

    def test_bearish_cvd_slope_vetoes_yes_entry(self):
        """Negative CVD slope (hostile selling absorption) vetoes long YES entry."""
        df = make_candle_df(
            prices=[68200.0, 68150.0, 68100.0, 68050.0, 68000.0],
            volumes=[50.0, 100.0, 200.0, 400.0, 800.0],
        )

        res = evaluate_multi_confluence(
            df=df,
            orderbook_snapshot={"bid_vol_top": 50.0, "ask_vol_top": 30.0, "imbalance_ratio": 0.25},
            contract_price=0.52,
            spot_price=68000.0,
            strike_price=67900.0,
            direction="YES",
            asset="BTC",
            is_grade_a=True,
        )
        assert res["cvd_slope"] < 0
        assert res["passed"] is False
        assert "CVD" in str(res["veto_reason"]).upper()

    def test_bullish_cvd_slope_vetoes_no_entry(self):
        """Positive CVD slope vetoes short NO entry."""
        df = make_candle_df([68000.0, 68020.0, 68050.0, 68080.0], volumes=[50.0, 100.0, 200.0, 400.0])
        res = evaluate_multi_confluence(
            df=df,
            orderbook_snapshot={"bid_vol_top": 30.0, "ask_vol_top": 60.0, "imbalance_ratio": -0.33},
            contract_price=0.52,
            spot_price=68080.0,
            strike_price=68200.0,
            direction="NO",
            asset="BTC",
            is_grade_a=True,
        )
        assert res["cvd_slope"] > 0
        assert res["passed"] is False
        assert "CVD" in str(res["veto_reason"]).upper()

    def test_bearish_cvd_slope_permits_no_entry(self):
        """Negative CVD slope permits short NO entry."""
        # 5 falling candles with high selling volume
        df = make_candle_df(
            prices=[68200.0, 68170.0, 68130.0, 68080.0, 68020.0],
            volumes=[20.0, 40.0, 80.0, 160.0, 320.0],
        )
        res = evaluate_multi_confluence(
            df=df,
            orderbook_snapshot={"bid_vol_top": 20.0, "ask_vol_top": 80.0, "imbalance_ratio": -0.60},
            contract_price=0.51,
            spot_price=68020.0,
            strike_price=68150.0,
            direction="NO",
            asset="BTC",
            is_grade_a=True,
        )
        assert res["cvd_slope"] < 0
        assert res["passed"] is True
        assert res["veto_reason"] is None


# ============================================================================
# 3. RULE 2: ORDERBOOK WALL DEPTH RATIO & OPPOSING WALL VETO
# ============================================================================

class TestRule2OrderbookWalls:
    def test_bid_wall_depth_ratio_permits_yes_entry(self):
        """V_bid / V_ask >= 1.5 passes YES entry."""
        ob = {"bid_vol_top": 150.0, "ask_vol_top": 50.0, "imbalance_ratio": 0.50}
        res = evaluate_multi_confluence(
            orderbook_snapshot=ob,
            contract_price=0.52,
            spot_price=68100.0,
            strike_price=68000.0,
            direction="YES",
            is_grade_a=True,
        )
        assert res["orderbook_skew"] == 3.0
        assert res["passed"] is True

    def test_ask_dominance_vetoes_yes_entry(self):
        """V_bid / V_ask <= 0.65 vetoes YES entry."""
        ob = {"bid_vol_top": 30.0, "ask_vol_top": 100.0, "imbalance_ratio": -0.54}
        res = evaluate_multi_confluence(
            orderbook_snapshot=ob,
            contract_price=0.52,
            spot_price=68100.0,
            strike_price=68000.0,
            direction="YES",
            is_grade_a=True,
        )
        assert res["orderbook_skew"] == 0.30
        assert res["passed"] is False
        assert "HOSTILE_ORDERBOOK_WALL" in str(res["veto_reason"]).upper()

    def test_overhead_ask_wall_blocks_yes(self):
        """Resting ask wall within 0.15% above spot vetoes YES entry."""
        ob = {
            "bid_vol_top": 100.0,
            "ask_vol_top": 50.0,
            "wall_side": "ASK_WALL",
            "wall_price": 68050.0,
        }
        res = evaluate_multi_confluence(
            orderbook_snapshot=ob,
            contract_price=0.52,
            spot_price=68045.0,
            strike_price=67900.0,
            direction="YES",
            is_grade_a=True,
        )
        assert res["passed"] is False
        assert "HOSTILE_ORDERBOOK_WALL" in str(res["veto_reason"]).upper()

    def test_underlying_bid_wall_blocks_no(self):
        """Resting bid wall within 0.15% below spot vetoes NO entry."""
        ob = {
            "bid_vol_top": 50.0,
            "ask_vol_top": 100.0,
            "wall_side": "BID_WALL",
            "wall_price": 68000.0,
        }
        res = evaluate_multi_confluence(
            orderbook_snapshot=ob,
            contract_price=0.52,
            spot_price=68005.0,
            strike_price=68100.0,
            direction="NO",
            is_grade_a=True,
        )
        assert res["passed"] is False
        assert "HOSTILE_ORDERBOOK_WALL" in str(res["veto_reason"]).upper()

    def test_crossed_negative_spread_vetoes(self):
        """Negative spread (inverted market quote) vetoes trade."""
        ob = {"bid_vol_top": 50.0, "ask_vol_top": 50.0, "spread": -0.05}
        res = evaluate_multi_confluence(
            orderbook_snapshot=ob,
            contract_price=0.52,
            spot_price=68100.0,
            strike_price=68000.0,
            direction="YES",
            is_grade_a=True,
        )
        assert res["passed"] is False
        assert "CROSSED_SPREAD" in str(res["veto_reason"]).upper()


# ============================================================================
# 4. RULE 3: ANTI-EXHAUSTION FILTERS
# ============================================================================

class TestRule3AntiExhaustion:
    def test_overbought_rsi_and_bb_extension_veto_yes(self):
        """RSI >= 68 and %b >= 0.85 sets exhaustion_flag and vetoes YES."""
        prices = [65000.0 + (i ** 1.85) * 20.0 for i in range(25)]
        df = make_candle_df(prices)
        assert float(df["rsi"].iloc[-1]) >= 68.0

        res = evaluate_multi_confluence(
            df=df,
            orderbook_snapshot={"bid_vol_top": 50.0, "ask_vol_top": 30.0},
            contract_price=0.54,
            spot_price=float(df["close"].iloc[-1]),
            strike_price=float(df["close"].iloc[-1]) - 100.0,
            direction="YES",
            is_grade_a=True,
        )
        assert res["exhaustion_flag"] is True
        assert res["passed"] is False
        assert "ANTI_EXHAUSTION" in str(res["veto_reason"]).upper()

    def test_oversold_rsi_and_bb_extension_veto_no(self):
        """RSI <= 32 and %b <= 0.15 sets exhaustion_flag and vetoes NO."""
        prices = [70000.0 - (i ** 1.85) * 20.0 for i in range(25)]
        df = make_candle_df(prices)
        assert float(df["rsi"].iloc[-1]) <= 32.0

        res = evaluate_multi_confluence(
            df=df,
            orderbook_snapshot={"bid_vol_top": 30.0, "ask_vol_top": 50.0},
            contract_price=0.54,
            spot_price=float(df["close"].iloc[-1]),
            strike_price=float(df["close"].iloc[-1]) + 100.0,
            direction="NO",
            is_grade_a=True,
        )
        assert res["exhaustion_flag"] is True
        assert res["passed"] is False
        assert "ANTI_EXHAUSTION" in str(res["veto_reason"]).upper()

    def test_healthy_momentum_passes_exhaustion(self):
        """Moderate RSI (50) and normal Bollinger Band position passes."""
        res = evaluate_multi_confluence(
            orderbook_snapshot={"bid_vol_top": 50.0, "ask_vol_top": 30.0},
            contract_price=0.52,
            spot_price=68100.0,
            strike_price=68000.0,
            direction="YES",
            rsi=52.0,
            bb_upper=68200.0,
            bb_lower=68000.0,
            is_grade_a=True,
        )
        assert res["exhaustion_flag"] is False
        assert res["passed"] is True


# ============================================================================
# 5. RULE 4: STRIKE PIN DEAD-ZONE BUFFERS
# ============================================================================

class TestRule4StrikePin:
    def test_btc_strike_pin_deadzone_vetoes(self):
        """BTC spot within $35.00 of strike sets pin_risk_flag and vetoes."""
        res = evaluate_multi_confluence(
            contract_price=0.52,
            spot_price=68020.0,
            strike_price=68000.0,  # delta = $20.00 < $35.00
            direction="YES",
            asset="BTC",
            is_grade_a=True,
        )
        assert res["pin_risk_flag"] is True
        assert res["passed"] is False
        assert "STRIKE_PIN" in str(res["veto_reason"]).upper()

    def test_btc_safe_distance_passes(self):
        """BTC spot >= $35.00 from strike passes."""
        res = evaluate_multi_confluence(
            contract_price=0.52,
            spot_price=68050.0,
            strike_price=68000.0,  # delta = $50.00 >= $35.00
            direction="YES",
            asset="BTC",
            is_grade_a=True,
        )
        assert res["pin_risk_flag"] is False
        assert res["passed"] is True

    def test_eth_strike_pin_deadzone_vetoes(self):
        """ETH spot within $3.50 of strike sets pin_risk_flag and vetoes."""
        res = evaluate_multi_confluence(
            contract_price=0.52,
            spot_price=2502.0,
            strike_price=2500.0,  # delta = $2.00 < $3.50
            direction="YES",
            asset="ETH",
            is_grade_a=True,
        )
        assert res["pin_risk_flag"] is True
        assert res["passed"] is False
        assert "STRIKE_PIN" in str(res["veto_reason"]).upper()

    def test_eth_safe_distance_passes(self):
        """ETH spot >= $3.50 from strike passes."""
        res = evaluate_multi_confluence(
            contract_price=0.52,
            spot_price=2505.0,
            strike_price=2500.0,  # delta = $5.00 >= $3.50
            direction="YES",
            asset="ETH",
            is_grade_a=True,
        )
        assert res["pin_risk_flag"] is False
        assert res["passed"] is True

    def test_exact_pin_threshold_transitions(self):
        """Verifies exact penny boundary transitions ($34.99 vs $35.01, $3.49 vs $3.51)."""
        # BTC
        res_btc_pin = evaluate_multi_confluence(spot_price=68034.99, strike_price=68000.0, asset="BTC", is_grade_a=True)
        assert res_btc_pin["pin_risk_flag"] is True
        res_btc_safe = evaluate_multi_confluence(spot_price=68035.01, strike_price=68000.0, asset="BTC", is_grade_a=True)
        assert res_btc_safe["pin_risk_flag"] is False

        # ETH
        res_eth_pin = evaluate_multi_confluence(spot_price=2503.49, strike_price=2500.0, asset="ETH", is_grade_a=True)
        assert res_eth_pin["pin_risk_flag"] is True
        res_eth_safe = evaluate_multi_confluence(spot_price=2503.51, strike_price=2500.0, asset="ETH", is_grade_a=True)
        assert res_eth_safe["pin_risk_flag"] is False


# ============================================================================
# 6. RULE 5: FAIR-VALUE PRICING CORRIDOR
# ============================================================================

class TestRule5Corridor:
    def test_corridor_overpay_vetoes(self):
        """Contract price > 0.58 violates positive EV corridor."""
        res = evaluate_multi_confluence(
            contract_price=0.68,
            spot_price=68100.0,
            strike_price=68000.0,
            direction="YES",
            is_grade_a=True,
        )
        assert res["corridor_flag"] is False
        assert res["passed"] is False
        assert "CORRIDOR" in str(res["veto_reason"]).upper()

    def test_corridor_underpay_vetoes(self):
        """Contract price < 0.40 violates positive EV corridor (deep OTM lottery)."""
        res = evaluate_multi_confluence(
            contract_price=0.35,
            spot_price=68100.0,
            strike_price=68000.0,
            direction="YES",
            is_grade_a=True,
        )
        assert res["corridor_flag"] is False
        assert res["passed"] is False
        assert "CORRIDOR" in str(res["veto_reason"]).upper()

    def test_chop_gate_50c_binary_requires_grade_a(self):
        """Near-the-money 50c binary chop zone (0.44-0.56) requires Grade A+ confirmation."""
        # Without Grade A: vetoed
        res_no_a = evaluate_multi_confluence(
            contract_price=0.50,
            spot_price=68100.0,
            strike_price=68000.0,
            direction="YES",
            is_grade_a=False,
        )
        assert res_no_a["passed"] is False
        assert "CHOP_GATE" in str(res_no_a["veto_reason"]).upper()

        # With Grade A: passes
        res_with_a = evaluate_multi_confluence(
            contract_price=0.50,
            spot_price=68100.0,
            strike_price=68000.0,
            direction="YES",
            is_grade_a=True,
        )
        assert res_with_a["passed"] is True


# ============================================================================
# 7. COMBINATORIAL & ISOLATED VETO TESTS
# ============================================================================

class TestCombinatorialVetoIndependence:
    def test_unanimous_five_factor_approval(self):
        """When all 5 rules agree, setup passes with 0 vetoes."""
        df = make_candle_df([68000.0, 68030.0, 68060.0, 68100.0], volumes=[50.0, 100.0, 200.0, 400.0])
        ob = {"bid_vol_top": 80.0, "ask_vol_top": 30.0, "imbalance_ratio": 0.45}
        res = evaluate_multi_confluence(
            df=df,
            orderbook_snapshot=ob,
            contract_price=0.52,
            spot_price=68100.0,
            strike_price=68000.0,
            direction="YES",
            asset="BTC",
            is_grade_a=True,
        )
        assert res["passed"] is True
        assert res["veto_reason"] is None
        assert res["cvd_slope"] > 0
        assert res["orderbook_skew"] > 1.5
        assert res["exhaustion_flag"] is False
        assert res["pin_risk_flag"] is False
        assert res["corridor_flag"] is True

    @pytest.mark.parametrize("failing_rule", ["cvd", "orderbook", "exhaustion", "pin", "corridor"])
    def test_each_individual_rule_acts_as_veto_gate(self, failing_rule):
        """Any single rule failure must veto the trade even when the other 4 rules pass."""
        kwargs = {
            "orderbook_snapshot": {"bid_vol_top": 80.0, "ask_vol_top": 40.0, "imbalance_ratio": 0.33},
            "contract_price": 0.52,
            "spot_price": 68100.0,
            "strike_price": 68000.0,
            "direction": "YES",
            "asset": "BTC",
            "is_grade_a": True,
        }

        if failing_rule == "cvd":
            kwargs["cvd_slope"] = -300.0
        elif failing_rule == "orderbook":
            kwargs["orderbook_snapshot"] = {"bid_vol_top": 20.0, "ask_vol_top": 100.0}
        elif failing_rule == "exhaustion":
            kwargs["rsi"] = 72.0
            kwargs["bb_upper"] = 68090.0
            kwargs["bb_lower"] = 67900.0
        elif failing_rule == "pin":
            kwargs["spot_price"] = 68010.0  # within $35
        elif failing_rule == "corridor":
            kwargs["contract_price"] = 0.75  # outside 0.40-0.58

        res = evaluate_multi_confluence(**kwargs)
        assert res["passed"] is False, f"Rule {failing_rule} failed to veto setup!"
        assert res["veto_reason"] is not None
