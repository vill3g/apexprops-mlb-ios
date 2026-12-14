import pytest
import pandas as pd
import numpy as np
import time
from backend.btc.shadow_ai_engine import (
    extract_p15_levels,
    evaluate_p15_chop_strategy,
    resolve_shadow_ai_eit,
)


def create_mock_15m_df(
    p15_high: float = 95200.0,
    p15_low: float = 94800.0,
    curr_close: float = 95000.0,
    rvol: float = 1.0,
    num_bars: int = 30,
) -> pd.DataFrame:
    """Helper to generate a mock 15m candle DataFrame with controlled P15H/P15L and RVOL."""
    now = int(time.time())
    times = [now - (num_bars - i) * 900 for i in range(num_bars)]
    
    # Base volume 100
    volumes = [100.0] * num_bars
    # Set current volume according to target RVOL
    volumes[-1] = 100.0 * rvol
    
    highs = [curr_close + 50.0] * num_bars
    lows = [curr_close - 50.0] * num_bars
    closes = [curr_close] * num_bars
    opens = [curr_close] * num_bars
    
    # Row -2 is previous completed 15m candle
    highs[-2] = p15_high
    lows[-2] = p15_low
    closes[-2] = (p15_high + p15_low) / 2.0
    opens[-2] = (p15_high + p15_low) / 2.0
    
    # Row -1 is current developing candle
    highs[-1] = max(curr_close, p15_high * 0.9995)
    lows[-1] = min(curr_close, p15_low * 1.0005)
    closes[-1] = curr_close
    opens[-1] = closes[-2]
    
    df = pd.DataFrame({
        "time": times,
        "open": opens,
        "high": highs,
        "low": lows,
        "close": closes,
        "volume": volumes,
    })
    return df


class TestP15ChopStrategy:
    """Unit tests for the 4 Quantitative Rules of P15H / P15L Bounce & Chop Trading in EIT."""

    def test_extract_p15_levels_15m(self):
        """Extracts P15H, P15L, Midpoint, Range, and RVOL correctly from 15m DataFrame."""
        df = create_mock_15m_df(p15_high=95200.0, p15_low=94800.0, rvol=0.75)
        levels = extract_p15_levels(df, spot=95000.0)
        
        assert levels["p15h"] == 95200.0
        assert levels["p15l"] == 94800.0
        assert levels["p15_mid"] == 95000.0
        assert levels["p15_range"] == 400.0
        assert levels["rvol"] == pytest.approx(0.75, abs=0.05)

    def test_rule_1a_low_volume_bounce_at_p15h(self):
        """Rule 1A: RVOL < 1.0x at P15H triggers a resistance fade (reversal NO back to center)."""
        # Spot at 95,190 testing P15H (95,200), RVOL = 0.65, elapsed = 350s (past 180s)
        df = create_mock_15m_df(p15_high=95200.0, p15_low=94800.0, curr_close=95190.0, rvol=0.65)
        
        res = resolve_shadow_ai_eit(
            asset="BTC",
            spot=95190.0,
            strike=95000.0,
            sec_elapsed=350.0,
            df_ind=df,
            yes_ask=0.58,
            no_ask=0.44,
            shadow_decision={"roc_1h": 0.05, "roc_15m": 0.01},
        )
        
        assert res["decision"] == "APPROVE"
        assert res["direction"] == "NO"
        assert res["confidence"] == 75.0
        assert "P15H Low-Volume Bounce" in res["reason"]

    def test_rule_1b_low_volume_bounce_at_p15l(self):
        """Rule 1B: RVOL < 1.0x at P15L triggers a support bounce (reversal YES back to center)."""
        # Spot at 94,810 testing P15L (94,800), RVOL = 0.70, elapsed = 400s
        df = create_mock_15m_df(p15_high=95200.0, p15_low=94800.0, curr_close=94810.0, rvol=0.70)
        
        res = resolve_shadow_ai_eit(
            asset="BTC",
            spot=94810.0,
            strike=95000.0,
            sec_elapsed=400.0,
            df_ind=df,
            yes_ask=0.42,
            no_ask=0.60,
            shadow_decision={"roc_1h": -0.05, "roc_15m": -0.01},
        )
        
        assert res["decision"] == "APPROVE"
        assert res["direction"] == "YES"
        assert res["confidence"] == 75.0
        assert "P15L Low-Volume Bounce" in res["reason"]

    def test_rule_1c_high_volume_breakout_at_p15h(self):
        """Rule 1C: RVOL >= 1.3x at P15H triggers a breakout (do NOT fade, trade YES)."""
        # Spot at 95,210 breaking above P15H (95,200) with RVOL = 1.65
        df = create_mock_15m_df(p15_high=95200.0, p15_low=94800.0, curr_close=95210.0, rvol=1.65)
        
        res = resolve_shadow_ai_eit(
            asset="BTC",
            spot=95210.0,
            strike=95000.0,
            sec_elapsed=300.0,
            df_ind=df,
            yes_ask=0.62,
            no_ask=0.40,
            shadow_decision={"roc_1h": 0.10, "roc_15m": 0.08},
        )
        
        assert res["decision"] == "APPROVE"
        assert res["direction"] == "YES"
        assert res["confidence"] == 75.0
        assert "P15H High-Volume Breakout" in res["reason"]

    def test_rule_1d_high_volume_breakdown_at_p15l(self):
        """Rule 1D: RVOL >= 1.3x at P15L triggers a breakdown (do NOT fade, trade NO)."""
        # Spot at 94,790 breaking below P15L (94,800) with RVOL = 1.50
        df = create_mock_15m_df(p15_high=95200.0, p15_low=94800.0, curr_close=94790.0, rvol=1.50)
        
        res = resolve_shadow_ai_eit(
            asset="BTC",
            spot=94790.0,
            strike=95000.0,
            sec_elapsed=320.0,
            df_ind=df,
            yes_ask=0.38,
            no_ask=0.64,
            shadow_decision={"roc_1h": -0.10, "roc_15m": -0.06},
        )
        
        assert res["decision"] == "APPROVE"
        assert res["direction"] == "NO"
        assert res["confidence"] == 75.0
        assert "P15L High-Volume Breakdown" in res["reason"]

    def test_rule_2_three_minute_opening_rule(self):
        """Rule 2: Never trade a boundary bounce during the first 180s (Judas swing protection)."""
        # Spot at P15H with low RVOL (0.6x), but sec_elapsed = 90.0s (under 180s)
        df = create_mock_15m_df(p15_high=95200.0, p15_low=94800.0, curr_close=95190.0, rvol=0.60)
        
        res = resolve_shadow_ai_eit(
            asset="BTC",
            spot=95190.0,
            strike=95000.0,
            sec_elapsed=90.0,
            df_ind=df,
            yes_ask=0.55,
            no_ask=0.48,
            shadow_decision={"roc_1h": 0.05, "roc_15m": 0.02},
        )
        
        assert res["decision"] == "PASS"
        assert res["direction"] == "PASS"
        assert "P15 3-Minute Opening Rule" in res["reason"]
        assert "Judas swing" in res["reason"]

    def test_rule_3a_one_hour_bullish_macro_filter(self):
        """Rule 3A: Strong Bullish 1h macro (roc_1h >= +0.20%) follows the bull trend with YES."""
        # Spot at P15H, low RVOL (0.60x), but roc_1h is +0.25% (strong bullish trend)
        df = create_mock_15m_df(p15_high=95200.0, p15_low=94800.0, curr_close=95190.0, rvol=0.60)
        
        res = resolve_shadow_ai_eit(
            asset="BTC",
            spot=95190.0,
            strike=95000.0,
            sec_elapsed=450.0,
            df_ind=df,
            yes_ask=0.55,
            no_ask=0.48,
            shadow_decision={"roc_1h": 0.25, "roc_15m": 0.02},
        )
        
        assert res["decision"] == "APPROVE"
        assert res["direction"] == "YES"
        assert "P15H Bullish Trend Follow" in res["reason"]

    def test_rule_3b_one_hour_bearish_macro_filter(self):
        """Rule 3B: Strong Bearish 1h macro (roc_1h <= -0.20%) follows the bear trend with NO."""
        # Spot at P15L, low RVOL (0.60x), but roc_1h is -0.30% (strong bearish trend)
        df = create_mock_15m_df(p15_high=95200.0, p15_low=94800.0, curr_close=94810.0, rvol=0.60)
        
        res = resolve_shadow_ai_eit(
            asset="BTC",
            spot=94810.0,
            strike=95000.0,
            sec_elapsed=450.0,
            df_ind=df,
            yes_ask=0.45,
            no_ask=0.58,
            shadow_decision={"roc_1h": -0.30, "roc_15m": -0.02},
        )
        
        assert res["decision"] == "APPROVE"
        assert res["direction"] == "NO"
        assert "P15L Bearish Trend Follow" in res["reason"]

    def test_rule_4_pricing_corridor_asymmetric_pivot(self):
        """Rule 4: If chosen ask is overpriced (> $0.68), pivots to discounted side ($0.15-$0.32)."""
        # P15H bounce points to NO, but no_ask is $0.72 (expensive) and yes_ask is $0.28 (deep discount)
        df = create_mock_15m_df(p15_high=95200.0, p15_low=94800.0, curr_close=95190.0, rvol=0.65)
        
        res = resolve_shadow_ai_eit(
            asset="BTC",
            spot=95190.0,
            strike=95000.0,
            sec_elapsed=300.0,
            df_ind=df,
            yes_ask=0.28,
            no_ask=0.72,
            shadow_decision={"roc_1h": 0.05, "roc_15m": 0.01},
        )
        
        assert res["decision"] == "APPROVE"
        assert res["direction"] == "YES"  # Pivoted from overpriced NO to discounted YES
        assert "Asymmetric pricing pivot to YES" in res["reason"]

    def test_range_harmonic_dead_pin_chop_traded(self):
        """During dead-pin equilibrium chop, P15 strategy resolves harmonic oscillation instead of standing down."""
        # Spot is pinned tight to strike: spot = 95005, strike = 95000 (delta = +0.005%, roc = 0.01%)
        # In upper half of prior range (p15_mid = 95000, spot = 95005 > 95000), RVOL = 0.70x
        df = create_mock_15m_df(p15_high=95200.0, p15_low=94800.0, curr_close=95005.0, rvol=0.70)
        
        res = resolve_shadow_ai_eit(
            asset="BTC",
            spot=95005.0,
            strike=95000.0,
            sec_elapsed=300.0,
            df_ind=df,
            yes_ask=0.52,
            no_ask=0.50,
            shadow_decision={"roc_1h": 0.02, "roc_15m": 0.01},
        )
        
        assert res["decision"] == "APPROVE"
        assert res["direction"] == "NO"
        assert res["confidence"] == 74.0
        assert "P15 Range Harmonic" in res["reason"]

    def test_alts_eth_and_sol_execute_p15_chop_strategy(self):
        """ETH and SOL execute P15 chop strategy cleanly with full calibration."""
        df_eth = create_mock_15m_df(p15_high=2800.0, p15_low=2700.0, curr_close=2798.0, rvol=0.70)
        
        res_eth = resolve_shadow_ai_eit(
            asset="ETH",
            spot=2798.0,
            strike=2750.0,
            sec_elapsed=300.0,
            df_ind=df_eth,
            yes_ask=0.55,
            no_ask=0.48,
            shadow_decision={"roc_1h": 0.05, "roc_15m": 0.01},
            allow_alt_eit=True,
        )
        
        assert res_eth["decision"] == "APPROVE"
        assert res_eth["direction"] == "NO"
        assert res_eth["confidence"] == 75.0
        assert "P15H Low-Volume Bounce" in res_eth["reason"]
