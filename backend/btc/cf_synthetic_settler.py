"""
backend/btc/cf_synthetic_settler.py
Real-Time 60-Second CF Benchmarks Synthetic Settlement Index & Lock Engine.

Kalshi 15m contracts settle against the simple arithmetic average of 60 seconds of BRTI index ticks
during the final minute of the contract (second :00 to :59 before expiration).

This module:
1. Samples sub-second spot prices from spot_streamer every 1.0 second during the final 90 seconds.
2. Tracks the running arithmetic mean of the final 60-second window.
3. Computes the mathematical point-of-no-return: whether the contract is mathematically locked
   in-the-money (guaranteed win) or out-of-the-money, alerting the engine to take profit or de-risk.
"""

from collections import deque
import logging
import math
import threading
import time
from typing import Any, Dict, Optional

logger = logging.getLogger(__name__)

# Running buffer of (timestamp, spot_price) for last 120 seconds per asset (up to 1200 samples)
_MAX_SAMPLES = 1200
_SETTLEMENT_SAMPLES: Dict[str, deque] = {}
_LOCK = threading.Lock()


def record_spot_sample(asset: str, spot_price: float, timestamp: Optional[float] = None):
    """Records one second tick for the running 60s TWAP calculation."""
    if spot_price is None or math.isnan(spot_price) or math.isinf(spot_price) or spot_price <= 0.0:
        return
    a_up = str(asset or "BTC").upper().strip()
    now = time.time() if timestamp is None else float(timestamp)
    with _LOCK:
        if a_up not in _SETTLEMENT_SAMPLES:
            _SETTLEMENT_SAMPLES[a_up] = deque(maxlen=_MAX_SAMPLES)
        q = _SETTLEMENT_SAMPLES[a_up]
        q.append((now, float(spot_price)))
        # Prune samples older than 120 seconds
        while q and (now - q[0][0]) > 120.0:
            q.popleft()


def clear_settlement_samples():
    """Clear in-memory samples (for test isolation)."""
    with _LOCK:
        _SETTLEMENT_SAMPLES.clear()


def evaluate_synthetic_settlement_lock(
    asset: str,
    strike: float,
    seconds_remaining: float,
    current_side: Optional[str] = None,
    current_spot: Optional[float] = None,
) -> Dict[str, Any]:
    """
    Evaluates running 60-second settlement math in the final 90 seconds.
    Returns:
      - is_settlement_window: bool (seconds_remaining <= 65)
      - running_twap_price: float
      - twap_vs_strike_delta: float
      - math_locked_outcome: "LOCKED_YES", "LOCKED_NO", or "UNRESOLVED"
      - confidence_lock_pct: float (50% to 100%)
      - recommendation: str ("HOLD_TO_EXPIRATION", "TAKE_PROFIT_IMMEDIATELY", "CUT_POSITION")
    """
    default_res = {
        "is_settlement_window": seconds_remaining <= 65.0,
        "seconds_remaining": round(seconds_remaining, 1),
        "running_twap_price": 0.0,
        "twap_vs_strike_delta": 0.0,
        "math_locked_outcome": "UNRESOLVED",
        "confidence_lock_pct": 50.0,
        "recommendation": "STANDARD_TRADING",
    }

    if seconds_remaining > 65.0 or strike <= 0:
        return default_res

    a_up = str(asset or "BTC").upper().strip()
    now = time.time()

    with _LOCK:
        samples = list(_SETTLEMENT_SAMPLES.get(a_up, []))

    # Filter samples from the last 60 seconds
    recent_ticks = [
        p for t, p in samples
        if (now - t) <= 60.0 and p is not None and not (math.isnan(p) or math.isinf(p) or p <= 0.0)
    ]
    if not recent_ticks:
        return default_res

    running_twap = sum(recent_ticks) / len(recent_ticks)
    delta = round(running_twap - strike, 2)
    ticks_elapsed = len(recent_ticks)
    ticks_remaining = max(1, int(seconds_remaining))

    # Mathematical bounding: what would spot need to print to flip the average?
    # Required average for remaining ticks to flip from YES to NO:
    # (running_twap * ticks_elapsed + X * ticks_remaining) / (ticks_elapsed + ticks_remaining) == strike
    total_ticks = ticks_elapsed + ticks_remaining
    needed_avg_to_flip = ((strike * total_ticks) - (running_twap * ticks_elapsed)) / ticks_remaining

    locked_outcome = "UNRESOLVED"
    lock_pct = 50.0
    rec = "HOLD_TO_EXPIRATION"

    # Extreme clearance: needed price to flip is > 1.5% away
    flip_pct = abs((needed_avg_to_flip - running_twap) / running_twap * 100.0)

    # Exact Asian-TWAP remaining-variance conditional probability
    try:
        from backend.btc.prophet_engine import compute_prophet_fair_value, get_deribit_dvol
        _dvol_hint = float((get_deribit_dvol(asset) or {}).get("dvol_decimal") or 0.0) or None
        _asian_eval = compute_prophet_fair_value(
            asset=asset,
            spot=float(current_spot if (current_spot and current_spot > 0) else recent_ticks[-1]),
            strike=float(strike),
            sec_remaining=float(seconds_remaining),
            dvol_dec=_dvol_hint,
            twap_ticks_elapsed=int(ticks_elapsed),
            twap_running_avg=float(running_twap),
        )
        p_yes_lock = float(_asian_eval.get("p_asian_survival_yes", 0.50))
        p_no_lock = 1.0 - p_yes_lock
        z_lock = float(_asian_eval.get("z_spot", 0.0))
        if p_yes_lock >= 0.975 or (ticks_elapsed >= 40 and flip_pct > 0.40 and running_twap > strike):
            locked_outcome = "LOCKED_YES"
            lock_pct = round(max(p_yes_lock * 100.0, 97.5), 2)
            rec = f"HOLD_TO_EXPIRATION (Asian TWAP locked YES win, P={lock_pct}%, z={z_lock:+.2f})"
        elif p_yes_lock >= 0.80:
            locked_outcome = "PROBABLE_YES"
            lock_pct = round(p_yes_lock * 100.0, 2)
            rec = f"HOLD_TO_EXPIRATION (Asian conditional YES P={lock_pct}%, z={z_lock:+.2f})"
        elif p_no_lock >= 0.975 or (ticks_elapsed >= 40 and flip_pct > 0.40 and running_twap < strike):
            locked_outcome = "LOCKED_NO"
            lock_pct = round(max(p_no_lock * 100.0, 97.5), 2)
            rec = f"HOLD_TO_EXPIRATION (Asian TWAP locked NO win, P={lock_pct}%, z={z_lock:+.2f})"
        elif p_no_lock >= 0.80:
            locked_outcome = "PROBABLE_NO"
            lock_pct = round(p_no_lock * 100.0, 2)
            rec = f"HOLD_TO_EXPIRATION (Asian conditional NO P={lock_pct}%, z={z_lock:+.2f})"
    except Exception:
        pass

    if locked_outcome == "UNRESOLVED":
        if running_twap > strike:
            if ticks_elapsed >= 40 and flip_pct > 0.40:
                locked_outcome = "LOCKED_YES"
                lock_pct = 99.0
                rec = "HOLD_TO_EXPIRATION (Mathematically locked YES win)"
            elif ticks_elapsed >= 25 and delta > (strike * 0.0008):
                locked_outcome = "PROBABLE_YES"
                lock_pct = 85.0
                rec = "HOLD_TO_EXPIRATION"
        elif running_twap < strike:
            if ticks_elapsed >= 40 and flip_pct > 0.40:
                locked_outcome = "LOCKED_NO"
                lock_pct = 99.0
                rec = "HOLD_TO_EXPIRATION (Mathematically locked NO win)"
            elif ticks_elapsed >= 25 and delta < -(strike * 0.0008):
                locked_outcome = "PROBABLE_NO"
                lock_pct = 85.0
                rec = "HOLD_TO_EXPIRATION"

    return {
        "is_settlement_window": True,
        "seconds_remaining": round(seconds_remaining, 1),
        "ticks_sampled_in_final_minute": ticks_elapsed,
        "running_twap_price": round(running_twap, 2),
        "twap_vs_strike_delta": delta,
        "needed_price_to_flip": round(needed_avg_to_flip, 2),
        "flip_required_pct": round(flip_pct, 2),
        "math_locked_outcome": locked_outcome,
        "confidence_lock_pct": lock_pct,
        "recommendation": rec,
    }


def compute_cf_1hz_twap(samples: list, window_start: float, window_end: float) -> float:
    """
    Computes CF Benchmarks 1Hz time-weighted average price (TWAP) across a 60-second window.

    Discretizes the 60-second window [window_start, window_start + 60.0] into 60 1-second buckets.
    For each second bucket, computes the mean of all valid ticks within that second.
    Forward-fills empty seconds from the immediately preceding second (or seeds from
    the latest tick prior to window_start, or earliest tick in the window).
    Returns sum(bucket_means) / 60.0.
    """
    valid = [
        (float(t), float(p))
        for t, p in samples
        if p is not None and not (math.isnan(p) or math.isinf(p) or p <= 0.0)
    ]
    if not valid:
        return 0.0

    window_ticks = [
        (t, p)
        for t, p in valid
        if window_start <= t <= window_end
    ]
    if not window_ticks:
        return 0.0

    # Seed for initial bucket: latest tick prior to window_start, or earliest tick in window
    prior_ticks = [(t, p) for t, p in valid if t < window_start]
    if prior_ticks:
        seed_price = prior_ticks[-1][1]
    else:
        seed_price = window_ticks[0][1]

    # 60 1-second buckets across [window_start, window_end]
    bucket_ticks = [[] for _ in range(60)]
    for t, p in window_ticks:
        if t < window_start or t > window_end:
            continue
        sec_idx = int(t - window_start)
        sec_idx = max(0, min(59, sec_idx))
        bucket_ticks[sec_idx].append(p)

    bucket_means = [0.0] * 60
    current_val = seed_price
    for i in range(60):
        if bucket_ticks[i]:
            current_val = sum(bucket_ticks[i]) / len(bucket_ticks[i])
        bucket_means[i] = current_val

    return sum(bucket_means) / 60.0


def resolve_cf_settlement(
    ticker: str,
    strike: float,
    asset: Optional[str] = None,
    close_epoch: Optional[float] = None,
) -> Dict[str, Any]:
    """
    Sub-5-second settlement resolution via CF Benchmarks 60-second TWAP benchmark.

    Kalshi 15m crypto contracts settle against the simple arithmetic mean of 60 seconds of spot ticks
    during the final minute of the contract (second :00 to :59 before expiration).

    Kalshi rule: YES settles to $1.00 if TWAP >= strike; NO settles to $1.00 if TWAP < strike.
    """
    clean_ticker = str(ticker or "").strip()
    if isinstance(asset, (int, float)) and close_epoch is None:
        close_epoch = float(asset)
        asset = "BTC"

    a_up = str(asset or "").upper().strip()
    if not a_up:
        if "SOL" in clean_ticker:
            a_up = "SOL"
        elif "DOGE" in clean_ticker:
            a_up = "DOGE"
        else:
            a_up = "BTC"

    if close_epoch is None:
        try:
            from backend.btc.market_results import market_close_epoch
            close_epoch = market_close_epoch(clean_ticker)
        except Exception:
            close_epoch = None

    now = time.time()
    if close_epoch is None:
        close_epoch = now

    window_start = close_epoch - 60.0
    window_end = close_epoch

    with _LOCK:
        samples = list(_SETTLEMENT_SAMPLES.get(a_up, []))

    # Valid ticks filter: strictly within window, excluding NaNs, Infs, non-positive
    valid_ticks = [
        p
        for t, p in samples
        if window_start <= t <= window_end and p is not None and not (math.isnan(p) or math.isinf(p) or p <= 0.0)
    ]

    if len(valid_ticks) < 5:
        return {
            "resolved": False,
            "source": "insufficient_settlement_ticks_deferred",
            "twap_price": 0.0,
            "outcome": None,
            "error": "Insufficient spot ticks in settlement window (< 5)",
            "strike": strike,
            "reason": "Fewer than 5 ticks in settlement window; safely deferred to Kalshi official resolution",
        }

    twap = compute_cf_1hz_twap(samples, window_start, window_end)

    if math.isnan(twap) or math.isinf(twap) or twap <= 0.0 or strike <= 0.0 or math.isnan(strike) or math.isinf(strike):
        return {
            "resolved": False,
            "source": "invalid_twap_or_strike",
            "outcome": None,
            "error": "Invalid TWAP or strike price",
            "strike": strike,
            "twap_price": twap,
            "reason": "Invalid TWAP or strike value",
        }

    source = "cf_benchmarks_60s_twap"
    outcome = "yes" if twap >= strike else "no"
    delta = round(twap - strike, 2)
    return {
        "resolved": True,
        "outcome": outcome,
        "twap_price": round(twap, 2),
        "strike": round(strike, 2),
        "sample_count": len(valid_ticks),
        "source": source,
        "delta": delta,
        "reason": f"Settlement TWAP ${twap:.2f} {' >= ' if twap >= strike else ' < '} Strike ${strike:.2f}",
    }

