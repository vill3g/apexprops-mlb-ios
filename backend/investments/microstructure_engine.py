"""
backend.investments.microstructure_engine
~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~
Frontier 1: Level 2 Order Book Imbalance (OBI), Cumulative Volume Delta (CVD),
and Multi-Timeframe Anchored VWAP with Standard Deviation Corridors (1σ, 2σ, 3σ).
"""

import math
import time
import logging
from typing import Dict, Any, List, Optional, Tuple

logger = logging.getLogger(__name__)


class MicrostructureEngine:
    @staticmethod
    def calculate_order_book_imbalance(
        bids: List[Tuple[float, float]],
        asks: List[Tuple[float, float]],
        depth: int = 5
    ) -> Dict[str, Any]:
        """
        Calculates instantaneous Order Book Imbalance (OBI) across top k levels.
        Formula: OBI = (Sum(Bid_Volume) - Sum(Ask_Volume)) / (Sum(Bid_Volume) + Sum(Ask_Volume))
        Range: [-1.0 (pure selling depth), +1.0 (pure buying depth)]
        """
        top_bids = bids[:depth]
        top_asks = asks[:depth]

        bid_vol = sum(vol for _, vol in top_bids) if top_bids else 0.0
        ask_vol = sum(vol for _, vol in top_asks) if top_asks else 0.0
        total_vol = bid_vol + ask_vol

        if total_vol <= 0.0:
            return {
                "obi": 0.0,
                "bias": "NEUTRAL",
                "bid_volume": 0.0,
                "ask_volume": 0.0,
                "imbalance_ratio": 1.0,
                "signal": "BALANCED_BOOK"
            }

        obi = (bid_vol - ask_vol) / total_vol
        obi = round(max(-1.0, min(1.0, obi)), 3)

        if obi > 0.35:
            signal = "HEAVY_BID_ACCUMULATION"
            bias = "BULLISH"
        elif obi < -0.35:
            signal = "HEAVY_ASK_ABSORPTION"
            bias = "BEARISH"
        else:
            signal = "BALANCED_DEPTH"
            bias = "NEUTRAL"

        return {
            "obi": obi,
            "bias": bias,
            "bid_volume": round(bid_vol, 2),
            "ask_volume": round(ask_vol, 2),
            "imbalance_ratio": round((bid_vol / max(ask_vol, 0.01)), 2),
            "signal": signal
        }

    @staticmethod
    def compute_anchored_vwap_bands(
        bars: List[Dict[str, Any]]
    ) -> Dict[str, Any]:
        """
        Computes Anchored VWAP with ±1σ, ±2σ, and ±3σ statistical volatility corridors.
        """
        if not bars:
            return {
                "vwap": 0.0,
                "sigma": 0.0,
                "upper_1s": 0.0,
                "lower_1s": 0.0,
                "upper_2s": 0.0,
                "lower_2s": 0.0,
                "upper_3s": 0.0,
                "lower_3s": 0.0,
                "stretch": "AT_VWAP"
            }

        cum_pv = 0.0
        cum_vol = 0.0

        for b in bars:
            high = float(b.get("high") or b.get("close") or 0.0)
            low = float(b.get("low") or b.get("close") or 0.0)
            close = float(b.get("close") or 0.0)
            vol = float(b.get("volume") or 1.0)

            typical_price = (high + low + close) / 3.0
            cum_pv += (typical_price * vol)
            cum_vol += vol

        if cum_vol <= 0:
            return {"vwap": 0.0, "sigma": 0.0, "stretch": "NO_VOLUME"}

        vwap = cum_pv / cum_vol

        # Variance calculation
        variance_sum = 0.0
        for b in bars:
            typical_price = (float(b.get("high", 0)) + float(b.get("low", 0)) + float(b.get("close", 0))) / 3.0
            vol = float(b.get("volume") or 1.0)
            variance_sum += ((typical_price - vwap) ** 2) * vol

        sigma = math.sqrt(variance_sum / cum_vol)
        last_price = float(bars[-1].get("close") or vwap)

        # Stretch classification
        diff = last_price - vwap
        if diff > (2.0 * sigma):
            stretch = "OVEREXTENDED_HIGH"
        elif diff < (-2.0 * sigma):
            stretch = "OVEREXTENDED_LOW"
        elif diff > (1.0 * sigma):
            stretch = "MILD_EXTENSION_HIGH"
        elif diff < (-1.0 * sigma):
            stretch = "MILD_EXTENSION_LOW"
        else:
            stretch = "AT_VALUE"

        return {
            "vwap": round(vwap, 2),
            "sigma": round(sigma, 2),
            "upper_1s": round(vwap + sigma, 2),
            "lower_1s": round(vwap - sigma, 2),
            "upper_2s": round(vwap + 2 * sigma, 2),
            "lower_2s": round(vwap - 2 * sigma, 2),
            "upper_3s": round(vwap + 3 * sigma, 2),
            "lower_3s": round(vwap - 3 * sigma, 2),
            "stretch": stretch,
            "distance_from_vwap_pct": round(((last_price - vwap) / max(vwap, 0.01)) * 100.0, 2)
        }

    @staticmethod
    def detect_fair_value_gaps(
        bars: List[Dict[str, Any]],
        lookback: int = 15
    ) -> List[Dict[str, Any]]:
        """
        Detects 3-candle Fair Value Gaps (FVG) / institutional liquidity imbalances.
        - Bullish FVG: Candle[i-2].high < Candle[i].low. Unfilled range: [Candle[i-2].high, Candle[i].low].
        - Bearish FVG: Candle[i-2].low > Candle[i].high. Unfilled range: [Candle[i].high, Candle[i-2].low].
        """
        if not bars or len(bars) < 3:
            return []

        fvgs: List[Dict[str, Any]] = []
        start_idx = max(2, len(bars) - max(3, lookback))

        for i in range(start_idx, len(bars)):
            c_prev2 = bars[i - 2]
            c_curr = bars[i]

            prev2_h = float(c_prev2.get("high") or 0.0)
            prev2_l = float(c_prev2.get("low") or 0.0)
            curr_h = float(c_curr.get("high") or 0.0)
            curr_l = float(c_curr.get("low") or 0.0)

            # Bullish FVG: Gap between candle i-2 high and candle i low
            if curr_l > prev2_h and prev2_h > 0:
                gap_size = round(curr_l - prev2_h, 3)
                gap_pct = round((gap_size / max(prev2_h, 0.01)) * 100.0, 2)
                if gap_size > 0.02 and gap_pct >= 0.08:
                    fvgs.append({
                        "type": "BULLISH",
                        "bar_index": i,
                        "fvg_low": round(prev2_h, 2),
                        "fvg_high": round(curr_l, 2),
                        "fvg_mid": round((prev2_h + curr_l) / 2.0, 2),  # Consequent Encroachment (50%)
                        "gap_size": gap_size,
                        "gap_pct": gap_pct,
                    })

            # Bearish FVG: Gap between candle i-2 low and candle i high
            elif prev2_l > curr_h and curr_h > 0:
                gap_size = round(prev2_l - curr_h, 3)
                gap_pct = round((gap_size / max(curr_h, 0.01)) * 100.0, 2)
                if gap_size > 0.02 and gap_pct >= 0.08:
                    fvgs.append({
                        "type": "BEARISH",
                        "bar_index": i,
                        "fvg_low": round(curr_h, 2),
                        "fvg_high": round(prev2_l, 2),
                        "fvg_mid": round((prev2_l + curr_h) / 2.0, 2),  # Consequent Encroachment (50%)
                        "gap_size": gap_size,
                        "gap_pct": gap_pct,
                    })

        return fvgs

    @staticmethod
    def detect_session_sweep_fvg(
        bars: List[Dict[str, Any]],
        curr_price: float,
        pdh: float = 0.0,
        pdl: float = 0.0,
        rvol: float = 1.0,
        vwap: float = 0.0,
        orb_high: float = 0.0,
        orb_low: float = 0.0,
        session_high: float = 0.0,
        session_low: float = 0.0,
    ) -> Optional[Dict[str, Any]]:
        """
        Institutional Smart Money Strategy:
        Detects Session / Prior-Day Liquidity Sweeps accompanied by a 3-candle Fair Value Gap (FVG)
        and Market Structure Shift (MSS) targeting the next Draw on Liquidity.
        """
        if not bars or len(bars) < 3 or curr_price <= 0:
            return None

        # Detect recent FVGs
        fvgs = MicrostructureEngine.detect_fair_value_gaps(bars, lookback=8)
        if not fvgs:
            return None

        # Inspect recent 6-candle swing window for sweeps
        recent_window = bars[-6:]
        recent_low = min(float(b.get("low") or curr_price) for b in recent_window)
        recent_high = max(float(b.get("high") or curr_price) for b in recent_window)

        # 1. Check Sell-Side Liquidity Sweep (Bullish Reversal)
        # Candidate support levels to sweep: London/Pre-market low, Prior Day Low, or 15m ORB low
        bull_sweep_levels = [
            ("London/Pre-Market Low", session_low),
            ("Prior Day Low (PDL)", pdl),
            ("15m Opening Low", orb_low),
        ]
        for name, lvl in bull_sweep_levels:
            if lvl and lvl > 0:
                # Did price sweep below the level and then recover back above?
                if recent_low < lvl and curr_price >= lvl:
                    # Look for active Bullish FVG in recent 4 bars
                    bullish_fvgs = [f for f in fvgs if f["type"] == "BULLISH" and f["bar_index"] >= len(bars) - 4]
                    if bullish_fvgs:
                        active_fvg = bullish_fvgs[-1]
                        invalidation_level = round(recent_low, 2)
                        # Draw on Liquidity: VWAP if below; otherwise session_high, pdh, or orb_high
                        targets = [t for t in (vwap, session_high, pdh, orb_high) if t > curr_price]
                        draw_on_liquidity = round(min(targets) if targets else curr_price * 1.025, 2)
                        
                        risk = max(curr_price - invalidation_level, curr_price * 0.005)
                        reward = max(draw_on_liquidity - curr_price, curr_price * 0.015)
                        rr = round(reward / max(risk, 0.01), 2)

                        conf = round(min(83.5, 76.0 + min(rvol * 2.0, 5.0) + (1.5 if curr_price > (bars[-1].get("open") or curr_price) else 0.0)), 1)
                        return {
                            "sweep_type": "SELL_SIDE_SWEEP",
                            "bias": "BULLISH",
                            "swept_level_name": name,
                            "swept_level_price": round(lvl, 2),
                            "sweep_extreme": invalidation_level,
                            "invalidation_level": invalidation_level,
                            "active_fvg": active_fvg,
                            "fvg_low": active_fvg["fvg_low"],
                            "fvg_high": active_fvg["fvg_high"],
                            "fvg_mid": active_fvg["fvg_mid"],
                            "draw_on_liquidity": draw_on_liquidity,
                            "projected_rr": rr,
                            "confidence": conf,
                        }

        # 2. Check Buy-Side Liquidity Sweep (Bearish Reversal)
        # Candidate resistance levels to sweep: London/Pre-market high, Prior Day High, or 15m ORB high
        bear_sweep_levels = [
            ("London/Pre-Market High", session_high),
            ("Prior Day High (PDH)", pdh),
            ("15m Opening High", orb_high),
        ]
        for name, lvl in bear_sweep_levels:
            if lvl and lvl > 0:
                # Did price sweep above the level and then reject back below?
                if recent_high > lvl and curr_price <= lvl:
                    # Look for active Bearish FVG in recent 4 bars
                    bearish_fvgs = [f for f in fvgs if f["type"] == "BEARISH" and f["bar_index"] >= len(bars) - 4]
                    if bearish_fvgs:
                        active_fvg = bearish_fvgs[-1]
                        invalidation_level = round(recent_high, 2)
                        # Draw on Liquidity: VWAP if above; otherwise session_low, pdl, or orb_low
                        targets = [t for t in (vwap, session_low, pdl, orb_low) if t < curr_price and t > 0]
                        draw_on_liquidity = round(max(targets) if targets else curr_price * 0.975, 2)

                        risk = max(invalidation_level - curr_price, curr_price * 0.005)
                        reward = max(curr_price - draw_on_liquidity, curr_price * 0.015)
                        rr = round(reward / max(risk, 0.01), 2)

                        conf = round(min(83.0, 75.5 + min(rvol * 2.0, 5.0) + (1.5 if curr_price < (bars[-1].get("open") or curr_price) else 0.0)), 1)
                        return {
                            "sweep_type": "BUY_SIDE_SWEEP",
                            "bias": "BEARISH",
                            "swept_level_name": name,
                            "swept_level_price": round(lvl, 2),
                            "sweep_extreme": invalidation_level,
                            "invalidation_level": invalidation_level,
                            "active_fvg": active_fvg,
                            "fvg_low": active_fvg["fvg_low"],
                            "fvg_high": active_fvg["fvg_high"],
                            "fvg_mid": active_fvg["fvg_mid"],
                            "draw_on_liquidity": draw_on_liquidity,
                            "projected_rr": rr,
                            "confidence": conf,
                        }

        return None
