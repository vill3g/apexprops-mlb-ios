"""
Gemini Decision 2 adapter (Dec 16).

Gemini Decision models do not generate text. They answer closed questions with probabilities via
POST /v1beta/decisions (key in the x-goog-api-key header). This module asks one yes/no question per
15m contract - "will this contract settle YES?" - and turns the probability into YES / NO / PASS with
the same entry-price corridor and EV margin used for EIT calls.

Selected per asset with model_choice "gemini-decision-2" (Model per asset). One call per contract,
cached. Every call is appended to data/gemini_decision_calls.jsonl so results can be compared later.
"""
import json
import logging
import math
import os
import random
import threading
import time
from pathlib import Path
from typing import Any, Dict, Optional

import requests

logger = logging.getLogger(__name__)

DECISION_MODEL_ID = os.getenv("GEMINI_DECISION_MODEL", "gemini-decision-2")
DECISIONS_URL = "https://generativelanguage.googleapis.com/v1beta/decisions"
EV_MARGIN = float(os.getenv("GEMINI_DECISION_EV_MARGIN", "0.0"))  # Dec 16: 0c - trade at fair value or better
# gemini-decision-vision: when on, also send the rendered chart PNG to the Decisions API as an image block
# ({"type":"image","data":<b64>,"mime_type":"image/png"} - the confirmed format). OFF by default.
def _env_flag(name: str, default: str = "0") -> bool:
    v = os.getenv(name)
    if v is None:
        try:
            from dotenv import dotenv_values
            v = dotenv_values(Path(__file__).resolve().parents[2] / ".env").get(name)
        except Exception:
            v = None
    return str(v if v is not None else default).strip().lower() in ("1", "true", "yes", "on")


VISION = _env_flag("GEMINI_DECISION_VISION", "0")
# remove-pass (user request): commit to the model's favoured side instead of PASS when no +EV corridor side qualifies.
# Price safety stays with the downstream entry corridor; set GEMINI_DECISION_NO_PASS=0 to restore the +EV-only PASS behaviour.
NO_PASS = _env_flag("GEMINI_DECISION_NO_PASS", "1")
LOG_PATH = Path(__file__).resolve().parents[1] / "data" / "gemini_decision_calls.jsonl"

_CACHE: Dict[tuple, Dict[str, Any]] = {}
_FAILED: Dict[tuple, float] = {}  # (asset, interval) -> time of last failed call
RETRY_AFTER_S = float(os.getenv("GEMINI_DECISION_RETRY_S", "300"))
MAX_ATTEMPTS = int(os.getenv("GEMINI_DECISION_MAX_ATTEMPTS", "2"))
_ATTEMPTS: Dict[tuple, int] = {}
_LOCK = threading.Lock()


def is_decision_model(model_choice: Any) -> bool:
    return str(model_choice or "").strip().lower().startswith("gemini-decision")


def _price(v: Any) -> float:
    try:
        f = float(v or 0.0)
    except (TypeError, ValueError):
        return 0.0
    return round(f / 100.0, 4) if f > 1.0 else f


def _col(df: Any, name: str, n: int = 1):
    try:
        if df is not None and name in df.columns:
            return [float(x) for x in df[name].tail(n).values]
    except Exception:
        pass
    return []


def _build_input(asset: str, spot: float, strike: float, sec_elapsed: float, yes_ask: float, no_ask: float, df: Any,
                 active_m: Optional[Dict[str, Any]] = None) -> str:
    a_up = str(asset or "BTC").upper().strip()
    sec_left = max(0.0, 900.0 - float(sec_elapsed or 0.0))
    mins_left = sec_left / 60.0
    delta_pct = (spot - strike) / strike * 100.0 if strike else 0.0
    lines = [
        f"Kalshi 15-minute {a_up} binary contract. Settles YES if CF Benchmarks spot 60s TWAP at expiry >= strike, otherwise NO.",
        f"Strike: {strike:.2f} | Spot: {spot:.2f} (Delta: {spot - strike:+.2f} / {delta_pct:+.3f}%; |delta|={'CONTESTED <0.04%' if abs(delta_pct) < 0.04 else 'CUSHION >=0.04%'}).",
        f"Time elapsed: {float(sec_elapsed or 0.0) / 60.0:.1f}m | Time left: {mins_left:.1f}m.",
    ]
    atr = _col(df, "atr")
    if atr and atr[-1] > 0:
        atr_cur = atr[-1]
        raw_atr_dist = (spot - strike) / atr_cur
        rem_sigma = atr_cur * math.sqrt(max(0.25, mins_left) / 15.0)
        z_rem = (spot - strike) / rem_sigma if rem_sigma > 0 else 0.0
        lines.append(f"15m ATR: {atr_cur:.2f} (Raw strike dist: {raw_atr_dist:+.2f} ATR | Time-scaled remaining z-score: {z_rem:+.2f} sigma).")
    for name, label in (("rsi", "RSI(14)"), ("ema_9", "EMA9"), ("ema_21", "EMA21"), ("bb_percent_b", "Bollinger %B"), ("adx", "ADX"), ("vwap", "Session VWAP")):
        v = _col(df, name)
        if v:
            if name == "vwap" and v[-1] > 0:
                lines.append(f"{label}: {v[-1]:.2f} (spot {(spot - v[-1]) / v[-1] * 100.0:+.3f}% vs VWAP)")
            else:
                lines.append(f"{label}: {v[-1]:.2f}")
    e9, e21 = _col(df, "ema_9"), _col(df, "ema_21")
    if e9 and e21 and e21[-1] > 0:
        ema_spr = (e9[-1] - e21[-1]) / e21[-1] * 100.0
        lines.append(f"15m Trend (EMA9 vs EMA21): {'BULLISH' if ema_spr > 0 else 'BEARISH'} ({ema_spr:+.3f}% spread).")
    # Prior 15m High/Low (P15H / P15L), 1H Box (H60 / L60), RVOL & P15 Bounce/Breakout State
    p15h, p15l, p15_range = 0.0, 0.0, 0.0
    h60, l60, range60, rvol = 0.0, 0.0, 0.0, 1.0
    try:
        from backend.btc.shadow_ai_engine import extract_p15_levels
        _p15 = extract_p15_levels(df, spot=spot)
        p15h = float(_p15.get("p15h") or 0.0)
        p15l = float(_p15.get("p15l") or 0.0)
        p15_range = float(_p15.get("p15_range") or max(0.0, p15h - p15l))
        h60 = float(_p15.get("h60") or p15h)
        l60 = float(_p15.get("l60") or p15l)
        range60 = float(_p15.get("range60") or max(0.0, h60 - l60))
        rvol = float(_p15.get("rvol") or 1.0)
    except Exception:
        hi_vals, lo_vals = _col(df, "high", 2), _col(df, "low", 2)
        if len(hi_vals) >= 2 and len(lo_vals) >= 2 and hi_vals[-2] > lo_vals[-2] > 0:
            p15h, p15l = hi_vals[-2], lo_vals[-2]
            p15_range = p15h - p15l
            h60, l60, range60 = p15h, p15l, p15_range
    # 1-minute micro-trajectory (momentum, intrabar curl/rollover, & P15 touch-bounce check)
    c1, h1, l1 = [], [], []
    try:
        from backend.engine.multi_asset_fetcher import fetch_asset_candles
        df1m = fetch_asset_candles(a_up, timeframe="1m", limit=12)
        if df1m is not None and not getattr(df1m, "empty", True) and len(df1m) >= 6:
            c1 = [float(x) for x in df1m["close"].tail(6).values]
            h1 = [float(x) for x in df1m["high"].tail(6).values]
            l1 = [float(x) for x in df1m["low"].tail(6).values]
            roc_1m = (c1[-1] - c1[-2]) / c1[-2] * 100.0 if c1[-2] else 0.0
            roc_5m = (c1[-1] - c1[-6]) / c1[-6] * 100.0 if c1[-6] else 0.0
            bars_1m = ", ".join(f"{l1[i]:.2f}-{h1[i]:.2f}->{c1[i]:.2f}" for i in range(len(c1)))
            lines.append(f"1m Micro Momentum: 1m ROC={roc_1m:+.3f}%, 5m ROC={roc_5m:+.3f}% | Last 6x1m (low-high->close): {bars_1m}")
            if "volume" in df1m.columns and len(df1m) >= 10:
                v1 = [float(x or 0.0) for x in df1m["volume"].values]
                v_base = sum(v1[:-3]) / max(1, len(v1) - 3)
                if v_base > 0:
                    v_recent = max(v1[-1], sum(v1[-3:]) / 3.0)
                    rvol = max(0.05, min(10.0, v_recent / v_base))
    except Exception:
        pass
    if p15h > p15l > 0 and p15_range > 0:
        p15_pos_pct = (spot - p15l) / p15_range * 100.0
        box60_pos_pct = (spot - l60) / range60 * 100.0 if range60 > 0 else p15_pos_pct
        dist_h_pct = (spot - p15h) / spot * 100.0 if spot > 0 else 0.0
        dist_l_pct = (spot - p15l) / spot * 100.0 if spot > 0 else 0.0
        rng_pos = "ABOVE_P15H" if spot > p15h else ("BELOW_P15L" if spot < p15l else "INSIDE_P15_RANGE")
        if float(sec_elapsed or 0.0) < 180.0:
            p15_state = "OPENING_SWEEP_WINDOW (<180s Judas-swing zone; P15 fake-breaks often snap back)"
        elif p15_pos_pct >= 85.0:
            p15_state = (
                "AT_P15H_CEILING_LOW_RVOL (RVOL <1.0x favors ping-pong bounce down / NO)"
                if rvol < 1.0 else
                ("AT_P15H_CEILING_HIGH_RVOL (RVOL >=1.3x favors breakout up / YES)" if rvol >= 1.3 else "AT_P15H_CEILING_NEUTRAL")
            )
        elif p15_pos_pct <= 15.0:
            p15_state = (
                "AT_P15L_FLOOR_LOW_RVOL (RVOL <1.0x favors ping-pong bounce up / YES)"
                if rvol < 1.0 else
                ("AT_P15L_FLOOR_HIGH_RVOL (RVOL >=1.3x favors breakdown / NO)" if rvol >= 1.3 else "AT_P15L_FLOOR_NEUTRAL")
            )
        else:
            p15_state = "MID_P15_RANGE"
        touch_events = []
        if h1 and max(h1) >= p15h and spot < p15h:
            touch_events.append("REJECTED_DOWN_OFF_P15H")
        if l1 and min(l1) <= p15l and spot > p15l:
            touch_events.append("BOUNCED_UP_OFF_P15L")
        touch_str = ", ".join(touch_events) if touch_events else "NONE"
        lines.append(
            f"Prior 15m Range: P15L={p15l:.2f}, P15H={p15h:.2f} -> Spot {rng_pos} "
            f"(pos={p15_pos_pct:.1f}%, dist P15L={dist_l_pct:+.3f}%, dist P15H={dist_h_pct:+.3f}%, RVOL={rvol:.2f}x) | "
            f"1H Box: L60={l60:.2f}, H60={h60:.2f} (pos={box60_pos_pct:.1f}%)."
        )
        lines.append(f"P15 Bounce/Break State: {p15_state} | Recent 6m P15 Touch: {touch_str}.")
    try:  # mr-features + asset-specific empirical exhaustion cliffs (BTC vs ETH)
        from backend.btc.shadow_ai_engine import mean_reversion_read
        mr = mean_reversion_read(df)
        body_cliff = 0.35 if a_up == "ETH" else 0.25
        ret_1h_cliff = 0.35 if a_up == "ETH" else 0.20
        if mr.get("body_pct") is not None:
            _b = float(mr["body_pct"])
            _b_tag = f" [EXHAUSTION >= {body_cliff:.2f}%]" if abs(_b) >= body_cliff else ""
            lines.append(f"Last closed 15m candle: {_b:+.3f}%{_b_tag} ({a_up} cliff +/-{body_cliff:.2f}%).")
        if mr.get("ret_1h_pct") is not None:
            _r1h = float(mr["ret_1h_pct"])
            _r_tag = f" [1H STRETCH >= {ret_1h_cliff:.2f}%]" if abs(_r1h) >= ret_1h_cliff else ""
            lines.append(f"1h move (4 closed 15m candles): {_r1h:+.3f}%{_r_tag} ({a_up} cliff +/-{ret_1h_cliff:.2f}%).")
    except Exception:
        pass
    try:  # live OKX perp orderflow, OI deltas & liquidations + ETH/BTC cross-asset divergence
        from backend.btc.shadow_ai_engine import _cross_asset_context
        _ca = _cross_asset_context(a_up)
        _okx = _ca.get("okx") or {}
        if _okx.get("valid"):
            oi15 = float(_okx.get("oi_delta_15m_pct", 0))
            oi_note = "fresh_trend_leverage" if oi15 >= 0.15 else ("unwind_exhaustion_fade" if oi15 <= -0.15 else "neutral_oi")
            lines.append(
                f"OKX Perp Flow: CVD={float(_okx.get('recent_cvd_imb', 0))*100:+.1f}%, "
                f"5m Taker={float(_okx.get('taker_5m_imb', 0))*100:+.1f}%, "
                f"Basis={float(_okx.get('basis_bps', 0)):+.1f}bps, "
                f"OI 5m={float(_okx.get('oi_delta_5m_pct', 0)):+.2f}% / 15m={oi15:+.2f}% ({oi_note}), "
                f"5m Liquidations={_okx.get('liq_dominant', 'BALANCED')} "
                f"(Long ${_okx.get('liq_long_5m_usd', 0):,.0f} vs Short ${_okx.get('liq_short_5m_usd', 0):,.0f})."
            )
        if _ca.get("eth_btc_spread_15m") is not None:
            spr = float(_ca["eth_btc_spread_15m"])
            decouple_note = " [ETH_DECOUPLING_LEAD]" if abs(spr) >= 0.15 else ""
            lines.append(
                f"Cross-Asset BTC/ETH: BTC 15m={float(_ca.get('btc_roc_cur', 0)):+.2f}%, "
                f"ETH 15m={float(_ca.get('eth_roc_cur', 0)):+.2f}% "
                f"(ETH-BTC spread {spr:+.2f}%{decouple_note}, {_ca['peer']} vs strike {float(_ca.get('peer_delta_pct') or 0):+.3f}%)."
            )
    except Exception:
        pass
    try:  # live Coinbase/Bitstamp spot 90s CVD
        from backend.btc.institutional_15m_alphas import get_live_cvd_metrics
        _scvd = get_live_cvd_metrics(a_up, window_sec=90.0)
        if _scvd.get("ready"):
            lines.append(
                f"Live Spot 90s CVD (Coinbase+Bitstamp): {float(_scvd.get('cvd_ratio', 0.0))*100:+.1f}% "
                f"({_scvd.get('trade_count', 0)} aggressive trades)."
            )
    except Exception:
        pass
    o, h, l, c = (_col(df, k, 6) for k in ("open", "high", "low", "close"))
    if c and len(o) == len(c) == len(h) == len(l):
        lines.append(f"Active 15m candle range: Open {o[-1]:.2f} | High {h[-1]:.2f} ({h[-1]-strike:+.2f} vs strike) | Low {l[-1]:.2f} ({l[-1]-strike:+.2f} vs strike) | Close {c[-1]:.2f}.")
        lines.append("Last 6x15m candles, oldest first (open/high/low/close):")
        for i in range(len(c)):
            lines.append(f"  {o[i]:.2f} / {h[i]:.2f} / {l[i]:.2f} / {c[i]:.2f}")
    return "\n".join(lines)


def _log(row: Dict[str, Any]) -> None:
    try:
        LOG_PATH.parent.mkdir(parents=True, exist_ok=True)
        with open(LOG_PATH, "a", encoding="utf-8") as f:
            f.write(json.dumps(row, default=str) + "\n")
    except Exception as e:
        logger.debug(f"[GeminiDecision] log note: {e}")


def _call(text: str, asset: str, image_b64: Optional[str] = None) -> Optional[Dict[str, Any]]:
    from backend.btc.gemini_15m_gate import _load_env_gemini_keys
    keys = _load_env_gemini_keys()
    if not keys:
        return None
    start = random.randrange(len(keys))
    _input = text
    if image_b64:
        _input = [
            {"type": "text", "text": text + "\nA rendered chart image is attached."},
            {"type": "image", "data": image_b64, "mime_type": "image/png"},
        ]
    body = {
        "model": DECISION_MODEL_ID,
        "input": _input,
        "questions": {
            "settles_yes": {
                "type": "noul",
                "instructions": (
                    f"Estimate the calibrated probability that this 15-minute {asset} Kalshi contract settles YES "
                    f"(60s CF Benchmarks spot TWAP at expiry >= strike). Weigh in priority order: "
                    f"(1) Time-scaled Brownian strike cushion (z-score) vs minutes remaining, "
                    f"(2) Primary 15m trend alignment (EMA9 vs EMA21 and Session VWAP — avoid predicting counter-trend reversals unless backed by strong 1m momentum/CVD divergence or extreme exhaustion), "
                    f"(3) Live Spot 90s CVD (Coinbase+Bitstamp) & 1m micro-trajectory vs P15H/P15L bounce/breakout state (RVOL <1.0x favors range bounce; RVOL >=1.3x favors breakout), and "
                    f"(4) OKX perp OI/taker flow & ETH-BTC cross-asset lead."
                ),
                "criteria": {
                    "true_description": (
                        f"{asset} finishes at or above the strike at expiry: positive time-scaled strike cushion, "
                        f"EMA9 > EMA21 & spot holding above VWAP, positive Spot 90s CVD / rising 1m closes, "
                        f"or confirmed P15L bounce / high-RVOL P15H breakout."
                    ),
                    "false_description": (
                        f"{asset} finishes below the strike at expiry: negative time-scaled strike cushion, "
                        f"EMA9 < EMA21 & spot capped below VWAP, negative Spot 90s CVD / falling 1m closes, "
                        f"or confirmed P15H rejection / high-RVOL P15L breakdown."
                    ),
                },
            }
        },
    }
    for i in range(len(keys)):
        k = keys[(start + i) % len(keys)]
        try:
            r = requests.post(DECISIONS_URL, headers={"x-goog-api-key": k, "Content-Type": "application/json"}, json=body, timeout=6)
        except Exception as e:
            logger.warning(f"[GeminiDecision] key #{(start + i) % len(keys) + 1} request error: {type(e).__name__}")
            continue
        if r.status_code == 200:
            a = ((r.json() or {}).get("answers") or {}).get("settles_yes") or {}
            if a.get("noul") is not None:
                return {"p_yes": float(a["noul"]), "confidence": float(a.get("confidence") or 0.0)}
            return None
        logger.warning(f"[GeminiDecision] key #{(start + i) % len(keys) + 1} HTTP {r.status_code}")
        if r.status_code not in (429, 500, 503):
            continue
    return None


def get_decision(asset: str, interval_id: str, strike: float, spot: float, sec_elapsed: float,
                 active_m: Optional[Dict[str, Any]], df_ind: Any) -> Optional[Dict[str, Any]]:
    """Cached per (asset, interval). Returns a master-decision dict, or None if the call failed."""
    a = str(asset or "BTC").upper()
    key = (a, str(interval_id))
    with _LOCK:
        if key in _CACHE:
            _cached_out = _CACHE[key]
            if _cached_out.get("direction") in ("YES", "NO") or (time.time() - float(_cached_out.get("timestamp") or 0)) < 30.0:
                return _cached_out
        # Cap API calls per contract: at most MAX_ATTEMPTS, spaced RETRY_AFTER_S apart after a failure.
        if _ATTEMPTS.get(key, 0) >= MAX_ATTEMPTS:
            return None
        if key in _FAILED and time.time() - _FAILED[key] < RETRY_AFTER_S:
            return None
    spot_f, strike_f = float(spot or 0.0), float(strike or 0.0)
    m = active_m or {}
    if strike_f <= 0:
        strike_f = float(m.get("strike") or m.get("floor_strike") or 0.0)
    y_ask, n_ask = _price(m.get("yes_ask")), _price(m.get("no_ask"))
    if spot_f <= 0 or strike_f <= 0:
        return None
    with _LOCK:
        _ATTEMPTS[key] = _ATTEMPTS.get(key, 0) + 1
        if len(_ATTEMPTS) > 1000:
            _ATTEMPTS.clear()
            _FAILED.clear()
    _img_b64 = None
    if VISION:
        try:
            from backend.btc.live_chart_vision import render_live_multi_layer_chart_canvas
            _canvas = render_live_multi_layer_chart_canvas(a, str(interval_id), df_ind, spot_f, strike_f, sec_elapsed=float(sec_elapsed or 0.0))
            _img_b64 = (_canvas or {}).get("base64_png") or None
        except Exception as _ve:
            logger.debug(f"[GeminiDecision] chart render note: {_ve}")
    t0 = time.time()
    res = _call(_build_input(a, spot_f, strike_f, sec_elapsed, y_ask, n_ask, df_ind, active_m=m), a, image_b64=_img_b64)
    latency = time.time() - t0
    if not res:
        with _LOCK:
            _FAILED[key] = time.time()
        return None
    raw_p_yes = max(0.0, min(1.0, res["p_yes"]))
    # Gentle un-anchored calibration (quotes omitted from prompt so probability stays independent)
    p_yes = round(0.5 + (raw_p_yes - 0.5) * 0.92, 4) if 0.35 < raw_p_yes < 0.65 else raw_p_yes
    try:
        from backend.btc.no_blocks import price_limits
        lo, hi = price_limits()
    except Exception:
        lo, hi = 0.40, 0.60
    # Best-+EV corridor selection: pick whichever side inside [lo, hi] has highest positive EV (>= +3c).
    # When the raw >50% side is overpriced (-EV) and the opposite side in [lo, hi] is +EV, take the +EV side.
    min_ev = max(EV_MARGIN, 0.03)
    candidates = []
    if y_ask > 0 and lo <= y_ask <= hi and (p_yes - y_ask) >= min_ev:
        candidates.append((p_yes - y_ask, "YES", p_yes, y_ask))
    if n_ask > 0 and lo <= n_ask <= hi and ((1.0 - p_yes) - n_ask) >= min_ev:
        candidates.append(((1.0 - p_yes) - n_ask, "NO", 1.0 - p_yes, n_ask))
    if candidates:
        candidates.sort(reverse=True)
        _, side, p_side, ask = candidates[0]
        direction = side
        ev_cents = round((p_side - ask) * 100.0, 1)
    elif y_ask <= 0 and n_ask <= 0:
        side = "YES" if p_yes >= 0.5 else "NO"
        p_side = p_yes if side == "YES" else 1.0 - p_yes
        ask = 0.0
        direction = side
        ev_cents = 0.0
    else:
        side = "YES" if p_yes >= 0.5 else "NO"
        p_side = p_yes if side == "YES" else 1.0 - p_yes
        ask = y_ask if side == "YES" else n_ask
        ev_cents = round((p_side - ask) * 100.0, 1) if ask > 0 else 0.0
        # remove-pass: always commit to the favoured side; the downstream corridor still enforces the price window.
        direction = side if NO_PASS else "PASS"
    why = f"model {p_side*100:.1f}% {side} vs ask ${ask:.2f} (EV {ev_cents:+.1f}c)"
    out = {
        "direction": direction,
        "decision": "APPROVE" if direction in ("YES", "NO") else "PASS",
        "confidence": round(p_side * 100.0, 1),
        "tier": 1 if direction in ("YES", "NO") else 2,
        "reason": f"[Gemini Decision 2] {why}",
        "playbook": "GEMINI_DECISION",
        "model": DECISION_MODEL_ID,
        "lead_model": DECISION_MODEL_ID,
        "challenger_model": DECISION_MODEL_ID,
        "fallback": False,
        "agent_override": False,
        "latency_s": round(latency, 3),
        "timestamp": time.time(),
        "decision_p_yes": round(p_yes, 4),
        "decision_confidence": round(res["confidence"], 4),
    }
    with _LOCK:
        _CACHE[key] = out
        if len(_CACHE) > 500:
            for k in list(_CACHE.keys())[:250]:
                _CACHE.pop(k, None)
    _log({"ts": out["timestamp"], "asset": a, "interval_id": interval_id, "ticker": m.get("ticker"),
          "spot": spot_f, "strike": strike_f, "sec_elapsed": sec_elapsed, "yes_ask": y_ask, "no_ask": n_ask,
          "p_yes": p_yes, "confidence": res["confidence"], "side": side, "direction": direction,
          "ev_cents": ev_cents, "vision": bool(_img_b64), "latency_s": latency})
    logger.info(f"[GeminiDecision] {a} {interval_id}: p_yes={p_yes:.3f} -> {direction} ({why}) in {latency*1000:.0f}ms")
    return out
