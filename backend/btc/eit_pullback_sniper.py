"""
EIT Pullback Sniper Mode Engine
-------------------------------
Provides intelligent lowest-entry stalking for Every-Interval Trading (EIT).
Rather than buying immediately at the opening 55s mark, this engine stalks the
contract for a dynamic (or user-configured) 3-7 minute window to capture the lowest
possible entry price as price pulls back into key indicator exhaustion and inflection
zones, falling back to a true EIT buy if the window concludes without a pullback.

Rules:
1. Locks in the Gemini/Council authoritative prediction (YES or NO) at T+55s.
2. Stalks the contract across an 8s-TTL 1m DataFrame + 15m indicator base.
3. Allows discounted entries down to $0.40 (bypassing the <45c side-flipper).
4. Enforces an Anti-Falling-Knife guard: waits while ask is actively dropping with accelerating
   adverse momentum until micro-inflection is confirmed.
5. Deadline Fallback: If stalking window expires without prior inflection, fires the AI's
   predicted side ONLY if ask is >= $0.45 (safe corridor). If ask decayed to sub-45¢, aborts.
"""

import time
import math
import logging
import threading
from typing import Dict, Any, Optional, Tuple

logger = logging.getLogger("EITPullbackSniper")

# Thread-safe registry for active stalking sessions:
# key: (user_id, asset, interval_id) -> session dict
_SNIPER_SESSIONS: Dict[Tuple[int, str, str], Dict[str, Any]] = {}
_SESSIONS_LOCK = threading.Lock()

# Public global telemetry snapshot for live dashboard HUD:
# key: (asset, interval_id) -> latest stalker stats
_LATEST_SNIPER_HUD: Dict[Tuple[str, str], Dict[str, Any]] = {}
_HUD_LOCK = threading.Lock()


def get_latest_sniper_hud(asset: str = "BTC", interval_id: str = "") -> Optional[Dict[str, Any]]:
    """Retrieve the latest live stalking HUD telemetry for an asset/interval."""
    with _HUD_LOCK:
        if interval_id:
            return _LATEST_SNIPER_HUD.get((str(asset).upper(), str(interval_id)))
        # If interval_id not passed, return the most recent active entry for this asset
        for (a, _iid), data in reversed(list(_LATEST_SNIPER_HUD.items())):
            if a == str(asset).upper():
                return data
        return None


def record_sniper_hud_telemetry(asset: str, interval_id: str, data: Dict[str, Any]) -> None:
    """Store latest HUD telemetry for dashboard display."""
    if isinstance(data, dict):
        # Attach high-precision timestamp and deadline epoch for smooth client countdown
        data["updated_at"] = time.time()
        rem = float(data.get("remaining_sec") or 0.0)
        data["deadline_ts"] = time.time() + rem if rem > 0 else time.time()
    with _HUD_LOCK:
        _LATEST_SNIPER_HUD[(str(asset).upper(), str(interval_id))] = data
        # Keep HUD cache pruned to 10 entries
        if len(_LATEST_SNIPER_HUD) > 10:
            oldest = list(_LATEST_SNIPER_HUD.keys())[0]
            del _LATEST_SNIPER_HUD[oldest]


def compute_dynamic_wait_seconds(df_ind_15m: Any, user_max_wait_minutes: int = 0) -> int:
    """
    Computes stalking window length in seconds.
    - If user_max_wait_minutes in 3..7: returns exact seconds (180s..420s).
    - If user_max_wait_minutes == 0 (AUTO): adapts dynamically between 180s and 420s
      based on 15m ATR percentile and volatility expansion.
    """
    if 3 <= int(user_max_wait_minutes) <= 7:
        return int(user_max_wait_minutes) * 60

    # AUTO Mode (3m - 7m Dynamic):
    # High volatility/expansion (ATR percentile >= 75% or vol_ratio >= 1.4) -> 180s (3m) fast window
    # Normal volatility (ATR percentile 35-74%) -> 300s (5m) balanced window
    # Low volatility compression / squeeze (ATR percentile < 35%) -> 420s (7m) extended patience
    try:
        if df_ind_15m is not None and len(df_ind_15m) >= 5:
            last = df_ind_15m.iloc[-1]
            atr_pct = float(last.get("atr_percentile", 50.0) or 50.0)
            vol_ratio = float(last.get("vol_ratio", 1.0) or 1.0)

            if atr_pct >= 75.0 or vol_ratio >= 1.4:
                return 180  # 3 minutes in fast trend/expansion
            elif atr_pct < 35.0 and vol_ratio < 0.9:
                return 420  # 7 minutes in tight compression / slow grind
            else:
                return 300  # 5 minutes standard baseline
    except Exception as e:
        logger.debug(f"[EIT Sniper] Volatility calc fallback: {e}")

    return 300  # Default 5 minutes


def get_or_create_sniper_session(
    user_id: int,
    interval_id: str,
    asset: str,
    target_side: str,
    initial_ask: float,
    initial_spot: float,
    sec_elapsed: float,
    df_ind_15m: Any,
    user_max_wait_minutes: int = 0,
) -> Dict[str, Any]:
    """Retrieve existing stalking session or initialize a new one at T+55s."""
    asset_u = str(asset).upper()
    sess_key = (int(user_id), asset_u, str(interval_id))
    with _SESSIONS_LOCK:
        sess = _SNIPER_SESSIONS.get(sess_key)
        if sess is not None:
            return sess

        # P0-16: Prune old intervals ONLY for this (user_id, asset) so BTC
        # never wipe each other's active stalking sessions every cycle.
        for k in list(_SNIPER_SESSIONS.keys()):
            if k[0] == int(user_id) and (
                (len(k) >= 3 and k[1] == asset_u and k[2] != str(interval_id))
                or (len(k) == 2 and _SNIPER_SESSIONS[k].get("asset") == asset_u and k[1] != str(interval_id))
            ):
                del _SNIPER_SESSIONS[k]

        wait_seconds = compute_dynamic_wait_seconds(df_ind_15m, user_max_wait_minutes)
        # Entry deadline is sec_elapsed (typically ~55s) + wait_seconds, clamped to max 600s
        deadline_sec = min(600.0, float(sec_elapsed) + float(wait_seconds))

        sess = {
            "user_id": int(user_id),
            "interval_id": str(interval_id),
            "asset": str(asset).upper(),
            "target_side": str(target_side).upper(),
            "initial_ask": float(initial_ask),
            "initial_spot": float(initial_spot),
            "min_seen_ask": float(initial_ask),
            "prev_ask": float(initial_ask),
            "start_sec_elapsed": float(sec_elapsed),
            "wait_seconds": int(wait_seconds),
            "deadline_sec": float(deadline_sec),
            "status": "STALKING",
            "ticks_seen": 0,
            "best_discount_cents": 0.0,
            "created_at": time.time(),
        }
        _SNIPER_SESSIONS[sess_key] = sess
        return sess


def evaluate_pullback_sniper_tick(
    user_id: int,
    interval_id: str,
    asset: str,
    target_side: str,
    current_ask: float,
    current_spot: float,
    strike: float,
    sec_elapsed: float,
    df_ind_1m: Any,
    df_ind_15m: Any,
    user_max_wait_minutes: int = 0,
) -> Dict[str, Any]:
    """
    Evaluates one 4s tick during the stalking window.
    Returns:
      {
        "action": "WAIT" | "FIRE_SNIPE" | "FIRE_DEADLINE" | "BLOCK_THESIS_BROKEN",
        "target_side": "YES" | "NO",
        "min_floor_dollars": 0.40,
        "sniper_score": int (0..100),
        "discount_cents": float,
        "reason": str,
        "telemetry": dict
      }
    """
    sess = get_or_create_sniper_session(
        user_id=user_id,
        interval_id=interval_id,
        asset=asset,
        target_side=target_side,
        initial_ask=current_ask,
        initial_spot=current_spot,
        sec_elapsed=sec_elapsed,
        df_ind_15m=df_ind_15m,
        user_max_wait_minutes=user_max_wait_minutes,
    )

    # Use locked target_side from session (NEVER flip AI direction)
    side = sess["target_side"]
    initial_ask = sess["initial_ask"]
    min_seen = min(sess["min_seen_ask"], current_ask)
    sess["min_seen_ask"] = min_seen
    prev_ask = sess["prev_ask"]
    sess["ticks_seen"] += 1

    discount_cents = round((initial_ask - current_ask) * 100.0, 1)
    sess["best_discount_cents"] = max(sess["best_discount_cents"], discount_cents)
    remaining_sec = max(0, int(sess["deadline_sec"] - sec_elapsed))

    # 1. HARD CEILING / FLOOR GUARDS
    # If ask > 70c, we never chase at the high end
    if current_ask > 0.70:
        telemetry = {
            "status": "WAITING_PRICE_HIGH",
            "side": side,
            "ask": current_ask,
            "initial_ask": initial_ask,
            "discount_cents": discount_cents,
            "remaining_sec": remaining_sec,
            "score": 0,
        }
        record_sniper_hud_telemetry(asset, interval_id, telemetry)
        sess["prev_ask"] = current_ask
        return {
            "action": "WAIT",
            "target_side": side,
            "min_floor_dollars": 0.40,
            "sniper_score": 0,
            "discount_cents": discount_cents,
            "reason": f"Ask {current_ask*100:.0f}¢ > 70¢ ceiling; waiting for pullback discount",
            "telemetry": telemetry,
        }

    # If ask < 40c, thesis has collapsed (broken knife) -> Block entry, NEVER flip
    if current_ask < 0.40:
        sess["status"] = "BLOCK_THESIS_BROKEN"
        telemetry = {
            "status": "BLOCK_THESIS_BROKEN",
            "side": side,
            "ask": current_ask,
            "initial_ask": initial_ask,
            "discount_cents": discount_cents,
            "remaining_sec": remaining_sec,
            "score": 0,
        }
        record_sniper_hud_telemetry(asset, interval_id, telemetry)
        sess["prev_ask"] = current_ask
        return {
            "action": "BLOCK_THESIS_BROKEN",
            "target_side": side,
            "min_floor_dollars": 0.40,
            "sniper_score": 0,
            "discount_cents": discount_cents,
            "reason": f"Contract ask collapsed to {current_ask*100:.0f}¢ (< 40¢ broken-knife floor); holding safe",
            "telemetry": telemetry,
        }

    # 2. CHECK DEADLINE EXPIRATION FALLBACK
    # If stalking window expired (or >= 600s):
    # Only fire true EIT fallback if current_ask >= 0.45 (safe corridor).
    # If current_ask has drifted below 0.45 (e.g. 0.40 - 0.44) without a technical inflection,
    # the contract is decaying / dying out-of-the-money — abort rather than forcing a low-winrate entry!
    if sec_elapsed >= sess["deadline_sec"] or sec_elapsed >= 600.0:
        if current_ask < 0.45:
            sess["status"] = "BLOCK_THESIS_BROKEN"
            telemetry = {
                "status": "BLOCK_THESIS_BROKEN",
                "side": side,
                "ask": current_ask,
                "initial_ask": initial_ask,
                "discount_cents": discount_cents,
                "remaining_sec": 0,
                "score": 0,
            }
            record_sniper_hud_telemetry(asset, interval_id, telemetry)
            sess["prev_ask"] = current_ask
            return {
                "action": "BLOCK_THESIS_BROKEN",
                "target_side": side,
                "min_floor_dollars": 0.40,
                "sniper_score": 0,
                "discount_cents": discount_cents,
                "reason": f"Stalking window expired ({sec_elapsed:.0f}s >= {sess['deadline_sec']:.0f}s) with ask at {current_ask*100:.0f}¢ (< 45¢ safe floor). Aborting to avoid dying contract.",
                "telemetry": telemetry,
            }

        sess["status"] = "TRIGGERED_DEADLINE"
        telemetry = {
            "status": "TRIGGERED_DEADLINE",
            "side": side,
            "ask": current_ask,
            "initial_ask": initial_ask,
            "discount_cents": discount_cents,
            "remaining_sec": 0,
            "score": 50,
        }
        record_sniper_hud_telemetry(asset, interval_id, telemetry)
        sess["prev_ask"] = current_ask
        return {
            "action": "FIRE_DEADLINE",
            "target_side": side,
            "min_floor_dollars": 0.40,
            "sniper_score": 50,
            "discount_cents": discount_cents,
            "reason": f"Stalking window expired ({sec_elapsed:.0f}s >= {sess['deadline_sec']:.0f}s). True-EIT fallback buy {side} @ {current_ask*100:.0f}¢",
            "telemetry": telemetry,
        }

    # 3. COMPUTE PULLBACK EXHAUSTION & INFLECTION SCORE (0 - 100)
    score = 0
    score_factors = []

    # Category 1: Ask Discount & Cup Inflection (Max 30 pts)
    bounce_off_low = round((current_ask - min_seen) * 100.0, 1)
    if discount_cents >= 10.0:
        score += 20
        score_factors.append(f"Deep discount -{discount_cents:.0f}¢")
    elif discount_cents >= 4.0:
        score += 15
        score_factors.append(f"Discount -{discount_cents:.0f}¢")
    elif 0.30 <= current_ask <= 0.48:
        score += 12
        score_factors.append(f"Value zone {current_ask*100:.0f}¢")

    # Bottom cup inflection: stopped falling and bounced +1c..+3c off low
    if 1.0 <= bounce_off_low <= 3.5:
        score += 10
        score_factors.append(f"Inflection +{bounce_off_low:.0f}¢ off low")
    elif bounce_off_low == 0.0 and discount_cents >= 6.0:
        # At absolute low; wait for first green tick unless structure is rock-solid
        pass

    # Extract 1m & 15m indicators
    c1m = df_ind_1m.iloc[-1] if (df_ind_1m is not None and len(df_ind_1m) > 0) else {}
    c1m_prev = df_ind_1m.iloc[-2] if (df_ind_1m is not None and len(df_ind_1m) > 1) else {}
    c15m = df_ind_15m.iloc[-1] if (df_ind_15m is not None and len(df_ind_15m) > 0) else {}

    rsi_1m = float(c1m.get("rsi") or c1m.get("rsi_1m") or 50.0)
    rsi_1m_prev = float(c1m_prev.get("rsi") or c1m_prev.get("rsi_1m") or rsi_1m)
    bb_pct_b_1m = float(c1m.get("bb_pct_b") or c1m.get("bb_percent_b") or 0.5)
    macd_hist_1m = float(c1m.get("macd_hist") or 0.0)
    macd_hist_prev = float(c1m_prev.get("macd_hist") or 0.0)
    roc_1m = float(c1m.get("roc_1m") or c1m.get("roc") or 0.0)

    # Category 2: 1m Oscillator Stretch & Curl (Max 25 pts)
    if side == "YES":
        # Bullish pullback bottom: oversold curling up
        if rsi_1m <= 38.0 and rsi_1m > rsi_1m_prev:
            score += 15
            score_factors.append(f"1m RSI {rsi_1m:.0f} curl up")
        elif rsi_1m <= 42.0:
            score += 8
            score_factors.append(f"1m RSI {rsi_1m:.0f} oversold")

        if bb_pct_b_1m <= 0.20 and bb_pct_b_1m >= float(c1m_prev.get("bb_pct_b") or 0.15):
            score += 10
            score_factors.append(f"BB %b {bb_pct_b_1m:.2f} reclaim")
        elif macd_hist_1m > macd_hist_prev and macd_hist_1m < 0:
            score += 5
            score_factors.append("MACD hist ticking up")
    else:  # side == "NO"
        # Bearish bounce top: overbought curling down
        if rsi_1m >= 62.0 and rsi_1m < rsi_1m_prev:
            score += 15
            score_factors.append(f"1m RSI {rsi_1m:.0f} roll down")
        elif rsi_1m >= 58.0:
            score += 8
            score_factors.append(f"1m RSI {rsi_1m:.0f} overbought")

        if bb_pct_b_1m >= 0.80 and bb_pct_b_1m <= float(c1m_prev.get("bb_pct_b") or 0.85):
            score += 10
            score_factors.append(f"BB %b {bb_pct_b_1m:.2f} rejection")
        elif macd_hist_1m < macd_hist_prev and macd_hist_1m > 0:
            score += 5
            score_factors.append("MACD hist ticking down")

    # Category 3: Structural Confluence Zone (Max 20 pts) — Asset-Scaled!
    vwap_1m = float(c1m.get("vwap") or c15m.get("vwap") or 0.0)
    ema9_15m = float(c15m.get("ema_9") or 0.0)
    ema21_15m = float(c15m.get("ema_21") or 0.0)
    asset_up = str(asset).upper()
    vwap_tol = max(0.25, current_spot * 0.00055) if current_spot > 0 else (25.0 if asset_up == "BTC" else 0.80)
    ema_tol = max(0.30, current_spot * 0.00065) if current_spot > 0 else (30.0 if asset_up == "BTC" else 0.95)

    if side == "YES":
        # Spot testing VWAP or EMA9/21 support from above
        if vwap_1m > 0 and abs(current_spot - vwap_1m) <= vwap_tol:
            score += 12
            score_factors.append("1m VWAP support test")
        elif ema9_15m > 0 and abs(current_spot - ema9_15m) <= ema_tol and current_spot >= ema21_15m:
            score += 10
            score_factors.append("15m EMA9 support test")
        elif current_spot >= strike:
            score += 8
            score_factors.append("Holding above strike")
    else:  # side == "NO"
        # Spot testing VWAP or EMA9/21 resistance from below
        if vwap_1m > 0 and abs(current_spot - vwap_1m) <= vwap_tol:
            score += 12
            score_factors.append("1m VWAP resistance test")
        elif ema9_15m > 0 and abs(current_spot - ema9_15m) <= ema_tol and current_spot <= ema21_15m:
            score += 10
            score_factors.append("15m EMA9 resistance test")
        elif current_spot <= strike:
            score += 8
            score_factors.append("Holding below strike")

    # Category 4: Wick Absorption, VSA & CVD Turn (Max 25 pts) — Asset-Scaled range floor!
    vsa_abs = float(c1m.get("vsa_absorption") or 1.0)
    sfp = float(c1m.get("sfp_score") or 0.0)
    c1m_open = float(c1m.get("open") or current_spot)
    c1m_high = float(c1m.get("high") or current_spot)
    c1m_low = float(c1m.get("low") or current_spot)
    min_rng = max(0.02, current_spot * 0.00002) if current_spot > 0 else (1.0 if asset_up == "BTC" else 0.03)
    c1m_range = max(min_rng, c1m_high - c1m_low)
    lower_wick = (min(c1m_open, current_spot) - c1m_low) / c1m_range
    upper_wick = (c1m_high - max(c1m_open, current_spot)) / c1m_range

    if side == "YES":
        if lower_wick >= 0.38:
            score += 15
            score_factors.append(f"1m Lower Wick {lower_wick*100:.0f}%")
        if vsa_abs >= 1.15:
            score += 5
            score_factors.append("VSA absorption")
        if sfp > 0:
            score += 5
            score_factors.append("Liquidity sweep")
    else:  # side == "NO"
        if upper_wick >= 0.38:
            score += 15
            score_factors.append(f"1m Upper Wick {upper_wick*100:.0f}%")
        if vsa_abs >= 1.15:
            score += 5
            score_factors.append("VSA supply test")
        if sfp < 0:
            score += 5
            score_factors.append("Liquidity sweep reject")

    # 4. ANTI-FALLING-KNIFE GUARD:
    # If the contract is actively falling right this tick (current_ask < prev_ask)
    # and 1m adverse rate of change is accelerating without an absorption wick, hold!
    is_actively_falling = (current_ask < prev_ask)
    is_knife = False
    if side == "YES" and is_actively_falling and roc_1m < -0.05 and lower_wick < 0.25:
        is_knife = True
    elif side == "NO" and is_actively_falling and roc_1m > 0.05 and upper_wick < 0.25:
        is_knife = True

    # 5. SUB-45c DISCOUNT MACRO STRUCTURE CHECK
    # If ask is in the deep discount zone ($0.30 - $0.44), make sure macro 15m structure didn't collapse
    is_macro_broken = False
    default_atr = max(1.5, current_spot * 0.0025) if current_spot > 0 else (120.0 if asset_up == "BTC" else 3.5)
    atr_15m = float(c15m.get("atr") or default_atr)
    delta_to_strike = current_spot - strike
    if current_ask < 0.45:
        if side == "YES" and delta_to_strike < -(1.25 * atr_15m) and ema9_15m < ema21_15m:
            is_macro_broken = True
        elif side == "NO" and delta_to_strike > (1.25 * atr_15m) and ema9_15m > ema21_15m:
            is_macro_broken = True

    telemetry = {
        "status": "STALKING",
        "side": side,
        "ask": current_ask,
        "initial_ask": initial_ask,
        "min_seen_ask": min_seen,
        "discount_cents": discount_cents,
        "remaining_sec": remaining_sec,
        "score": score,
        "factors": score_factors,
    }

    # EVALUATE TRIGGER THRESHOLD (Score >= 60 triggers snipe entry)
    trigger_threshold = 60
    # If discounted >= 12c, trigger slightly earlier (Score >= 50)
    if discount_cents >= 12.0:
        trigger_threshold = 50

    if is_macro_broken:
        sess["prev_ask"] = current_ask
        telemetry["status"] = "HOLD_MACRO_BROKEN"
        record_sniper_hud_telemetry(asset, interval_id, telemetry)
        return {
            "action": "WAIT",
            "target_side": side,
            "min_floor_dollars": 0.40,
            "sniper_score": score,
            "discount_cents": discount_cents,
            "reason": f"Ask {current_ask*100:.0f}¢ sub-45¢ discount but 15m macro structure broken (delta {delta_to_strike:.1f}); waiting for stabilization",
            "telemetry": telemetry,
        }

    if is_knife:
        sess["prev_ask"] = current_ask
        telemetry["status"] = "HOLD_FALLING_KNIFE"
        record_sniper_hud_telemetry(asset, interval_id, telemetry)
        return {
            "action": "WAIT",
            "target_side": side,
            "min_floor_dollars": 0.40,
            "sniper_score": score,
            "discount_cents": discount_cents,
            "reason": f"Anti-Falling-Knife Guard: Ask actively dipping ({current_ask*100:.0f}¢ < {prev_ask*100:.0f}¢, ROC {roc_1m:+.2f}%); waiting for bottom inflection tick",
            "telemetry": telemetry,
        }

    if score >= trigger_threshold and (discount_cents >= 3.0 or current_ask <= 0.50):
        sess["status"] = "TRIGGERED_SNIPE"
        telemetry["status"] = "TRIGGERED_SNIPE"
        record_sniper_hud_telemetry(asset, interval_id, telemetry)
        sess["prev_ask"] = current_ask
        factor_str = ", ".join(score_factors[:3])
        return {
            "action": "FIRE_SNIPE",
            "target_side": side,
            "min_floor_dollars": 0.40,
            "sniper_score": score,
            "discount_cents": discount_cents,
            "reason": f"🎯 EIT Pullback Snipe {side} @ {current_ask*100:.0f}¢ (-{discount_cents:.0f}¢ vs {initial_ask*100:.0f}¢ open | Score {score}/100: {factor_str})",
            "telemetry": telemetry,
        }

    sess["prev_ask"] = current_ask
    record_sniper_hud_telemetry(asset, interval_id, telemetry)
    return {
        "action": "WAIT",
        "target_side": side,
        "min_floor_dollars": 0.40,
        "sniper_score": score,
        "discount_cents": discount_cents,
        "reason": f"Stalking lowest entry on {side} (Ask {current_ask*100:.0f}¢, -{discount_cents:.0f}¢ vs {initial_ask*100:.0f}¢ open, Score {score}/{trigger_threshold}, {remaining_sec}s left)",
        "telemetry": telemetry,
    }
