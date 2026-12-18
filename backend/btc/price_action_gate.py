"""
Live 1-Minute Price-Action Confirmation Gate & Strike Location Validator.

Enforces real chart-reading discipline for binary options entries:
1. "Don't Step in Front of a Freight Train" Ban:
   - Forbids buying NO while 1m candle is actively expanding green (d1 > +0.05% or positive EMA9 slope).
   - Forbids buying YES while 1m candle is actively dumping red (d1 < -0.05% or negative EMA9 slope).
2. Micro Price-Action Confirmation:
   - Requires rejection wick (upper shadow >= 25%), counter bar (red bar on NO, green on YES), or stalling velocity (|d1| < 0.02%).
3. Strict Strike Location Filter:
   - Blocks buying NO when Spot is > 0.15 ATR above strike without confirmed structural reversal wick (>= 35%).
   - Blocks buying YES when Spot is > 0.15 ATR below strike without confirmed structural absorption wick (>= 35%).
"""

import logging
import math
from typing import Any, Dict, List, Optional, Tuple

logger = logging.getLogger(__name__)


def normalize_1m_candles(candles_1m: Any) -> List[Dict[str, float]]:
    """Convert a DataFrame or list of dicts to sorted 1m OHLCV dicts."""
    rows: List[Dict[str, float]] = []
    if candles_1m is None:
        return rows
    try:
        if hasattr(candles_1m, "itertuples"):
            col_map = {str(c).lower(): c for c in candles_1m.columns}
            t_col = col_map.get("time") or col_map.get("timestamp")
            o_col = col_map.get("open", "open")
            h_col = col_map.get("high", "high")
            l_col = col_map.get("low", "low")
            c_col = col_map.get("close", "close")
            v_col = col_map.get("volume", "volume")
            for idx, r in candles_1m.iterrows():
                t_val = r[t_col] if t_col and t_col in r else idx
                if hasattr(t_val, "timestamp"):
                    t_sec = int(t_val.timestamp())
                else:
                    try:
                        t_sec = int(float(t_val))
                        if t_sec > 10_000_000_000:
                            t_sec //= 1000
                    except Exception:
                        t_sec = int(idx) if isinstance(idx, (int, float)) else 0
                rows.append({
                    "t": t_sec,
                    "o": float(r[o_col]),
                    "h": float(r[h_col]),
                    "l": float(r[l_col]),
                    "c": float(r[c_col]),
                    "v": float(r[v_col]) if v_col in r else 1.0,
                })
        elif isinstance(candles_1m, list):
            for r in candles_1m:
                t_sec = int(float(r.get("t", r.get("time", 0))))
                if t_sec > 10_000_000_000:
                    t_sec //= 1000
                rows.append({
                    "t": t_sec,
                    "o": float(r.get("o", r.get("open", 0))),
                    "h": float(r.get("h", r.get("high", 0))),
                    "l": float(r.get("l", r.get("low", 0))),
                    "c": float(r.get("c", r.get("close", 0))),
                    "v": float(r.get("v", r.get("volume", 1.0))),
                })
    except Exception as e:
        logger.debug(f"[PriceActionGate] candle normalization error: {e}")

    rows = [r for r in rows if r["c"] > 0 and r["o"] > 0]
    rows.sort(key=lambda x: x["t"])
    return rows


def compute_micro_price_action(candles_1m: Any, spot_price: Optional[float] = None) -> Dict[str, Any]:
    """
    Extract comprehensive 1m candle metrics:
    - 1m/3m/5m price deltas and percentages
    - Upper wick ratio (rejection), lower wick ratio (absorption), body ratio
    - 1-minute EMA9 and slope
    - Consecutive green/red bar streaks
    """
    rows = normalize_1m_candles(candles_1m)
    if not rows:
        return {"valid": False, "reason": "No 1m candles available"}

    cur = dict(rows[-1])
    if spot_price and spot_price > 0:
        cur["c"] = float(spot_price)
        cur["h"] = max(cur["h"], spot_price)
        cur["l"] = min(cur["l"], spot_price)
    # P0-12 fix: patch rows[-1] with live spot so ema9, ema9_slope, and streaks reflect live price
    rows = list(rows)
    rows[-1] = cur

    c_open = cur["o"]
    c_high = cur["h"]
    c_low = cur["l"]
    c_close = cur["c"]
    c_rng = max(1e-4, c_high - c_low)

    upper_wick = max(0.0, c_high - max(c_open, c_close))
    lower_wick = max(0.0, min(c_open, c_close) - c_low)
    body = abs(c_close - c_open)

    upper_wick_ratio = upper_wick / c_rng
    lower_wick_ratio = lower_wick / c_rng
    body_ratio = body / c_rng

    d1 = (c_close - c_open)
    d1_pct = (c_close - c_open) / c_open * 100.0 if c_open > 0 else 0.0

    d3 = (c_close - rows[-3]["c"]) if len(rows) >= 3 else d1
    d3_pct = (d3 / rows[-3]["c"] * 100.0) if len(rows) >= 3 and rows[-3]["c"] > 0 else d1_pct

    d5 = (c_close - rows[-5]["c"]) if len(rows) >= 5 else d3
    d5_pct = (d5 / rows[-5]["c"] * 100.0) if len(rows) >= 5 and rows[-5]["c"] > 0 else d3_pct

    # Previous candle metrics
    prev_bar = rows[-2] if len(rows) >= 2 else cur
    p_rng = max(1e-4, prev_bar["h"] - prev_bar["l"])
    p_upper_wick = max(0.0, prev_bar["h"] - max(prev_bar["o"], prev_bar["c"]))
    p_lower_wick = max(0.0, min(prev_bar["o"], prev_bar["c"]) - prev_bar["l"])
    p_upper_wick_ratio = p_upper_wick / p_rng
    p_lower_wick_ratio = p_lower_wick / p_rng
    prev_is_green = prev_bar["c"] > prev_bar["o"]
    prev_is_red = prev_bar["c"] < prev_bar["o"]
    prev_d1_pct = ((prev_bar["c"] - prev_bar["o"]) / prev_bar["o"] * 100.0) if prev_bar["o"] > 0 else 0.0

    # P0-12 fix: detect fresh minute-rollover bar (< 15s old) on live data
    is_fresh_rollover_bar = False
    try:
        import time as _pa_time
        try:
            from backend.btc.kalshi_client import get_kalshi_epoch
            _now_ep = float(get_kalshi_epoch())
        except Exception:
            _now_ep = _pa_time.time()
        _bar_t = float(cur.get("t") or 0)
        if _bar_t > 1_000_000_000 and abs(_now_ep - _bar_t) < 120.0:
            _age_s = _now_ep - _bar_t
            if 0.0 <= _age_s < 15.0 and len(rows) >= 2:
                is_fresh_rollover_bar = True
    except Exception:
        is_fresh_rollover_bar = False

    # 1m EMA9 calculation
    k = 2.0 / 10.0
    ema = None
    ema_vals = []
    for r in rows[-20:]:
        ema = r["c"] if ema is None else (r["c"] * k + ema * (1.0 - k))
        ema_vals.append(ema)

    ema9 = ema_vals[-1] if ema_vals else c_close
    ema9_slope = (ema_vals[-1] - ema_vals[-3]) / 2.0 if len(ema_vals) >= 3 else 0.0

    # Count consecutive bar streaks
    consec_green = 0
    consec_red = 0
    for r in reversed(rows[-10:]):
        if r["c"] > r["o"]:
            if consec_red == 0:
                consec_green += 1
            else:
                break
        elif r["c"] < r["o"]:
            if consec_green == 0:
                consec_red += 1
            else:
                break
        else:
            break

    # Check for engulfing reversal patterns
    is_bearish_engulfing = (
        prev_is_green
        and (c_close < c_open)
        and (c_open >= prev_bar["c"])
        and (c_close <= prev_bar["o"])
    )
    is_bullish_engulfing = (
        prev_is_red
        and (c_close > c_open)
        and (c_open <= prev_bar["c"])
        and (c_close >= prev_bar["o"])
    )

    return {
        "valid": True,
        "close": c_close,
        "open": c_open,
        "high": c_high,
        "low": c_low,
        "d1": d1,
        "d1_pct": d1_pct,
        "d3": d3,
        "d3_pct": d3_pct,
        "d5": d5,
        "d5_pct": d5_pct,
        "upper_wick_ratio": upper_wick_ratio,
        "lower_wick_ratio": lower_wick_ratio,
        "body_ratio": body_ratio,
        "prev_upper_wick_ratio": p_upper_wick_ratio,
        "prev_lower_wick_ratio": p_lower_wick_ratio,
        "prev_is_green": prev_is_green,
        "prev_is_red": prev_is_red,
        "prev_d1_pct": prev_d1_pct,
        "is_fresh_rollover_bar": is_fresh_rollover_bar,
        "ema9": ema9,
        "ema9_slope": ema9_slope,
        "consec_green": consec_green,
        "consec_red": consec_red,
        "is_bearish_engulfing": is_bearish_engulfing,
        "is_bullish_engulfing": is_bullish_engulfing,
        "is_green": c_close > c_open,
        "is_red": c_close < c_open,
    }


def evaluate_price_action_confirmation(
    *,
    side: str,
    candles_1m: Any,
    spot_price: float,
    strike_price: float,
    c_atr: float = 0.0,
    sec_elapsed: int = 180,
) -> Dict[str, Any]:
    """
    Evaluates whether live 1-minute chart price action confirms entering a binary trade on `side`.
    
    Returns:
    {
        "allowed": bool,
        "code": str,
        "reason": str,
        "micro_pa": dict
    }
    """
    side_u = str(side or "").upper().strip()
    if side_u not in ("YES", "NO"):
        return {"allowed": False, "code": "INVALID_SIDE", "reason": f"Invalid side: {side_u}", "micro_pa": {}}

    micro = compute_micro_price_action(candles_1m, spot_price)
    if not micro.get("valid"):
        # Fallback if no 1m candles are returned
        return {"allowed": True, "code": "NO_CANDLE_FALLBACK", "reason": "No 1m candles available, defaulting to pass", "micro_pa": {}}

    d1_pct = micro["d1_pct"]
    d3_pct = micro["d3_pct"]
    ema_slope = micro["ema9_slope"]
    uw_ratio = micro["upper_wick_ratio"]
    lw_ratio = micro["lower_wick_ratio"]
    p_uw_ratio = micro["prev_upper_wick_ratio"]
    p_lw_ratio = micro["prev_lower_wick_ratio"]
    is_green = micro["is_green"]
    is_red = micro["is_red"]
    consec_green = micro["consec_green"]
    consec_red = micro["consec_red"]
    prev_d1_pct = float(micro.get("prev_d1_pct", 0.0) or 0.0)
    prev_is_green = bool(micro.get("prev_is_green", False))
    prev_is_red = bool(micro.get("prev_is_red", False))
    is_fresh_rollover = bool(micro.get("is_fresh_rollover_bar", False))

    # ─────────────────────────────────────────────────────────────────────────
    # RULE SET FOR NO ENTRIES (Fading or Selling)
    # ─────────────────────────────────────────────────────────────────────────
    if side_u == "NO":
        # 1. The "Green Freight Train" Ban
        # Active aggressive green expansion candle without rejection
        # P0-12 fix: during first <15s of a new 1m bar, evaluate against prev_bar if not yet reversed
        prev_green_freight = (
            is_fresh_rollover
            and prev_d1_pct >= 0.05
            and prev_is_green
            and p_uw_ratio < 0.20
            and not (is_red and d1_pct <= -0.02)
            and uw_ratio < 0.25
        )
        is_green_expansion = (d1_pct >= 0.05 and is_green and uw_ratio < 0.20) or prev_green_freight
        is_surging_uptrend = (ema_slope > 0.0 and consec_green >= 2 and d1_pct > 0.03 and uw_ratio < 0.20)
        is_multi_bar_surge = (d3_pct >= 0.12 and (is_green or is_fresh_rollover) and uw_ratio < 0.20)

        if is_green_expansion or is_surging_uptrend or is_multi_bar_surge:
            logger.info(
                f"[PriceActionGate] 🛑 GREEN FREIGHT TRAIN VETO on NO: "
                f"1m bar surging +{d1_pct:.2f}% (prev={prev_d1_pct:+.2f}%, d3={d3_pct:+.2f}%, green_streak={consec_green}, UW={uw_ratio*100:.0f}%). "
                f"Holding entry until momentum stalls or rejection wick forms."
            )
            return {
                "allowed": False,
                "code": "GREEN_FREIGHT_TRAIN",
                "reason": (
                    f"Price Action Veto: 1m bar actively expanding green (+{d1_pct:.2f}%, prev={prev_d1_pct:+.2f}%, d3={d3_pct:+.2f}%) "
                    f"without upper rejection wick (UW={uw_ratio*100:.0f}% < 25%). Waiting for stall or upper wick."
                ),
                "micro_pa": micro,
            }

        # 2. Rejection Confirmation Check
        # Requires at least one confirmation signal:
        # a) Upper rejection wick >= 25% (on current bar or previous bar)
        has_upper_wick = (uw_ratio >= 0.25 or p_uw_ratio >= 0.25)
        # b) Red 1-minute candle (sellers in control of bar)
        has_red_bar = (is_red and d1_pct <= 0.0)
        # c) Velocity stalled at resistance (|d1_pct| < 0.02%) — never falsely triggered by fresh <15s rollover bar
        has_stalled_velocity = (abs(d1_pct) < 0.02 and not is_green_expansion and not (is_fresh_rollover and prev_is_green and prev_d1_pct > 0.02))
        # d) Bearish engulfing pattern
        has_bearish_engulf = micro["is_bearish_engulfing"]

        has_rejection_confirmation = (
            has_upper_wick
            or has_red_bar
            or has_stalled_velocity
            or has_bearish_engulf
        )

        if not has_rejection_confirmation:
            logger.info(
                f"[PriceActionGate] ⏳ AWAITING NO CONFIRMATION: "
                f"1m bar still advancing (d1={d1_pct:+.2f}%, UW={uw_ratio*100:.0f}%, red_bar={has_red_bar}). "
                f"Waiting for upper rejection wick >= 25% or red confirmation bar."
            )
            return {
                "allowed": False,
                "code": "AWAITING_REJECTION_CONFIRMATION",
                "reason": (
                    f"Price Action Wait: 1m candle has not formed upper rejection wick (UW={uw_ratio*100:.0f}% < 25%) "
                    f"or red confirmation bar. Waiting for rejection."
                ),
                "micro_pa": micro,
            }

        # 3. Strike Location Filter for NO
        delta_strike = float(spot_price - strike_price)
        effective_atr = max(1.0, float(c_atr)) if c_atr > 0 else max(1.0, spot_price * 0.003)
        strike_threshold = 0.15 * effective_atr

        # If spot is > 0.15 ATR ABOVE the strike when buying NO, require structural reversal wick (>= 35%)
        if delta_strike > strike_threshold:
            has_structural_reversal = (uw_ratio >= 0.35 or p_uw_ratio >= 0.35 or has_bearish_engulf)
            if not has_structural_reversal:
                logger.info(
                    f"[PriceActionGate] 🛑 STRIKE LOCATION VETO on NO: "
                    f"Spot ${spot_price:.2f} is +${delta_strike:.2f} (>0.15 ATR=${strike_threshold:.2f}) ABOVE strike "
                    f"without structural reversal wick (UW={uw_ratio*100:.0f}% < 35%). Entry blocked."
                )
                return {
                    "allowed": False,
                    "code": "STRIKE_LOCATION_NO_BLOCKED",
                    "reason": (
                        f"Strike Location Veto: Spot is +${delta_strike:.2f} above strike (>${strike_threshold:.2f} cushion) "
                        f"without structural rejection wick (need UW >= 35%, got {uw_ratio*100:.0f}%)."
                    ),
                    "micro_pa": micro,
                }

    # ─────────────────────────────────────────────────────────────────────────
    # RULE SET FOR YES ENTRIES (Buying Dip or Breakout)
    # ─────────────────────────────────────────────────────────────────────────
    elif side_u == "YES":
        # 1. The "Red Waterfall" Ban
        # Active aggressive red expansion candle without absorption
        prev_red_waterfall = (
            is_fresh_rollover
            and prev_d1_pct <= -0.05
            and prev_is_red
            and p_lw_ratio < 0.20
            and not (is_green and d1_pct >= 0.02)
            and lw_ratio < 0.25
        )
        is_red_expansion = (d1_pct <= -0.05 and is_red and lw_ratio < 0.20) or prev_red_waterfall
        is_dumping_downtrend = (ema_slope < 0.0 and consec_red >= 2 and d1_pct < -0.03 and lw_ratio < 0.20)
        is_multi_bar_dump = (d3_pct <= -0.12 and (is_red or is_fresh_rollover) and lw_ratio < 0.20)

        if is_red_expansion or is_dumping_downtrend or is_multi_bar_dump:
            logger.info(
                f"[PriceActionGate] 🛑 RED WATERFALL VETO on YES: "
                f"1m bar dumping {d1_pct:.2f}% (prev={prev_d1_pct:+.2f}%, d3={d3_pct:+.2f}%, red_streak={consec_red}, LW={lw_ratio*100:.0f}%). "
                f"Holding entry until downward velocity stalls or absorption hammer forms."
            )
            return {
                "allowed": False,
                "code": "RED_WATERFALL",
                "reason": (
                    f"Price Action Veto: 1m bar actively dumping red ({d1_pct:.2f}%, prev={prev_d1_pct:+.2f}%, d3={d3_pct:+.2f}%) "
                    f"without lower absorption wick (LW={lw_ratio*100:.0f}% < 25%). Waiting for stall or hammer wick."
                ),
                "micro_pa": micro,
            }

        # 2. Absorption Confirmation Check
        # Requires at least one confirmation signal:
        # a) Lower absorption wick / hammer >= 25% (on current bar or previous bar)
        has_lower_wick = (lw_ratio >= 0.25 or p_lw_ratio >= 0.25)
        # b) Green 1-minute candle (buyers in control of bar)
        has_green_bar = (is_green and d1_pct >= 0.0)
        # c) Velocity stalled at support (|d1_pct| < 0.02%) — never falsely triggered by fresh <15s rollover bar
        has_stalled_velocity = (abs(d1_pct) < 0.02 and not is_red_expansion and not (is_fresh_rollover and prev_is_red and prev_d1_pct < -0.02))
        # d) Bullish engulfing pattern
        has_bullish_engulf = micro["is_bullish_engulfing"]

        has_absorption_confirmation = (
            has_lower_wick
            or has_green_bar
            or has_stalled_velocity
            or has_bullish_engulf
        )

        if not has_absorption_confirmation:
            logger.info(
                f"[PriceActionGate] ⏳ AWAITING YES CONFIRMATION: "
                f"1m bar still falling (d1={d1_pct:+.2f}%, LW={lw_ratio*100:.0f}%, green_bar={has_green_bar}). "
                f"Waiting for lower absorption wick >= 25% or green confirmation bar."
            )
            return {
                "allowed": False,
                "code": "AWAITING_ABSORPTION_CONFIRMATION",
                "reason": (
                    f"Price Action Wait: 1m candle has not formed lower absorption hammer (LW={lw_ratio*100:.0f}% < 25%) "
                    f"or green confirmation bar. Waiting for absorption."
                ),
                "micro_pa": micro,
            }

        # 3. Strike Location Filter for YES
        delta_strike = float(strike_price - spot_price)
        effective_atr = max(1.0, float(c_atr)) if c_atr > 0 else max(1.0, spot_price * 0.003)
        strike_threshold = 0.15 * effective_atr

        # If spot is > 0.15 ATR BELOW the strike when buying YES, require structural absorption hammer (>= 35%)
        if delta_strike > strike_threshold:
            has_structural_absorption = (lw_ratio >= 0.35 or p_lw_ratio >= 0.35 or has_bullish_engulf)
            if not has_structural_absorption:
                logger.info(
                    f"[PriceActionGate] 🛑 STRIKE LOCATION VETO on YES: "
                    f"Spot ${spot_price:.2f} is -${delta_strike:.2f} (>0.15 ATR=${strike_threshold:.2f}) BELOW strike "
                    f"without structural absorption wick (LW={lw_ratio*100:.0f}% < 35%). Entry blocked."
                )
                return {
                    "allowed": False,
                    "code": "STRIKE_LOCATION_YES_BLOCKED",
                    "reason": (
                        f"Strike Location Veto: Spot is -${delta_strike:.2f} below strike (>${strike_threshold:.2f} deficit) "
                        f"without structural absorption hammer (need LW >= 35%, got {lw_ratio*100:.0f}%)."
                    ),
                    "micro_pa": micro,
                }

    # 4. Tight < 8 bps Anti-Chase Shakeout Filter on Fresh Unconfirmed P15H/P15L First Touches
    # Tick study: 60-100% of shallow 0-8 bps first touches snap back 25-50 bps within 15-60s after the 3x stop burst.
    # Hold ONLY shallow (< 8 bps) unconfirmed first touches until the 1m body closes beyond P15H/P15L or pushes >= 8 bps.
    try:
        pa_rows = normalize_1m_candles(candles_1m)
        if len(pa_rows) >= 6:
            _cur_t = int(pa_rows[-1]["t"])
            _cur15 = (_cur_t // 900) * 900
            _prev_15_bars = [r for r in pa_rows if (_cur15 - 900) <= r["t"] < _cur15]
            _closed_cur_bars = [r for r in pa_rows[:-1] if _cur15 <= r["t"] < _cur15 + 900]
            if len(_prev_15_bars) >= 12:
                _p15h = max(r["h"] for r in _prev_15_bars)
                _p15l = min(r["l"] for r in _prev_15_bars)
                if side_u == "YES" and _p15h > 0:
                    _last_brk_y = max((i for i, r in enumerate(_closed_cur_bars) if r["c"] > _p15h), default=-1)
                    _last_rec_y = max((i for i, r in enumerate(_closed_cur_bars) if r["c"] < _p15h), default=-1)
                    if _last_brk_y >= 0 and _last_rec_y > _last_brk_y and float(spot_price) <= _p15h * 1.0003:
                        logger.info(
                            f"[PriceActionGate] 🛑 P15H FAILED-BREAKOUT VETO on YES: "
                            f"1m closed above P15H ${_p15h:,.2f} then reclaimed below it (spot=${float(spot_price):,.2f}). "
                            f"Blocking bull-trap YES."
                        )
                        return {
                            "allowed": False,
                            "code": "P15H_FAILED_BREAKOUT_VETO",
                            "reason": (
                                f"P15H Failed-Breakout Veto: price broke above P15H ${_p15h:,.2f} then closed back below it "
                                f"(spot=${float(spot_price):,.2f}). Blocking bull-trap YES."
                            ),
                            "micro_pa": micro,
                        }
                    _pen_bps = ((float(spot_price) - _p15h) / _p15h) * 10000.0
                    _has_closed_brk = any(r["c"] > _p15h for r in _closed_cur_bars)
                    if 0.0 <= _pen_bps < 8.0 and not _has_closed_brk:
                        logger.info(
                            f"[PriceActionGate] ⏳ AWAITING P15H BODY CONFIRMATION on YES: "
                            f"shallow first touch (+{_pen_bps:.1f} bps < 8.0 bps above P15H ${_p15h:,.2f}). "
                            f"Holding through 15-60s shakeout pullback."
                        )
                        return {
                            "allowed": False,
                            "code": "AWAITING_P15_BODY_CONFIRM",
                            "reason": (
                                f"P15H Anti-Chase Hold: shallow first touch (+{_pen_bps:.1f} bps < 8 bps above P15H ${_p15h:,.2f}) "
                                f"with no closed 1m body break yet. Waiting for shakeout pullback or >=8 bps acceptance."
                            ),
                            "micro_pa": micro,
                        }
                elif side_u == "NO" and _p15l > 0:
                    _last_brk_n = max((i for i, r in enumerate(_closed_cur_bars) if r["c"] < _p15l), default=-1)
                    _last_rec_n = max((i for i, r in enumerate(_closed_cur_bars) if r["c"] > _p15l), default=-1)
                    if _last_brk_n >= 0 and _last_rec_n > _last_brk_n and float(spot_price) >= _p15l * 0.9997:
                        logger.info(
                            f"[PriceActionGate] 🛑 P15L RECLAIM BOUNCE VETO on NO: "
                            f"1m closed below P15L ${_p15l:,.2f} then reclaimed above it (spot=${float(spot_price):,.2f}). "
                            f"Blocking bear-trap NO."
                        )
                        return {
                            "allowed": False,
                            "code": "P15L_RECLAIM_BOUNCE_VETO",
                            "reason": (
                                f"P15L Reclaim Bounce Veto: price broke below P15L ${_p15l:,.2f} then closed back above it "
                                f"(spot=${float(spot_price):,.2f}). Blocking bear-trap NO."
                            ),
                            "micro_pa": micro,
                        }
                    _pen_bps = ((_p15l - float(spot_price)) / _p15l) * 10000.0
                    _has_closed_brk = any(r["c"] < _p15l for r in _closed_cur_bars)
                    if 0.0 <= _pen_bps < 8.0 and not _has_closed_brk:
                        logger.info(
                            f"[PriceActionGate] ⏳ AWAITING P15L BODY CONFIRMATION on NO: "
                            f"shallow first touch (+{_pen_bps:.1f} bps < 8.0 bps below P15L ${_p15l:,.2f}). "
                            f"Holding through 15-60s shakeout pullback."
                        )
                        return {
                            "allowed": False,
                            "code": "AWAITING_P15_BODY_CONFIRM",
                            "reason": (
                                f"P15L Anti-Chase Hold: shallow first touch (+{_pen_bps:.1f} bps < 8 bps below P15L ${_p15l:,.2f}) "
                                f"with no closed 1m body break yet. Waiting for shakeout pullback or >=8 bps acceptance."
                            ),
                            "micro_pa": micro,
                        }
    except Exception as _p15_pa_err:
        logger.debug(f"[PriceActionGate] P15H/L anti-chase check skipped: {_p15_pa_err}")

    # 5. Extreme 1m Blow-Off Extension Hold (symmetric for YES & NO)
    # Prevents buying the exact peak of a >= 0.50% single-minute vertical spike with near-zero pullback wick
    if side_u == "YES" and d1_pct >= 0.50 and uw_ratio < 0.10:
        logger.info(
            f"[PriceActionGate] ⏳ AWAITING BLOW-OFF PULLBACK on YES: "
            f"1m bar spiked +{d1_pct:.2f}% vertically (UW={uw_ratio*100:.0f}% < 10%). Holding to avoid chasing peak."
        )
        return {
            "allowed": False,
            "code": "AWAITING_BLOWOFF_PULLBACK",
            "reason": (
                f"1m Blow-Off Extension Hold: vertical +{d1_pct:.2f}% single-minute spike (UW={uw_ratio*100:.0f}%). "
                f"Waiting for micro pullback instead of buying top."
            ),
            "micro_pa": micro,
        }
    if side_u == "NO" and d1_pct <= -0.50 and lw_ratio < 0.10:
        logger.info(
            f"[PriceActionGate] ⏳ AWAITING BLOW-OFF PULLBACK on NO: "
            f"1m bar dumped {d1_pct:.2f}% vertically (LW={lw_ratio*100:.0f}% < 10%). Holding to avoid chasing bottom."
        )
        return {
            "allowed": False,
            "code": "AWAITING_BLOWOFF_PULLBACK",
            "reason": (
                f"1m Blow-Off Extension Hold: vertical {d1_pct:.2f}% single-minute dump (LW={lw_ratio*100:.0f}%). "
                f"Waiting for micro bounce instead of selling bottom."
            ),
            "micro_pa": micro,
        }

    # All price-action checks passed cleanly!
    logger.info(
        f"[PriceActionGate] ✅ PRICE ACTION CONFIRMED for {side_u}: "
        f"1m d1={d1_pct:+.2f}%, UW={uw_ratio*100:.0f}%, LW={lw_ratio*100:.0f}%, green_streak={consec_green}, red_streak={consec_red}."
    )
    return {
        "allowed": True,
        "code": "CONFIRMED",
        "reason": f"Live 1m price action confirms {side_u} entry (d1={d1_pct:+.2f}%, UW={uw_ratio*100:.0f}%, LW={lw_ratio*100:.0f}%)",
        "micro_pa": micro,
    }
