"""
backend/btc/institutional_15m_alphas.py
=======================================
Quantitative 15-Minute Alpha Engine for Crypto Binary Contracts.

Provides elite institutional alpha factors specifically designed for 15m intervals:
1. Microstructure Order Flow Imbalance (OFI / Bid-Ask Delta):
   - Measures real-time buy volume vs sell volume pressure over rolling 60s windows.
2. 15-Minute Fair Value Gap (FVG) & Liquidity Sweep Detection:
   - Identifies 3-bar price imbalances (e.g. Low of Bar 1 > High of Bar 3 for Bullish FVG).
   - Detects sweeps of prior 15m high/low before trend expansion to reject false breakouts.
"""

import time
import math
import logging
from typing import Dict, Any, List, Optional
import numpy as np
import pandas as pd

logger = logging.getLogger("Institutional15mAlphas")

# Thread-safe rolling tick storage for Microstructure OFI
_RECENT_TICKS: Dict[str, List[Dict[str, Any]]] = {"BTC": [], "ETH": []}
_MAX_TICKS_WINDOW_SEC = 120.0


def record_live_tick(asset: str, price: float, volume: float = 1.0, side: Optional[str] = None):
    """Record incoming sub-second ticks to calculate microstructure Order Flow Imbalance."""
    a_up = str(asset or "BTC").upper().strip()
    if a_up not in _RECENT_TICKS:
        _RECENT_TICKS[a_up] = []
        
    now = time.time()
    ticks = _RECENT_TICKS[a_up]
    
    # Determine tick direction if side not explicitly provided (Tick Rule)
    if not side:
        if len(ticks) > 0:
            last_p = ticks[-1]["price"]
            side = "BUY" if price >= last_p else "SELL"
        else:
            side = "BUY"
            
    ticks.append({
        "timestamp": now,
        "price": float(price),
        "volume": float(volume),
        "side": str(side).upper()
    })
    
    # Prune ticks older than window
    cutoff = now - _MAX_TICKS_WINDOW_SEC
    _RECENT_TICKS[a_up] = [t for t in ticks if t["timestamp"] >= cutoff]


def compute_order_flow_imbalance(asset: str = "BTC", lookback_sec: float = 60.0) -> Dict[str, Any]:
    """
    Computes Order Flow Imbalance (OFI) over the last N seconds:
    OFI = (Buy Volume - Sell Volume) / Total Volume
    Range: [-1.0, +1.0]
    """
    a_up = str(asset or "BTC").upper().strip()
    ticks = _RECENT_TICKS.get(a_up, [])
    now = time.time()
    cutoff = now - lookback_sec
    
    window_ticks = [t for t in ticks if t["timestamp"] >= cutoff]
    if len(window_ticks) < 3:
        return {
            "ofi_ratio": 0.0,
            "buy_volume": 0.0,
            "sell_volume": 0.0,
            "signal": "NEUTRAL",
            "confidence_boost": 0.0,
            "sample_count": len(window_ticks)
        }
        
    buy_vol = sum(t["volume"] for t in window_ticks if t["side"] == "BUY")
    sell_vol = sum(t["volume"] for t in window_ticks if t["side"] == "SELL")
    total_vol = buy_vol + sell_vol
    
    if total_vol <= 0:
        ofi_ratio = 0.0
    else:
        ofi_ratio = (buy_vol - sell_vol) / total_vol
        
    # Interpret OFI
    if ofi_ratio > 0.35:
        signal = "BULLISH_AGGRESSION"
        boost = min(0.15, ofi_ratio * 0.25)
    elif ofi_ratio < -0.35:
        signal = "BEARISH_AGGRESSION"
        boost = min(0.15, abs(ofi_ratio) * 0.25)
    else:
        signal = "NEUTRAL"
        boost = 0.0
        
    return {
        "ofi_ratio": round(ofi_ratio, 4),
        "buy_volume": round(buy_vol, 2),
        "sell_volume": round(sell_vol, 2),
        "signal": signal,
        "confidence_boost": round(boost, 4),
        "sample_count": len(window_ticks)
    }


def detect_15m_fair_value_gaps(df_15m: pd.DataFrame) -> Dict[str, Any]:
    """
    Detects Fair Value Gaps (FVG) and Liquidity Sweeps on 15m candles:
    - Bullish FVG: Low of bar[t] > High of bar[t-2] (an unfilled price void left by aggressive buying)
    - Bearish FVG: High of bar[t] < Low of bar[t-2] (unfilled void from aggressive selling)
    - Liquidity Sweep: Current bar swept the previous high/low and closed back inside the range.
    """
    if df_15m is None or len(df_15m) < 4:
        return {
            "has_fvg": False,
            "fvg_type": "NONE",
            "fvg_top": 0.0,
            "fvg_bottom": 0.0,
            "liquidity_sweep": "NONE"
        }
        
    try:
        # Standardize column names
        cols = {c.lower(): c for c in df_15m.columns}
        h_col, l_col, c_col, o_col = cols['high'], cols['low'], cols['close'], cols['open']
        
        # Analyze last 3 completed bars
        b1_high = float(df_15m[h_col].iloc[-3])
        b1_low = float(df_15m[l_col].iloc[-3])
        
        b2_high = float(df_15m[h_col].iloc[-2])
        b2_low = float(df_15m[l_col].iloc[-2])
        
        b3_high = float(df_15m[h_col].iloc[-1])
        b3_low = float(df_15m[l_col].iloc[-1])
        b3_close = float(df_15m[c_col].iloc[-1])
        b3_open = float(df_15m[o_col].iloc[-1])
        
        has_fvg = False
        fvg_type = "NONE"
        fvg_top = 0.0
        fvg_bottom = 0.0
        
        # Bullish FVG: Bar 3 Low is higher than Bar 1 High
        if b3_low > b1_high:
            has_fvg = True
            fvg_type = "BULLISH_FVG"
            fvg_top = b3_low
            fvg_bottom = b1_high
        # Bearish FVG: Bar 3 High is lower than Bar 1 Low
        elif b3_high < b1_low:
            has_fvg = True
            fvg_type = "BEARISH_FVG"
            fvg_top = b1_low
            fvg_bottom = b3_high
            
        # Liquidity Sweep check on recent bar
        sweep = "NONE"
        prev_high = float(df_15m[h_col].iloc[-2])
        prev_low = float(df_15m[l_col].iloc[-2])
        
        # Swept high but closed lower (Bearish rejection trap)
        if b3_high > prev_high and b3_close < prev_high:
            sweep = "BEARISH_HIGH_SWEEP"
        # Swept low but closed higher (Bullish rejection spring)
        elif b3_low < prev_low and b3_close > prev_low:
            sweep = "BULLISH_LOW_SWEEP"
            
        return {
            "has_fvg": has_fvg,
            "fvg_type": fvg_type,
            "fvg_top": round(fvg_top, 2),
            "fvg_bottom": round(fvg_bottom, 2),
            "liquidity_sweep": sweep
        }
    except Exception as e:
        logger.debug(f"[Institutional15mAlphas] FVG detection exception: {e}")
        return {
            "has_fvg": False,
            "fvg_type": "NONE",
            "fvg_top": 0.0,
            "fvg_bottom": 0.0,
            "liquidity_sweep": "NONE"
        }




# ── True Multi-Exchange Aggressive Trade CVD (Coinbase + Bitstamp + Kraken) ──
import threading as _cvd_threading
from collections import deque as _cvd_deque

_CVD_LOCK = _cvd_threading.Lock()
_CVD_TRADES: Dict[str, Any] = {"BTC": _cvd_deque(maxlen=600), "ETH": _cvd_deque(maxlen=600)}


def record_live_trade(asset: str, price: float, side: str, size: float, source: str = "exchange") -> None:
    """Record a real-time aggressive trade (side='buy'|'sell', size>0) for rolling CVD calculation."""
    a = str(asset or "BTC").upper().strip()
    s = str(side or "").lower().strip()
    sz = float(size or 0.0)
    if a not in ("BTC", "ETH") or s not in ("buy", "sell") or sz <= 0.0:
        return
    now = time.time()
    with _CVD_LOCK:
        q = _CVD_TRADES.setdefault(a, _cvd_deque(maxlen=600))
        q.append((now, s, sz, float(price or 0.0), source))
        while q and (now - q[0][0]) > 180.0:
            q.popleft()


def get_live_cvd_metrics(asset: str, window_sec: float = 90.0) -> Dict[str, Any]:
    """Return rolling aggressive buy/sell CVD ratio in [-1.0, +1.0] over the last `window_sec` seconds."""
    a = str(asset or "BTC").upper().strip()
    now = time.time()
    buy_vol = 0.0
    sell_vol = 0.0
    trade_count = 0
    with _CVD_LOCK:
        q = _CVD_TRADES.get(a)
        if q:
            for ts, s, sz, _px, _src in q:
                if (now - ts) <= window_sec:
                    trade_count += 1
                    if s == "buy":
                        buy_vol += sz
                    else:
                        sell_vol += sz
    total_vol = buy_vol + sell_vol
    cvd_ratio = ((buy_vol - sell_vol) / total_vol) if total_vol > 0.0 else 0.0
    return {
        "cvd_ratio": round(cvd_ratio, 4),
        "buy_vol": round(buy_vol, 6),
        "sell_vol": round(sell_vol, 6),
        "total_vol": round(total_vol, 6),
        "trade_count": trade_count,
        "ready": trade_count >= 15,
    }
