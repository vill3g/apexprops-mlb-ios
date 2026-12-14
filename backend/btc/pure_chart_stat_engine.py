"""
Pure Chart-Stat Probability & Multi-Timeframe Structure Engine (0% Kalshi-Price Input).

Provides the Crypto Universe AI Trader and Dashboard with:
  1. 100% Kalshi-price-free empirical chart hit rates (H / N matching historical candle analogs)
     blended with realized-volatility survival probability (pure_chart_yes_pct / pure_chart_no_pct).
  2. Live realized annualized volatility (15m + 1m log-return std) replacing static 50% vol assumptions.
  3. Multi-timeframe numeric candle sequences (12x 15m = 3h, 12x 5m = 1h) with wicks, body %, RSI, BB %b.
  4. Explicit Higher-Timeframe (24H, 4H, 1H) structural support/resistance levels and exact $ / ATR distances.
  5. Consecutive candle streak counter + empirical next-bar continuation / exhaustion base-rate.
"""

import logging
import math
import threading
import time
from typing import Any, Dict, List, Optional, Tuple

logger = logging.getLogger(__name__)

_MTF_CANDLE_CACHE: Dict[Tuple[str, str], Dict[str, Any]] = {}
_CACHE_LOCK = threading.Lock()


def _sf(val: Any, default: float = 0.0) -> float:
    if val is None:
        return default
    try:
        f = float(val)
        return default if (math.isnan(f) or math.isinf(f)) else f
    except (TypeError, ValueError):
        return default


def _norm_cdf(x: float) -> float:
    if not math.isfinite(x):
        return 0.5
    return 0.5 * (1.0 + math.erf(x / math.sqrt(2.0)))


def _fmt_price_compact(val: float, asset: str = "BTC") -> str:
    a = str(asset or "BTC").upper()
    v = abs(val)
    sign = "-" if val < 0 else ""
    if a == "DOGE" or (0 < v < 1.0):
        return f"{sign}${v:,.5f}"
    if a in ("SOL", "XRP") or (1.0 <= v < 500.0):
        return f"{sign}${v:,.2f}"
    return f"{sign}${v:,.0f}" if v >= 1000 else f"{sign}${v:,.2f}"


def _get_cached_tf_candles(asset: str, tf: str, limit: int, ttl_s: float = 25.0) -> Any:
    key = (str(asset or "BTC").upper(), tf)
    now = time.time()
    with _CACHE_LOCK:
        cached = _MTF_CANDLE_CACHE.get(key)
        if cached and (now - cached["ts"]) < ttl_s and cached.get("df") is not None:
            return cached["df"]
    try:
        from backend.engine.multi_asset_fetcher import fetch_asset_candles
        df = fetch_asset_candles(key[0], tf, limit=limit)
        if df is not None and len(df) > 0:
            with _CACHE_LOCK:
                _MTF_CANDLE_CACHE[key] = {"ts": now, "df": df}
        return df
    except Exception as e:
        logger.debug(f"[PureChartStat] {key} candle fetch skipped: {e}")
        return None


def _summarize_candle_sequence(df: Any, max_bars: int = 12, include_ind: bool = False) -> List[Dict[str, Any]]:
    if df is None or len(df) == 0:
        return []
    sub = df.tail(max_bars)
    avg_vol = 0.0
    try:
        vols = [_sf(v, 0.0) for v in df["volume"].tail(min(len(df), 48)).values]
        pos_vols = [v for v in vols if v > 0]
        avg_vol = (sum(pos_vols) / len(pos_vols)) if pos_vols else 0.0
    except Exception:
        avg_vol = 0.0

    prec = 5 if len(sub) > 0 and 0 < _sf(sub.iloc[-1].get("close"), 0.0) < 2.0 else 2
    out: List[Dict[str, Any]] = []
    for idx, (_, row) in enumerate(sub.iterrows()):
        o = _sf(row.get("open"), 0.0)
        h = _sf(row.get("high"), o)
        l = _sf(row.get("low"), o)
        c = _sf(row.get("close"), o)
        v = _sf(row.get("volume"), 0.0)
        rng = max(h - l, 1e-9)
        body = c - o
        u_wick = max(0.0, h - max(o, c))
        l_wick = max(0.0, min(o, c) - l)
        bar: Dict[str, Any] = {
            "bars_ago": len(sub) - 1 - idx,
            "open": round(o, prec),
            "high": round(h, prec),
            "low": round(l, prec),
            "close": round(c, prec),
            "dir": "GREEN" if c >= o else "RED",
            "body_pct": round(abs(body) / rng * 100.0, 1),
            "upper_wick_pct": round(u_wick / rng * 100.0, 1),
            "lower_wick_pct": round(l_wick / rng * 100.0, 1),
            "vol_rel": round(v / avg_vol, 2) if avg_vol > 0 else 1.0,
        }
        if include_ind:
            if "rsi" in row:
                bar["rsi"] = round(_sf(row.get("rsi"), 50.0), 1)
            if "bb_pct_b" in row:
                bar["bb_pct_b"] = round(_sf(row.get("bb_pct_b"), 0.5), 2)
        out.append(bar)
    return out


def _compute_streak_and_base_rate(df_15m: Any, df_5m: Any) -> Dict[str, Any]:
    streak_15m_dir = "NEUTRAL"
    streak_15m_len = 0
    streak_5m_dir = "NEUTRAL"
    streak_5m_len = 0
    next_up_hits = 0
    next_up_n = 0
    curr_bb = 0.5

    if df_15m is not None and len(df_15m) >= 3:
        # Count consecutive closed 15m bars (excluding currently forming bar iloc[-1])
        closed = df_15m.iloc[:-1]
        if len(closed) >= 1:
            last_bull = _sf(closed.iloc[-1].get("close")) >= _sf(closed.iloc[-1].get("open"))
            streak_15m_dir = "GREEN" if last_bull else "RED"
            for i in range(len(closed) - 1, -1, -1):
                r = closed.iloc[i]
                is_b = _sf(r.get("close")) >= _sf(r.get("open"))
                if is_b == last_bull:
                    streak_15m_len += 1
                else:
                    break
        curr_bb = _sf(df_15m.iloc[-1].get("bb_pct_b"), 0.5)

        # Empirical historical next-bar up rate after matching streak (+/- BB stretch if >=3)
        if streak_15m_len >= 1 and len(closed) >= 25:
            opens = [_sf(x) for x in closed["open"].values]
            closes = [_sf(x) for x in closed["close"].values]
            bbs = [_sf(x, 0.5) for x in closed["bb_pct_b"].values] if "bb_pct_b" in closed.columns else [0.5] * len(closed)
            target_bull = (streak_15m_dir == "GREEN")
            req_len = min(streak_15m_len, 4)
            is_stretched_hi = curr_bb >= 0.92 and target_bull
            is_stretched_lo = curr_bb <= 0.08 and (not target_bull)

            for idx in range(req_len, len(closes) - 1):
                ok = True
                for k in range(req_len):
                    b_k = closes[idx - k] >= opens[idx - k]
                    if b_k != target_bull:
                        ok = False
                        break
                if not ok:
                    continue
                if is_stretched_hi and bbs[idx] < 0.85:
                    continue
                if is_stretched_lo and bbs[idx] > 0.15:
                    continue
                next_up_n += 1
                if closes[idx + 1] > closes[idx]:
                    next_up_hits += 1

            # Fallback without BB filter if stretched sample is < 6
            if next_up_n < 6:
                next_up_hits, next_up_n = 0, 0
                for idx in range(req_len, len(closes) - 1):
                    if all((closes[idx - k] >= opens[idx - k]) == target_bull for k in range(req_len)):
                        next_up_n += 1
                        if closes[idx + 1] > closes[idx]:
                            next_up_hits += 1

    if df_5m is not None and len(df_5m) >= 3:
        closed_5 = df_5m.iloc[:-1]
        if len(closed_5) >= 1:
            last_b5 = _sf(closed_5.iloc[-1].get("close")) >= _sf(closed_5.iloc[-1].get("open"))
            streak_5m_dir = "GREEN" if last_b5 else "RED"
            for i in range(len(closed_5) - 1, -1, -1):
                r = closed_5.iloc[i]
                if (_sf(r.get("close")) >= _sf(r.get("open"))) == last_b5:
                    streak_5m_len += 1
                else:
                    break

    # Empirical Bayes smoothing Beta(2, 2) around 50%
    next_up_pct = round(((next_up_hits + 2.0) / (next_up_n + 4.0)) * 100.0, 1) if next_up_n > 0 else 50.0
    exhaustion_risk = "NONE"
    if streak_15m_dir == "GREEN" and streak_15m_len >= 3 and curr_bb >= 0.94:
        exhaustion_risk = f"HIGH_BULL_EXHAUSTION ({streak_15m_len} green 15m bars into BB %b={curr_bb:.2f}; next-bar up rate {next_up_pct:.0f}%)"
    elif streak_15m_dir == "RED" and streak_15m_len >= 3 and curr_bb <= 0.06:
        exhaustion_risk = f"HIGH_BEAR_EXHAUSTION ({streak_15m_len} red 15m bars into BB %b={curr_bb:.2f}; next-bar bounce rate {next_up_pct:.0f}%)"

    return {
        "streak_15m_closed_bars": streak_15m_len,
        "streak_15m_direction": streak_15m_dir,
        "streak_5m_closed_bars": streak_5m_len,
        "streak_5m_direction": streak_5m_dir,
        "empirical_next_bar_up_hits": f"{next_up_hits}/{next_up_n}" if next_up_n > 0 else "0/0",
        "empirical_next_bar_up_pct": next_up_pct,
        "exhaustion_regime": exhaustion_risk,
    }


def _compute_htf_key_levels(
    asset: str,
    spot: float,
    strike: float,
    atr_15m: float,
    df_15m: Any,
    df_1h: Any,
    df_4h: Any,
) -> Dict[str, Any]:
    # Guard against cold-boot stale disk spot before WebSocket streamer warms up
    if df_15m is not None and len(df_15m) >= 2:
        last_c = _sf(df_15m.iloc[-1].get("close"), spot)
        if last_c > 0 and (spot <= 0 or abs(spot - last_c) / last_c > 0.08):
            spot = last_c
    prec = 5 if 0 < spot < 2.0 else 2
    eff_atr = max(atr_15m, spot * 0.0015, 1e-6) if spot > 0 else 1.0

    # 24H High / Low from 96x 15m bars or 24x 1h bars
    high_24h, low_24h = spot, spot
    if df_15m is not None and len(df_15m) >= 4:
        sub24 = df_15m.tail(min(len(df_15m), 96))
        high_24h = max(_sf(x, spot) for x in sub24["high"].values)
        low_24h = min(_sf(x, spot) for x in sub24["low"].values)
    elif df_1h is not None and len(df_1h) >= 2:
        sub24 = df_1h.tail(min(len(df_1h), 24))
        high_24h = max(_sf(x, spot) for x in sub24["high"].values)
        low_24h = min(_sf(x, spot) for x in sub24["low"].values)

    rng_24h = max(high_24h - low_24h, 1e-9)
    pos_24h_pct = round(min(100.0, max(0.0, (spot - low_24h) / rng_24h * 100.0)), 1) if high_24h > low_24h else 50.0

    # 4H Swing Resistance / Support (last 6x 4h bars = 24h or 16x 15m bars = 4h)
    res_4h, sup_4h = high_24h, low_24h
    if df_4h is not None and len(df_4h) >= 3:
        sub4 = df_4h.tail(min(len(df_4h), 8))
        res_4h = max(_sf(x, spot) for x in sub4["high"].values)
        sup_4h = min(_sf(x, spot) for x in sub4["low"].values)
    elif df_15m is not None and len(df_15m) >= 8:
        sub16 = df_15m.tail(min(len(df_15m), 16))
        res_4h = max(_sf(x, spot) for x in sub16["high"].values)
        sup_4h = min(_sf(x, spot) for x in sub16["low"].values)

    # 1H Swing Resistance / Support (last 6x 1h bars or last 4x 15m bars)
    res_1h, sup_1h = res_4h, sup_4h
    if df_1h is not None and len(df_1h) >= 3:
        sub1 = df_1h.tail(min(len(df_1h), 6))
        res_1h = max(_sf(x, spot) for x in sub1["high"].values)
        sup_1h = min(_sf(x, spot) for x in sub1["low"].values)
    elif df_15m is not None and len(df_15m) >= 4:
        sub4_15 = df_15m.tail(4)
        res_1h = max(_sf(x, spot) for x in sub4_15["high"].values)
        sup_1h = min(_sf(x, spot) for x in sub4_15["low"].values)

    dist_4h_res = max(0.0, res_4h - spot)
    dist_4h_sup = max(0.0, spot - sup_4h)
    dist_4h_res_atr = dist_4h_res / eff_atr
    dist_4h_sup_atr = dist_4h_sup / eff_atr

    proximity_status = "CLEAR_MID_RANGE"
    if pos_24h_pct >= 95.0 or dist_4h_res_atr <= 0.25:
        proximity_status = "PRESSING_HTF_CEILING_RESISTANCE"
    elif pos_24h_pct <= 5.0 or dist_4h_sup_atr <= 0.25:
        proximity_status = "TESTING_HTF_FLOOR_SUPPORT"

    return {
        "high_24h": round(high_24h, prec),
        "low_24h": round(low_24h, prec),
        "range_24h_position_pct": pos_24h_pct,
        "resistance_4h": round(res_4h, prec),
        "support_4h": round(sup_4h, prec),
        "dist_to_4h_resistance": round(dist_4h_res, prec),
        "dist_to_4h_support": round(dist_4h_sup, prec),
        "dist_to_4h_resistance_atr": round(dist_4h_res_atr, 2),
        "dist_to_4h_support_atr": round(dist_4h_sup_atr, 2),
        "resistance_1h": round(res_1h, prec),
        "support_1h": round(sup_1h, prec),
        "dist_to_1h_resistance": round(max(0.0, res_1h - spot), prec),
        "dist_to_1h_support": round(max(0.0, spot - sup_1h), prec),
        "strike_vs_4h_range": (
            "STRIKE_ABOVE_4H_RESISTANCE" if strike > res_4h
            else ("STRIKE_BELOW_4H_SUPPORT" if strike < sup_4h else "STRIKE_INSIDE_4H_RANGE")
        ),
        "htf_wall_proximity": proximity_status,
    }


def compute_realized_annualized_vol(asset: str, df_15m: Any, df_1m: Any = None) -> Dict[str, Any]:
    a_up = str(asset or "BTC").upper()
    default_vol = 0.50 if a_up == "BTC" else (0.85)
    vols: List[Tuple[float, float]] = []

    if df_15m is not None and len(df_15m) >= 8:
        closes = [_sf(x) for x in df_15m["close"].tail(25).values if _sf(x) > 0]
        if len(closes) >= 6:
            rets = [math.log(closes[i] / closes[i - 1]) for i in range(1, len(closes)) if closes[i - 1] > 0]
            if len(rets) >= 5:
                mu = sum(rets) / len(rets)
                var = sum((r - mu) ** 2 for r in rets) / max(1, len(rets) - 1)
                ann_15m = math.sqrt(max(var, 0.0)) * math.sqrt(96.0 * 365.25)
                if math.isfinite(ann_15m) and ann_15m > 0.01:
                    vols.append((ann_15m, 0.65))

    if df_1m is not None and len(df_1m) >= 6:
        c1 = [_sf(x) for x in df_1m["close"].tail(16).values if _sf(x) > 0]
        if len(c1) >= 6:
            r1 = [math.log(c1[i] / c1[i - 1]) for i in range(1, len(c1)) if c1[i - 1] > 0]
            if len(r1) >= 5:
                mu1 = sum(r1) / len(r1)
                var1 = sum((r - mu1) ** 2 for r in r1) / max(1, len(r1) - 1)
                ann_1m = math.sqrt(max(var1, 0.0)) * math.sqrt(1440.0 * 365.25)
                if math.isfinite(ann_1m) and ann_1m > 0.01:
                    vols.append((ann_1m, 0.35))

    if vols:
        w_sum = sum(w for _, w in vols)
        blended = sum(v * w for v, w in vols) / w_sum
        real_vol = max(0.12, min(2.50, blended))
    else:
        real_vol = default_vol

    if real_vol < 0.35:
        regime = "QUIET_COMPRESSION"
    elif real_vol <= 0.72:
        regime = "NORMAL_TREND"
    else:
        regime = "WHIPPY_HIGH_VOL"

    return {
        "realized_ann_vol": round(real_vol, 4),
        "realized_ann_vol_pct": round(real_vol * 100.0, 1),
        "static_baseline_vol_pct": round(default_vol * 100.0, 1),
        "vol_regime": regime,
    }


def compute_pure_chart_intelligence(
    asset: str,
    spot: float,
    strike: float,
    sec_elapsed: float,
    df_15m: Any,
    yes_ask: float = 0.0,
    no_ask: float = 0.0,
    df_5m: Any = None,
    df_1m: Any = None,
    df_1h: Any = None,
    df_4h: Any = None,
    fetch_missing_mtf: bool = True,
) -> Dict[str, Any]:
    """
    Computes 100% Kalshi-price-free Pure Chart-Stat Win % (H / N empirical analogs + realized-vol survival),
    multi-timeframe numeric candle sequences (15m + 5m), 24H/4H/1H key levels, and streak exhaustion.
    """
    a_up = str(asset or "BTC").upper()
    spot_v = _sf(spot, 0.0)
    strike_v = _sf(strike, spot_v)
    sec_el = max(0.0, min(899.0, _sf(sec_elapsed, 65.0)))
    sec_rem = max(1.0, 900.0 - sec_el)

    if fetch_missing_mtf and spot_v > 0:
        if df_5m is None:
            df_5m = _get_cached_tf_candles(a_up, "5m", limit=20, ttl_s=25.0)
        if df_1m is None:
            df_1m = _get_cached_tf_candles(a_up, "1m", limit=18, ttl_s=12.0)
        if df_1h is None:
            df_1h = _get_cached_tf_candles(a_up, "1h", limit=28, ttl_s=60.0)
        if df_4h is None:
            df_4h = _get_cached_tf_candles(a_up, "4h", limit=16, ttl_s=120.0)

    atr_15m = 0.0
    curr_e9 = spot_v
    curr_e21 = spot_v
    curr_rsi = 50.0
    curr_bb = 0.50
    curr_roc15 = 0.0
    if df_15m is not None and len(df_15m) >= 2:
        last = df_15m.iloc[-1]
        atr_15m = _sf(last.get("atr"), 0.0)
        curr_e9 = _sf(last.get("ema_9"), spot_v)
        curr_e21 = _sf(last.get("ema_21"), spot_v)
        curr_rsi = _sf(last.get("rsi"), 50.0)
        curr_bb = _sf(last.get("bb_pct_b"), 0.50)
        curr_roc15 = _sf(last.get("roc_15m"), 0.0)
    eff_atr = max(atr_15m, spot_v * 0.0018, 1e-6) if spot_v > 0 else 1.0

    vol_info = compute_realized_annualized_vol(a_up, df_15m, df_1m)
    real_vol = vol_info["realized_ann_vol"]
    streak_info = _compute_streak_and_base_rate(df_15m, df_5m)
    htf_levels = _compute_htf_key_levels(a_up, spot_v, strike_v, eff_atr, df_15m, df_1h, df_4h)
    seq_15m = _summarize_candle_sequence(df_15m, max_bars=12, include_ind=True)
    seq_5m = _summarize_candle_sequence(df_5m, max_bars=12, include_ind=False)

    # ── 1. Empirical Historical Analog Matching (H / N, 0% Kalshi Price Input) ──
    # Scale current cushion (spot - strike)/ATR to a full-bar equivalent threshold using sqrt(900 / sec_rem)
    time_scale = math.sqrt(900.0 / max(45.0, sec_rem))
    scaled_dist_atr = ((spot_v - strike_v) / eff_atr) * min(3.0, time_scale) if (spot_v > 0 and strike_v > 0) else 0.0
    curr_bull_trend = curr_e9 >= curr_e21

    analog_hits_yes = 0
    analog_n = 0
    if df_15m is not None and len(df_15m) >= 25 and spot_v > 0 and strike_v > 0:
        closed = df_15m.iloc[:-1]
        opens = [_sf(x) for x in closed["open"].values]
        closes = [_sf(x) for x in closed["close"].values]
        atrs = [_sf(x, eff_atr) for x in closed["atr"].values] if "atr" in closed.columns else [eff_atr] * len(closed)
        e9s = [_sf(x) for x in closed["ema_9"].values] if "ema_9" in closed.columns else closes
        e21s = [_sf(x) for x in closed["ema_21"].values] if "ema_21" in closed.columns else closes
        rsis = [_sf(x, 50.0) for x in closed["rsi"].values] if "rsi" in closed.columns else [50.0] * len(closed)

        for i in range(15, len(closes)):
            bar_atr = max(atrs[i - 1], opens[i] * 0.0015, 1e-6)
            trend_match = (e9s[i - 1] >= e21s[i - 1]) == curr_bull_trend
            if not trend_match:
                continue
            # Match RSI regime if currently stretched
            if curr_rsi >= 66.0 and rsis[i - 1] < 58.0:
                continue
            if curr_rsi <= 34.0 and rsis[i - 1] > 42.0:
                continue
            # Equivalent strike relative to bar open: spot_equiv - strike_equiv = scaled_dist_atr * bar_atr
            # Bar settles YES if (close - open)/bar_atr + scaled_dist_atr >= 0
            bar_move_atr = (closes[i] - opens[i]) / bar_atr
            analog_n += 1
            if (bar_move_atr + scaled_dist_atr) >= 0.0:
                analog_hits_yes += 1

        # Broaden filter if RSI-stretched bucket had < 12 historical analogs
        if analog_n < 12:
            analog_hits_yes, analog_n = 0, 0
            for i in range(15, len(closes)):
                bar_atr = max(atrs[i - 1], opens[i] * 0.0015, 1e-6)
                if (e9s[i - 1] >= e21s[i - 1]) == curr_bull_trend:
                    analog_n += 1
                    if ((closes[i] - opens[i]) / bar_atr + scaled_dist_atr) >= 0.0:
                        analog_hits_yes += 1

    emp_yes_prob = ((analog_hits_yes + 2.0) / (analog_n + 4.0)) if analog_n > 0 else 0.50

    # ── 2. Asian-60s-TWAP Volatility & Localized Empirical Drift ──
    if spot_v > 0 and strike_v > 0:
        tau_eff_sec = max(20.0, sec_rem - 40.0) if sec_rem > 60.0 else max(10.0, sec_rem * 0.58)
        t_years = tau_eff_sec / (365.25 * 24.0 * 3600.0)
        sigma_sqrt_t = max(1e-6, real_vol * math.sqrt(t_years))
        log_ratio = math.log(spot_v / strike_v)
        z_raw = log_ratio / sigma_sqrt_t

        # Localized OOS-validated mean-reversion + exhaustion adjustment:
        # Mean reversion (RSI/BB/24h range) applies near the strike and decays away from strike
        # via exp(-0.75 * z^2) * (tau_eff / 900)^0.75 so late-interval ITM survival math dominates.
        raw_drift_z = (
            -0.09 * max(-2.0, min(2.0, (curr_rsi - 50.0) / 15.0))
            - 0.06 * max(-1.5, min(1.5, (curr_bb - 0.50) * 2.0))
        )
        if curr_roc15 > 0.10:
            raw_drift_z += 0.06
        elif curr_roc15 < -0.10:
            raw_drift_z -= 0.06

        # Mean-reversion exhaustion penalty when chasing 3+ bars into BB %b >= 0.95 / <= 0.05
        if streak_info["streak_15m_direction"] == "GREEN" and streak_info["streak_15m_closed_bars"] >= 3 and curr_bb >= 0.95:
            raw_drift_z -= 0.20
        elif streak_info["streak_15m_direction"] == "RED" and streak_info["streak_15m_closed_bars"] >= 3 and curr_bb <= 0.05:
            raw_drift_z += 0.20

        # HTF ceiling/floor resistance friction
        if htf_levels["htf_wall_proximity"] == "PRESSING_HTF_CEILING_RESISTANCE" and curr_rsi >= 64.0:
            raw_drift_z -= 0.12
        elif htf_levels["htf_wall_proximity"] == "TESTING_HTF_FLOOR_SUPPORT" and curr_rsi <= 36.0:
            raw_drift_z += 0.12

        prox_w = math.exp(-0.75 * z_raw * z_raw)
        horiz_w = math.pow(max(0.0, min(1.0, tau_eff_sec / 900.0)), 0.75)
        drift_z = max(-0.30, min(0.30, raw_drift_z * prox_w * horiz_w))

        d2_adj = (z_raw + drift_z) / 1.03
        surv_yes_prob = _norm_cdf(d2_adj)
    else:
        surv_yes_prob = 0.50

    if analog_n >= 10:
        pure_yes = 0.50 * emp_yes_prob + 0.50 * surv_yes_prob
    else:
        pure_yes = surv_yes_prob

    pure_yes_pct = round(min(98.5, max(1.5, pure_yes * 100.0)), 1)
    pure_no_pct = round(100.0 - pure_yes_pct, 1)
    favored_side = "YES" if pure_yes_pct >= 50.0 else "NO"
    favored_pct = pure_yes_pct if favored_side == "YES" else pure_no_pct
    favored_hits = analog_hits_yes if favored_side == "YES" else max(0, analog_n - analog_hits_yes)

    y_ask_pct = round(_sf(yes_ask) * 100.0, 1) if 0.0 < _sf(yes_ask) < 1.0 else None
    n_ask_pct = round(_sf(no_ask) * 100.0, 1) if 0.0 < _sf(no_ask) < 1.0 else None
    edge_yes_cents = round(pure_yes_pct - y_ask_pct, 1) if y_ask_pct is not None else None
    edge_no_cents = round(pure_no_pct - n_ask_pct, 1) if n_ask_pct is not None else None

    # Actionable chart warning (only when genuinely stretched or colliding with HTF wall)
    warning_text: Optional[str] = None
    if streak_info["exhaustion_regime"] != "NONE":
        warning_text = f"Chart exhaustion: {streak_info['exhaustion_regime']}"
    elif htf_levels["htf_wall_proximity"] == "PRESSING_HTF_CEILING_RESISTANCE" and spot_v >= strike_v:
        warning_text = (
            f"At {htf_levels['range_24h_position_pct']:.0f}% of 24h range "
            f"({_fmt_price_compact(htf_levels['dist_to_4h_resistance'], a_up)} below 4h ceiling)"
        )
    elif htf_levels["htf_wall_proximity"] == "TESTING_HTF_FLOOR_SUPPORT" and spot_v < strike_v:
        warning_text = (
            f"At {htf_levels['range_24h_position_pct']:.0f}% of 24h range "
            f"({_fmt_price_compact(htf_levels['dist_to_4h_support'], a_up)} above 4h support)"
        )

    # Compact human-readable strings for the Dashboard Dossier card
    fav_ask_edge = edge_yes_cents if favored_side == "YES" else edge_no_cents
    edge_suffix = f" ({fav_ask_edge:+.0f}¢ vs ask)" if fav_ask_edge is not None else ""
    hits_suffix = f" [{favored_hits}/{analog_n}]" if analog_n >= 10 else ""
    panel_stat_label = f"{favored_side} {favored_pct:.1f}%{hits_suffix}{edge_suffix}"

    panel_htf_label = (
        f"{htf_levels['range_24h_position_pct']:.0f}% of 24h · "
        f"-{_fmt_price_compact(htf_levels['dist_to_4h_resistance'], a_up).lstrip('-')} to 4h Res / "
        f"+{_fmt_price_compact(htf_levels['dist_to_4h_support'], a_up).lstrip('-')} Sup"
    )
    panel_streak_label = (
        f"{streak_info['streak_15m_closed_bars']} {streak_info['streak_15m_direction'].title()} 15m · "
        f"{streak_info['streak_5m_closed_bars']} {streak_info['streak_5m_direction'].title()} 5m "
        f"(Next Up {streak_info['empirical_next_bar_up_pct']:.0f}%)"
    )
    panel_vol_label = f"{vol_info['realized_ann_vol_pct']:.0f}% Ann. ({vol_info['vol_regime'].replace('_', ' ').title()})"

    return {
        "pure_chart_yes_pct": pure_yes_pct,
        "pure_chart_no_pct": pure_no_pct,
        "favored_side": favored_side,
        "favored_prob_pct": favored_pct,
        "empirical_analog_hits_yes": f"{analog_hits_yes}/{analog_n}",
        "empirical_analog_sample_n": analog_n,
        "empirical_analog_yes_pct": round(emp_yes_prob * 100.0, 1),
        "realized_vol_survival_yes_pct": round(surv_yes_prob * 100.0, 1),
        "pure_stat_edge_yes_cents": edge_yes_cents,
        "pure_stat_edge_no_cents": edge_no_cents,
        "realized_volatility": vol_info,
        "candle_streaks_and_base_rates": streak_info,
        "htf_structural_levels": htf_levels,
        "candles_15m_3h": seq_15m,
        "candles_5m_1h": seq_5m,
        "warning": warning_text,
        "panel_labels": {
            "pure_stat": panel_stat_label,
            "htf_structure": panel_htf_label,
            "streak": panel_streak_label,
            "realized_vol": panel_vol_label,
        },
    }
