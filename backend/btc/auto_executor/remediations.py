import json
import logging
import math
import threading
import time
from typing import Any, Dict, Optional, Tuple

from backend.btc.fees import net_pnl

try:
    from backend.btc.kalshi_trader import PAPER_LATENCY_TAX_DOLLARS
except Exception:
    PAPER_LATENCY_TAX_DOLLARS = 0.01

logger = logging.getLogger("Remediations")


def is_net_profitable_exit(
    entry_price: float,
    exit_bid: float,
    count: float = 1.0,
    latency_tax_dollars: float = PAPER_LATENCY_TAX_DOLLARS,
) -> bool:
    """Return True iff closing at exit_bid (after latency tax and Kalshi taker fees) nets > $0.00."""
    if entry_price <= 0.0 or exit_bid <= entry_price or exit_bid < 0.05:
        return False
    cnt = max(1.0, float(count or 1.0))
    tax = max(0.0, float(latency_tax_dollars or 0.0))
    eff_exit = round(max(0.01, float(exit_bid) - tax), 4)
    if eff_exit <= entry_price:
        return False
    return net_pnl(entry_price, eff_exit, cnt) > 0.0


def get_min_profitable_bid(
    entry_price: float,
    count: float = 1.0,
    latency_tax_dollars: float = PAPER_LATENCY_TAX_DOLLARS,
) -> float:
    """Lowest whole-cent bid above entry_price whose post-fee, post-latency-tax net_pnl is strictly positive."""
    if entry_price <= 0.0:
        return 1.0
    start_cents = int(math.floor(round(entry_price * 100.0, 6))) + 1
    for cents in range(max(5, start_cents), 100):
        cand = round(cents / 100.0, 2)
        if is_net_profitable_exit(entry_price, cand, count=count, latency_tax_dollars=latency_tax_dollars):
            return cand
    return 1.0

def _resolve_trade_side(trade: Optional[dict]) -> Tuple[bool, str]:
    """Return (is_yes, canonical_side) honoring explicit purchased side before direction."""
    t = trade or {}
    side = str(t.get("side") or "").upper().strip()
    if side in ("YES", "NO"):
        return (side == "YES"), side
    direction = str(t.get("direction") or "").upper().strip()
    if direction in ("ABOVE", "YES", "BELOW", "NO"):
        is_yes = direction in ("ABOVE", "YES")
        return is_yes, ("YES" if is_yes else "NO")
    return True, "YES"


# Remediation 2: Exit Discipline with Pre-Settlement Expiration Guard
def evaluate_exit_discipline(
    trade: dict,
    current_bid: float,
    spot_price: float,
    strike_price: float,
    seconds_left: int,
    asset: Optional[str] = None,
    cushion_threshold: Optional[float] = None,
    disaster_threshold: Optional[float] = None,
) -> dict:
    entry_price = float(trade.get("entry_price", 0.50))
    is_yes, _ = _resolve_trade_side(trade)

    # Multi-asset resolution: explicit asset parameter takes highest priority,
    # followed by ticker pattern matching, then trade dict asset field.
    raw_ticker = str(trade.get("ticker") or trade.get("market_ticker") or trade.get("symbol") or "").upper()
    raw_trade_asset = str(trade.get("asset") or "").upper().strip()

    if asset and str(asset).strip():
        candidate = str(asset).upper().strip()
        if "ETH" in candidate:
            asset_norm = "ETH"
        elif "BTC" in candidate or "XBT" in candidate:
            asset_norm = "BTC"
        else:
            asset_norm = candidate
    elif "ETH" in raw_ticker:
        asset_norm = "ETH"
    elif "BTC" in raw_ticker or "XBT" in raw_ticker:
        asset_norm = "BTC"
    elif raw_trade_asset and raw_trade_asset not in ["CRYPTO", "NONE", ""]:
        asset_norm = "ETH" if "ETH" in raw_trade_asset else ("BTC" if ("BTC" in raw_trade_asset or "XBT" in raw_trade_asset) else raw_trade_asset)
    else:
        asset_norm = "BTC"

    # Asset-calibrated cushions (relative ~0.04% cushion / ~0.09% disaster across BTC & ETH)
    ASSET_CUSHIONS = {
        "BTC": 35.00,
        "ETH": 0.75,
    }
    ASSET_DISASTERS = {
        "BTC": 75.00,
        "ETH": 1.65,
    }

    # Respect explicitly passed or trade-specified thresholds without parameter shadowing
    eff_cushion = cushion_threshold if cushion_threshold is not None else float(trade.get("cushion_threshold") or ASSET_CUSHIONS.get(asset_norm, 35.00))
    eff_disaster = disaster_threshold if disaster_threshold is not None else float(trade.get("disaster_threshold") or ASSET_DISASTERS.get(asset_norm, 75.00))

    # 1. High Conviction Hold & Deep ITM Runner: If contract is deeply in the money (bid >= 80c)
    if current_bid >= 0.80:
        if float(trade.get("count", 1)) > 1 and not trade.get("scalp_locked"):
            return {
                "should_close": True,
                "is_scalp_lock": True,
                "reason": "SCALP_LOCK_FREE_ROLL",
                "exit_price": current_bid
            }
        return {
            "should_close": False,
            "reason": "HIGH_CONVICTION_HOLD_TO_SETTLEMENT",
            "exit_price": current_bid
        }

    # Measure spot distance to strike
    spot_cushion = (spot_price - strike_price) if is_yes else (strike_price - spot_price)
    spot_deficit = -spot_cushion

    # 2. Pre-Settlement Expiration Guard (T-90s to T-15s before expiry)
    # Prevents holding dangerous coin-flips into a 0c settlement wipeout
    if 15 <= seconds_left <= 90:
        if current_bid > 0.05 and (current_bid < 0.70 or spot_cushion < eff_cushion):
            return {
                "should_close": True,
                "reason": f"PRE_SETTLEMENT_SALVAGE_GUARD (T-{seconds_left}s bid ${current_bid:.2f}, cushion ${spot_cushion:.1f}, {asset_norm})",
                "exit_price": current_bid
            }

    # 3. Structural Mid-Interval Invalidation
    if spot_deficit > eff_disaster and seconds_left > 180:
        return {
            "should_close": True,
            "reason": f"STRUCTURAL_SPOT_INVALIDATION ({asset_norm} deficit ${spot_deficit:.2f} > ${eff_disaster:.2f})",
            "exit_price": current_bid
        }

    return {"should_close": False, "reason": "HOLD_TO_SETTLEMENT", "exit_price": current_bid}

# Remediation 3
def is_reentry_permitted(user_history: list, current_ticker: str, last_exit_reason: str, seconds_left: int) -> bool:
    if "STOP_LOSS" in str(last_exit_reason).upper() or "INVALIDATION" in str(last_exit_reason).upper():
        logger.info(f"[ReEntry Guard] Blocked: Re-entry after stop loss prohibited on {current_ticker}.")
        return False
        
    if seconds_left < 120:
        return False
        
    return True

# Remediation 4
def calculate_anti_whipsaw_trailing_stop(
    entry_price: float,
    max_seen_bid: float,
    current_bid: float,
    ts_activation_pct: float = 35.0,
    ts_distance_pct: float = 6.0,
    min_buffer_cents: float = 0.02
) -> dict:
    if entry_price <= 0:
        return {"should_exit": False}
    profit_pct = ((max_seen_bid - entry_price) / entry_price) * 100.0
    
    if profit_pct < ts_activation_pct:
        return {"should_exit": False}
        
    percentage_distance = max_seen_bid * (ts_distance_pct / 100.0)
    effective_trail_distance = max(min_buffer_cents, percentage_distance)
    
    stop_threshold = max_seen_bid - effective_trail_distance
    
    # Guarantee at least break-even (or minimum profit floor of entry + 1 cent) once trailing stop activates
    breakeven_floor = entry_price + 0.04
    stop_threshold = max(stop_threshold, breakeven_floor)
    
    # High-Water Profit Ratchet: If trade touched >= 40% gain at peak, lock in AT LEAST +25% profit floor
    # so a winning spike can NEVER degrade into a breakeven or fee-eating exit.
    if profit_pct >= 40.0:
        high_water_floor = entry_price * 1.25
        stop_threshold = max(stop_threshold, high_water_floor)
    elif profit_pct >= 30.0:
        high_water_floor = entry_price * 1.15
        stop_threshold = max(stop_threshold, high_water_floor)
    
    if current_bid <= stop_threshold:
        return {
            "should_exit": True,
            "exit_threshold": round(stop_threshold, 2),
            "current_bid": round(current_bid, 2),
            "reason": "ANTI_WHIPSAW_TRAILING_STOP"
        }
        
    return {"should_exit": False, "stop_threshold": round(stop_threshold, 2)}

# Remediation 5
def determine_execution_signal(model_prob: float, heuristic_grade: str, is_force_flag: bool) -> dict:
    if is_force_flag:
        logger.warning("[Execution Gate] Force trade flag detected. Bypassing force mode; applying strict EV validation.")
        
    MINIMUM_CONVICTION = 55.0
    if model_prob < MINIMUM_CONVICTION:
        return {
            "execute": False,
            "direction": "PASS",
            "reason": f"INSUFFICIENT_CONVICTION: Model {model_prob:.1f}% < {MINIMUM_CONVICTION}% required"
        }
        
    direction = "YES" if model_prob >= 50.0 else "NO"
    
    return {
        "execute": True,
        "direction": direction,
        "conviction": model_prob
    }

# Remediation 7
def check_kalshi_market_structure_confluence(kalshi_market: dict, thresholds: dict) -> dict:
    if not kalshi_market:
        return {"override": False}
        
    raw_yes = float(kalshi_market.get("yes_ask", 0.50) or 0.50)
    raw_no = float(kalshi_market.get("no_ask", 0.50) or 0.50)
    
    yes_cents = raw_yes * 100.0 if raw_yes <= 1.0 else raw_yes
    no_cents = raw_no * 100.0 if raw_no <= 1.0 else raw_no
    imbalance = float(kalshi_market.get("book_imbalance", 0.0) or 0.0)
    
    target_yes = float(thresholds.get("kalshi_override_yes", 62.0))
    target_imbalance = float(thresholds.get("kalshi_imbalance_threshold", 0.35))
    
    if yes_cents >= target_yes or imbalance >= target_imbalance:
        return {
            "override": True,
            "direction": "YES",
            "implied_prob": yes_cents,
            "imbalance": imbalance
        }
        
    return {"override": False}

# Remediation 8
def is_entry_timing_valid(seconds_left: int, timeframe_seconds: int = 900) -> dict:
    seconds_elapsed = timeframe_seconds - seconds_left
    minute_elapsed = seconds_elapsed // 60
    
    if seconds_left < 120:
        return {
            "valid": False,
            "reason": f"TERMINAL_GAMMA_LOCK: {seconds_left}s remaining < 120s minimum corridor"
        }
        
    return {"valid": True, "minute": minute_elapsed, "seconds_left": seconds_left}

# Remediation 9
def evaluate_consecutive_interval_circuit_breaker(today_trades: list, max_consecutive_losing_intervals: int = 3) -> str:
    interval_pnl_map = {}
    
    for trade in sorted(today_trades, key=lambda x: str(x.get("timestamp", ""))):
        ticker = trade.get("ticker")
        if trade.get("status") in ["SETTLED", "CLOSED"]:
            pnl = float(trade.get("pnl", 0.0))
            interval_pnl_map.setdefault(ticker, []).append(pnl)
            
    consecutive_losses = 0
    for ticker in reversed(list(interval_pnl_map.keys())):
        net_interval_pnl = sum(interval_pnl_map[ticker])
        if net_interval_pnl < 0.0:
            consecutive_losses += 1
            if consecutive_losses >= max_consecutive_losing_intervals:
                return f"CIRCUIT_BREAKER_ACTIVE: {consecutive_losses} consecutive losing INTERVALS. Halting trading."
        else:
            break
            
    return "OK"


# Remediation: Strict Trade Sizing & Risk Guardrails Clamp
def calculate_contract_count(
    configured_size_dollars: float,
    avail_balance: float,
    contract_price: float,
    dynamic_contracts: Optional[int] = None,
    max_daily_risk: Optional[float] = None,
    current_daily_risk: float = 0.0,
) -> int:
    """
    Computes strictly guarded contract count for trade sizing.
    Invariants:
      - Validates and sanitizes all inputs using math.isfinite()
      - Rejects non-finite inputs (NaN, Inf, -Inf) and non-numeric types
      - Enforces Kalshi contract price boundaries: $0.01 <= contract_price <= $0.99
      - spendable_budget = min(configured_size_dollars, avail_balance * 0.95)
      - if max_daily_risk is given: spendable_budget = min(spendable_budget, max(0.0, max_daily_risk - current_daily_risk))
      - Verifies balance covers at least 1 contract + Kalshi taker fee: min_cost = price + kalshi_order_fee(price, 1). If avail_balance < min_cost or spendable_budget < contract_price: returns 0
      - contracts = int(spendable_budget / contract_price)
      - if dynamic_contracts is provided: contracts = min(contracts, int(dynamic_contracts)) (prevents RL from exceeding budget)
      - O(1) bound: u = price * (1.0 + 0.07 * (1.0 - price)); contracts = min(contracts, int(avail_bal / u))
      - Exact Kalshi fee decrement loop: while contracts > 0 and (contracts * price + kalshi_order_fee(price, contracts)) > avail_bal: contracts -= 1
      - Catches all arithmetic exceptions (ValueError, TypeError, OverflowError, ZeroDivisionError) returning 0
      - returns int >= 0
    """
    from backend.btc.fees import kalshi_order_fee

    try:
        try:
            configured_size = float(configured_size_dollars)
            avail_bal = float(avail_balance)
            price = float(contract_price)
        except (ValueError, TypeError):
            return 0

        if not (math.isfinite(configured_size) and math.isfinite(avail_bal) and math.isfinite(price)):
            return 0

        if configured_size <= 0.0 or avail_bal <= 0.0:
            return 0

        # Exact Kalshi contract price boundaries ($0.01 <= P <= $0.99)
        if price < 0.01 or price > 0.99:
            return 0

        try:
            cdr = float(current_daily_risk if current_daily_risk is not None else 0.0)
        except (ValueError, TypeError):
            return 0
        if not math.isfinite(cdr) or cdr < 0.0:
            return 0

        spendable_budget = min(configured_size, avail_bal * 0.95)

        if max_daily_risk is not None:
            try:
                mdr = float(max_daily_risk)
            except (ValueError, TypeError):
                return 0
            if not math.isfinite(mdr) or mdr <= 0.0:
                return 0
            remaining_risk = max(0.0, mdr - cdr)
            spendable_budget = min(spendable_budget, remaining_risk)

        min_cost = price + kalshi_order_fee(price, 1)
        if avail_bal < min_cost or spendable_budget < price:
            return 0

        contracts = int(spendable_budget / price)

        if dynamic_contracts is not None:
            try:
                dc = int(dynamic_contracts)
                contracts = min(contracts, dc)
            except (ValueError, TypeError, OverflowError):
                pass

        if contracts <= 0:
            return 0

        # O(1) bound using effective unit cost: u = p * (1 + 0.07 * (1 - p))
        u = price * (1.0 + 0.07 * (1.0 - price))
        if u > 0.0 and math.isfinite(u):
            contracts = min(contracts, int(avail_bal / u))

        # Exact Kalshi fee decrement loop: guarantees zero overdrafts
        while contracts > 0 and (contracts * price + kalshi_order_fee(price, contracts)) > avail_bal:
            contracts -= 1

        return max(0, contracts)

    except (ValueError, TypeError, OverflowError, ZeroDivisionError) as exc:
        logger.warning(f"[calculate_contract_count] Arithmetic error: {exc}")
        return 0


AI_CUSHIONS = {
    "BTC": 25.0,
    "ETH": 0.75,
}
AI_DISASTERS = {
    "BTC": 55.0,
    "ETH": 1.65,
}


def normalize_trade_asset(trade: Optional[dict] = None, asset: Optional[str] = None) -> str:
    """Resolve canonical upper-case asset code from explicit asset or trade metadata."""
    t = trade or {}
    raw_ticker = str(t.get("ticker") or t.get("market_ticker") or t.get("symbol") or "").upper()
    raw_trade_asset = str(t.get("asset") or "").upper().strip()
    if asset and str(asset).strip():
        candidate = str(asset).upper().strip()
        for token, canonical in (("BTC", "BTC"), ("XBT", "BTC"), ("ETH", "ETH")):
            if token in candidate:
                return canonical
        return candidate
    for token, canonical in (("BTC", "BTC"), ("XBT", "BTC"), ("ETH", "ETH")):
        if token in raw_ticker:
            return canonical
    if raw_trade_asset and raw_trade_asset not in ("CRYPTO", "NONE", ""):
        for token, canonical in (("BTC", "BTC"), ("XBT", "BTC"), ("ETH", "ETH")):
            if token in raw_trade_asset:
                return canonical
        return raw_trade_asset
    return "BTC"


def resolve_spot_cushion(
    trade: Optional[dict],
    side_or_direction: str,
    spot_price: float,
    strike_price: float,
    asset: Optional[str] = None,
    cushion_threshold: Optional[float] = None,
    disaster_threshold: Optional[float] = None,
) -> Dict[str, Any]:
    """Compute signed spot cushion/deficit and threshold flags relative to contract strike."""
    t = trade or {}
    asset_norm = normalize_trade_asset(t, asset=asset)
    _strike_f = float(strike_price or 0.0)
    _pct_scales = {
        "BTC": (0.00036, 0.00080, 15.0, 35.0),
        "ETH": (0.00040, 0.00090, 0.40, 0.90),
    }
    _c_pct, _d_pct, _c_min, _d_min = _pct_scales.get(asset_norm, (0.0010, 0.0025, 0.10, 0.25))
    _default_cushion = AI_CUSHIONS.get(asset_norm, 25.0)
    _default_disaster = AI_DISASTERS.get(asset_norm, 55.0)
    if _strike_f > 0.0:
        _default_cushion = max(_c_min, min(_default_cushion, round(_strike_f * _c_pct, 4)))
        _default_disaster = max(_d_min, min(_default_disaster, round(_strike_f * _d_pct, 4)))
    eff_cushion = float(cushion_threshold if cushion_threshold is not None else (t.get("cushion_threshold") or _default_cushion))
    eff_disaster = float(disaster_threshold if disaster_threshold is not None else (t.get("disaster_threshold") or _default_disaster))
    side_u = str(side_or_direction or t.get("direction") or t.get("side") or "YES").upper()
    is_yes = side_u in ("ABOVE", "YES")
    has_spot = (float(spot_price or 0.0) > 0.0 and float(strike_price or 0.0) > 0.0)
    spot_cushion = ((float(spot_price) - float(strike_price)) if is_yes else (float(strike_price) - float(spot_price))) if has_spot else 0.0
    return {
        "asset_norm": asset_norm,
        "eff_cushion": eff_cushion,
        "eff_disaster": eff_disaster,
        "has_spot": has_spot,
        "spot_cushion": spot_cushion,
        "spot_deficit": -spot_cushion,
        "is_spot_in_money": bool(has_spot and spot_cushion > 0.0),
        "is_solid_itm": bool(has_spot and spot_cushion >= eff_cushion),
    }


def should_fast_wake_ai_stop(
    trade: Optional[dict],
    side: str,
    entry_price: float,
    current_bid: float,
    current_ask: float,
    max_seen_bid: float,
    spot_price: float,
    strike_price: float,
    trade_age_seconds: float,
    grace_seconds: float = 30.0,
    seconds_left: Optional[int] = None,
) -> bool:
    """Return True when 1.5s fast_exit_check should wake settler for an AI Spot-Deficit stop."""
    if entry_price <= 0.01 or current_bid < 0.01 or trade_age_seconds < grace_seconds:
        return False
    spot_info = resolve_spot_cushion(trade, side, spot_price, strike_price)
    if not spot_info["has_spot"] or spot_info["is_spot_in_money"]:
        return False
    mid_price = (current_bid + current_ask) / 2.0 if current_ask > 0.0 else current_bid
    bid_loss_pct = (entry_price - current_bid) / entry_price
    mid_loss_pct = (entry_price - mid_price) / entry_price
    spot_deficit = spot_info["spot_deficit"]

    in_early_shakeout = (
        trade_age_seconds < 90.0
        and (seconds_left is None or int(seconds_left) <= 0 or int(seconds_left) > 180)
    )
    has_prior_wick = bool(
        trade
        and (
            int(trade.get("ai_catastrophe_wick_count", 0) or 0) >= 1
            or int(trade.get("ai_early_cut_wick_count", 0) or 0) >= 1
            or int(trade.get("ai_sl_wick_count", 0) or 0) >= 1
        )
    )
    if in_early_shakeout:
        if spot_deficit >= (1.75 * spot_info["eff_disaster"]) and (bid_loss_pct >= 0.45 or mid_loss_pct >= 0.45):
            return True
        if spot_deficit >= (1.25 * spot_info["eff_disaster"]) and (bid_loss_pct >= 0.34 or mid_loss_pct >= 0.34):
            return True
        if has_prior_wick and spot_deficit >= spot_info["eff_cushion"] and (bid_loss_pct >= 0.25 or mid_loss_pct >= 0.25):
            return True
        return False
    elif spot_deficit >= spot_info["eff_disaster"] and (bid_loss_pct >= 0.30 or mid_loss_pct >= 0.30):
        return True
    if spot_deficit >= (0.85 * spot_info["eff_cushion"]) and (bid_loss_pct >= 0.24 or mid_loss_pct >= 0.24):
        return True
    max_peak = max(float(max_seen_bid or 0.0), float((trade or {}).get("max_seen_bid", 0.0) or 0.0), current_bid, entry_price)
    peak_profit_pct = (max_peak - entry_price) / entry_price
    return bool((peak_profit_pct >= 0.18 or max_peak >= 0.76) and (bid_loss_pct >= 0.12 or mid_loss_pct >= 0.12) and spot_deficit >= (0.5 * spot_info["eff_cushion"]))


AI_HARVEST_ROI_TARGET = 0.50
AI_HARVEST_ROI_PRICE_CAP = 0.90
SECOND_ENTRY_MAX_TRADES = 2
SECOND_ENTRY_MIN_SECONDS_LEFT = 210
SECOND_ENTRY_MIN_PULLBACK = 0.05
SECOND_ENTRY_CORRIDOR_MAX = 0.62


def get_ai_harvest_profit_target(entry_price: float) -> float:
    """Return full-exit bid target for +50% ROI on entry cost, capped at $0.90."""
    ep = max(0.01, float(entry_price or 0.50))
    return min(round(ep * (1.0 + AI_HARVEST_ROI_TARGET), 4), AI_HARVEST_ROI_PRICE_CAP)


def classify_exit_for_reentry(exit_reason: str, pnl: float = 0.0) -> Dict[str, bool]:
    """Classify a closed trade exit for same-interval re-entry gating."""
    reason_u = str(exit_reason or "").upper()
    is_manual = ("MANUAL" in reason_u) or ("SYNC_CLOSED" in reason_u)
    is_stop = any(
        kw in reason_u
        for kw in (
            "STOP_LOSS",
            "STRUCTURAL_STOP",
            "DISASTER_STOP",
            "REVERSAL_STOP",
            "SPOT_STOP",
            "STRUCTURAL_SPOT",
            "CAPITAL_PRESERVATION",
            "LIQUIDITY_PULL",
            "SALVAGE",
            "LOSS_CUT",
            "ADVERSE_CUT",
        )
    )
    is_defensive_shield = ("BREAKEVEN" in reason_u) or ("SHIELD" in reason_u)
    has_profit_tag = any(
        kw in reason_u
        for kw in (
            "AI_HARVEST_50PCT_TARGET",
            "AI_HARVEST_MAX_PARITY",
            "AI_HARVEST_90PCT_SPIKE_LOCK",
            "AI_HARVEST_HIGH_WATER_LOCK",
            "AI_HARVEST_SOLID_WIN_RATCHET",
            "PROFIT_HARVEST",
            "TAKE_PROFIT",
            "TRAILING_STOP",
            "AI_SMART_TRAIL_PROFIT",
            "SCALP_LOCK",
            "RUNNER_PROFIT",
            "RUNNER_LOCK",
            "SWEEP_SNATCH",
            "CLIMAX_SWEEP",
        )
    )
    pnl_f = float(pnl or 0.0)
    is_profit_harvest = (
        (not is_manual)
        and (not is_stop)
        and (not is_defensive_shield)
        and has_profit_tag
        and (pnl_f > 0.0)
    )
    return {
        "is_manual_close": is_manual,
        "is_stop_exit": is_stop,
        "is_defensive_shield": is_defensive_shield,
        "is_profit_harvest": is_profit_harvest,
    }


def _dcs_alignment(side: str, dc_score: Optional[float], threshold: float = 0.25) -> Optional[bool]:
    if dc_score is None:
        return None
    try:
        dcs_f = float(dc_score)
        if math.isfinite(dcs_f) and abs(dcs_f) >= threshold:
            return (dcs_f > 0.0) if str(side or "").upper().strip() == "YES" else (dcs_f < 0.0)
    except (TypeError, ValueError):
        pass
    return None


def _cvd_alignment(side: str, cvd_acceleration: Optional[float]) -> Optional[bool]:
    if cvd_acceleration is None:
        return None
    try:
        cvd_f = float(cvd_acceleration)
        if math.isfinite(cvd_f) and abs(cvd_f) > 1e-6:
            return (cvd_f > 0.0) if str(side or "").upper().strip() == "YES" else (cvd_f < 0.0)
    except (TypeError, ValueError):
        pass
    return None


def evaluate_second_entry_gate(
    *,
    side: str,
    entry_num: int,
    market_price: float,
    sec_left: int,
    last_trade: Optional[Dict[str, Any]],
    dc_score: Optional[float] = None,
    cvd_acceleration: Optional[float] = None,
    empirical_floor: float = 0.45,
    reentry_max_ask: float = SECOND_ENTRY_CORRIDOR_MAX,
    effective_ceiling: float = 0.70,
    reentry_after_stop_loss: bool = False,
    has_open_prior: bool = False,
    is_auto_force: bool = False,
    is_ignore_pass_tech: bool = False,
    is_one_shot: bool = False,
    max_entries: int = SECOND_ENTRY_MAX_TRADES,
    min_seconds_left: int = SECOND_ENTRY_MIN_SECONDS_LEFT,
    min_pullback: float = SECOND_ENTRY_MIN_PULLBACK,
) -> Dict[str, Any]:
    """Validate whether a same-interval second entry satisfies harvest, pullback, corridor, and confluence rules."""
    side_u = str(side or "").upper().strip()
    mp = float(market_price or 0.0)
    capped_max_ask = min(
        float(reentry_max_ask or SECOND_ENTRY_CORRIDOR_MAX),
        float(effective_ceiling or SECOND_ENTRY_CORRIDOR_MAX),
        SECOND_ENTRY_CORRIDOR_MAX,
    )

    if has_open_prior and not is_one_shot:
        return {"allowed": False, "code": "OPEN_POSITION_EXISTS", "reason": "an open trade already exists in this interval", "capped_max_ask": capped_max_ask}

    if entry_num > max_entries and not is_one_shot:
        return {"allowed": False, "code": "MAX_ENTRIES_REACHED", "reason": f"max {max_entries} entries per 15M interval reached (entry #{entry_num})", "capped_max_ask": capped_max_ask}

    if not is_one_shot and (mp < float(empirical_floor) or mp > capped_max_ask):
        return {
            "allowed": False,
            "code": "OUTSIDE_REENTRY_CORRIDOR",
            "reason": f"ask ${mp:.2f} outside safe re-entry corridor [${empirical_floor:.2f}, ${capped_max_ask:.2f}]",
            "capped_max_ask": capped_max_ask,
        }

    if int(sec_left) < int(min_seconds_left) and not (is_auto_force or is_ignore_pass_tech or is_one_shot):
        return {
            "allowed": False,
            "code": "INSUFFICIENT_TIME_LEFT",
            "reason": f"only {sec_left / 60.0:.1f}m left in candle (< {min_seconds_left / 60.0:.1f}m min)",
            "capped_max_ask": capped_max_ask,
        }

    lt = last_trade or {}
    last_reason = str(lt.get("exit_reason") or lt.get("reason") or "")
    last_pnl = float(lt.get("pnl") or 0.0)
    last_side = str(lt.get("side") or "").upper().strip()
    last_exit_price = float(lt.get("exit_price") or lt.get("entry_price") or 0.50)
    exit_cls = classify_exit_for_reentry(last_reason, last_pnl)

    if exit_cls["is_manual_close"] and not is_one_shot:
        return {
            "allowed": False,
            "code": "MANUAL_CLOSE_LOCKOUT",
            "reason": f"prior trade exited manually ({last_reason})",
            "capped_max_ask": capped_max_ask,
        }

    sl_reversal_allowed = bool(reentry_after_stop_loss and exit_cls["is_stop_exit"] and last_side and side_u != last_side)
    if not exit_cls["is_profit_harvest"] and not sl_reversal_allowed and not is_one_shot:
        return {
            "allowed": False,
            "code": "NON_HARVEST_EXIT_LOCKOUT",
            "reason": f"prior exit '{last_reason}' (pnl=${last_pnl:+.2f}) is not a profitable harvest; no 2nd entry",
            "capped_max_ask": capped_max_ask,
        }

    if exit_cls["is_profit_harvest"] and last_side and side_u == last_side and not (is_auto_force or is_one_shot):
        max_pullback_ask = round(last_exit_price - float(min_pullback), 4)
        if mp > max_pullback_ask:
            return {
                "allowed": False,
                "code": "PULLBACK_TOO_SHALLOW",
                "reason": f"ask ${mp:.2f} has not pulled back >= {int(round(min_pullback * 100))}c below harvest exit ${last_exit_price:.2f} (need <= ${max_pullback_ask:.2f})",
                "capped_max_ask": capped_max_ask,
            }

    if not (is_auto_force or is_one_shot):
        dcs_ok = _dcs_alignment(side_u, dc_score, threshold=0.50)
        if dc_score is not None and dcs_ok is not True:
            return {
                "allowed": False,
                "code": "DCS_NOT_ALIGNED",
                "reason": f"7-factor DCS ({float(dc_score):+.1f}) does not confirm {side_u} 2nd entry",
                "capped_max_ask": capped_max_ask,
            }
        cvd_ok = _cvd_alignment(side_u, cvd_acceleration)
        if cvd_ok is False:
            return {
                "allowed": False,
                "code": "CVD_OPPOSING",
                "reason": f"spot CVD acceleration ({float(cvd_acceleration):+.1f}) opposes {side_u} 2nd entry",
                "capped_max_ask": capped_max_ask,
            }

    return {
        "allowed": True,
        "code": "ALLOWED",
        "reason": None,
        "capped_max_ask": capped_max_ask,
        "is_reversal": bool(last_side and side_u != last_side),
        "is_profit_harvest": exit_cls["is_profit_harvest"],
    }


def compute_selective_risk_budget(
    base_size_dollars: float,
    asset: str,
    side: str,
    entry_price: float,
    confidence: float = 65.0,
    dc_score: Optional[float] = None,
    cvd_acceleration: Optional[float] = None,
    vol_percentile: Optional[float] = None,
    delta_strike: Optional[float] = None,
    is_bullish_uptrend: bool = False,
    is_one_shot: bool = False,
    price_floor: Optional[float] = None,
) -> Dict[str, Any]:
    """Enforce empirical corridor/confluence gates and selective $25-$50 risk-budgeted sizing (Option A)."""
    asset_u = normalize_trade_asset(asset=asset)
    side_u = str(side or "").upper().strip()
    is_yes = (side_u == "YES")
    ep = float(entry_price or 0.0)
    floor = float(price_floor) if price_floor is not None else (0.45 if asset_u == "BTC" else 0.40)

    if not is_one_shot and ep < floor:
        return {
            "allowed": False,
            "block_reason": f"SUB_{int(floor * 100)}C_FLOOR (${ep:.2f} < ${floor:.2f})",
            "size_multiplier": 0.0,
            "adjusted_dollars": 0.0,
            "risk_tier": "BLOCKED",
            "reasons": ["below_empirical_floor"],
        }

    dcs_aligns = _dcs_alignment(side_u, dc_score, threshold=0.25)
    cvd_aligns = _cvd_alignment(side_u, cvd_acceleration)

    is_itm: Optional[bool] = None
    if delta_strike is not None:
        try:
            ds_f = float(delta_strike)
            if math.isfinite(ds_f) and ds_f != 0.0:
                is_itm = (ds_f > 0.0) if is_yes else (ds_f < 0.0)
        except (TypeError, ValueError):
            pass

    if not is_one_shot and dcs_aligns is False and cvd_aligns is False:
        return {
            "allowed": False,
            "block_reason": f"DUAL_ANTI_CONFLUENCE (DCS={float(dc_score):+.1f} & CVD_accel={float(cvd_acceleration):+.1f} both oppose {side_u})",
            "size_multiplier": 0.0,
            "adjusted_dollars": 0.0,
            "risk_tier": "BLOCKED",
            "reasons": ["dual_anti_confluence"],
        }

    mult = 1.0
    reasons = []
    if vol_percentile is not None:
        try:
            vp = float(vol_percentile)
            if math.isfinite(vp) and vp < 0.25:
                mult = min(mult, 0.50)
                reasons.append(f"low_vol_chop({vp:.2f}->0.50x)")
        except (TypeError, ValueError):
            pass
    if ep >= 0.62:
        mult = min(mult, 0.60)
        reasons.append(f"skewed_rr_ask({ep:.2f}->0.60x)")
    if cvd_aligns is False:
        mult = min(mult, 0.60)
        reasons.append("cvd_opposing(0.60x)")
    if not is_yes and is_bullish_uptrend:
        mult = min(mult, 0.50)
        reasons.append("counter_trend_no(0.50x)")
    if dcs_aligns is False or (float(confidence or 0.0) < 65.0 and is_itm is False):
        mult = min(mult, 0.70)
        reasons.append("partial_headwind(0.70x)")

    base = max(0.0, float(base_size_dollars or 0.0))
    min_floor = 1.0 if base >= 1.0 else 0.50
    adjusted = round(min(base, max(min_floor, base * mult)), 2) if base > 0 else 0.0
    tier = "A_PLUS" if mult >= 0.99 else ("REDUCED_CAUTION" if mult <= 0.55 else "REDUCED_FRAGILE")
    return {
        "allowed": True,
        "block_reason": None,
        "size_multiplier": mult,
        "adjusted_dollars": adjusted,
        "risk_tier": tier,
        "reasons": reasons,
    }


def evaluate_mid_peak_harvester(
    entry_price: float,
    current_bid: float,
    max_peak: float,
    is_solid_itm: bool = False,
    count: float = 1.0,
    latency_tax_dollars: float = PAPER_LATENCY_TAX_DOLLARS,
) -> Optional[dict]:
    """Evaluate Tier 2 Solid Win Ratchet and Tier 2.5 Hard Breakeven+ Profit Shield."""
    if entry_price <= 0 or current_bid < 0.05:
        return None
    if not is_net_profitable_exit(entry_price, current_bid, count=count, latency_tax_dollars=latency_tax_dollars):
        return None
    min_profit_bid = get_min_profitable_bid(entry_price, count=count, latency_tax_dollars=latency_tax_dollars)
    peak_gain = round(max_peak - entry_price, 4)
    peak_profit_pct = peak_gain / entry_price

    # Tier 2: Solid Win Ratchet
    # - Near-high $0.80+ peaks (with >= +$0.16 gain) trail $0.06 (or $0.08 if solidly ITM).
    # - Lower-entry +60% / +$0.25 surges give wider room ($0.09-$0.12) when spot holds cushion.
    # - Minimum exit >= max(entry + $0.08, fee+latency breakeven) keeps round-trip Kalshi fees net positive.
    is_high_peak_ratchet = (max_peak >= 0.80 and peak_gain >= 0.16)
    is_wide_run_ratchet = ((max_peak >= 0.78 or peak_profit_pct >= 0.60) and peak_gain >= 0.25)
    # - Settlement Runner Mandate: If trade is solidly in the money (is_solid_itm), hold for $1.00 settlement!
    # Only ratchet if spot cushion is thin or contested (not is_solid_itm).
    if not is_solid_itm and (is_high_peak_ratchet or is_wide_run_ratchet):
        if is_high_peak_ratchet and not is_wide_run_ratchet:
            trail_dist = 0.08 if is_solid_itm else 0.06
            min_exit = max(min_profit_bid, round(entry_price + 0.08, 4))
            floor_base = max(min_profit_bid, round(entry_price + 0.09, 4))
        else:
            trail_dist = (0.08 if is_solid_itm else 0.06) if max_peak >= 0.80 else (0.12 if is_solid_itm else 0.09)
            min_exit = max(min_profit_bid, round(entry_price + 0.08, 4))
            floor_base = max(min_profit_bid, round(entry_price + 0.10, 4))
        ratchet_floor = max(floor_base, round(max_peak - trail_dist, 4))
        if current_bid <= ratchet_floor and current_bid >= min_exit:
            return {
                "should_close": True,
                "reason": f"AI_HARVEST_SOLID_WIN_RATCHET (Banked ${current_bid:.2f} from peak ${max_peak:.2f}, floor ${ratchet_floor:.2f})",
                "exit_price": current_bid,
                "is_harvest": True,
            }

    # Tier 2.5: Hard Breakeven+ Profit Shield (strictly fee+latency covered)
    # - Large runs (peak_gain >= +$0.25 or max_peak >= $0.82): protect at max(fee+tax breakeven, entry + $0.08).
    # - Mid-high surges (max_peak >= $0.75 with peak_gain >= +$0.12): protect at max(fee+tax breakeven, entry + $0.06).
    # - +35% ROI surges (peak_profit_pct >= 0.35): protect at max(fee+tax breakeven, entry * 1.15) so +35% spikes never turn into full losses.
    # - Settlement Runner Mandate: If trade is solidly in the money (is_solid_itm), DO NOT dump at breakeven! Let it run to settlement.
    if not is_solid_itm:
        shield_floor = (
            max(min_profit_bid, round(entry_price + 0.08, 4))
            if (peak_gain >= 0.25 or max_peak >= 0.82)
            else (
                max(min_profit_bid, round(entry_price + 0.06, 4))
                if (max_peak >= 0.75 and peak_gain >= 0.12)
                else (max(min_profit_bid, round(entry_price * 1.15, 4)) if peak_profit_pct >= 0.35 else None)
            )
        )
        if shield_floor is not None and min_profit_bid <= current_bid <= shield_floor:
            return {
                "should_close": True,
                "reason": f"AI_HARVEST_BREAKEVEN_SHIELD (Protected ${current_bid:.2f} after ${max_peak:.2f} peak, floor ${min_profit_bid:.2f})",
                "exit_price": current_bid,
                "is_harvest": True,
            }
    return None


_WATCHER_CACHE: Dict[str, Tuple[float, Dict[str, Any]]] = {}
_WATCHER_LOCK = threading.Lock()
_WATCHER_TTL_SEC = 2.0


def _get_live_watcher_telemetry(
    asset_norm: str,
    spot_price: float,
    is_yes_side: bool,
    market_snapshot: Optional[dict] = None,
) -> Dict[str, Any]:
    """Read 2s-cached live CVD, 1m micro-trajectory, P15 boundary bounce/rejection, and OKX perp flow."""
    snap = market_snapshot if isinstance(market_snapshot, dict) else {}
    if snap.get("_watcher_override"):
        raw = dict(snap["_watcher_override"])
    else:
        now = time.time()
        with _WATCHER_LOCK:
            cached = _WATCHER_CACHE.get(asset_norm)
            raw = dict(cached[1]) if (cached and (now - cached[0]) < _WATCHER_TTL_SEC) else None

        if raw is None:
            raw = {
                "cvd_ready": False,
                "raw_cvd": 0.0,
                "roc_1m": 0.0,
                "roc_3m": 0.0,
                "rvol_1m": 1.0,
                "p15_touch": "NONE",
                "p15_pos_pct": 50.0,
                "oi_delta_15m_pct": 0.0,
                "taker_5m_imb": 0.0,
                "liq_dominant": "BALANCED",
                "curling_up": False,
                "rolling_down": False,
            }
            try:
                from backend.btc.institutional_15m_alphas import get_live_cvd_metrics
                _cvd = get_live_cvd_metrics(asset_norm, window_sec=90.0)
                if _cvd and _cvd.get("ready"):
                    raw["cvd_ready"] = True
                    raw["raw_cvd"] = float(_cvd.get("cvd_ratio", 0.0) or 0.0)
            except Exception:
                pass
            try:
                from backend.engine.multi_asset_fetcher import fetch_asset_candles
                df1m = fetch_asset_candles(asset_norm, timeframe="1m", limit=15)
                if df1m is not None and not getattr(df1m, "empty", True) and len(df1m) >= 5:
                    c1 = [float(x) for x in df1m["close"].tail(6).values]
                    h1 = [float(x) for x in df1m["high"].tail(6).values]
                    l1 = [float(x) for x in df1m["low"].tail(6).values]
                    roc_1m = (c1[-1] - c1[-2]) / c1[-2] * 100.0 if c1[-2] else 0.0
                    roc_3m = (c1[-1] - c1[-4]) / c1[-4] * 100.0 if len(c1) >= 4 and c1[-4] else roc_1m
                    raw["roc_1m"] = roc_1m
                    raw["roc_3m"] = roc_3m
                    raw_bar_rng = max(1e-9, h1[-1] - l1[-1])
                    close_pos = (c1[-1] - l1[-1]) / raw_bar_rng
                    raw["curling_up"] = bool(roc_1m >= 0.008 and (c1[-1] > c1[-2] or close_pos >= 0.65))
                    raw["rolling_down"] = bool(roc_1m <= -0.008 and (c1[-1] < c1[-2] or close_pos <= 0.35))
                    if "volume" in df1m.columns and len(df1m) >= 10:
                        v1 = [float(x or 0.0) for x in df1m["volume"].values]
                        v_base = sum(v1[:-3]) / max(1, len(v1) - 3)
                        if v_base > 0:
                            raw["rvol_1m"] = max(0.05, min(10.0, max(v1[-1], sum(v1[-3:]) / 3.0) / v_base))
                    df15 = fetch_asset_candles(asset_norm, timeframe="15m", limit=10)
                    if df15 is not None and not getattr(df15, "empty", True) and len(df15) >= 2:
                        from backend.btc.shadow_ai_engine import extract_p15_levels
                        _p15 = extract_p15_levels(df15, spot=spot_price)
                        _h, _l, _rng = float(_p15.get("p15h") or 0.0), float(_p15.get("p15l") or 0.0), float(_p15.get("p15_range") or 0.0)
                        if _h > _l > 0 and _rng > 0 and spot_price > 0:
                            raw["p15_pos_pct"] = (spot_price - _l) / _rng * 100.0
                            if max(h1) >= _h and spot_price < _h:
                                raw["p15_touch"] = "REJECTED_DOWN_OFF_P15H"
                            elif min(l1) <= _l and spot_price > _l:
                                raw["p15_touch"] = "BOUNCED_UP_OFF_P15L"
            except Exception:
                pass
            try:
                from backend.btc.shadow_ai_engine import _cross_asset_context
                _okx = (_cross_asset_context(asset_norm) or {}).get("okx") or {}
                if _okx.get("valid"):
                    raw["oi_delta_15m_pct"] = float(_okx.get("oi_delta_15m_pct", 0.0) or 0.0)
                    raw["taker_5m_imb"] = float(_okx.get("taker_5m_imb", 0.0) or 0.0)
                    raw["liq_dominant"] = str(_okx.get("liq_dominant") or "BALANCED").upper()
            except Exception:
                pass
            with _WATCHER_LOCK:
                _WATCHER_CACHE[asset_norm] = (now, dict(raw))

    sign = 1.0 if is_yes_side else -1.0
    aligned_cvd = float(raw.get("raw_cvd", 0.0) or 0.0) * sign
    aligned_roc_1m = float(raw.get("roc_1m", 0.0) or 0.0) * sign
    aligned_roc_3m = float(raw.get("roc_3m", 0.0) or 0.0) * sign
    micro_curling_for_us = bool(raw.get("curling_up")) if is_yes_side else bool(raw.get("rolling_down"))
    micro_rolling_against_us = bool(raw.get("rolling_down")) if is_yes_side else bool(raw.get("curling_up"))
    p15_touch = str(raw.get("p15_touch", "NONE"))
    p15_for_us = (is_yes_side and p15_touch == "BOUNCED_UP_OFF_P15L") or ((not is_yes_side) and p15_touch == "REJECTED_DOWN_OFF_P15H")
    p15_against_us = (is_yes_side and p15_touch == "REJECTED_DOWN_OFF_P15H") or ((not is_yes_side) and p15_touch == "BOUNCED_UP_OFF_P15L")
    liq_dom = str(raw.get("liq_dominant", "BALANCED")).upper()
    liq_adverse = (is_yes_side and liq_dom == "LONG_FLUSH") or ((not is_yes_side) and liq_dom == "SHORT_SQUEEZE")
    return {
        "cvd_ready": bool(raw.get("cvd_ready", False)),
        "aligned_cvd": aligned_cvd,
        "aligned_roc_1m": aligned_roc_1m,
        "aligned_roc_3m": aligned_roc_3m,
        "micro_curling_for_us": micro_curling_for_us,
        "micro_rolling_against_us": micro_rolling_against_us,
        "p15_touch": p15_touch,
        "p15_for_us": p15_for_us,
        "p15_against_us": p15_against_us,
        "rvol_1m": float(raw.get("rvol_1m", 1.0) or 1.0),
        "p15_pos_pct": float(raw.get("p15_pos_pct", 50.0) or 50.0),
        "oi_delta_15m_pct": float(raw.get("oi_delta_15m_pct", 0.0) or 0.0),
        "aligned_taker_5m": float(raw.get("taker_5m_imb", 0.0) or 0.0) * sign,
        "liq_adverse": liq_adverse,
    }


def _compute_runner_score(
    spot_info: Dict[str, Any],
    tel: Dict[str, Any],
    trade: dict,
    current_bid: float,
    max_peak: float,
    seconds_left: int,
) -> Tuple[float, bool]:
    """Compute unified 6-factor Runner Score [-1.0, +1.0] and active recovery bounce flag."""
    score = 0.0
    eff_c = max(1e-6, float(spot_info["eff_cushion"]))
    if spot_info["has_spot"]:
        if spot_info["is_solid_itm"]:
            score += 0.40
        elif spot_info["spot_cushion"] >= eff_c:
            score += 0.22
        elif spot_info["spot_cushion"] > 0.0:
            score += 0.05
        else:
            otm_ratio = min(1.5, spot_info["spot_deficit"] / eff_c)
            score -= (0.25 + 0.17 * otm_ratio)

    if tel["cvd_ready"]:
        if tel["aligned_cvd"] >= 0.25:
            score += 0.25
        elif tel["aligned_cvd"] <= -0.30:
            score -= 0.30
        elif tel["aligned_cvd"] <= -0.15:
            score -= 0.12

    if tel["micro_curling_for_us"] and tel["aligned_roc_3m"] >= 0.015:
        score += 0.20
    elif tel["micro_rolling_against_us"] and tel["aligned_roc_3m"] <= -0.015:
        score -= 0.22

    if tel["p15_for_us"] and tel["rvol_1m"] < 1.3:
        score += 0.12
    elif tel["p15_against_us"]:
        score -= 0.18

    if tel["oi_delta_15m_pct"] >= 0.15 and tel["aligned_taker_5m"] >= 0.10:
        score += 0.10
    elif tel["oi_delta_15m_pct"] <= -0.15 or tel["liq_adverse"]:
        score -= 0.15

    # Fast bid drop velocity penalty over recent 30s
    bid_path = trade.get("bid_path")
    if isinstance(bid_path, list) and len(bid_path) >= 2 and (max_peak - current_bid) >= 0.08:
        now_s = time.time()
        recent_hi = max((float(pt[1]) for pt in bid_path if len(pt) >= 2 and (now_s - float(pt[0])) <= 35.0), default=current_bid)
        if (recent_hi - current_bid) >= 0.08:
            score -= 0.15

    if 0 < seconds_left <= 150 and spot_info["has_spot"] and spot_info["spot_cushion"] < eff_c:
        score -= 0.25

    runner_score = round(max(-1.0, min(1.0, score)), 2)
    recovery_active = bool(tel["micro_curling_for_us"] and tel["aligned_cvd"] >= 0.15)
    return runner_score, recovery_active


def _stepped_profit_floor(
    entry_price: float,
    max_peak: float,
    peak_gain: float,
    peak_profit_pct: float,
    min_profit_bid: float,
) -> float:
    """Return high-water profit shield bid floor, never exceeding max_peak - 0.05."""
    if peak_profit_pct >= 0.70:
        floor_target = entry_price * 1.42
    elif peak_profit_pct >= 0.45:
        floor_target = entry_price * 1.24
    elif peak_profit_pct >= 0.25 or max_peak >= 0.78:
        floor_target = entry_price * 1.10
    else:
        floor_target = entry_price + 0.02
    capped_floor = min(floor_target, max(min_profit_bid, max_peak - 0.05))
    return round(max(min_profit_bid, capped_floor), 4)


def evaluate_ai_dynamic_exits(
    trade: dict,
    current_bid: float,
    current_ask: float,
    spot_price: float,
    strike_price: float,
    seconds_left: int,
    asset: Optional[str] = None,
    max_seen_bid: float = 0.0,
    trade_age_seconds: float = 0.0,
    market_snapshot: Optional[dict] = None,
    cushion_threshold: Optional[float] = None,
    disaster_threshold: Optional[float] = None,
) -> dict:
    """
    God-Tier Smart AI Position Watcher & Dynamic Exit Engine for 15M Binary Options.
    Watches every open trade post-entry across 6 live market signals (Spot cushion,
    90s CVD, 1m micro-trajectory, P15 bounce/rejection + RVOL, OKX perp OI/takers,
    and bid velocity) to:
      1. Let healthy ITM winners ride to $1.00 settlement (or scale out 50% at stalled peaks).
      2. Lock high-water profit floors (breakeven+ at +16%, escalating up to +42%) before peaks wipe out.
      3. Cut confirmed broken theses early (~-25%) in ~3 ticks while holding recoverable dips.
    """
    entry_price = float(trade.get("entry_price", 0.50))
    if entry_price <= 0:
        return {"should_close": False, "reason": "INVALID_ENTRY", "exit_price": current_bid}

    is_yes_side, eff_side = _resolve_trade_side(trade)
    spot_info = resolve_spot_cushion(
        trade=trade,
        side_or_direction=eff_side,
        spot_price=spot_price,
        strike_price=strike_price,
        asset=asset,
        cushion_threshold=cushion_threshold,
        disaster_threshold=disaster_threshold,
    )
    asset_norm = spot_info["asset_norm"]
    eff_cushion = spot_info["eff_cushion"]
    eff_disaster = spot_info["eff_disaster"]
    has_spot = spot_info["has_spot"]
    spot_cushion = spot_info["spot_cushion"]
    spot_deficit = spot_info["spot_deficit"]
    is_spot_in_money = spot_info["is_spot_in_money"]
    is_solid_itm = spot_info["is_solid_itm"]

    max_peak = max(float(max_seen_bid or 0.0), float(trade.get("max_seen_bid", 0.0) or 0.0), current_bid, entry_price)
    peak_gain = max_peak - entry_price
    peak_profit_pct = peak_gain / entry_price if entry_price > 0 else 0.0
    bid_loss_pct = (entry_price - current_bid) / entry_price if entry_price > 0 else 0.0
    mid_price = (current_bid + current_ask) / 2.0 if current_ask > 0 else current_bid
    mid_loss_pct = (entry_price - mid_price) / entry_price if entry_price > 0 else 0.0
    sec_left_int = int(seconds_left or 0)

    trade_count = max(1.0, float(trade.get("count", 1) or 1))
    trade_mode = str(trade.get("mode") or trade.get("trade_mode") or "PAPER").upper()
    latency_tax = 0.0 if trade_mode == "LIVE" else PAPER_LATENCY_TAX_DOLLARS

    tel = _get_live_watcher_telemetry(asset_norm, spot_price, is_yes_side, market_snapshot=market_snapshot)
    runner_score, recovery_active = _compute_runner_score(spot_info, tel, trade, current_bid, max_peak, sec_left_int)
    trade["ai_runner_score"] = runner_score
    net_ok = is_net_profitable_exit(entry_price, current_bid, count=trade_count, latency_tax_dollars=latency_tax)
    min_profit_bid = get_min_profitable_bid(entry_price, count=trade_count, latency_tax_dollars=latency_tax)

    # =========================================================================
    # STAGE 1: DEEP SETTLEMENT IMMUNITY (Ride $0.85+ Solid ITM to $1.00)
    # =========================================================================
    if is_solid_itm and max_peak >= 0.85 and current_bid >= max(min_profit_bid, entry_price + 0.12, max_peak - 0.14):
        trade["ai_trail_hit_count"] = 0
        trade["ai_trail_stop_price"] = round(max(min_profit_bid, max_peak - 0.14), 4)
        return {"should_close": False, "reason": "AI_DEEP_SETTLEMENT_IMMUNITY", "exit_price": current_bid}

    # =========================================================================
    # STAGE 2: 50/50 FREE-ROLL SCALE-OUT (Only on +55% non-solid-ITM stalls)
    # =========================================================================
    if (
        trade_count >= 4
        and not trade.get("partial_harvested")
        and not is_solid_itm
        and net_ok
        and peak_profit_pct >= 0.55
        and current_bid >= max(round(entry_price + 0.22, 4), 0.78)
        and runner_score < 0.15
    ):
        roi_pct = ((current_bid - entry_price) / entry_price) * 100.0
        return {
            "should_close": True,
            "partial_pct": 0.50,
            "reason": (
                f"AI_GODTIER_PARTIAL_SCALE (Banked 50% @ ${current_bid:.2f}, +{roi_pct:.1f}% ROI, "
                f"runner={runner_score:+.2f}, CVD={tel['aligned_cvd']:+.2f}, let 50% free-roll)"
            ),
            "exit_price": current_bid,
            "is_harvest": True,
        }

    # =========================================================================
    # STAGE 3: ADAPTIVE HIGH-WATER PROFIT SHIELD & SMART TRAILING STOP
    # =========================================================================
    # Require a strong expansion (+20c & +35% ROI, or $0.80+ peak with +12c) before arming trailing stop
    # so normal mid-candle swings never get choked early while momentum/CVD is still aligned.
    trail_activated = (peak_gain >= 0.20 and peak_profit_pct >= 0.35) or (max_peak >= 0.80 and peak_gain >= 0.12)
    if trail_activated and current_bid >= 0.05:
        stepped_floor = _stepped_profit_floor(entry_price, max_peak, peak_gain, peak_profit_pct, min_profit_bid)
        if is_solid_itm and runner_score >= 0.45:
            trail_dist = 0.15 if max_peak >= 0.82 else 0.17
            trail_regime = "GODMODE_WIDE_RUNNER"
        elif runner_score >= 0.15:
            trail_dist = 0.13 if max_peak >= 0.84 else 0.16
            trail_regime = "BALANCED_RUNNER"
        else:
            trail_dist = 0.14 if (is_spot_in_money and sec_left_int > 180) else (0.10 if max_peak >= 0.78 else 0.12)
            trail_regime = "TIGHT_REVERSAL_LOCK"

        trail_stop_price = round(max(stepped_floor, max_peak - trail_dist), 4)
        trade["ai_trail_stop_price"] = trail_stop_price

        # Hold solid-ITM winners to $1.00: deep_itm (>=1.5x cushion) or solid_itm with non-collapsed flow holds above breakeven
        deep_itm = bool(has_spot and spot_cushion >= (1.5 * eff_cushion))
        if (deep_itm and current_bid >= min_profit_bid) or (is_solid_itm and runner_score >= -0.35 and current_bid >= min_profit_bid):
            trade["ai_trail_hit_count"] = 0
            return {"should_close": False, "reason": "AI_SOLID_ITM_RUNNER_LOCK", "exit_price": current_bid}

        min_trail_exit_bid = max(min_profit_bid, round(entry_price + 0.08, 4))
        if current_bid <= trail_stop_price and current_bid >= min_trail_exit_bid and net_ok:
            # Don't bail early if spot is still ITM and either 1m micro-candles or aggressive CVD flow supports us
            if is_spot_in_money and current_bid > stepped_floor and (tel["micro_curling_for_us"] or (runner_score >= 0.15 and tel["aligned_cvd"] >= 0.30)):
                trade["ai_trail_hit_count"] = 0
                return {"should_close": False, "reason": f"AI_SMART_TRAIL_HOLDING_CURL (runner={runner_score:+.2f}, CVD={tel['aligned_cvd']:+.2f})", "exit_price": current_bid}
            hit_cnt = int(trade.get("ai_trail_hit_count", 0) or 0) + 1
            trade["ai_trail_hit_count"] = hit_cnt
            sharp_drop = (max_peak - current_bid) >= (trail_dist + 0.05) and not tel["micro_curling_for_us"]
            if hit_cnt >= 2 or sharp_drop:
                roi_pct = ((current_bid - entry_price) / entry_price) * 100.0
                return {
                    "should_close": True,
                    "reason": (
                        f"AI_SMART_TRAIL_PROFIT ({trail_regime}: Locked ${current_bid:.2f} vs peak ${max_peak:.2f}, "
                        f"floor ${trail_stop_price:.2f}, +{roi_pct:.1f}% ROI, runner={runner_score:+.2f}, "
                        f"1m={tel['aligned_roc_1m']:+.2f}%, CVD={tel['aligned_cvd']:+.2f}, cushion=${spot_cushion:.2f})"
                    ),
                    "exit_price": current_bid,
                    "is_harvest": True,
                }
        elif trade.get("ai_trail_hit_count", 0) > 0:
            trade["ai_trail_hit_count"] = 0
    elif is_solid_itm:
        trade["ai_trail_hit_count"] = 0
        trade["ai_trail_stop_price"] = None
        return {"should_close": False, "reason": "AI_SOLID_ITM_RUNNER_LOCK", "exit_price": current_bid}

    if is_spot_in_money and current_bid >= entry_price:
        return {"should_close": False, "reason": f"AI_SMART_TRAIL_RUNNING (runner={runner_score:+.2f})", "exit_price": current_bid}

    # =========================================================================
    # STAGE 4: RECOVERY-AWARE LOSS MINIMIZATION & CAPITAL PROTECTION
    # =========================================================================
    if current_bid >= 0.01 and trade_age_seconds >= 8.0:
        is_early_noise = (trade_age_seconds < 90.0)
        peaked_winner = (peak_profit_pct >= 0.18 or max_peak >= 0.76) and peak_gain >= 0.05

        # Stage 4C: Post-Peak Collapse Backstop (prevents $0.80 peak from ever becoming -$46 wipe)
        if peaked_winner and not is_spot_in_money and (current_bid <= max(0.10, entry_price - 0.03)) and not (0 < sec_left_int <= 90 and current_bid < 0.15):
            wick_cnt = int(trade.get("ai_sl_wick_count", 0) or 0) + 1
            trade["ai_sl_wick_count"] = wick_cnt
            if wick_cnt >= 2 or (has_spot and spot_deficit >= 0.60 * eff_cushion and runner_score <= -0.20):
                return {
                    "should_close": True,
                    "reason": (
                        f"AI_POST_PEAK_SHIELD_STOP (Protected @ ${current_bid:.2f} after ${max_peak:.2f} peak, "
                        f"runner={runner_score:+.2f}, {asset_norm} deficit=${spot_deficit:.2f})"
                    ),
                    "exit_price": current_bid,
                }

        # Hold recoverable dips when 1m trajectory + CVD actively curl back toward strike (unless extreme disaster)
        early_cut_ticks = 7 if (recovery_active and spot_deficit < eff_disaster) else 5
        struct_cut_ticks = 6 if (recovery_active and spot_deficit < eff_disaster) else 4

        # Stage 4A: Fast Early Thesis-Breakdown Cut (-40% when spot + momentum confirm thesis broke)
        # Requires >=120s age and >=2.25x cushion deficit (~$1.28+ ETH) so normal opening wiggles don't chop winners.
        _early_runner_gate = -0.25 if (has_spot and spot_deficit >= (2.75 * eff_cushion)) else -0.40
        if (
            not is_spot_in_money
            and trade_age_seconds >= 120.0
            and sec_left_int >= 120
            and has_spot
            and spot_deficit >= (2.25 * eff_cushion)
            and (bid_loss_pct >= 0.40 or mid_loss_pct >= 0.40)
            and current_bid >= 0.12
            and runner_score <= _early_runner_gate
        ):
            early_cut_cnt = int(trade.get("ai_early_cut_wick_count", 0) or 0) + 1
            trade["ai_early_cut_wick_count"] = early_cut_cnt
            if early_cut_cnt >= early_cut_ticks:
                return {
                    "should_close": True,
                    "reason": (
                        f"AI_EARLY_THESIS_BREAKDOWN_CUT (-{bid_loss_pct*100:.1f}%, {asset_norm} deficit ${spot_deficit:.2f}, "
                        f"runner={runner_score:+.2f}, 1m={tel['aligned_roc_1m']:+.2f}%, tick #{early_cut_cnt})"
                    ),
                    "exit_price": current_bid,
                    "is_early_momentum_cut": True,
                    "is_catastrophe": True,
                }
        elif trade.get("ai_early_cut_wick_count", 0) > 0:
            trade["ai_early_cut_wick_count"] = 0

        # Stage 4B: Catastrophic / Structural Spot Breakdown Stop (-34% to -45%)
        if not is_spot_in_money and not is_early_noise and has_spot and spot_deficit >= eff_disaster and (bid_loss_pct >= 0.42 or mid_loss_pct >= 0.42):
            cat_wick_cnt = int(trade.get("ai_catastrophe_wick_count", 0) or 0) + 1
            trade["ai_catastrophe_wick_count"] = cat_wick_cnt
            extreme_flash = (spot_deficit >= (2.0 * eff_disaster) and (bid_loss_pct >= 0.50 or mid_loss_pct >= 0.50) and cat_wick_cnt >= 2)
            fast_disaster = (runner_score <= -0.50 and cat_wick_cnt >= 2)
            if extreme_flash or fast_disaster or cat_wick_cnt >= 4:
                return {
                    "should_close": True,
                    "reason": f"AI_CATASTROPHE_DISASTER_STOP (-{bid_loss_pct*100:.1f}%, {asset_norm} deficit ${spot_deficit:.2f}, runner={runner_score:+.2f}, tick #{cat_wick_cnt})",
                    "exit_price": current_bid,
                    "is_catastrophe": True,
                }
        elif trade.get("ai_catastrophe_wick_count", 0) > 0:
            trade["ai_catastrophe_wick_count"] = 0

        if not is_spot_in_money and not is_early_noise:
            is_terminal_window = (0 < sec_left_int <= 90)
            # Stage 4D: Terminal Salvage Guard (15s-90s left: save >= $0.20, let < $0.15 lottery ride)
            if (
                15 <= sec_left_int <= 90
                and has_spot
                and spot_deficit >= eff_cushion
                and current_bid >= 0.20
                and runner_score <= -0.25
            ):
                wick_cnt = int(trade.get("ai_sl_wick_count", 0) or 0) + 1
                trade["ai_sl_wick_count"] = wick_cnt
                if wick_cnt >= 2:
                    return {
                        "should_close": True,
                        "reason": f"AI_TERMINAL_SALVAGE_STOP (T-{sec_left_int}s saved ${current_bid:.2f}, {asset_norm} deficit ${spot_deficit:.2f}, runner={runner_score:+.2f})",
                        "exit_price": current_bid,
                    }
            elif (
                sec_left_int > 90
                and has_spot
                and spot_deficit >= (1.75 * eff_cushion)
                and current_bid >= 0.12
                and (bid_loss_pct >= 0.42 or mid_loss_pct >= 0.42)
                and (not recovery_active or bid_loss_pct >= 0.48)
            ):
                wick_cnt = int(trade.get("ai_sl_wick_count", 0) or 0) + 1
                trade["ai_sl_wick_count"] = wick_cnt
                if wick_cnt >= struct_cut_ticks:
                    return {
                        "should_close": True,
                        "reason": f"AI_STRUCTURAL_STOP (-{bid_loss_pct*100:.1f}%, {asset_norm} deficit ${spot_deficit:.2f}, runner={runner_score:+.2f}, wick #{wick_cnt})",
                        "exit_price": current_bid,
                    }
            elif not peaked_winner and trade.get("ai_sl_wick_count", 0) > 0:
                trade["ai_sl_wick_count"] = 0
        else:
            if trade.get("ai_sl_wick_count", 0) > 0:
                trade["ai_sl_wick_count"] = 0

    return {"should_close": False, "reason": f"AI_HOLD_TO_SETTLEMENT (runner={runner_score:+.2f})", "exit_price": current_bid}
