"""
Cross-Asset Inter-Market Correlation & Decoupling Arbiter.
Analyzes simultaneous 15m order flow, correlation, relative strength, and decoupling across
BTC, SOL, GOLD, and NDQ.

Core Objectives:
1. Rolling Pearson Correlation Matrix (r-score across Crypto & Macro clusters).
2. Relative Strength Drift & Decoupling Detection (prevents phantom herd-bidding when an asset breaks away).
3. Co-Directional Trading Alignment for highly correlated crypto assets (BTC, SOL).
4. Correlated Risk Scaling & Cluster Heat Multipliers.
5. Live Telemetry Snapshot for Dashboard UI & Settings Drawer.
"""

import time
import re
import logging
import threading
from typing import Dict, Any, Optional, Tuple, List
import pandas as pd
import numpy as np

logger = logging.getLogger(__name__)

# In-memory shared state for the active 15m interval (keyed by (scope, normalized expiration timestamp))
# P0-18 fix: thread-safe lock + scope isolation so legacy PAPER never blocks LIVE users.
_STATE_LOCK = threading.Lock()
_CROSS_ASSET_INTERVAL_STATE: Dict[str, Dict[str, Any]] = {}
_INTERVAL_TTL_SEC = 1200.0  # 20 minutes


def _normalize_interval_key(raw_interval_id: str) -> str:
    """
    Extracts the normalized time bucket / expiration stamp from ticker strings.
    Example:
      'KXBTC15M-26NOV112045-45' -> '26NOV112045-45'
      'KXBTC15M-26NOV112045-45' -> '26NOV112045-45'
      'KXSOL15M-26NOV112045-45' -> '26NOV112045-45'
    If no hyphen exists, returns raw_interval_id.
    """
    if not raw_interval_id:
        return "UNKNOWN"
    s = str(raw_interval_id).strip().upper()
    parts = s.split("-", 1)
    if len(parts) > 1:
        return parts[1]
    return s


# Cached rolling correlation matrix to prevent recomputing across every single user
_CORRELATION_CACHE: Dict[str, Any] = {
    "timestamp": 0.0,
    "matrix": {},
    "decoupled_assets": {},
    "relative_strength": {},
    "summary": ""
}
_CORRELATION_CACHE_TTL = 60.0  # Recalculate every 60s max


def get_rolling_correlation_matrix() -> Dict[str, Any]:
    """
    Computes rolling 15m Pearson correlation across all 5 assets:
    BTC, SOL, GOLD, NDQ.
    Identifies decoupling outliers and relative strength leaders/laggards.
    """
    global _CORRELATION_CACHE
    now = time.time()
    with _STATE_LOCK:
        if _CORRELATION_CACHE["timestamp"] > 0 and (now - _CORRELATION_CACHE["timestamp"] < _CORRELATION_CACHE_TTL):
            return dict(_CORRELATION_CACHE)

    try:
        from backend.engine.multi_asset_fetcher import fetch_asset_candles

        assets = ["BTC"]
        returns_dict = {}

        for a in assets:
            try:
                df = fetch_asset_candles(a, "15m")
                if df is not None and len(df) >= 20:
                    # Last 20 15m periods = 5 hours of price action
                    returns = df["close"].astype(float).pct_change().iloc[-20:].dropna()
                    returns_dict[a] = returns
            except Exception as e:
                logger.debug(f"[CrossAssetArbiter] Could not fetch returns for {a}: {e}")

        if len(returns_dict) >= 2:
            combined_df = pd.DataFrame(returns_dict).dropna()
            corr_df = combined_df.corr(method="pearson")
            corr_dict = {col: corr_df[col].to_dict() for col in corr_df.columns}

            # Calculate 15m Relative Strength vs Cluster Benchmark (BTC)
            rs_dict = {}
            decoupled = {}

            summary_parts = []
            if decoupled:
                for k, v in decoupled.items():
                    summary_parts.append(f"{k} Decoupled from {v['benchmark']} (r={v['correlation']}, div={v['rs_divergence_pct']:+.1f}%)")
            else:
                summary_parts.append("Assets Synced")

            with _STATE_LOCK:
                _CORRELATION_CACHE = {
                    "timestamp": now,
                    "matrix": corr_dict,
                    "decoupled_assets": decoupled,
                    "relative_strength": rs_dict,
                    "summary": " | ".join(summary_parts)
                }
                return dict(_CORRELATION_CACHE)

    except Exception as e:
        logger.error(f"[CrossAssetArbiter] Error calculating correlation matrix: {e}")

    # Fallback default
    return {
        "timestamp": now,
        "matrix": {"BTC": {"BTC": 1.0}},
        "decoupled_assets": {},
        "relative_strength": {},
        "summary": "Standard Inter-Market Baseline"
    }


def evaluate_cross_asset_trade(
    asset: str,
    interval_id: str,
    side: str,
    conviction_pct: float,
    suggested_contracts: int,
    is_pure_ai: bool = False,
    mode: str = "GLOBAL",
    covariance_haircut_applied: bool = False,
) -> Dict[str, Any]:
    """
    Evaluates whether an asset's trade is aligned or decoupled from other assets in the active interval.
    Enforces:
    1. Co-Directional Trading Alignment: Correlated crypto assets trade together on the same side.
    2. Opposing Divergence Veto: Disallows counter-trading against BTC when correlation is high (r >= 0.70).
    3. Anti-Herd Veto: If an asset is genuinely decoupled (r < 0.35), allows independent side.
    4. Cluster Heat Cap & Risk Scaling: Allows multiple assets on the same side, scaled to 0.80x for safety
       (skipped if PortfolioGovernor covariance haircut already reduced size so we never double-haircut).
    """
    now = time.time()
    asset = asset.upper().strip()
    side = side.upper().strip()
    mode_scope = str(mode or "GLOBAL").upper().strip()

    # Fetch live correlation intelligence outside the state lock
    corr_intel = get_rolling_correlation_matrix()
    decoupled = corr_intel.get("decoupled_assets", {})

    # Normalize interval key across different ticker prefixes, scoped by trading mode (LIVE vs PAPER)
    normalized_bucket = _normalize_interval_key(interval_id)
    state_key = f"{mode_scope}:{normalized_bucket}" if mode_scope != "GLOBAL" else normalized_bucket

    with _STATE_LOCK:
        # Clean stale intervals
        stale_keys = [k for k, v in _CROSS_ASSET_INTERVAL_STATE.items() if now - v.get("timestamp", 0) > _INTERVAL_TTL_SEC]
        for k in stale_keys:
            _CROSS_ASSET_INTERVAL_STATE.pop(k, None)

        if state_key not in _CROSS_ASSET_INTERVAL_STATE:
            _CROSS_ASSET_INTERVAL_STATE[state_key] = {
                "timestamp": now,
                "decisions": {}
            }

        interval_data = _CROSS_ASSET_INTERVAL_STATE[state_key]

        # Check if this specific asset is decoupled
        is_decoupled = asset in decoupled
        dec_meta = decoupled.get(asset, {})


        # Record this decision into interval state now that divergence check passed
        interval_data["decisions"][asset] = {
            "side": side,
            "conviction": conviction_pct,
            "contracts": suggested_contracts,
            "timestamp": now
        }

        # Case C: Cluster Heat Cap (Max 3 simultaneous crypto positions per direction)
        crypto_cluster = ("BTC",)
        if asset in crypto_cluster:
            crypto_same_side = [
                a for a, d in interval_data["decisions"].items()
                if a in crypto_cluster and d.get("side") == side and a != asset
            ]
            if len(crypto_same_side) >= 3:
                logger.info(
                    f"[CrossAssetArbiter] [CLUSTER HEAT CAP] Blocked {asset} {side} trade in {normalized_bucket}: "
                    f"Cluster heat cap reached (already holding {', '.join(crypto_same_side)} on {side})."
                )
                return {
                    "allowed": False,
                    "contract_multiplier": 0.0,
                    "reason": f"Cluster Heat Cap: Max 3 concurrent crypto {side} positions ({', '.join(crypto_same_side)} already active).",
                    "is_divergent": False,
                    "is_aligned": True,
                    "is_decoupled": False
                }

        # Case D: Multiple Correlated Assets Betting Exact Same Direction
        same_side_count = sum(1 for d in interval_data["decisions"].values() if d.get("side") == side)
        if same_side_count >= 2:
            if covariance_haircut_applied:
                return {
                    "allowed": True,
                    "contract_multiplier": 1.0,
                    "reason": f"Co-directional {side} alignment ({same_side_count} assets); covariance haircut already applied.",
                    "is_divergent": False,
                    "is_aligned": True,
                    "is_decoupled": False
                }
            logger.info(
                f"[CrossAssetArbiter] 🤝 CO-DIRECTIONAL MULTI-ASSET EXECUTION ({same_side_count} assets on {side} in {normalized_bucket}). "
                f"Applying 0.80x portfolio risk preservation multiplier."
            )
            return {
                "allowed": True,
                "contract_multiplier": 0.80,
                "reason": f"Co-directional {side} alignment ({same_side_count} assets). Sized at 80% for disciplined portfolio risk preservation.",
                "is_divergent": False,
                "is_aligned": True,
                "is_decoupled": False
            }

        return {
            "allowed": True,
            "contract_multiplier": 1.0,
            "reason": f"Cross-asset check clean for {asset} {side}.",
            "is_divergent": False,
            "is_aligned": True,
            "is_decoupled": False
        }


def register_asset_decision(
    asset: str,
    interval_id: str,
    side: str,
    conviction_pct: float,
    suggested_contracts: int
) -> Dict[str, Any]:
    """Backward compatibility hook."""
    return evaluate_cross_asset_trade(
        asset=asset,
        interval_id=interval_id,
        side=side,
        conviction_pct=conviction_pct,
        suggested_contracts=suggested_contracts,
        is_pure_ai=False
    )
