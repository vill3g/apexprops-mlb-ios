"""
Live Empirical 15-Minute Probability & Timing Confluence Gate.

Loads the walk-forward calibrated model (`backend/btc/models/empirical_15m_model.joblib`)
trained on rolling 7-day Coinbase 1-minute candles and evaluates live setups in < 1ms.
"""

import logging
import math
import os
import threading
import time
from typing import Any, Dict, List, Optional

import numpy as np

logger = logging.getLogger(__name__)

_MODEL_PATH = os.path.join(os.path.dirname(__file__), "models", "empirical_15m_model.joblib")
_MODEL_LOCK = threading.Lock()
_CACHED_BUNDLE: Optional[Dict[str, Any]] = None
_CACHED_MTIME: float = 0.0


def _load_bundle() -> Optional[Dict[str, Any]]:
    global _CACHED_BUNDLE, _CACHED_MTIME
    try:
        if not os.path.exists(_MODEL_PATH):
            return None
        mtime = os.path.getmtime(_MODEL_PATH)
        with _MODEL_LOCK:
            if _CACHED_BUNDLE is not None and mtime == _CACHED_MTIME:
                return _CACHED_BUNDLE
            import joblib
            bundle = joblib.load(_MODEL_PATH)
            _CACHED_BUNDLE = bundle
            _CACHED_MTIME = mtime
            logger.info(
                f"[Empirical15M] Loaded calibrated model (days={bundle.get('days')}, "
                f"oos_auc={bundle.get('oos_auc')}, oos_brier={bundle.get('oos_brier')})"
            )
            return _CACHED_BUNDLE
    except Exception as e:
        logger.warning(f"[Empirical15M] Model load failed (falling back to analytical curve): {e}")
        return None


def _normalize_candles(candles_1m: Any) -> List[Dict[str, float]]:
    """Accept a pandas DataFrame or list of dicts and return sorted 1m OHLCV dicts."""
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
                    t_sec = int(float(t_val))
                    if t_sec > 10_000_000_000:
                        t_sec //= 1000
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
        logger.debug(f"[Empirical15M] candle normalize error: {e}")
    rows = [r for r in rows if r["c"] > 0 and r["o"] > 0]
    rows.sort(key=lambda x: x["t"])
    return rows


def extract_live_features(
    candles_1m: Any,
    spot_price: float,
    strike_price: float,
    sec_left: float,
) -> Dict[str, Any]:
    rows = _normalize_candles(candles_1m)
    sec_left_f = max(1.0, min(900.0, float(sec_left)))
    sec_elapsed_f = max(0.0, 900.0 - sec_left_f)

    price = float(spot_price or 0.0)
    if price <= 0 and rows:
        price = rows[-1]["c"]
    strike = float(strike_price or 0.0)
    if strike <= 0 or price <= 0:
        return {"valid": False}

    delta_pct = (price - strike) / strike * 100.0
    abs_delta_pct = abs(delta_pct)
    side = 1.0 if delta_pct >= 0 else -1.0

    # Compute EMA9, rolling 60m VWAP, 20-bar RVOL, 1m/3m/5m deltas, Prev 15M High/Low, realized sigma
    k = 2.0 / 10.0
    ema9 = price
    vwap = price
    rvol = 1.0
    d1 = d3 = d5 = 0.0
    p15_brk = 0.0
    p15_high = 0.0
    p15_low = 0.0
    p15_pen_bps = 0.0
    p15_status = "INSIDE_RANGE"
    p15_opp_body_confirmed = False
    p15h_taps = 0
    p15l_taps = 0
    p15h_double_tap_break = False
    p15l_double_tap_break = False
    p15h_double_top_reject = False
    p15l_double_bottom_reject = False
    p15_last_touch = "NONE"
    sigma_per_sec = 0.00006
    signed_wick_pressure = 0.0
    prev_signed_wick_pressure = 0.0
    vol_regime_ratio = 1.0
    intrabar_range_pos = 0.0
    utc_hour = (time.time() % 86400.0) / 3600.0

    def _wick_imb(bar_d: Dict[str, float]) -> float:
        rng = max(1e-6, bar_d["h"] - bar_d["l"])
        uw = max(0.0, bar_d["h"] - max(bar_d["o"], bar_d["c"])) / rng
        lw = max(0.0, min(bar_d["o"], bar_d["c"]) - bar_d["l"]) / rng
        return lw - uw

    if len(rows) >= 5:
        # P0-11 fix: compute EMA9 over closed bars rows[-40:-1] and apply live price ONCE (no double-count)
        ema = None
        for r in rows[-40:-1]:
            ema = r["c"] if ema is None else (r["c"] * k + ema * (1.0 - k))
        ema9 = price if ema is None else (price * k + ema * (1.0 - k))

        vw_rows = rows[-60:]
        pv = sum(((r["h"] + r["l"] + r["c"]) / 3.0) * max(r["v"], 1e-6) for r in vw_rows)
        vv = sum(max(r["v"], 1e-6) for r in vw_rows)
        vwap = pv / vv if vv > 0 else price

        # Determine live calibrated epoch for RVOL normalization and 15m rollover anchoring
        try:
            from backend.btc.kalshi_client import get_kalshi_epoch
            cal_now = float(get_kalshi_epoch())
        except Exception:
            cal_now = time.time()
        is_live_clock = abs(cal_now - rows[-1]["t"]) <= 180.0

        v_hist = rows[-21:-1] if len(rows) > 21 else rows[:-1]
        avg_v = sum(r["v"] for r in v_hist) / max(1, len(v_hist)) if v_hist else 1.0
        # P0-11 fix: avoid starving RVOL during the opening seconds of an incomplete 1m bar
        cur_v = rows[-1]["v"]
        if is_live_clock:
            bar_age = cal_now - rows[-1]["t"]
            if 0.0 <= bar_age < 60.0:
                scaled_v = cur_v * min(4.0, 60.0 / max(15.0, bar_age))
                if bar_age < 25.0 and len(rows) >= 2:
                    cur_v = max(scaled_v, rows[-2]["v"])
                else:
                    cur_v = scaled_v
        rvol = min(10.0, cur_v / avg_v) if avg_v > 0 else 1.0

        d1 = price - rows[-2]["c"] if len(rows) >= 2 else 0.0
        d3 = price - rows[-4]["c"] if len(rows) >= 4 else d1
        d5 = price - rows[-6]["c"] if len(rows) >= 6 else d3

        # Live wick pressure (current bar updated with live spot + previous bar)
        cur_bar = dict(rows[-1])
        cur_bar["c"] = price
        cur_bar["h"] = max(cur_bar["h"], price)
        cur_bar["l"] = min(cur_bar["l"], price)
        signed_wick_pressure = _wick_imb(cur_bar) * side
        prev_signed_wick_pressure = (_wick_imb(rows[-2]) * side) if len(rows) >= 2 else 0.0

        # Previous 15-minute interval high/low & confirmed 1m body-close breakout state
        # P0-11 fix: anchor cur15 to calibrated exchange epoch when running live so lagging
        # Coinbase 1m bars don't misalign the 15m boundary right after rollover.
        now_sec = int(cal_now) if is_live_clock else int(rows[-1]["t"])
        utc_hour = (now_sec % 86400) / 3600.0
        cur15 = (now_sec // 900) * 900
        prev15 = cur15 - 900
        prev_bars = [r for r in rows if prev15 <= r["t"] < cur15]
        closed_cur_bars = [r for r in rows[:-1] if cur15 <= r["t"] < cur15 + 900]
        p15_high = 0.0
        p15_low = 0.0
        p15_pen_bps = 0.0
        p15_status = "INSIDE_RANGE"
        p15_opp_body_confirmed = False
        p15h_taps = 0
        p15l_taps = 0
        p15h_double_tap_break = False
        p15l_double_tap_break = False
        p15h_double_top_reject = False
        p15l_double_bottom_reject = False
        p15_last_touch = "NONE"
        if len(prev_bars) >= 12 or (prev_bars and not is_live_clock):
            prev_h = max(r["h"] for r in prev_bars)
            prev_l = min(r["l"] for r in prev_bars)
            p15_high = prev_h
            p15_low = prev_l
            p15_pen_bps = (
                ((price - prev_h) / prev_h * 10000.0)
                if side > 0
                else ((prev_l - price) / prev_l * 10000.0)
            )
            _last_yes_brk = max((i for i, r in enumerate(closed_cur_bars) if r["c"] > prev_h), default=-1)
            _last_yes_rec = max((i for i, r in enumerate(closed_cur_bars) if r["c"] < prev_h), default=-1)
            yes_reclaimed = (_last_yes_brk >= 0 and _last_yes_rec > _last_yes_brk and price <= prev_h * 1.0003)

            _last_no_brk = max((i for i, r in enumerate(closed_cur_bars) if r["c"] < prev_l), default=-1)
            _last_no_rec = max((i for i, r in enumerate(closed_cur_bars) if r["c"] > prev_l), default=-1)
            no_reclaimed = (_last_no_brk >= 0 and _last_no_rec > _last_no_brk and price >= prev_l * 0.9997)

            yes_body_brk = (_last_yes_brk >= 0) and not yes_reclaimed and (price >= prev_h * 0.9995)
            no_body_brk = (_last_no_brk >= 0) and not no_reclaimed and (price <= prev_l * 1.0005)
            body_confirmed = yes_body_brk if side > 0 else no_body_brk
            power_break = (p15_pen_bps >= 15.0 and rvol >= 1.5)
            if body_confirmed:
                p15_brk = 1.0
                p15_status = "CONFIRMED_1M_BODY_BREAK"
            elif power_break:
                p15_brk = 1.0
                p15_status = "POWER_BREAK"
            elif side < 0 and no_reclaimed:
                p15_status = "P15L_RECLAIM_BOUNCE"
            elif side > 0 and yes_reclaimed:
                p15_status = "P15H_FAILED_BREAKOUT"
            elif p15_pen_bps >= 0.0 or (side > 0 and cur_bar["h"] >= prev_h) or (side < 0 and cur_bar["l"] <= prev_l):
                p15_status = "UNCONFIRMED_WICK_SWEEP"
            # Detect confirmed 1m body break on the OPPOSITE side (used to block counter-P15 fades after M5)
            # P0-11 fix: scale leash dynamically to prior 15m range so narrow ranges aren't false-blocked
            _prev_rng_frac = max(0.0, (prev_h - prev_l) / max(prev_h, 1e-6))
            _opp_leash = min(0.0030, max(0.0008, _prev_rng_frac * 0.65))
            p15_opp_body_confirmed = bool(
                (side < 0 and any(r["c"] > prev_h for r in closed_cur_bars) and price > max(prev_l, prev_h * (1.0 - _opp_leash)))
                or (side > 0 and any(r["c"] < prev_l for r in closed_cur_bars) and price < min(prev_h, prev_l * (1.0 + _opp_leash)))
            )
            # Count distinct touch episodes of P15H / P15L inside the current 15m interval (2nd-tap confirmation)
            _in_h = False
            _in_l = False
            for _r in closed_cur_bars:
                if _r["h"] >= prev_h:
                    if not _in_h:
                        p15h_taps += 1
                        _in_h = True
                else:
                    _in_h = False
                if _r["l"] <= prev_l:
                    if not _in_l:
                        p15l_taps += 1
                        _in_l = True
                else:
                    _in_l = False
            _last_c = closed_cur_bars[-1]["c"] if closed_cur_bars else price
            p15h_double_tap_break = bool(p15h_taps >= 2 and yes_body_brk and _last_c > prev_h)
            p15l_double_tap_break = bool(p15l_taps >= 2 and no_body_brk and _last_c < prev_l)
            p15h_double_top_reject = bool(p15h_taps >= 2 and _last_c < prev_h and price < prev_h)
            p15l_double_bottom_reject = bool(p15l_taps >= 2 and _last_c > prev_l and price > prev_l)
            # Track which P15 boundary was touched MOST RECENTLY inside a 3-minute freshness window,
            # with a 0.20% (~$100 BTC) proximity cushion capped at 30% of the P15 range.
            _touch_cushion = min(max(price, 1e-6) * 0.0020, max(0.0, prev_h - prev_l) * 0.30)
            _p15h_zone = prev_h - _touch_cushion
            _p15l_zone = prev_l + _touch_cushion
            # Scan across interval boundaries (last 30 1m bars) so P15 touches don't reset on :00/:15/:30/:45
            _touch_bars = [r for r in rows[-30:] if r["t"] <= (cur_bar["t"] if cur_bar else rows[-1]["t"])]
            _ref_bar_ts = _touch_bars[-1]["t"] if _touch_bars else 0
            _p15_last_touch_ts = 0
            for _r in _touch_bars:
                _hit_h = (_r["h"] >= _p15h_zone)
                _hit_l = (_r["l"] <= _p15l_zone)
                if _hit_h and _hit_l:
                    p15_last_touch = "P15H" if abs(_r["c"] - prev_h) <= abs(_r["c"] - prev_l) else "P15L"
                    _p15_last_touch_ts = _r["t"]
                elif _hit_h:
                    p15_last_touch = "P15H"
                    _p15_last_touch_ts = _r["t"]
                elif _hit_l:
                    p15_last_touch = "P15L"
                    _p15_last_touch_ts = _r["t"]
            if p15_last_touch != "NONE" and _ref_bar_ts > 0 and (_ref_bar_ts - _p15_last_touch_ts) > 180:
                p15_last_touch = "NONE"

        cur_bars = [r for r in rows if cur15 <= r["t"] < cur15 + 900]
        if cur_bars:
            run_h = max(max(r["h"] for r in cur_bars), price)
            run_l = min(min(r["l"] for r in cur_bars), price)
            rng15 = max(1e-6, run_h - run_l)
            raw_pos = ((price - run_l) / rng15) * 2.0 - 1.0
            intrabar_range_pos = raw_pos * side

        log_rets = []
        sig_rows = rows[-31:]
        for i in range(1, len(sig_rows)):
            if sig_rows[i - 1]["c"] > 0 and sig_rows[i]["c"] > 0:
                log_rets.append(math.log(sig_rows[i]["c"] / sig_rows[i - 1]["c"]))
        bar_sigma = 0.00046
        if len(log_rets) >= 5:
            mean_r = sum(log_rets) / len(log_rets)
            var_r = sum((x - mean_r) ** 2 for x in log_rets) / len(log_rets)
            bar_sigma = math.sqrt(max(var_r, 1e-12))
            sigma_per_sec = max(0.000018, min(0.00035, bar_sigma / math.sqrt(60.0)))
        if len(log_rets) >= 3:
            w5 = log_rets[-5:]
            m5 = sum(w5) / len(w5)
            v5 = sum((x - m5) ** 2 for x in w5) / len(w5)
            sig5 = math.sqrt(max(v5, 1e-12))
            vol_regime_ratio = min(4.0, sig5 / max(bar_sigma, 1e-6))

    ema9_signed_pct = ((price - ema9) / price * 100.0) * side
    vwap_signed_pct = ((price - vwap) / price * 100.0) * side

    align = 0.0
    for d in (d1, d3, d5):
        if d * side > 0:
            align += 1.0
        elif d * side < 0:
            align -= 1.0

    exp_move_pct = max(0.015, sigma_per_sec * math.sqrt(sec_left_f) * 100.0)
    sigma_cushion = min(6.0, abs_delta_pct / exp_move_pct)
    d3_signed_z = max(-5.0, min(5.0, ((d3 / price * 100.0) * side) / exp_move_pct))
    utc_hour_sin = math.sin(2.0 * math.pi * utc_hour / 24.0)
    utc_hour_cos = math.cos(2.0 * math.pi * utc_hour / 24.0)

    # 15m and 60m macro return from 1m candle history (detects dead-cat bounces into 1H crashes/rallies)
    roc_15m = 0.0
    roc_60m = 0.0
    if len(rows) >= 16 and rows[-16]["c"] > 0:
        roc_15m = (price - rows[-16]["c"]) / rows[-16]["c"] * 100.0
    if len(rows) >= 60 and rows[-60]["c"] > 0:
        roc_60m = (price - rows[-60]["c"]) / rows[-60]["c"] * 100.0
    elif len(rows) >= 30 and rows[0]["c"] > 0:
        roc_60m = (price - rows[0]["c"]) / rows[0]["c"] * 100.0

    vec = np.array([[
        sec_elapsed_f,
        sec_left_f,
        delta_pct,
        abs_delta_pct,
        ema9_signed_pct,
        vwap_signed_pct,
        align,
        rvol,
        p15_brk,
        sigma_cushion,
        signed_wick_pressure,
        prev_signed_wick_pressure,
        vol_regime_ratio,
        d3_signed_z,
        intrabar_range_pos,
        utc_hour_sin,
        utc_hour_cos,
    ]], dtype=np.float32)

    return {
        "valid": True,
        "vec": vec,
        "side": "YES" if side > 0 else "NO",
        "sec_elapsed": sec_elapsed_f,
        "sec_left": sec_left_f,
        "delta_pct": delta_pct,
        "abs_delta_pct": abs_delta_pct,
        "ema_ok": ema9_signed_pct > 0,
        "vwap_ok": vwap_signed_pct > 0,
        "d3_ok": (d3 * side) > 0,
        "align": align,
        "rvol": rvol,
        "p15_breakout": p15_brk > 0.5,
        "p15_high": round(p15_high, 4),
        "p15_low": round(p15_low, 4),
        "p15_pen_bps": round(p15_pen_bps, 2),
        "p15_status": p15_status,
        "p15_opp_body_confirmed": p15_opp_body_confirmed,
        "p15h_taps": p15h_taps,
        "p15l_taps": p15l_taps,
        "p15h_double_tap_break": p15h_double_tap_break,
        "p15l_double_tap_break": p15l_double_tap_break,
        "p15h_double_top_reject": p15h_double_top_reject,
        "p15l_double_bottom_reject": p15l_double_bottom_reject,
        "p15_last_touch": p15_last_touch,
        "sigma_cushion": sigma_cushion,
        "roc_15m": roc_15m,
        "roc_60m": roc_60m,
    }


def score_15m_setup(
    asset: str,
    candles_1m: Any,
    spot_price: float,
    strike_price: float,
    sec_left: float,
    kalshi_yes_ask: float = 0.50,
    kalshi_no_ask: float = 0.50,
    min_edge_cents: float = 5.0,
) -> Dict[str, Any]:
    """
    Evaluates a live 15-minute binary setup using the trained calibrated model +
    empirical timing/confluence rules. Returns action ('YES'|'NO'|'PASS'),
    calibrated p_true, edge_cents, and veto/pass reason.
    """
    t0 = time.perf_counter()
    feat = extract_live_features(candles_1m, spot_price, strike_price, sec_left)
    if not feat.get("valid"):
        return {
            "action": "PASS",
            "allow": False,
            "p_true": 0.50,
            "edge_cents": 0.0,
            "reason": "Empirical15M: missing spot/strike data",
        }

    bundle = _load_bundle()
    p_true = None
    if bundle is not None:
        try:
            vec = feat["vec"]
            n_expected = len(bundle.get("feature_names") or [])
            if n_expected > 0 and vec.shape[1] > n_expected:
                vec = vec[:, :n_expected]
            p_hgb = None
            p_lr = None
            try:
                p_hgb = float(bundle["hgb"].predict_proba(vec)[0, 1])
            except Exception as _e_hgb:
                logger.debug(f"[Empirical15M] hgb predict error: {_e_hgb}")
            try:
                p_lr = float(bundle["lr"].predict_proba(vec)[0, 1])
            except Exception as _e_lr:
                logger.debug(f"[Empirical15M] lr predict error: {_e_lr}")

            w_hgb = float(bundle.get("weights", {}).get("hgb", 0.65))
            w_lr = float(bundle.get("weights", {}).get("lr", 0.35))

            if p_hgb is not None and p_lr is not None:
                p_true = max(0.05, min(0.94, w_hgb * p_hgb + w_lr * p_lr))
            elif p_hgb is not None:
                p_true = max(0.05, min(0.94, p_hgb))
            elif p_lr is not None:
                p_true = max(0.05, min(0.94, p_lr))
        except Exception as _bundle_err:
            logger.debug(f"[Empirical15M] bundle predict exception: {_bundle_err}")

    if p_true is None:
        # Smooth analytical fallback based on sigma cushion
        p_true = max(0.50, min(0.92, 0.50 + 0.42 * math.tanh(feat["sigma_cushion"] * 0.75)))

    side = feat["side"]
    roc_15m = float(feat.get("roc_15m", 0.0))
    roc_60m = float(feat.get("roc_60m", 0.0))

    # Hard 1H Macro Trend Penalty: never overrate dead-cat bounces against a >= 0.30% 1H trend
    counter_1h_trend = (side == "YES" and roc_60m <= -0.30) or (side == "NO" and roc_60m >= 0.30)
    if counter_1h_trend:
        p_true = min(p_true, 0.52)

    ask = float(kalshi_yes_ask if side == "YES" else kalshi_no_ask)
    # P0-11 fix: never fabricate ask = 0.50 on missing/empty/99c books (created fake +44c A+ setups)
    if ask <= 0.01 or ask >= 0.99:
        latency_ms = round((time.perf_counter() - t0) * 1000.0, 2)
        return {
            "action": "PASS",
            "allow": False,
            "side": side,
            "p_true": round(p_true, 4),
            "p_true_pct": round(p_true * 100.0, 1),
            "kalshi_ask": round(ask, 4),
            "edge_cents": 0.0,
            "confluence": {
                "ema9": feat["ema_ok"],
                "vwap": feat["vwap_ok"],
                "d3": feat["d3_ok"],
                "align": float(feat["align"]),
                "rvol": round(float(feat["rvol"]), 2),
                "p15_breakout": bool(feat["p15_breakout"]),
                "p15_high": feat.get("p15_high", 0.0),
                "p15_low": feat.get("p15_low", 0.0),
                "p15_pen_bps": feat.get("p15_pen_bps", 0.0),
                "p15_status": feat.get("p15_status", "INSIDE_RANGE"),
                "p15_opp_body_confirmed": bool(feat.get("p15_opp_body_confirmed", False)),
                "p15h_taps": int(feat.get("p15h_taps", 0)),
                "p15l_taps": int(feat.get("p15l_taps", 0)),
                "p15h_double_tap_break": bool(feat.get("p15h_double_tap_break", False)),
                "p15l_double_tap_break": bool(feat.get("p15l_double_tap_break", False)),
                "p15h_double_top_reject": bool(feat.get("p15h_double_top_reject", False)),
                "p15l_double_bottom_reject": bool(feat.get("p15l_double_bottom_reject", False)),
                "p15_last_touch": str(feat.get("p15_last_touch", "NONE")),
                "sigma_cushion": round(float(feat["sigma_cushion"]), 2),
                "roc_15m": round(roc_15m, 3),
                "roc_60m": round(roc_60m, 3),
            },
            "reason": f"Empirical15M Veto: Invalid/unavailable Kalshi ask ({ask*100:.0f}¢)",
            "latency_ms": latency_ms,
        }
    edge_cents = round((p_true - ask) * 100.0, 2)

    asset_u = str(asset or "BTC").upper()
    sec_elapsed = feat["sec_elapsed"]
    sec_left_f = feat["sec_left"]
    abs_d = feat["abs_delta_pct"]
    full_conf = bool(feat["ema_ok"] and feat["vwap_ok"] and feat["d3_ok"])
    p15_brk = bool(feat["p15_breakout"])
    rvol = float(feat["rvol"])
    align = float(feat["align"])
    sigma_c = float(feat["sigma_cushion"])

    allow = False
    reason = ""

    # ── Phase 0: Hard 1-Hour Macro Trend Alignment Veto ──
    if counter_1h_trend:
        reason = f"Empirical15M Veto: Counter-1H Trend Trap ({side} opposes 1H ROC {roc_60m:+.2f}%, 15m ROC {roc_15m:+.2f}%)"
    # ── Phase 1: Early Noise Trap (M00-M02: <180s elapsed) ──
    elif sec_elapsed < 120.0:
        reason = f"Empirical15M Veto: Early Noise Trap ({sec_elapsed:.0f}s < 180s, ~40% flip zone)"
    # ── Phase 1B: Early Surge Exception (M03-M04: 180s-300s elapsed) ──
    elif sec_elapsed < 300.0:
        if rvol >= 1.15 and align >= 3.0 and abs_d >= 0.08:
            allow = True
            reason = f"Empirical15M Early Surge ({sec_elapsed:.0f}s): RVOL {rvol:.1f}x + 1m/3m/5m aligned, P={p_true*100:.1f}% vs {ask*100:.0f}¢ ({edge_cents:+.1f}¢)"
        else:
            reason = f"Empirical15M Wait ({sec_elapsed:.0f}s): Needs RVOL>=1.15x + 1m/3m/5m aligned before M05"
    # ── Phase 2: Prime Confirmation Window (M05-M09: 300s-570s elapsed) ──
    elif sec_elapsed <= 570.0:
        if abs_d < 0.08 and not p15_brk:
            reason = f"Empirical15M Veto: Cushion too tight (|{abs_d:.3f}%| < 0.08% & no P15H/L breakout)"
        elif not (full_conf or p15_brk):
            reason = f"Empirical15M Veto: Confluence incomplete (EMA9={feat['ema_ok']}, VWAP={feat['vwap_ok']}, 3m={feat['d3_ok']}, P15={p15_brk})"
        elif ask > 0.85:
            reason = f"Empirical15M Veto: Ask too expensive ({ask*100:.0f}¢ > 85¢ cap for M05-M09)"
        elif edge_cents < min_edge_cents:
            reason = f"Empirical15M Veto: Sub-threshold edge (P={p_true*100:.1f}% vs Ask {ask*100:.0f}¢ = {edge_cents:+.1f}¢ < +{min_edge_cents:.1f}¢)"
        else:
            allow = True
            tag = "P15H/L Breakout" if p15_brk else "Full Confluence"
            reason = f"Empirical15M PRIME {side} ({tag}): P={p_true*100:.1f}% vs {ask*100:.0f}¢ (+{edge_cents:.1f}¢ edge, |d|={abs_d:.3f}%)"
    # ── Phase 3: Late Lock-In (M10-M13: 570s-780s elapsed, >=120s left) ──
    elif sec_left_f >= 120.0:
        if sigma_c >= 1.2 and edge_cents >= max(6.0, min_edge_cents):
            allow = True
            reason = f"Empirical15M LATE LOCK {side}: σ={sigma_c:.2f}, P={p_true*100:.1f}% vs {ask*100:.0f}¢ (+{edge_cents:.1f}¢)"
        else:
            reason = f"Empirical15M Late Veto: σ={sigma_c:.2f} or edge {edge_cents:+.1f}¢ insufficient (<120s-330s left)"
    else:
        reason = f"Empirical15M Veto: Final 2m expiry cutoff ({sec_left_f:.0f}s left)"

    latency_ms = round((time.perf_counter() - t0) * 1000.0, 2)
    return {
        "action": side if allow else "PASS",
        "allow": allow,
        "side": side,
        "p_true": round(p_true, 4),
        "p_true_pct": round(p_true * 100.0, 1),
        "kalshi_ask": round(ask, 4),
        "edge_cents": edge_cents,
        "confluence": {
            "ema9": feat["ema_ok"],
            "vwap": feat["vwap_ok"],
            "d3": feat["d3_ok"],
            "align": align,
            "rvol": round(rvol, 2),
            "p15_breakout": p15_brk,
            "p15_high": feat.get("p15_high", 0.0),
            "p15_low": feat.get("p15_low", 0.0),
            "p15_pen_bps": feat.get("p15_pen_bps", 0.0),
            "p15_status": feat.get("p15_status", "INSIDE_RANGE"),
            "p15_opp_body_confirmed": bool(feat.get("p15_opp_body_confirmed", False)),
            "p15h_taps": int(feat.get("p15h_taps", 0)),
            "p15l_taps": int(feat.get("p15l_taps", 0)),
            "p15h_double_tap_break": bool(feat.get("p15h_double_tap_break", False)),
            "p15l_double_tap_break": bool(feat.get("p15l_double_tap_break", False)),
            "p15h_double_top_reject": bool(feat.get("p15h_double_top_reject", False)),
            "p15l_double_bottom_reject": bool(feat.get("p15l_double_bottom_reject", False)),
            "p15_last_touch": str(feat.get("p15_last_touch", "NONE")),
            "abs_delta_pct": round(abs_d, 4),
            "sigma_cushion": round(sigma_c, 2),
            "roc_15m": round(roc_15m, 3),
            "roc_60m": round(roc_60m, 3),
        },
        "reason": reason,
        "latency_ms": latency_ms,
    }
