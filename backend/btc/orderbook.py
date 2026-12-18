import logging
from typing import Any, Dict

logger = logging.getLogger(__name__)

def fetch_coinbase_orderbook_imbalance(asset: str = "BTC") -> float:
    """
    Fetches the Level 2 Orderbook from Coinbase for the given asset (e.g., 'BTC', 'SOL', 'DOGE').
    Delegates to backend.btc.data_fetcher.get_coinbase_orderbook_imbalance to utilize the thread-locked
    in-memory cache and prevent uncached redundant REST calls.
    Returns an imbalance score between -1.0 and 1.0 (or percentage / 100.0).
    Positive -> More buy pressure (Bids > Asks)
    Negative -> More sell pressure (Asks > Bids)
    """
    try:
        from backend.btc.data_fetcher import get_coinbase_orderbook_imbalance
        res = get_coinbase_orderbook_imbalance(asset=asset)
        if isinstance(res, dict):
            # get_coinbase_orderbook_imbalance returns 'imbalance' as percentage: ((bid_vol - ask_vol) / total_vol) * 100.0
            # fetch_coinbase_orderbook_imbalance returns score between -1.0 and 1.0
            raw_imb = res.get("imbalance", 0.0)
            return float(raw_imb or 0.0) / 100.0
        return 0.0
    except Exception as e:
        logger.warning(f"[Orderbook] Failed to fetch Coinbase L2 orderbook via data_fetcher for {asset}: {e}")
        return 0.0

