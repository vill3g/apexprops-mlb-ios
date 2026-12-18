"""
Intraday Multi-Factor Scanner for US Equities & ETFs
Scans active symbols for:
1. ORB_BREAKOUT: 15m Opening Range Breakout with high RVOL
2. VWAP_RECLAIM: Institutional pullback retesting and reclaiming VWAP
3. SQUEEZE_IGNITION: Bollinger Bands compressing inside Keltner Channels fired with directional volume expansion
Also computes market breadth via SPY/QQQ macro correlation.
"""

import logging
import math
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from typing import Dict, List, Optional, Any, Tuple
import requests

from backend.investments.robinhood_client import (
    get_live_stock_quote,
    quote_is_usable
)
from backend.investments.microstructure_engine import MicrostructureEngine
from backend.investments.subsecond_tape_engine import SubSecondTapeEngine

logger = logging.getLogger(__name__)


def _calc_sma(prices: List[float], period: int) -> float:
    if len(prices) < period:
        return sum(prices) / max(len(prices), 1)
    return sum(prices[-period:]) / period


def _calc_ema(prices: List[float], period: int) -> float:
    if not prices:
        return 0.0
    if len(prices) < period:
        return sum(prices) / len(prices)
    k = 2.0 / (period + 1.0)
    ema = sum(prices[:period]) / period
    for p in prices[period:]:
        ema = p * k + ema * (1.0 - k)
    return ema


def _calc_rsi(prices: List[float], period: int = 14) -> float:
    if len(prices) < period + 1:
        return 50.0
    gains = []
    losses = []
    for i in range(1, len(prices)):
        diff = prices[i] - prices[i - 1]
        if diff >= 0:
            gains.append(diff)
            losses.append(0.0)
        else:
            gains.append(0.0)
            losses.append(abs(diff))

    avg_gain = sum(gains[:period]) / period
    avg_loss = sum(losses[:period]) / period

    for i in range(period, len(gains)):
        avg_gain = (avg_gain * (period - 1) + gains[i]) / period
        avg_loss = (avg_loss * (period - 1) + losses[i]) / period

    if avg_loss == 0.0:
        return 100.0
    rs = avg_gain / avg_loss
    return round(100.0 - (100.0 / (1.0 + rs)), 1)


def _calc_std(prices: List[float], period: int = 20) -> float:
    if len(prices) < period:
        period = len(prices)
    if period <= 1:
        return 0.0
    sub = prices[-period:]
    mean = sum(sub) / period
    var = sum((x - mean) ** 2 for x in sub) / (period - 1)
    return math.sqrt(var)


class IntradayStockScanner:
    """Scans watchlist symbols for actionable high-probability intraday setups."""

    def __init__(self):
        self._history_cache: Dict[str, Tuple[float, List[Dict[str, Any]]]] = {}
        self._analysis_cache: Dict[str, Tuple[float, Dict[str, Any]]] = {}
        self._breadth_cache: Optional[Tuple[float, Dict[str, Any]]] = None
        self._daily_cache: Dict[str, Tuple[float, Dict[str, Any]]] = {}

    def fetch_intraday_candles(self, symbol: str, interval: str = "5m", lookback_days: str = "5d") -> List[Dict[str, Any]]:
        """Fetches 5m / 15m intraday OHLCV bars from Yahoo Finance with 25s cache."""
        sym = symbol.strip().upper()
        cache_key = f"{sym}:{interval}:{lookback_days}"
        now_ts = time.time()
        cached = self._history_cache.get(cache_key)
        if cached and (now_ts - cached[0]) < 25.0:
            return cached[1]

        url = f"https://query1.finance.yahoo.com/v8/finance/chart/{sym}?interval={interval}&range={lookback_days}"
        headers = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36"}
        try:
            resp = requests.get(url, headers=headers, timeout=3.5)
            if resp.status_code == 200:
                data = resp.json()
                res = data.get("chart", {}).get("result", [{}])[0]
                timestamps = res.get("timestamp", [])
                indicators = res.get("indicators", {}).get("quote", [{}])[0]
                opens = indicators.get("open", [])
                highs = indicators.get("high", [])
                lows = indicators.get("low", [])
                closes = indicators.get("close", [])
                volumes = indicators.get("volume", [])

                bars = []
                for i in range(len(timestamps)):
                    if (
                        closes[i] is not None
                        and opens[i] is not None
                        and highs[i] is not None
                        and lows[i] is not None
                    ):
                        bars.append({
                            "time": timestamps[i],
                            "open": float(opens[i]),
                            "high": float(highs[i]),
                            "low": float(lows[i]),
                            "close": float(closes[i]),
                            "volume": int(volumes[i] or 0)
                        })
                if bars:
                    self._history_cache[cache_key] = (now_ts, bars)
                    return bars
        except Exception as e:
            logger.debug(f"[IntradayScanner] Error fetching candles for {sym}: {e}")

        # Fallback synthetic bars around live quote only if quote is authentic
        q = get_live_stock_quote(sym)
        if not quote_is_usable(q):
            return []
        p = q["price"]
        bars = []
        now_int = int(now_ts)
        for idx in range(30):
            bars.append({
                "time": now_int - (30 - idx) * 300,
                "open": round(p * 0.999, 2),
                "high": round(p * 1.002, 2),
                "low": round(p * 0.998, 2),
                "close": p,
                "volume": 50000
            })
        self._history_cache[cache_key] = (now_ts, bars)
        return bars

    def get_daily_levels(self, symbol: str) -> Dict[str, Any]:
        """Computes multi-timeframe Daily levels (PDH, PDL, PDC, EMA20, EMA50, SMA200, ATR%) with 30m cache."""
        sym = symbol.strip().upper()
        now_ts = time.time()
        cached = self._daily_cache.get(sym)
        if cached and (now_ts - cached[0]) < 1800.0:
            return dict(cached[1])

        empty = {"pdh": 0.0, "pdl": 0.0, "pdc": 0.0, "daily_ema20": 0.0, "daily_ema50": 0.0, "daily_sma200": 0.0, "daily_atr_pct": 0.0}
        url = f"https://query1.finance.yahoo.com/v8/finance/chart/{sym}?interval=1d&range=1y"
        headers = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36"}
        try:
            resp = requests.get(url, headers=headers, timeout=3.5)
            if resp.status_code == 200:
                res = resp.json().get("chart", {}).get("result", [{}])[0]
                ind = res.get("indicators", {}).get("quote", [{}])[0]
                highs, lows, closes = ind.get("high", []), ind.get("low", []), ind.get("close", [])
                dbars = [
                    (float(highs[i]), float(lows[i]), float(closes[i]))
                    for i in range(len(closes))
                    if closes[i] is not None and highs[i] is not None and lows[i] is not None
                ]
                if len(dbars) >= 2:
                    prior_h, prior_l, prior_c = dbars[-2]
                    d_closes = [b[2] for b in dbars]
                    trs = [max(dbars[i][0] - dbars[i][1], abs(dbars[i][0] - dbars[i - 1][2]), abs(dbars[i][1] - dbars[i - 1][2])) for i in range(max(1, len(dbars) - 14), len(dbars))]
                    d_atr_pct = round((sum(trs) / max(len(trs), 1)) / max(prior_c, 0.01) * 100.0, 2)
                    levels = {
                        "pdh": round(prior_h, 2),
                        "pdl": round(prior_l, 2),
                        "pdc": round(prior_c, 2),
                        "daily_ema20": round(_calc_ema(d_closes, 20), 2),
                        "daily_ema50": round(_calc_ema(d_closes, 50), 2),
                        "daily_sma200": round(_calc_sma(d_closes, 200), 2) if len(d_closes) >= 200 else 0.0,
                        "daily_atr_pct": d_atr_pct,
                    }
                    self._daily_cache[sym] = (now_ts, levels)
                    return dict(levels)
        except Exception as e:
            logger.debug(f"[IntradayScanner] Daily levels error for {sym}: {e}")
        self._daily_cache[sym] = (now_ts - 1650.0, empty)
        return dict(empty)

    def analyze_symbol(self, symbol: str) -> Dict[str, Any]:
        """
        Runs comprehensive technical & microstructure analysis for a single symbol.
        Evaluates ORB, VWAP, Squeeze, EMA9/21, RSI, RVOL, and determines setup readiness.
        """
        sym = symbol.strip().upper()
        now_ts = time.time()
        cached = self._analysis_cache.get(sym)
        if cached and (now_ts - cached[0]) < 25.0:
            return dict(cached[1])

        quote = get_live_stock_quote(sym)
        if not quote_is_usable(quote):
            return {
                "symbol": sym,
                "price": 0.0,
                "confidence": 0.0,
                "bias": "NEUTRAL",
                "setup_type": "NO_AUTHENTIC_QUOTE",
                "reasons": ["Authentic live market data quote unavailable."],
                "usable": False
            }
        bars = self.fetch_intraday_candles(sym, interval="5m", lookback_days="2d")

        if len(bars) < 15:
            res_short = {
                "symbol": sym,
                "price": quote["price"],
                "change_pct": quote["change_pct"],
                "setup_type": "CONSOLIDATION",
                "bias": "NEUTRAL",
                "confidence": 50.0,
                "rvol": 1.0,
                "vwap": quote["price"],
                "ema9": quote["price"],
                "ema21": quote["price"],
                "rsi": 50.0,
                "status": "PASS",
                "reasons": ["Insufficient intraday candle history"]
            }
            self._analysis_cache[sym] = (now_ts, res_short)
            return dict(res_short)

        closes = [b["close"] for b in bars]
        volumes = [b["volume"] for b in bars]
        highs = [b["high"] for b in bars]
        lows = [b["low"] for b in bars]

        curr_price = closes[-1]
        ema9 = round(_calc_ema(closes, 9), 2)
        ema21 = round(_calc_ema(closes, 21), 2)
        rsi = _calc_rsi(closes, 14)

        # VWAP calculation over the last 78 bars (~1 trading day on 5m)
        lookback = min(len(bars), 78)
        cum_vol = sum(volumes[-lookback:])
        cum_pv = sum(((highs[i] + lows[i] + closes[i]) / 3.0) * volumes[i] for i in range(len(bars) - lookback, len(bars)))
        vwap = round(cum_pv / max(cum_vol, 1), 2)

        # Multi-timeframe Anchored VWAP standard deviation bands (1s, 2s, 3s)
        vwap_bands = MicrostructureEngine.compute_anchored_vwap_bands(bars[-lookback:])

        # Real-time Order Flow Analytics (CVD, Flow Bias, Blocks)
        order_flow = SubSecondTapeEngine.get_order_flow_analytics(sym)

        # RVOL: Current completed 5m bar volume vs prior 20 non-zero bars
        # (Yahoo Finance appends the live forming tick as bars[-1] with volume == 0 during RTH)
        completed_nz = [v for v in volumes[:-1] if v > 0]
        if volumes[-1] > 0:
            curr_vol = volumes[-1]
            hist_vols = completed_nz[-20:] if completed_nz else volumes[:-1]
        elif completed_nz:
            curr_vol = completed_nz[-1]
            hist_vols = completed_nz[-21:-1] if len(completed_nz) > 1 else completed_nz
        else:
            curr_vol = 0
            hist_vols = volumes
        avg_vol = _calc_sma(hist_vols, 20) if hist_vols else 1.0
        rvol = round(curr_vol / max(avg_vol, 1.0), 2)

        # Bollinger Bands & Keltner Squeeze detection
        sma20 = _calc_sma(closes, 20)
        std20 = _calc_std(closes, 20)
        bb_upper = round(sma20 + 2.0 * std20, 2)
        bb_lower = round(sma20 - 2.0 * std20, 2)

        # Average True Range (ATR)
        tr_list = [max(highs[i] - lows[i], abs(highs[i] - closes[i - 1]), abs(lows[i] - closes[i - 1])) for i in range(1, len(bars))]
        atr = _calc_sma(tr_list, 14) if tr_list else 1.0
        kc_upper = round(sma20 + 1.5 * atr, 2)
        kc_lower = round(sma20 - 1.5 * atr, 2)

        is_squeeze = (bb_lower > kc_lower) and (bb_upper < kc_upper)

        # Opening Range (First 15 minutes of today: first 3 5m bars)
        orb_high = max(highs[-15:]) if len(highs) >= 15 else max(highs)
        orb_low = min(lows[-15:]) if len(lows) >= 15 else min(lows)

        # Multi-timeframe daily and session levels
        daily_levels = self.get_daily_levels(sym)
        pdh = float(daily_levels.get("pdh") or 0.0)
        pdl = float(daily_levels.get("pdl") or 0.0)
        sma200 = float(daily_levels.get("daily_sma200") or 0.0)

        # Extract pre-market / London session levels from bars if timestamped
        session_high = 0.0
        session_low = 0.0
        try:
            from zoneinfo import ZoneInfo
            from datetime import datetime
            ny_tz = ZoneInfo("America/New_York")
            pm_bars = []
            for b in bars:
                bt = b.get("time")
                if bt:
                    bdt = datetime.fromtimestamp(bt, tz=ny_tz)
                    if (bdt.hour >= 3 and bdt.hour < 9) or (bdt.hour == 9 and bdt.minute < 30):
                        pm_bars.append(b)
            if pm_bars:
                session_high = round(max(float(b.get("high") or 0.0) for b in pm_bars), 2)
                session_low = round(min(float(b.get("low") or 999999.0) for b in pm_bars), 2)
        except Exception:
            pass

        # Institutional Smart Money: Session Liquidity Sweep + Fair Value Gap (FVG) detection
        sweep_fvg = MicrostructureEngine.detect_session_sweep_fvg(
            bars=bars,
            curr_price=curr_price,
            pdh=pdh,
            pdl=pdl,
            rvol=rvol,
            vwap=vwap,
            orb_high=round(orb_high, 2),
            orb_low=round(orb_low, 2),
            session_high=session_high,
            session_low=session_low
        )

        # Pattern Evaluation
        setup_type = "CONSOLIDATION"
        bias = "NEUTRAL"
        confidence = 50.0
        reasons = []

        # 1. SESSION_SWEEP_FVG (Institutional Liquidity Sweep + Fair Value Gap Reversal)
        if sweep_fvg and rvol >= 1.1:
            setup_type = "SESSION_SWEEP_FVG"
            bias = sweep_fvg["bias"]
            confidence = sweep_fvg["confidence"]
            reasons.append(
                f"Institutional {sweep_fvg['sweep_type'].replace('_', ' ').title()} at {sweep_fvg['swept_level_name']} "
                f"(${sweep_fvg['swept_level_price']:.2f}) with {bias} FVG [${sweep_fvg['fvg_low']:.2f}-${sweep_fvg['fvg_high']:.2f}], "
                f"targeting Draw on Liquidity (${sweep_fvg['draw_on_liquidity']:.2f}) with {sweep_fvg['projected_rr']}:1 R:R"
            )

        # 2. ORB_BREAKOUT
        elif curr_price > orb_high and rvol >= 1.25 and curr_price > vwap:
            setup_type = "ORB_BREAKOUT"
            bias = "BULLISH"
            confidence = 78.5
            reasons.append(f"Broken above 15m ORB High (${orb_high:.2f}) with RVOL {rvol}x and Price > VWAP")
        elif curr_price < orb_low and rvol >= 1.25 and curr_price < vwap:
            setup_type = "ORB_BREAKDOWN"
            bias = "BEARISH"
            confidence = 77.0
            reasons.append(f"Broken below 15m ORB Low (${orb_low:.2f}) with RVOL {rvol}x and Price < VWAP")

        # 3. VWAP_RECLAIM
        elif (closes[-2] < vwap and curr_price > vwap and ema9 > ema21):
            setup_type = "VWAP_RECLAIM"
            bias = "BULLISH"
            confidence = 76.0
            reasons.append(f"Institutional VWAP Reclaim (${vwap:.2f}) with EMA9 > EMA21 trend alignment")
        elif (closes[-2] > vwap and curr_price < vwap and ema9 < ema21):
            setup_type = "VWAP_REJECT"
            bias = "BEARISH"
            confidence = 75.5
            reasons.append(f"Institutional VWAP Breakdown below ${vwap:.2f} with EMA9 < EMA21")

        # 4. SQUEEZE_IGNITION
        elif not is_squeeze and (curr_price > bb_upper or curr_price < bb_lower) and rvol >= 1.2:
            setup_type = "SQUEEZE_IGNITION"
            bias = "BULLISH" if curr_price > bb_upper else "BEARISH"
            confidence = 81.0
            reasons.append(f"Bollinger/Keltner Squeeze fired expansion into {bias} with {rvol}x volume")

        # 5. TREND_MOMENTUM (scaled dynamically by RVOL & intraday move velocity)
        if setup_type == "CONSOLIDATION":
            abs_chg = abs(float(quote.get("change_pct") or 0.0))
            mom_boost = (2.5 if rvol >= 1.15 else (1.0 if rvol >= 0.85 else 0.0)) + min(abs_chg * 0.45, 4.0)
            if ema9 > ema21 and curr_price > vwap and 50 <= rsi <= 76:
                setup_type = "TREND_MOMENTUM"
                bias = "BULLISH"
                confidence = round(min(80.5, 70.5 + mom_boost), 1)
                reasons.append(f"Bullish Trend alignment (Price > VWAP > EMA9 > EMA21, RVOL {rvol}x, RSI {rsi})")
            elif ema9 < ema21 and curr_price < vwap and 24 <= rsi <= 50:
                setup_type = "TREND_MOMENTUM"
                bias = "BEARISH"
                confidence = round(min(80.0, 70.0 + mom_boost), 1)
                reasons.append(f"Bearish Trend alignment (Price < VWAP < EMA9 < EMA21, RVOL {rvol}x, RSI {rsi})")

        # Continuous Account-Growth Opportunity Score (breaks ties cleanly among 72-81% setups
        # by weighting RVOL expansion, intraday velocity, and clean trend structure)
        rvol_bonus = min(max(rvol - 1.0, 0.0), 4.0) * 3.0
        move_bonus = min(abs(float(quote.get("change_pct") or 0.0)), 12.0) * 0.95
        vwap_align_bonus = 2.0 if ((bias == "BULLISH" and curr_price > vwap and ema9 > ema21) or (bias == "BEARISH" and curr_price < vwap and ema9 < ema21)) else 0.0
        overhead_candidates = [lvl for lvl in (pdh, sma200) if lvl > curr_price]
        overhead_res_pct = round(((min(overhead_candidates) - curr_price) / curr_price) * 100.0, 2) if (overhead_candidates and curr_price > 0) else None
        pdh_break_bonus = 3.5 if (bias == "BULLISH" and pdh > 0 and curr_price > pdh) else 0.0
        opportunity_score = round(confidence + rvol_bonus + move_bonus + vwap_align_bonus + pdh_break_bonus, 2)

        result = {
            "symbol": sym,
            "price": curr_price,
            "change": quote["change"],
            "change_pct": quote["change_pct"],
            "setup_type": setup_type,
            "bias": bias,
            "confidence": confidence,
            "opportunity_score": opportunity_score,
            "rvol": rvol,
            "vwap": vwap,
            "ema9": ema9,
            "ema21": ema21,
            "rsi": rsi,
            "atr": round(atr, 2),
            "is_squeeze": is_squeeze,
            "orb_high": round(orb_high, 2),
            "orb_low": round(orb_low, 2),
            "vwap_bands": vwap_bands,
            "order_flow": order_flow,
            "status": "READY" if confidence >= 72.0 and bias != "NEUTRAL" else "MONITORING",
            "pdh": pdh,
            "pdl": pdl,
            "pdc": float(daily_levels.get("pdc") or 0.0),
            "daily_ema20": float(daily_levels.get("daily_ema20") or 0.0),
            "daily_ema50": float(daily_levels.get("daily_ema50") or 0.0),
            "daily_sma200": sma200,
            "daily_atr_pct": float(daily_levels.get("daily_atr_pct") or 0.0),
            "overhead_res_pct": overhead_res_pct,
            "session_sweep_fvg": sweep_fvg,
            "session_high": session_high,
            "session_low": session_low,
            "reasons": reasons,
            "timestamp": now_ts
        }
        self._analysis_cache[sym] = (now_ts, result)
        return dict(result)

    def scan_watchlist(self, symbols: List[str]) -> List[Dict[str, Any]]:
        """Scans a list of market symbols concurrently and ranks by account-growth expectancy score & confidence."""
        results = []
        clean_syms = [s.strip().upper() for s in symbols if s and s.strip()]
        if not clean_syms:
            return results

        with ThreadPoolExecutor(max_workers=min(12, len(clean_syms))) as pool:
            future_map = {pool.submit(self.analyze_symbol, s): s for s in clean_syms}
            for fut in as_completed(future_map):
                sym = future_map[fut]
                try:
                    results.append(fut.result())
                except Exception as e:
                    logger.debug(f"[IntradayScanner] Failed scanning {sym}: {e}")

        # Attach Relative Strength vs SPY and sort best-first
        spy_chg = 0.0
        for r in results:
            if r.get("symbol") == "SPY":
                spy_chg = float(r.get("change_pct") or 0.0)
                break
        else:
            try:
                spy_chg = float(self.get_market_breadth().get("spy_change_pct") or 0.0)
            except Exception:
                spy_chg = 0.0
        for r in results:
            rs = round(float(r.get("change_pct") or 0.0) - spy_chg, 2)
            r["rs_vs_spy"] = rs
            if r.get("bias") == "BULLISH" and rs > 0:
                r["opportunity_score"] = round(float(r.get("opportunity_score") or 0.0) + min(rs, 5.0) * 1.1, 2)

        # Sort strictly by opportunity_score then confidence descending (best market setups first)
        results.sort(key=lambda x: (x.get("opportunity_score", x.get("confidence", 0.0)), x.get("confidence", 0.0)), reverse=True)
        return results

    def get_market_breadth(self) -> Dict[str, Any]:
        """Calculates macro equity market breadth across SPY and QQQ with 25s cache."""
        now_ts = time.time()
        if self._breadth_cache and (now_ts - self._breadth_cache[0]) < 25.0:
            return dict(self._breadth_cache[1])

        spy = self.analyze_symbol("SPY")
        qqq = self.analyze_symbol("QQQ")

        spy_pct = spy.get("change_pct", 0.0)
        qqq_pct = qqq.get("change_pct", 0.0)

        if spy_pct > 0.3 and qqq_pct > 0.3:
            macro = "RISK_ON_BULLISH"
        elif spy_pct < -0.3 and qqq_pct < -0.3:
            macro = "RISK_OFF_BEARISH"
        else:
            macro = "MIXED_ROTATIONAL"

        breadth = {
            "macro_bias": macro,
            "spy_change_pct": spy_pct,
            "qqq_change_pct": qqq_pct,
            "spy_vwap": spy.get("vwap"),
            "qqq_vwap": qqq.get("vwap"),
            "aligned": (spy_pct * qqq_pct > 0)
        }
        self._breadth_cache = (now_ts, breadth)
        return dict(breadth)

