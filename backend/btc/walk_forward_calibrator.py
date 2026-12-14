"""Walk-forward self-calibrator grounded in live/paper settled fills in users.db."""
from __future__ import annotations

import logging
import os
import sqlite3
import time
from typing import Dict, Optional, Tuple

logger = logging.getLogger(__name__)

_DB_PATH = os.path.join(
    os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
    "data",
    "users.db",
)
_CACHE_TTL_S = 900.0  # Refresh every 15 minutes
_MIN_BUCKET_SAMPLES = 15

_cache: Dict[str, object] = {
    "ts": 0.0,
    "stats": {},
}


def _price_bucket(price: float) -> str:
    if price < 0.45:
        return "low_35_44"
    if price < 0.58:
        return "mid_45_57"
    return "high_58_72"


def refresh_calibration_stats(force: bool = False) -> Dict[Tuple[str, str, str], Dict[str, float]]:
    """Aggregate settled KXBTC15M win rates by (asset, side, price_bucket)."""
    now = time.time()
    if not force and (now - float(_cache["ts"])) < _CACHE_TTL_S and _cache["stats"]:
        return _cache["stats"]  # type: ignore[return-value]

    stats: Dict[Tuple[str, str, str], Dict[str, float]] = {}
    if not os.path.exists(_DB_PATH):
        _cache["ts"] = now
        _cache["stats"] = stats
        return stats

    try:
        conn = sqlite3.connect(_DB_PATH, timeout=2.0)
        cur = conn.cursor()
        rows = cur.execute(
            """
            SELECT ticker, side, entry_price, pnl
            FROM trades
            WHERE status = 'CLOSED'
              AND (ticker LIKE 'KXBTC15M%')
              AND entry_price IS NOT NULL
              AND pnl IS NOT NULL
            ORDER BY settled_at DESC
            LIMIT 600
            """
        ).fetchall()
        conn.close()

        buckets: Dict[Tuple[str, str, str], list] = {}
        for ticker, side, entry_price, pnl in rows:
            t_u = str(ticker or "").upper()
            asset = "BTC" if "KXBTC15M" in t_u else ""
            side_u = str(side or "").upper()
            if not asset or side_u not in ("YES", "NO"):
                continue
            try:
                ep = float(entry_price)
                p = float(pnl)
            except (TypeError, ValueError):
                continue
            key = (asset, side_u, _price_bucket(ep))
            buckets.setdefault(key, []).append(1.0 if p > 0.0 else 0.0)

        for key, outcomes in buckets.items():
            n = len(outcomes)
            if n >= _MIN_BUCKET_SAMPLES:
                wr = sum(outcomes) / n
                stats[key] = {"n": float(n), "win_rate": round(wr, 4)}

        _cache["ts"] = now
        _cache["stats"] = stats
    except Exception as exc:
        logger.debug(f"[WalkForward] Calibration refresh skipped: {exc}")

    return stats


def get_calibration_adjustment(asset: str, side: str, ask_price: Optional[float]) -> Dict[str, float]:
    """
    Return a bounded confidence adjustment (-4.0 to +4.0) and cushion multiplier (0.90 to 1.15)
    based on out-of-sample win rate for (asset, side, price_bucket).
    """
    if ask_price is None or ask_price <= 0.0:
        return {"conf_delta": 0.0, "cushion_mult": 1.0, "win_rate": 0.0, "samples": 0.0}

    stats = refresh_calibration_stats()
    key = (str(asset).upper(), str(side).upper(), _price_bucket(float(ask_price)))
    bucket = stats.get(key)
    if not bucket:
        return {"conf_delta": 0.0, "cushion_mult": 1.0, "win_rate": 0.0, "samples": 0.0}

    wr = bucket["win_rate"]
    n = bucket["n"]
    # Center around 55% baseline win rate
    if wr >= 0.65:
        return {"conf_delta": 4.0, "cushion_mult": 0.92, "win_rate": wr, "samples": n}
    if wr >= 0.58:
        return {"conf_delta": 2.0, "cushion_mult": 0.96, "win_rate": wr, "samples": n}
    if wr <= 0.42:
        return {"conf_delta": -4.0, "cushion_mult": 1.15, "win_rate": wr, "samples": n}
    if wr <= 0.48:
        return {"conf_delta": -2.0, "cushion_mult": 1.08, "win_rate": wr, "samples": n}
    return {"conf_delta": 0.0, "cushion_mult": 1.0, "win_rate": wr, "samples": n}
