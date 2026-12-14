import logging

logger = logging.getLogger(__name__)
"""
Technical Indicators & Momentum Calculations for 15-Minute Bitcoin Analysis.
Includes EMAs (9, 21, 50, 200), RSI (14) with Bullish/Bearish Divergence,
MACD (12, 26, 9), Bollinger Bands (20, 2), ATR (14), and Volume Surge detection.
"""

import numpy as np
import pandas as pd


def compute_ema(series: pd.Series, period: int) -> pd.Series:
    """Calculate Exponential Moving Average."""
    return series.ewm(span=period, adjust=False).mean()


def compute_rsi(series: pd.Series, period: int = 14) -> pd.Series:
    """Calculate Relative Strength Index (RSI) using Wilder's smoothing."""
    delta = series.diff()
    gain = delta.clip(lower=0)
    loss = -delta.clip(upper=0)

    avg_gain = gain.ewm(alpha=1.0 / period, min_periods=1, adjust=False).mean()
    avg_loss = loss.ewm(alpha=1.0 / period, min_periods=1, adjust=False).mean()

    rs = avg_gain / (avg_loss + 1e-10)
    rsi = 100 - (100 / (1 + rs))
    return rsi.fillna(50.0)


def compute_macd(series: pd.Series, fast: int = 12, slow: int = 26, signal: int = 9):
    """Calculate MACD Line, Signal Line, and Histogram."""
    ema_fast = compute_ema(series, fast)
    ema_slow = compute_ema(series, slow)
    macd_line = ema_fast - ema_slow
    signal_line = compute_ema(macd_line, signal)
    histogram = macd_line - signal_line
    return macd_line, signal_line, histogram


def compute_bollinger_bands(series: pd.Series, period: int = 20, std_dev: float = 2.0):
    """Calculate Bollinger Bands and Bandwidth."""
    sma = series.rolling(window=period).mean()
    std = series.rolling(window=period).std()
    upper = sma + (std * std_dev)
    lower = sma - (std * std_dev)
    bandwidth = (upper - lower) / (sma + 1e-10)
    return upper, sma, lower, bandwidth


def compute_roc(series: pd.Series, period: int = 1) -> pd.Series:
    """Calculate Rate of Change (ROC) in percent with safe zero/empty handling."""
    if series is None or len(series) <= period:
        return pd.Series(0.0, index=series.index if series is not None else [0])
    shifted = series.shift(period)
    roc = ((series - shifted) / shifted.replace(0, np.nan)) * 100.0
    return roc.fillna(0.0)


def compute_atr(df: pd.DataFrame, period: int = 14) -> pd.Series:
    """Calculate Average True Range (ATR)."""
    high = df["high"]
    low = df["low"]
    close_prev = df["close"].shift(1)

    tr1 = high - low
    tr2 = (high - close_prev).abs()
    tr3 = (low - close_prev).abs()
    tr = pd.concat([tr1, tr2, tr3], axis=1).max(axis=1)

    atr = tr.ewm(alpha=1.0 / period, min_periods=1, adjust=False).mean()
    return atr.bfill().fillna(0.0)


def compute_cvd_proxy(df: pd.DataFrame) -> pd.Series:
    """
    Approximates Cumulative Volume Delta (CVD) using candle structure.
    Formula: Volume * ((Close - Open) / (High - Low + epsilon))
    """
    # Use replace(0) then clip to avoid doji candles producing inf/nan in delta
    range_hl = (df["high"] - df["low"]).replace(0, 1e-9)
    range_hl = range_hl.where(range_hl.abs() >= 1e-9, 1e-9)
    delta_proxy = df["volume"] * ((df["close"] - df["open"]) / range_hl)
    return delta_proxy.cumsum()

def detect_rsi_divergences(df: pd.DataFrame, lookback: int = 25) -> list[dict]:
    """
    Detect regular bullish and bearish RSI divergences.
    - Bullish: Price Lower Low while RSI Higher Low (in oversold/rebound territory < 45).
    - Bearish: Price Higher High while RSI Lower High (in overbought/toppy territory > 55).
    """
    divergences = []
    if df is None or len(df) == 0:
        return divergences
    n = len(df)
    if n < lookback + 5:
        return divergences

    # Inspect the last few candles against previous swing points in lookback
    curr_low = df["low"].iloc[-1]
    curr_high = df["high"].iloc[-1]
    curr_rsi = df["rsi"].iloc[-1]

    # Search for regular Bullish Divergence:
    # Find minimum price in lookback (excluding the latest 2 candles)
    prev_low_slice = df["low"].iloc[-lookback : -2]
    if not prev_low_slice.empty:
        prev_low_idx = prev_low_slice.argmin()
        prev_low = prev_low_slice.iloc[prev_low_idx]
        prev_rsi = df["rsi"].iloc[-lookback : -2].iloc[prev_low_idx]

        if curr_low < prev_low and curr_rsi > prev_rsi and curr_rsi < 45 and prev_rsi < 45 and (n - 1 - (n - lookback + prev_low_idx)) >= 3:
            curr_idx = n - 1
            divergences.append({
                "type": "BULLISH_RSI_DIVERGENCE",
                "curr_idx": curr_idx,
                "prev_idx": int(n - lookback + prev_low_idx),
                "price_low_curr": curr_low,
                "price_low_prev": prev_low,
                "rsi_curr": round(curr_rsi, 2),
                "rsi_prev": round(prev_rsi, 2),
                "description": f"Price made Lower Low ({curr_low:.1f} < {prev_low:.1f}) but RSI made Higher Low ({curr_rsi:.1f} > {prev_rsi:.1f})"
            })

    curr_idx = n - 1
    
    # Search for regular Bearish Divergence:
    prev_high_slice = df["high"].iloc[-lookback : -2]
    if not prev_high_slice.empty:
        prev_high_idx = prev_high_slice.argmax()
        prev_high = prev_high_slice.iloc[prev_high_idx]
        prev_rsi = df["rsi"].iloc[-lookback : -2].iloc[prev_high_idx]

        if curr_high > prev_high and curr_rsi < prev_rsi and curr_rsi > 55 and prev_rsi > 55 and (n - 1 - (n - lookback + prev_high_idx)) >= 3:
            divergences.append({
                "type": "BEARISH_RSI_DIVERGENCE",
                "curr_idx": curr_idx,
                "prev_idx": int(n - lookback + prev_high_idx),
                "price_high_curr": curr_high,
                "price_high_prev": prev_high,
                "rsi_curr": round(curr_rsi, 2),
                "rsi_prev": round(prev_rsi, 2),
                "description": f"Price made Higher High ({curr_high:.1f} > {prev_high:.1f}) but RSI made Lower High ({curr_rsi:.1f} < {prev_rsi:.1f})"
            })

    return divergences


def detect_cvd_divergences(df: pd.DataFrame, lookback: int = 25) -> list[dict]:
    """
    Detect CVD (Cumulative Volume Delta) divergences against price action.
    Bullish Divergence: Price making Lower Lows, but CVD making Higher Lows.
    Bearish Divergence: Price making Higher Highs, but CVD making Lower Highs.
    """
    divs = []
    if len(df) < lookback + 5 or "cvd" not in df.columns:
        return divs
        
    window = df.tail(lookback)
    p_highs, p_lows = window["high"].values, window["low"].values
    c_vals = window["cvd"].values
    
    # Bearish CVD Divergence (Price HH, CVD LH)
    if p_highs[-1] >= max(p_highs[:-1]) and c_vals[-1] < max(c_vals[:-1]):
        divs.append({
            "type": "BEARISH_CVD_DIVERGENCE",
            "description": "Price pushing to local highs but aggressive Volume Delta (CVD) is dropping (Fakeout up)"
        })
        
    # Bullish CVD Divergence (Price LL, CVD HL)
    if p_lows[-1] <= min(p_lows[:-1]) and c_vals[-1] > min(c_vals[:-1]):
        divs.append({
            "type": "BULLISH_CVD_DIVERGENCE",
            "description": "Price pushing to local lows but aggressive Volume Delta (CVD) is rising (Absorption)"
        })
        
    return divs


def compute_adx(high: pd.Series, low: pd.Series, close: pd.Series, window: int = 14) -> pd.Series:
    import numpy as np
    h = high.values
    l = low.values
    c = close.values
    
    plus_dm = h[1:] - h[:-1]
    minus_dm = l[:-1] - l[1:]
    
    plus_dm_arr = np.where((plus_dm > minus_dm) & (plus_dm > 0), plus_dm, 0.0)
    minus_dm_arr = np.where((minus_dm > plus_dm) & (minus_dm > 0), minus_dm, 0.0)
    
    tr1 = h[1:] - l[1:]
    tr2 = np.abs(h[1:] - c[:-1])
    tr3 = np.abs(l[1:] - c[:-1])
    tr = np.maximum(tr1, np.maximum(tr2, tr3))
    
    plus_dm_arr = np.concatenate([[0.0], plus_dm_arr])
    minus_dm_arr = np.concatenate([[0.0], minus_dm_arr])
    tr = np.concatenate([[0.0], tr])
    
    def smooth(data, win):
        s = pd.Series(data)
        # Wilder's Smoothing is essentially an exponential moving average with alpha = 1/win
        # We use adjust=False to closely match the recursive formula
        res = s.ewm(alpha=1/win, adjust=False).mean().to_numpy(copy=True)
        # To match the original logic where the first `win` values are zero:
        res[:win] = 0.0
        return res
        
    atr = smooth(tr, window)
    plus_di = 100 * smooth(plus_dm_arr, window) / np.where(atr == 0, 1, atr)
    minus_di = 100 * smooth(minus_dm_arr, window) / np.where(atr == 0, 1, atr)
    
    dx = 100 * np.abs(plus_di - minus_di) / np.where((plus_di + minus_di) == 0, 1, (plus_di + minus_di))
    adx = smooth(dx, window)
    
    return pd.Series(adx, index=high.index)

def add_all_indicators(df: pd.DataFrame) -> pd.DataFrame:
    """
    Append all technical indicators to the DataFrame.
    """
    # Modifies df inplace instead of copying
    if "adx" in df.columns and hasattr(df, "_cached_len") and df._cached_len == len(df):
        if hasattr(df, "_cached_close") and abs(df._cached_close - df["close"].iloc[-1]) < 1e-9:
            return df

    df["adx"] = compute_adx(df["high"], df["low"], df["close"], 14)

    # Multi-timeframe Rate of Change indicators (P0-16: detect bar spacing so 1m/5m/15m use true horizons)
    _bar_mins = 15.0
    try:
        _t_col = "time" if "time" in df.columns else ("timestamp" if "timestamp" in df.columns else None)
        if _t_col and len(df) >= 2:
            _v1 = df[_t_col].iloc[-1]
            _v2 = df[_t_col].iloc[-2]
            if hasattr(_v1, "timestamp") and hasattr(_v2, "timestamp"):
                _dt_s = abs(_v1.timestamp() - _v2.timestamp())
            else:
                _f1, _f2 = float(_v1), float(_v2)
                _div = 1000.0 if abs(_f1) > 1e11 else 1.0
                _dt_s = abs(_f1 - _f2) / _div
            if 30.0 <= _dt_s <= 7200.0:
                _bar_mins = _dt_s / 60.0
    except Exception:
        _bar_mins = 15.0

    _p_1m = 1
    _p_5m = max(1, int(round(5.0 / _bar_mins)))
    _p_15m = max(1, int(round(15.0 / _bar_mins)))
    _p_1h = max(1, int(round(60.0 / _bar_mins)))
    _p_4h = max(1, int(round(240.0 / _bar_mins)))

    df["roc_1m"] = compute_roc(df["close"], _p_1m)
    df["roc_5m"] = compute_roc(df["close"], _p_5m) if len(df) > _p_5m else pd.Series(0.0, index=df.index)
    df["roc_15m"] = compute_roc(df["close"], _p_15m) if len(df) > _p_15m else pd.Series(0.0, index=df.index)
    df["roc_1h"] = compute_roc(df["close"], _p_1h) if len(df) > _p_1h else pd.Series(0.0, index=df.index)
    df["roc_4h"] = compute_roc(df["close"], _p_4h) if len(df) > _p_4h else pd.Series(0.0, index=df.index)
    
    # ML Feature Optimization: Pre-compute sliding volume aggregate to avoid O(N*W) slicing in ML loop
    df["volume_288_mean"] = df["volume"].rolling(288, min_periods=1).mean().shift(1).fillna(0)

    # Moving Averages
    df["ema_9"] = compute_ema(df["close"], 9)
    df["ema_21"] = compute_ema(df["close"], 21)
    df["ema_50"] = compute_ema(df["close"], 50)
    df["ema_200"] = compute_ema(df["close"], 200)

    # RSI
    df["rsi"] = compute_rsi(df["close"], 14)
    df["rsi_224"] = compute_rsi(df["close"], 224)

    # MACD
    macd_line, signal_line, histogram = compute_macd(df["close"], 12, 26, 9)
    df["macd_line"] = macd_line
    df["macd_signal"] = signal_line
    df["macd_hist"] = histogram
    df["macd_hist_momentum"] = df["macd_hist"] - df["macd_hist"].shift(1).fillna(0)

    # Bollinger Bands
    upper, middle, lower, bandwidth = compute_bollinger_bands(df["close"], 20, 2.0)
    df["bb_upper"] = upper
    df["bb_middle"] = middle
    df["bb_lower"] = lower
    df["bb_bandwidth"] = bandwidth
    bb_range = (upper - lower).replace(0, 1e-9)
    df["bb_pct_b"] = ((df["close"] - lower) / bb_range).fillna(0.5)
    # 50-candle lowest 20% quantile for squeeze detection
    df["bb_squeeze"] = df["bb_bandwidth"] < df["bb_bandwidth"].rolling(50, min_periods=20).quantile(0.20)

    # ATR
    df["atr"] = compute_atr(df, 14)

    # Volume
    df["vol_sma"] = df["volume"].rolling(20, min_periods=5).mean()
    raw_vol_ratio = df["volume"] / (df["vol_sma"] + 1e-10)
    # The current candle is incomplete and has artificially low volume.
    # Blend with the previous candle's volume ratio to maintain momentum context.
    df["vol_ratio"] = raw_vol_ratio.combine(raw_vol_ratio.shift(1), max).fillna(raw_vol_ratio)
    df["vol_surge"] = df["vol_ratio"] >= 1.5

    # VWAP
    df["vwap"] = compute_vwap(df)
    
    # CVD Proxy
    df["cvd"] = compute_cvd_proxy(df)
    df["cvd_acceleration"] = compute_cvd_acceleration(df)
    
    
    # --- Institutional Volume Spread Analysis (VSA) ---
    # High volume but small body indicates limit order absorption (effort vs result)
    range_hl = (df["high"] - df["low"]).replace(0, 1e-9)
    body = (df["close"] - df["open"]).abs()
    body_ratio = body / range_hl
    # vsa_absorption = high volume ratio * small body ratio
    df["vsa_absorption"] = df.get("vol_ratio", 1.0) * (1.0 - body_ratio)

    # --- Swing Failure Pattern (Liquidity Swipes) ---
    # Detects if price wicked past a 20-candle high/low but closed inside
    rolling_high = df["high"].shift(1).rolling(20).max()
    rolling_low = df["low"].shift(1).rolling(20).min()
    
    sfp_bullish = ((df["low"] < rolling_low) & (df["close"] > rolling_low)).astype(float)
    sfp_bearish = ((df["high"] > rolling_high) & (df["close"] < rolling_high)).astype(float)
    df["sfp_score"] = sfp_bullish - sfp_bearish

    # Point of Control (POC)
    df["poc"] = compute_trailing_poc(df)

    if len(df) > 0:
        df._cached_len = len(df)
        df._cached_close = df["close"].iloc[-1]

    return df


def compute_vwap(df: pd.DataFrame) -> pd.Series:
    """Calculate Intraday Session (Daily) Volume Weighted Average Price (VWAP)."""
    if df is None or len(df) == 0:
        return pd.Series(dtype=float)
    typical_price = (df["high"] + df["low"] + df["close"]) / 3.0
    vol = df["volume"].fillna(0.0)
    vol_price = typical_price * vol
    
    # We need a date column to group by. If 'timestamp' exists and is datetime, use it.
    if pd.api.types.is_datetime64_any_dtype(df.index):
        dates = df.index.date
    elif "datetime" in df.columns:
        dates = pd.to_datetime(df["datetime"]).dt.date
    else:
        # Fallback to cumulative if no datetime available
        cum_vol_price = vol_price.cumsum()
        cum_vol = vol.cumsum().replace(0, np.nan)
        vwap = cum_vol_price / cum_vol
        return vwap.fillna(df["close"])
        
    cum_vol_grp = vol.groupby(dates).cumsum().replace(0, np.nan)
    cum_vol_price_grp = vol_price.groupby(dates).cumsum()
    vwap = cum_vol_price_grp / cum_vol_grp
    return vwap.fillna(df["close"])

def compute_atr_percentile(df: pd.DataFrame, period: int = 14, lookback: int = 100) -> float:
    """Calculates the current ATR as a percentile of its recent history (volatility regime)."""
    if "atr" not in df.columns:
        df["atr"] = compute_atr(df, period)
    
    if len(df) < lookback:
        return 50.0  # default middle ground
        
    recent_atrs = df["atr"].dropna().tail(lookback)
    if recent_atrs.empty:
        return 50.0
        
    current_atr = recent_atrs.iloc[-1]
    percentile = (recent_atrs < current_atr).mean() * 100.0
    return round(percentile, 1)


def detect_fair_value_gaps(df: pd.DataFrame, min_gap_pct: float = 0.03) -> list[dict]:
    """
    Detect Fair Value Gaps (FVG) / Imbalances on 3-candle sequences.
    - Bullish FVG: Candle 1 High < Candle 3 Low
    - Bearish FVG: Candle 1 Low > Candle 3 High
    """
    fvgs = []
    n = len(df)
    if n < 5:
        return fvgs

    for i in range(max(2, n - 20), n):
        c1 = df.iloc[i - 2]
        c2 = df.iloc[i - 1]
        c3 = df.iloc[i]

        if c3["low"] > c1["high"]:
            gap_size = c3["low"] - c1["high"]
            gap_pct = (gap_size / (c1["high"] + 1e-10)) * 100
            if gap_pct >= min_gap_pct:
                fvgs.append({
                    "type": "BULLISH_FVG",
                    "top": round(float(c3["low"]), 2),
                    "bottom": round(float(c1["high"]), 2),
                    "size": round(float(gap_size), 2),
                    "candle_index": i - 1,
                    "time": int(c2.get("time", 0)),
                    "description": f"Bullish FVG between ${c1['high']:.1f} and ${c3['low']:.1f} (+${gap_size:.1f})"
                })
        elif c1["low"] > c3["high"]:
            gap_size = c1["low"] - c3["high"]
            gap_pct = (gap_size / (c1["low"] + 1e-10)) * 100
            if gap_pct >= min_gap_pct:
                fvgs.append({
                    "type": "BEARISH_FVG",
                    "top": round(float(c1["low"]), 2),
                    "bottom": round(float(c3["high"]), 2),
                    "size": round(float(gap_size), 2),
                    "candle_index": i - 1,
                    "time": int(c2.get("time", 0)),
                    "description": f"Bearish FVG between ${c3['high']:.1f} and ${c1['low']:.1f} (-${gap_size:.1f})"
                })
    return fvgs


def extract_indicator_summary(df: pd.DataFrame) -> dict:
    """
    Extract a clean status summary of the latest candle's indicators.
    """
    if df.empty or len(df) < 5:
        return {}

    last = df.iloc[-1]
    prev = df.iloc[-2]

    # Trend ribbon
    bullish_ribbon = (last["ema_9"] > last["ema_21"] > last["ema_50"])
    bearish_ribbon = (last["ema_9"] < last["ema_21"] < last["ema_50"])
    macro_bull = last["close"] > last["ema_200"] if not pd.isna(last["ema_200"]) else None

    # EMA crossover
    ema_cross = None
    if prev["ema_9"] <= prev["ema_21"] and last["ema_9"] > last["ema_21"]:
        ema_cross = "BULLISH_CROSS"
    elif prev["ema_9"] >= prev["ema_21"] and last["ema_9"] < last["ema_21"]:
        ema_cross = "BEARISH_CROSS"

    # RSI condition
    rsi_val = float(last["rsi"]) if not pd.isna(last["rsi"]) else 50.0
    rsi_status = "OVERSOLD" if rsi_val <= 30 else ("OVERBOUGHT" if rsi_val >= 70 else "NEUTRAL")

    # Divergences
    divergences = detect_rsi_divergences(df)
    cvd_divergences = detect_cvd_divergences(df)

    # MACD crossover
    macd_cross = None
    if prev["macd_line"] <= prev["macd_signal"] and last["macd_line"] > last["macd_signal"]:
        macd_cross = "BULLISH_CROSS"
    elif prev["macd_line"] >= prev["macd_signal"] and last["macd_line"] < last["macd_signal"]:
        macd_cross = "BEARISH_CROSS"

    macd_hist_direction = "EXPANDING_UP" if last["macd_hist"] > prev["macd_hist"] else "EXPANDING_DOWN"

    atr_percentile = compute_atr_percentile(df)

    return {
        "price": float(last["close"]),
        "ema_9": float(last["ema_9"]),
        "ema_21": float(last["ema_21"]),
        "ema_50": float(last["ema_50"]),
        "ema_200": float(last["ema_200"]) if not pd.isna(last["ema_200"]) else None,
        "bullish_ribbon": bool(bullish_ribbon),
        "bearish_ribbon": bool(bearish_ribbon),
        "macro_bull": macro_bull,
        "ema_cross": ema_cross,
        "rsi": round(rsi_val, 2),
        "rsi_status": rsi_status,
        "divergences": divergences,
        "cvd_divergences": cvd_divergences,
        "macd_line": round(float(last["macd_line"]), 2),
        "macd_signal": round(float(last["macd_signal"]), 2),
        "macd_hist": round(float(last["macd_hist"]), 2),
        "macd_cross": macd_cross,
        "macd_hist_direction": macd_hist_direction,
        "bb_upper": round(float(last["bb_upper"]), 5 if float(last["close"]) < 500 else 2),
        "bb_lower": round(float(last["bb_lower"]), 5 if float(last["close"]) < 500 else 2),
        "bb_pct_b": round(float(last["bb_pct_b"]), 4) if "bb_pct_b" in last and not pd.isna(last["bb_pct_b"]) else 0.5,
        "bb_squeeze": bool(last["bb_squeeze"]),
        "atr": round(float(last["atr"]), 6 if float(last["close"]) < 500 else 2),
        "atr_percentile": atr_percentile,
        "volume": round(float(last["volume"]), 4),
        "vol_ratio": round(float(last["vol_ratio"]), 2),
        "vol_surge": bool(last["vol_surge"]),
        "vwap": round(float(last["vwap"]), 2) if "vwap" in last and not pd.isna(last["vwap"]) else None,
        "vwap_status": "ABOVE_VWAP" if ("vwap" in last and last["close"] >= last["vwap"]) else "BELOW_VWAP",
        "roc_1m": round(float(last["roc_1m"]), 4) if "roc_1m" in last and not pd.isna(last["roc_1m"]) else 0.0,
        "roc_5m": round(float(last["roc_5m"]), 4) if "roc_5m" in last and not pd.isna(last["roc_5m"]) else 0.0,
        "roc_15m": round(float(last["roc_15m"]), 4) if "roc_15m" in last and not pd.isna(last["roc_15m"]) else 0.0,
        "roc_1h": round(float(last["roc_1h"]), 4) if "roc_1h" in last and not pd.isna(last["roc_1h"]) else 0.0,
        "roc_4h": round(float(last["roc_4h"]), 4) if "roc_4h" in last and not pd.isna(last["roc_4h"]) else 0.0,
        "vsa_absorption": round(float(last["vsa_absorption"]), 4) if "vsa_absorption" in last and not pd.isna(last["vsa_absorption"]) else 0.0,
        "sfp_score": round(float(last["sfp_score"]), 2) if "sfp_score" in last and not pd.isna(last["sfp_score"]) else 0.0,
        "fvgs": detect_fair_value_gaps(df),
        "cvd_acceleration": round(float(last["cvd_acceleration"]), 2) if "cvd_acceleration" in last and not pd.isna(last["cvd_acceleration"]) else 0.0,
        "poc": round(float(last["poc"]), 2) if "poc" in last and not pd.isna(last["poc"]) else None,
    }

def compute_cvd_acceleration(df: pd.DataFrame) -> pd.Series:
    range_hl = (df["high"] - df["low"]).replace(0, 1e-9)
    delta_proxy = df["volume"] * ((df["close"] - df["open"]) / range_hl)
    return delta_proxy.rolling(3).sum()

def compute_trailing_poc(df: pd.DataFrame, window: int = 96) -> pd.Series:
    import numpy as np

    # Only calculate for the most recent candle to save O(N) loop time!
    pocs = df['close'].values.copy()
    
    if len(df) < 10:
        return pd.Series(pocs, index=df.index)
        
    i = len(df) - 1
    start = max(0, i - window + 1)
    
    sub_high = df['high'].values[start:i+1]
    sub_low = df['low'].values[start:i+1]
    sub_close = df['close'].values[start:i+1]
    sub_vol = df['volume'].values[start:i+1]
    sub_typ = (sub_high + sub_low + sub_close) / 3.0
    
    min_p = np.min(sub_low)
    max_p = np.max(sub_high)
    
    if min_p == max_p:
        pocs[-1] = min_p
    else:
        bins = np.linspace(min_p, max_p, 50)
        idx = np.digitize(sub_typ, bins) - 1
        idx = np.clip(idx, 0, 48)
        vol_profile = np.bincount(idx, weights=sub_vol, minlength=49)
        poc_idx = np.argmax(vol_profile)
        pocs[-1] = (bins[poc_idx] + bins[poc_idx+1]) / 2.0
        
    return pd.Series(pocs, index=df.index) 

if __name__ == "__main__":
    from data_fetcher import fetch_15m_candles
    df = fetch_15m_candles(limit=250)
    df = add_all_indicators(df)
    summary = extract_indicator_summary(df)
    logger.info("Indicator Summary:")
    for k, v in summary.items():
        logger.info(f"  {k}: {v}")
