import re
from backend.sports_engine.math.devig import devig_kalshi_two_way


def calculate_empirical_90_hit_rate(cand: dict) -> float:
    """
    Computes empirical/devigged hit rate for heavy-favorite (88c-95c) sports lines.
    Prefers authentic historical hit rate / calibrated model probability if provided,
    otherwise uses power-devigged Kalshi two-way probability without synthetic +1.5% inflation.
    """
    tk = str(cand.get("ticker") or "").upper()
    sub = str(cand.get("sub_title") or cand.get("line") or cand.get("team") or "").upper()
    side = str(cand.get("side") or "YES").upper()
    price = float(cand.get("price") or 0.90)
    if price > 1.0:
        price /= 100.0

    # User directive: Total ban on NBA Total points Overs (severe pace & cold-shooting variance)
    if "NBA" in tk and "TOTAL" in tk and side == "YES":
        return 0.0

    # 1. Prefer authentic upstream empirical hit rate / calibrated model probability if present
    for k in ("empirical_rate", "historical_hit_rate", "l20_hit_rate", "l10_hit_rate", "model_prob"):
        val = cand.get(k)
        if val is not None:
            try:
                fv = float(val)
                if 0.0 < fv <= 1.0:
                    return round(fv * 100.0, 1)
                if 1.0 < fv <= 100.0:
                    return round(fv, 1)
            except (ValueError, TypeError):
                pass

    # 2. Devig two-way Kalshi book when quotes are available (never add fake edge above ask)
    fair_p, _ = devig_kalshi_two_way(
        cand.get("yes_ask"),
        cand.get("no_ask"),
        cand.get("yes_bid"),
        cand.get("no_bid"),
        side=side,
    )
    if fair_p is not None and 0.0 < fair_p < 1.0:
        return round(fair_p * 100.0, 1)

    # 3. Single-sided conservative baseline (no synthetic +1.5% inflation above ask)
    return round(min(99.0, max(1.0, price * 100.0)), 1)
