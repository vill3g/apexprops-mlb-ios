"""
Claude Haiku 5.5 Sentinel - Real-Time Mid-Interval Radar & Dynamic Corridor Re-Entry Gate.
Monitors price action, order flow, and corridor entry points ($0.45 – $0.70) during 15-minute intervals.
Allows widening Gemini's trade window safely beyond the opening 65s-120s window up to minute 10 (600s).
"""

import json
import logging
import os
import re
import time
from typing import Any, Dict, Optional
import requests

logger = logging.getLogger(__name__)

ANTHROPIC_API_URL = "https://api.anthropic.com/v1/messages"
ANTHROPIC_VERSION = "2023-06-01"
HAIKU_MODEL = "claude-haiku-5-5"

# Throttle sentinel calls per interval
_SENTINEL_CACHE: Dict[str, Dict[str, Any]] = {}
_LAST_CALL_TS: Dict[str, float] = {}
_CALL_INTERVAL_SEC = 20.0  # Min seconds between Claude Haiku calls for the same contract


def get_anthropic_api_key() -> str:
    """Retrieve Anthropic API key from environment or .env."""
    key = os.environ.get("ANTHROPIC_API_KEY", "").strip()
    if not key:
        try:
            from dotenv import load_dotenv
            env_path = os.path.join(os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))), ".env")
            if os.path.exists(env_path):
                load_dotenv(env_path, override=True)
                key = os.environ.get("ANTHROPIC_API_KEY", "").strip()
        except Exception:
            pass
    return key


def evaluate_sentinel_reentry(
    asset: str,
    interval_id: str,
    strike: float,
    spot: float,
    sec_elapsed: float,
    active_m: Dict[str, Any],
    df_ind: Any,
    candidate_side: str,
    candidate_ask: float,
    corridor_floor: float = 0.45,
    corridor_ceiling: float = 0.70,
) -> Dict[str, Any]:
    """
    Evaluates whether a contract that was outside the corridor at open (or waiting on confirmation)
    has entered the $0.45 - $0.70 corridor with physical trend confirmation.
    """
    t0 = time.time()
    side_u = candidate_side.upper().strip()
    cache_key = f"{asset}_{interval_id}_{side_u}"

    # Pre-check: Contract price MUST be inside the corridor [0.45, 0.70]
    if candidate_ask < corridor_floor or candidate_ask > corridor_ceiling:
        return {
            "approved": False,
            "action": "WAIT",
            "direction": "WAIT",
            "confidence": 50.0,
            "reason": f"Contract ask ${candidate_ask:.2f} outside corridor [${corridor_floor:.2f}, ${corridor_ceiling:.2f}]",
            "latency_s": 0.0,
            "model": HAIKU_MODEL,
        }

    # Pre-check: Elapsed time window check (between 110s and 600s / 10m)
    if sec_elapsed < 110.0 or sec_elapsed > 600.0:
        return {
            "approved": False,
            "action": "WAIT",
            "direction": "WAIT",
            "confidence": 50.0,
            "reason": f"Outside sentinel monitoring window ({sec_elapsed:.0f}s elapsed, valid: 110s - 600s)",
            "latency_s": 0.0,
            "model": HAIKU_MODEL,
        }

    # Throttle: Check if we recently evaluated this interval
    last_ts = _LAST_CALL_TS.get(cache_key, 0.0)
    if (t0 - last_ts) < _CALL_INTERVAL_SEC and cache_key in _SENTINEL_CACHE:
        return _SENTINEL_CACHE[cache_key]

    api_key = get_anthropic_api_key()
    if not api_key:
        return _local_sentinel_heuristic(
            asset, interval_id, strike, spot, sec_elapsed, active_m, df_ind, side_u, candidate_ask
        )

    # Gather indicators
    c_last = df_ind.iloc[-1] if df_ind is not None and len(df_ind) > 0 else {}
    c_open = float(c_last.get("open", spot))
    c_high = float(c_last.get("high", spot))
    c_low = float(c_last.get("low", spot))
    c_close = float(spot)
    ema9 = float(c_last.get("ema_9", c_close))
    ema21 = float(c_last.get("ema_21", c_close))
    vwap = float(c_last.get("vwap", 0.0))
    rsi = float(c_last.get("rsi", 50.0))
    cvd = float(c_last.get("cvd_value", 0.0))
    c_range = max(1.0, c_high - c_low)
    up_wick_pct = round(((c_high - max(c_open, c_close)) / c_range) * 100, 1)
    dn_wick_pct = round(((min(c_open, c_close) - c_low) / c_range) * 100, 1)
    delta_strike = round(c_close - strike, 2)
    sec_left = max(0, int(900 - sec_elapsed))

    yes_ask = float(active_m.get("yes_ask", 0.0) or 0.0)
    yes_bid = float(active_m.get("yes_bid", 0.0) or 0.0)
    no_ask = float(active_m.get("no_ask", 0.0) or (1.0 - yes_bid if yes_bid > 0 else 0.0))
    no_bid = float(active_m.get("no_bid", 0.0) or (1.0 - yes_ask if yes_ask > 0 else 0.0))

    system_msg = (
        "You are Claude Haiku 5.5, a quantitative telemetry analyzer and real-time sentinel radar. "
        "You evaluate technical indicators, orderbook pricing, and corridor validity for 15-minute intervals. "
        "You output strictly JSON."
    )

    user_msg = f"""Analyze this technical telemetry for mid-interval corridor entry:
- Asset: {asset} | Ticker: {interval_id}
- Time Elapsed: {sec_elapsed:.0f}s | Time Left: {sec_left}s
- Spot Price: ${c_close:,.2f} | Strike: ${strike:,.2f} | Delta (Spot - Strike): ${delta_strike:+,.2f}
- Candidate Side: {side_u} | Ask Price: ${candidate_ask:.2f} (Corridor [${corridor_floor:.2f}, ${corridor_ceiling:.2f}])
- Orderbook: YES {yes_bid:.2f}/{yes_ask:.2f} | NO {no_bid:.2f}/{no_ask:.2f}
- Trend Indicators: EMA9=${ema9:,.2f}, EMA21=${ema21:,.2f} (EMA9 > EMA21: {ema9 > ema21})
- VWAP: ${vwap:,.2f} (Spot >= VWAP: {c_close >= vwap}) | RSI: {rsi:.1f} | CVD: {cvd:+.0f}
- Candle Wicks: Upper Wick {up_wick_pct}%, Lower Wick {dn_wick_pct}%

Does the telemetry support executing BUY {side_u} right now within the [${corridor_floor:.2f}, ${corridor_ceiling:.2f}] corridor?
Respond ONLY with a valid JSON object matching this schema:
{{"approved": true, "action": "ENTER_{side_u}", "confidence": 65, "reason": "<concise reason>"}}
"""

    # ?? HARD VETO: COMPRESSION DEADZONE CONTINUATION GUARD ??
    comp_zone = 60.0
    if side_u == "YES" and delta_strike < 0 and abs(delta_strike) <= comp_zone and cvd < 0:
        return {
            "approved": False,
            "action": "ENTER_NO",
            "direction": "NO",
            "confidence": 75.0,
            "reason": f"Hard Veto: Spot - trapped below strike in compression zone with negative CVD ({cvd:+.0f}). Momentum continuation mandates NO.",
            "model": "rule_guard",
            "latency_s": 0.0,
        }
    if side_u == "NO" and delta_strike > 0 and abs(delta_strike) <= comp_zone and cvd > 0:
        return {
            "approved": False,
            "action": "ENTER_YES",
            "direction": "YES",
            "confidence": 75.0,
            "reason": f"Hard Veto: Spot + above strike in compression zone with positive CVD ({cvd:+.0f}). Momentum expansion mandates YES.",
            "model": "rule_guard",
            "latency_s": 0.0,
        }

    headers = {
        "x-api-key": api_key,
        "anthropic-version": ANTHROPIC_VERSION,
        "content-type": "application/json",
    }
    payload = {
        "model": HAIKU_MODEL,
        "max_tokens": 250,
        "thinking": {"type": "disabled"},
        "system": system_msg,
        "messages": [{"role": "user", "content": user_msg}],
    }

    try:
        resp = requests.post(ANTHROPIC_API_URL, headers=headers, json=payload, timeout=5.0)
        latency = round(time.time() - t0, 3)
        if resp.status_code == 200:
            data = resp.json()
            content_list = data.get("content", [])
            raw_text = "".join(b.get("text", "") for b in content_list if b.get("type") == "text").strip()
            if raw_text.startswith("```"):
                lines = raw_text.splitlines()
                raw_text = "\n".join(lines[1:-1] if lines[-1].startswith("```") else lines[1:])
            # Extract JSON block if surrounded by prose
            json_match = re.search(r"\{.*\}", raw_text, re.DOTALL)
            if json_match:
                raw_text = json_match.group(0)
            res = json.loads(raw_text)
            approved = bool(res.get("approved", False))
            action = str(res.get("action", "WAIT")).upper()
            conf = float(res.get("confidence", 50.0))
            reason = str(res.get("reason", "Haiku sentinel evaluated"))
            direction = "YES" if action == "ENTER_YES" else ("NO" if action == "ENTER_NO" else "WAIT")

            output = {
                "approved": approved,
                "action": action,
                "direction": direction,
                "confidence": conf,
                "reason": reason,
                "latency_s": latency,
                "model": HAIKU_MODEL,
            }
            _LAST_CALL_TS[cache_key] = t0
            _SENTINEL_CACHE[cache_key] = output
            logger.info(
                f"[Haiku Sentinel] {asset} {interval_id} {action} (approved={approved}, conf={conf:.0f}%, "
                f"ask=${candidate_ask:.2f}, {latency}s): {reason}"
            )
            return output
        else:
            logger.warning(f"[Haiku Sentinel] API error {resp.status_code}: {resp.text[:200]}")
    except Exception as e:
        logger.error(f"[Haiku Sentinel] Invocation exception: {e}")

    # Fallback heuristic if API failed
    return _local_sentinel_heuristic(
        asset, interval_id, strike, spot, sec_elapsed, active_m, df_ind, side_u, candidate_ask
    )


def _local_sentinel_heuristic(
    asset: str,
    interval_id: str,
    strike: float,
    spot: float,
    sec_elapsed: float,
    active_m: Dict[str, Any],
    df_ind: Any,
    candidate_side: str,
    candidate_ask: float,
) -> Dict[str, Any]:
    """Fast local fallback if API is unreachable."""
    c_last = df_ind.iloc[-1] if df_ind is not None and len(df_ind) > 0 else {}
    c_close = float(spot)
    ema9 = float(c_last.get("ema_9", c_close))
    ema21 = float(c_last.get("ema_21", c_close))
    vwap = float(c_last.get("vwap", 0.0))
    side_u = candidate_side.upper().strip()

    is_bull = (ema9 >= ema21) and (vwap == 0.0 or c_close >= vwap)
    is_bear = (ema9 <= ema21) and (vwap == 0.0 or c_close <= vwap)

    if side_u == "YES" and (is_bull or c_close >= strike):
        return {
            "approved": True,
            "action": "ENTER_YES",
            "direction": "YES",
            "confidence": 65.0,
            "reason": f"Local Sentinel: Spot ${c_close:.2f} confirms bull trend/recovery above strike ${strike:.2f}",
            "latency_s": 0.0,
            "model": "haiku_local_fallback",
        }
    elif side_u == "NO" and (is_bear or c_close <= strike):
        return {
            "approved": True,
            "action": "ENTER_NO",
            "direction": "NO",
            "confidence": 65.0,
            "reason": f"Local Sentinel: Spot ${c_close:.2f} confirms bear trend/rejection below strike ${strike:.2f}",
            "latency_s": 0.0,
            "model": "haiku_local_fallback",
        }

    return {
        "approved": False,
        "action": "WAIT",
        "direction": "WAIT",
        "confidence": 50.0,
        "reason": f"Local Sentinel: Spot ${c_close:.2f} does not align with {side_u}",
        "latency_s": 0.0,
        "model": "haiku_local_fallback",
    }
