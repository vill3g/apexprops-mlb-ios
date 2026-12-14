"""
Authoritative Kalshi MVE parlay net-of-fee pricing and two-way quote derivation.
Single source of truth used by ladder_picker, ladder_executor, and engine_sports.
"""

import math
from typing import Dict, Any, Tuple

# Hardcoded institutional floor: >= 100.0% net profit after Kalshi MVE fees requires combined P <= 0.4800
R90_MAX_COMB_PRICE: float = 0.4800
R90_MIN_NET_ROI_PCT: float = 100.0


def calc_kalshi_net_parlay_payout(wager: float, combined_prob: float) -> Dict[str, Any]:
    """
    Exact Kalshi MVE parlay net payout after:
      1. 1-cent ask ceiling rounding: mve_ask = ceil(P * 100) / 100
      2. Kalshi taker fee: fee_per_contract = round(0.07 * mve_ask * (1 - mve_ask), 4)
      3. Integer contract sizing: contracts = floor(wager / (mve_ask + fee_per_contract))
    """
    w = max(0.0, float(wager or 0.0))
    p = max(0.01, min(0.99, float(combined_prob or 0.50)))
    mve_ask = min(0.99, math.ceil(round(p * 100.0, 6)) / 100.0)
    fee_per_c = round(0.07 * mve_ask * (1.0 - mve_ask), 4)
    cost_per_c = round(mve_ask + fee_per_c, 4)

    if w <= 0.0 or cost_per_c <= 0.0:
        return {
            "mve_ask": mve_ask,
            "fee_per_contract": fee_per_c,
            "cost_per_contract": cost_per_c,
            "contracts": 0,
            "total_cost": 0.0,
            "net_payout": 0.0,
            "net_profit": 0.0,
            "net_roi_pct": 0.0,
        }

    contracts = math.floor((w / cost_per_c) * 100.0) / 100.0
    if contracts <= 0:
        # Compute theoretical per-contract ROI even if wager < 0.01 contract
        theo_roi = round(((1.0 - cost_per_c) / cost_per_c) * 100.0, 1)
        return {
            "mve_ask": mve_ask,
            "fee_per_contract": fee_per_c,
            "cost_per_contract": cost_per_c,
            "contracts": 0.0,
            "total_cost": 0.0,
            "net_payout": 0.0,
            "net_profit": 0.0,
            "net_roi_pct": theo_roi,
        }

    total_cost = round(contracts * cost_per_c, 2)
    leftover = round(max(0.0, w - total_cost), 2)
    net_payout = round(float(contracts) + leftover, 2)
    net_profit = round(net_payout - w, 2)
    net_roi_pct = round((net_profit / max(0.01, w)) * 100.0, 1)
    return {
        "mve_ask": mve_ask,
        "fee_per_contract": fee_per_c,
        "cost_per_contract": cost_per_c,
        "contracts": round(contracts, 2),
        "total_cost": total_cost,
        "net_payout": net_payout,
        "net_profit": net_profit,
        "net_roi_pct": net_roi_pct,
    }


def derive_two_way_quotes(
    yes_bid: Any,
    yes_ask: Any,
    no_bid: Any,
    no_ask: Any,
) -> Tuple[float, float, float, float]:
    """
    Normalizes Kalshi market quotes and derives complementary NO/YES prices whenever
    Kalshi's cache omits one side of the orderbook (no_ask = 1 - yes_bid, no_bid = 1 - yes_ask).
    """
    yb = float(yes_bid or 0.0)
    ya = float(yes_ask or 0.0)
    nb = float(no_bid or 0.0)
    na = float(no_ask or 0.0)

    if ya > 0.0 and nb <= 0.0:
        nb = max(0.01, round(1.0 - ya, 4))
    if yb > 0.0 and na <= 0.0:
        na = min(0.99, round(1.0 - yb, 4))
    if na > 0.0 and yb <= 0.0:
        yb = max(0.01, round(1.0 - na, 4))
    if nb > 0.0 and ya <= 0.0:
        ya = min(0.99, round(1.0 - nb, 4))
    return yb, ya, nb, na
