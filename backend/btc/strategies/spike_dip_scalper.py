"""
15M Volatility Spike & Dip Scalper for Kalshi Crypto Contracts.
"""
import math
import logging
from typing import Dict, Any, Optional

logger = logging.getLogger(__name__)


class SpikeDipScalper:
    @staticmethod
    def calculate_fair_value_prob(spot_price: float, strike_price: float, atr: float = 120.0, side: str = "YES") -> float:
        eff_atr = max(atr, 20.0)
        dist = spot_price - strike_price
        z = dist / (eff_atr * 0.75)
        p_yes = 1.0 / (1.0 + math.exp(-max(min(z, 10.0), -10.0)))
        return round(p_yes if side.upper() == "YES" else (1.0 - p_yes), 4)

    @classmethod
    def evaluate_opportunity(
        cls,
        ticker: str,
        spot_price: float,
        strike_price: float,
        yes_bid: float,
        yes_ask: float,
        no_bid: float,
        no_ask: float,
        seconds_left: int,
        atr: float = 100.0,
        min_edge_cents: float = 3.5,
    ) -> Optional[Dict[str, Any]]:
        fair_yes = cls.calculate_fair_value_prob(spot_price, strike_price, atr, "YES")
        fair_no = 1.0 - fair_yes
        min_edge = min_edge_cents / 100.0

        # Dip Buy YES
        if fair_yes >= 0.48 and 0.15 <= yes_ask <= 0.40:
            edge = fair_yes - yes_ask
            if edge >= min_edge:
                return {
                    "action": "BUY",
                    "side": "YES",
                    "ticker": ticker,
                    "target_price": yes_ask,
                    "fair_value": fair_yes,
                    "edge_cents": round(edge * 100.0, 1),
                    "setup_type": "15M_DIP_SCALP",
                    "reason": f"15M DIP SCALP: YES ask at ${yes_ask:.2f} is deep discount vs fair value ${fair_yes:.2f} (+{edge*100:.1f}¢ edge)",
                    "expected_tp_price": min(0.90, round(yes_ask * 1.35, 2)),
                }

        # Spike Fade (Buy Cheap NO)
        if fair_no >= 0.48 and 0.15 <= no_ask <= 0.40:
            edge = fair_no - no_ask
            if edge >= min_edge:
                return {
                    "action": "BUY",
                    "side": "NO",
                    "ticker": ticker,
                    "target_price": no_ask,
                    "fair_value": fair_no,
                    "edge_cents": round(edge * 100.0, 1),
                    "setup_type": "15M_SPIKE_FADE",
                    "reason": f"15M SPIKE FADE: NO ask at ${no_ask:.2f} is deep discount vs fair value ${fair_no:.2f} (+{edge*100:.1f}¢ edge)",
                    "expected_tp_price": min(0.90, round(no_ask * 1.35, 2)),
                }
        return None
