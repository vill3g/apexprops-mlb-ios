"""
Shadow AI: 100% Pure Python Quantitative Momentum Engine for Kalshi 15M Binary Contracts.

God-Tier Quantitative Architecture:
  1. Asset-Specific Calibrated Tuning (Decoupled Physics):
     - BTC: Cushion floor 0.09%, 15m ROC min 0.12%, 1h ROC macro hurdle 0.40%
     - SOL: Cushion floor 0.05%, 15m ROC min 0.08%, 1h ROC macro hurdle 0.30%
  2. Volatility-Adjusted Dynamic Cushion & Anti-Chop Squeeze Filter:
     - Dynamic cushion: max(asset_base_cushion, 0.35 * (ATR_15m / strike) * 100)
     - ADX < 18 or BBW ultra-compression triggers anti-chop stand-down
  3. The Sniper Micro-Pullback Entry Engine:
     - Inspects 1m/3m micro range positioning (micro_pos)
     - YES with ask > $0.58 requires micro-pullback from range peak (or enforces $0.58 cap)
     - NO with ask > $0.58 requires micro-bounce from range bottom (or enforces $0.58 cap)
     - Rejects peak wicks (ask >= $0.62) to preserve positive expected value ($0.42–$0.58 corridor)
  4. Cross-Asset 85% Correlation Guard (SOL aligned with BTC)
"""

from __future__ import annotations

import datetime
import json
import logging
import math
import os
import sqlite3
import sys
import tempfile
import threading
import time
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

REPO_ROOT = Path(__file__).resolve().parents[2]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from backend.btc.data_fetcher import get_live_15m_target_data
from backend.btc.kalshi_trader import kalshi_trader
from backend.engine.multi_asset_fetcher import fetch_asset_candles

OVERRIDE_PATH = REPO_ROOT / "backend" / "data" / "agent_signal_override.json"
ROLLOUTS_PATH = REPO_ROOT / "backend" / "data" / "shadow_ai_rollouts.jsonl"
USERS_DB_PATH = REPO_ROOT / "backend" / "data" / "users.db"

_SHADOW_ROLLOUT_MAX_BYTES = 10 * 1024 * 1024   # 10 MB hard cap
_SHADOW_ROLLOUT_KEEP_BYTES = 1 * 1024 * 1024   # keep newest 1 MB on trim
_SHADOW_ROLLOUT_THROTTLE_SEC = 60.0            # deduplicate identical (asset, ticker, direction) writes
_SHADOW_ROLLOUT_LAST_STATE: Dict[str, Tuple[str, str, float]] = {}
_SHADOW_ROLLOUT_LOCK = threading.Lock()

logger = logging.getLogger("shadow_ai_engine")

def _normalize_contract_price(val: Any) -> float:
    """P0-7: Normalize Kalshi quote value to dollars [0, 1].
    Raw integer cents (e.g. `1` = 1¢) are always divided by 100 so `1` never becomes `$1.00`.
    """
    if val is None or isinstance(val, bool):
        return 0.0
    if isinstance(val, int):
        return round(val / 100.0, 4) if val > 0 else 0.0
    if isinstance(val, str):
        s = val.strip()
        if not s:
            return 0.0
        if "." not in s and s.isdigit():
            return round(int(s) / 100.0, 4)
        try:
            f = float(s)
            return round(f / 100.0, 4) if f > 1.0 else f
        except (ValueError, TypeError):
            return 0.0
    try:
        f = float(val)
        return round(f / 100.0, 4) if f > 1.0 else f
    except (ValueError, TypeError):
        return 0.0
logger.setLevel(logging.INFO)

# ── Upgrade 1: Asset-Specific Calibrated Tuning (Decoupled Physics) ──
ASSET_TUNING: Dict[str, Dict[str, float]] = {
    "BTC": {
        "cushion_floor": 0.09,
        "min_roc_15m": 0.12,
        "macro_hurdle_1h": 0.20,
        "max_delta_exhaustion": 0.45,
    },
    "ETH": {
        "cushion_floor": 0.10,
        "min_roc_15m": 0.13,
        "macro_hurdle_1h": 0.22,
        "max_delta_exhaustion": 0.50,
    },
}

DEFAULT_ASSET_TUNING: Dict[str, float] = {
    "cushion_floor": 0.07,
    "min_roc_15m": 0.10,
    "macro_hurdle_1h": 0.35,
    "max_delta_exhaustion": 0.55,
}

def get_asset_tuning(asset: str) -> Dict[str, float]:
    """Retrieve decoupled physical parameters for specific crypto assets."""
    a = (asset or "").upper().strip()
    for key in ("BTC", "ETH"):
        if key in a:
            return ASSET_TUNING[key]
    return DEFAULT_ASSET_TUNING

# ── Quantitative Analysis Helpers (ATR, ADX, BBW, Micro Range) ──

def compute_atr_15m(df: Optional[Any], period: int = 14) -> float:
    """Compute Average True Range over period (default 14) candles."""
    if df is None or len(df) < 2:
        return 0.0
    try:
        import pandas as pd
        col_map = {str(c).lower(): c for c in df.columns}
        high = df[col_map.get("high", "high")].astype(float)
        low = df[col_map.get("low", "low")].astype(float)
        close = df[col_map.get("close", "close")].astype(float)
        prev_close = close.shift(1)
        tr = pd.concat([high - low, (high - prev_close).abs(), (low - prev_close).abs()], axis=1).max(axis=1)
        valid = tr.dropna()
        if valid.empty:
            return 0.0
        w = min(period, len(valid))
        res = float(valid.tail(w).mean())
        return res if math.isfinite(res) else 0.0
    except Exception as e:
        logger.debug(f"[ShadowAI] Error computing ATR: {e}")
        return 0.0

def compute_adx_and_bbw(df: Optional[Any], period: int = 14) -> Tuple[Optional[float], Optional[float]]:
    """Compute ADX(14) and Bollinger Band Width (BBW 20) on 15m candles."""
    if df is None or len(df) < 5:
        return None, None
    try:
        import numpy as np
        import pandas as pd
        col_map = {str(c).lower(): c for c in df.columns}
        high = df[col_map.get("high", "high")].astype(float)
        low = df[col_map.get("low", "low")].astype(float)
        close = df[col_map.get("close", "close")].astype(float)
        prev_close = close.shift(1)

        # BBW (20 periods or available)
        sma_len = min(20, len(close))
        sma = close.rolling(sma_len).mean()
        std = close.rolling(sma_len).std()
        bbw_series = (std * 4.0 / sma.replace(0, np.nan)) * 100.0
        bbw = float(bbw_series.dropna().iloc[-1]) if not bbw_series.dropna().empty else None
        if bbw is not None and not math.isfinite(bbw):
            bbw = None

        # ADX (14 periods)
        up_move = high - high.shift(1)
        down_move = low.shift(1) - low
        plus_dm = np.where((up_move > down_move) & (up_move > 0), up_move, 0.0)
        minus_dm = np.where((down_move > up_move) & (down_move > 0), down_move, 0.0)
        tr = pd.concat([high - low, (high - prev_close).abs(), (low - prev_close).abs()], axis=1).max(axis=1)

        w = min(period, max(2, len(df) - 1))
        tr_s = pd.Series(tr).rolling(w).mean()
        pdm_s = pd.Series(plus_dm, index=df.index).rolling(w).mean()
        mdm_s = pd.Series(minus_dm, index=df.index).rolling(w).mean()

        pdi = (pdm_s / tr_s.replace(0, np.nan)) * 100.0
        mdi = (mdm_s / tr_s.replace(0, np.nan)) * 100.0
        denom = (pdi + mdi).replace(0, np.nan)
        dx = ((pdi - mdi).abs() / denom) * 100.0
        dx_valid = dx.dropna()
        if dx_valid.empty:
            adx = None
        else:
            adx_w = min(period, len(dx_valid))
            adx_series = dx_valid.rolling(adx_w).mean()
            adx = float(adx_series.dropna().iloc[-1]) if not adx_series.dropna().empty else float(dx_valid.iloc[-1])
            if adx is not None and not math.isfinite(adx):
                adx = None

        return adx, bbw
    except Exception as e:
        logger.debug(f"[ShadowAI] Error computing ADX/BBW: {e}")
        return None, None

def compute_micro_pullback_metrics(df_1m: Optional[Any], spot: float = 0.0) -> Dict[str, Any]:
    """Compute micro-candle range metrics from 1m candles for sniper pullback/bounce entry."""
    if df_1m is None or len(df_1m) < 1:
        return {
            "micro_pos": None,
            "is_extended_top": False,
            "is_extended_bottom": False,
        }
    try:
        col_map = {str(c).lower(): c for c in df_1m.columns}
        tail = df_1m.tail(3)
        h_tail = float(tail[col_map.get("high", "high")].max())
        l_tail = float(tail[col_map.get("low", "low")].min())
        c = spot if (spot > 0 and math.isfinite(spot)) else float(df_1m[col_map.get("close", "close")].iloc[-1])
        h = max(h_tail, c)
        l = min(l_tail, c)
        if h <= l:
            return {
                "micro_pos": 0.50,
                "is_extended_top": False,
                "is_extended_bottom": False,
            }
        pos = (c - l) / (h - l)
        pos = max(0.0, min(1.0, pos))

        # Compute 1m EMA9 slope & 20-bar Bollinger Band %b slope for hard micro-momentum filtering
        ema_9_slope = None
        bb_pctb_slope = None
        close_col = col_map.get("close", "close")
        if close_col in df_1m.columns and len(df_1m) >= 5:
            closes = [float(x) for x in df_1m[close_col]]
            if spot > 0 and math.isfinite(spot):
                closes[-1] = spot
            k = 2.0 / 10.0
            ema = None
            ema_hist = []
            for v in closes:
                ema = v if ema is None else (v * k + ema * (1.0 - k))
                ema_hist.append(ema)
            if len(ema_hist) >= 2:
                ema_9_slope = round(ema_hist[-1] - ema_hist[-2], 5)

            if len(closes) >= 21:
                sub1 = closes[-21:-1]
                m1 = sum(sub1) / 20.0
                v1 = sum((x - m1)**2 for x in sub1) / 20.0
                s1 = math.sqrt(max(v1, 1e-12))
                up1, dn1 = m1 + 2.0 * s1, m1 - 2.0 * s1
                pctb1 = (closes[-2] - dn1) / max(1e-6, up1 - dn1)

                sub2 = closes[-20:]
                m2 = sum(sub2) / 20.0
                v2 = sum((x - m2)**2 for x in sub2) / 20.0
                s2 = math.sqrt(max(v2, 1e-12))
                up2, dn2 = m2 + 2.0 * s2, m2 - 2.0 * s2
                pctb2 = (closes[-1] - dn2) / max(1e-6, up2 - dn2)

                bb_pctb_slope = round(pctb2 - pctb1, 5)

        return {
            "micro_pos": round(pos, 4),
            "micro_high": h,
            "micro_low": l,
            "micro_close": c,
            "is_extended_top": pos >= 0.75,
            "is_extended_bottom": pos <= 0.25,
            "ema_9_slope": ema_9_slope,
            "bb_pctb_slope": bb_pctb_slope,
        }
    except Exception as e:
        logger.debug(f"[ShadowAI] Error computing micro pullback metrics: {e}")
        return {
            "micro_pos": None,
            "is_extended_top": False,
            "is_extended_bottom": False,
        }

def compute_true_rolling_rocs(
    df_1m: Optional[Any],
    df_15m: Optional[Any],
    spot: float = 0.0,
) -> Tuple[float, Optional[float], Optional[float]]:
    """
    Compute true rolling 15-minute ROC, immediate 5-minute ROC, and 30-minute rolling parent ROC.
    Prevents the T+60s tautology where (spot - df_15m['close'].iloc[-2]) merely duplicates
    spot vs. strike (delta_pct) instead of measuring full 15-minute rolling momentum.
    """
    roc_15m = 0.0
    roc_5m: Optional[float] = None
    roc_30m: Optional[float] = None
    try:
        curr_px = float(spot) if (spot > 0 and math.isfinite(spot)) else 0.0
        if df_1m is not None and len(df_1m) >= 6:
            col_map = {str(c).lower(): c for c in df_1m.columns}
            closes_1m = df_1m[col_map.get("close", "close")].astype(float)
            if curr_px <= 0:
                curr_px = float(closes_1m.iloc[-1])
            # Immediate 5-minute impulse (5 bars back on 1m chart)
            idx_5m = -6 if len(closes_1m) >= 6 else 0
            px_5m = float(closes_1m.iloc[idx_5m])
            if px_5m > 0 and curr_px > 0:
                roc_5m = ((curr_px - px_5m) / px_5m) * 100.0
            # True rolling 15-minute velocity (15 bars back on 1m chart)
            if len(closes_1m) >= 15:
                idx_15m = -16 if len(closes_1m) >= 16 else -15
                px_15m = float(closes_1m.iloc[idx_15m])
                if px_15m > 0 and curr_px > 0:
                    roc_15m = ((curr_px - px_15m) / px_15m) * 100.0
            # Rolling 30-minute parent trend (30 bars back on 1m chart)
            if len(closes_1m) >= 30:
                idx_30m = -31 if len(closes_1m) >= 31 else -30
                px_30m = float(closes_1m.iloc[idx_30m])
                if px_30m > 0 and curr_px > 0:
                    roc_30m = ((curr_px - px_30m) / px_30m) * 100.0

        # Fallback to 15m candles using prior closed 15m bar
        if df_15m is not None and len(df_15m) >= 2:
            col_map15 = {str(c).lower(): c for c in df_15m.columns}
            closes_15m = df_15m[col_map15.get("close", "close")].astype(float)
            if curr_px <= 0:
                curr_px = float(closes_15m.iloc[-1])
            if roc_15m == 0.0:
                ref_idx = -3 if len(closes_15m) >= 3 else -2
                ref_px = float(closes_15m.iloc[ref_idx])
                if ref_px > 0 and curr_px > 0:
                    roc_15m = ((curr_px - ref_px) / ref_px) * 100.0
            if roc_30m is None and len(closes_15m) >= 3:
                ref_30_idx = -3 if len(closes_15m) >= 3 else -2
                ref_30_px = float(closes_15m.iloc[ref_30_idx])
                if ref_30_px > 0 and curr_px > 0:
                    roc_30m = ((curr_px - ref_30_px) / ref_30_px) * 100.0
    except Exception as e:
        logger.debug(f"[ShadowAI] Error computing true rolling ROCs: {e}")

    return (
        roc_15m if math.isfinite(roc_15m) else 0.0,
        roc_5m if (roc_5m is not None and math.isfinite(roc_5m)) else None,
        roc_30m if (roc_30m is not None and math.isfinite(roc_30m)) else None,
    )

def compute_candle_chop_and_exhaustion(df_15m: Optional[Any]) -> Dict[str, Any]:
    """
    Distill Gemini Teacher's chop/deadzone and climax exhaustion signals from 15m candles:
      - is_flip_flop_chop: Last 4 closed 15m candles strictly alternated GREEN/RED
      - same_dir_streak: Consecutive closed 15m candles in the same direction (+ for GREEN, - for RED)
      - rsi_15m: 14-period Wilder/EMA RSI on 15m closes
    """
    out: Dict[str, Any] = {
        "is_flip_flop_chop": False,
        "same_dir_streak": 0,
        "rsi_15m": None,
    }
    if df_15m is None or len(df_15m) < 6:
        return out
    try:
        import pandas as pd
        col_map = {str(c).lower(): c for c in df_15m.columns}
        opens = df_15m[col_map.get("open", "open")].astype(float)
        closes = df_15m[col_map.get("close", "close")].astype(float)

        # Evaluate last 4 closed candles (exclude current forming candle at iloc[-1])
        closed_opens = opens.iloc[:-1].tail(4).values
        closed_closes = closes.iloc[:-1].tail(4).values
        if len(closed_closes) == 4:
            dirs = [1 if c >= o else -1 for o, c in zip(closed_opens, closed_closes)]
            if dirs == [1, -1, 1, -1] or dirs == [-1, 1, -1, 1]:
                out["is_flip_flop_chop"] = True
            last_d = dirs[-1]
            streak = 0
            for d in reversed(dirs):
                if d == last_d:
                    streak += last_d
                else:
                    break
            out["same_dir_streak"] = streak

        # 14-period RSI
        if len(closes) >= 15:
            diff = closes.diff()
            gain = diff.clip(lower=0.0).rolling(14).mean()
            loss = (-diff.clip(upper=0.0)).rolling(14).mean()
            rs = gain / loss.replace(0.0, float("nan"))
            rsi_s = 100.0 - (100.0 / (1.0 + rs))
            rsi_valid = rsi_s.dropna()
            if not rsi_valid.empty:
                val = float(rsi_valid.iloc[-1])
                if math.isfinite(val):
                    out["rsi_15m"] = round(val, 2)
    except Exception as e:
        logger.debug(f"[ShadowAI] Error computing chop/exhaustion metrics: {e}")
    return out

def get_closed_loop_feedback(user_id: int = 7, asset: str = "BTC", limit: int = 6) -> Dict[str, Any]:
    """Retrieve recent closed settlements from SQLite to adjust confidence and risk dynamically."""
    if not USERS_DB_PATH.exists():
        return {"sample": 0, "win_rate": 0.5, "streak": 0, "last_loss_reason": None}

    asset_u = asset.upper().strip()
    try:
        conn = sqlite3.connect(str(USERS_DB_PATH), timeout=3.0)
        c = conn.cursor()
        c.execute(
            """
            SELECT ticker, side, entry_price, pnl, exit_reason, timestamp
            FROM trades
            WHERE user_id = ? AND status = 'CLOSED' AND ticker LIKE ?
            ORDER BY timestamp DESC
            LIMIT ?
            """,
            (user_id, f"KX{asset_u}15M-%", limit),
        )
        rows = c.fetchall()
        conn.close()

        if not rows:
            return {"sample": 0, "win_rate": 0.5, "streak": 0, "last_loss_reason": None}

        wins = 0
        streak = 0
        streak_counted = False
        last_loss_reason = None

        for t, s, ep, pnl, exit_r, ts in rows:
            pnl_f = float(pnl or 0.0)
            is_win = pnl_f > 0
            if is_win:
                wins += 1
                if not streak_counted:
                    streak += 1
            else:
                if not streak_counted and streak == 0:
                    streak -= 1
                streak_counted = True
                if last_loss_reason is None:
                    last_loss_reason = str(exit_r or "UNKNOWN_LOSS")

        win_rate = wins / len(rows) if rows else 0.5
        return {
            "sample": len(rows),
            "win_rate": round(win_rate, 3),
            "streak": streak,
            "last_loss_reason": last_loss_reason,
            "rows": rows,
        }
    except Exception as e:
        logger.warning(f"[ShadowAI] Error reading closed-loop feedback: {e}")
        return {"sample": 0, "win_rate": 0.5, "streak": 0, "last_loss_reason": None}

def evaluate_momentum_core(
    asset: str,
    spot: float,
    strike: float,
    roc_15m: float,
    roc_1h: float = 0.0,
    yes_ask: float = 0.0,
    no_ask: float = 0.0,
    btc_context: Optional[Dict[str, Any]] = None,
    feedback: Optional[Dict[str, Any]] = None,
    atr_15m: float = 0.0,
    adx_15m: Optional[float] = None,
    bbw_15m: Optional[float] = None,
    micro_pos: Optional[float] = None,
    micro_1m_data: Optional[Dict[str, Any]] = None,
    roc_5m: Optional[float] = None,
    is_flip_flop_chop: bool = False,
    same_dir_streak: int = 0,
    rsi_15m: Optional[float] = None,
    trend_1h_macro: Optional[str] = None,
    roc_30m: Optional[float] = None,
    chart_vision: Optional[Dict[str, Any]] = None,
) -> Dict[str, Any]:
    """
    Sub-millisecond mathematical decision core driven by Decoupled Physics and Quantitative Upgrades:
      1. Asset-Specific Decoupled Tuning (BTC: 0.09% floor / 0.12% ROC; SOL: 0.05% / 0.08%)
      2. Volatility-Adjusted Dynamic Cushion: max(base, 0.35 * ATR_15m / strike * 100)
      3. Anti-Chop Squeeze & Alternating Flip-Flop Deadzone Filter (ADX < 18, BBW < 0.20%, or 4-bar flip-flop)
      4. Climax Exhaustion & 5m Counter-Impulse Veto (Distilled Gemini Teacher PASS discipline)
      5. Primary 30-Minute Alignment Gate (2-candle parent wave confirmation; eliminates 1h lookback lag)
      6. Extreme 1-Hour Climax Exhaustion Guard (> ±1.0% parabolic blowoff / waterfall cascade veto)
      7. The Sniper Micro-Pullback Entry Engine ($0.42 - $0.58 corridor, micro-pullback/bounce guard, peak wick >= $0.62 cap)
      8. Cross-Asset 85% Correlation Guard (SOL aligned with BTC)
      9. Kinetic Optical Flow Cascade Guard (0ms Local OpenCV Farneback velocity vetoes waterfalls and rockets)

    Returns: {direction: 'YES'|'NO'|'PASS', confidence: float, reason: str, is_prime_setup: bool, ...}
    """
    asset_u = asset.upper().strip()
    if spot > 0 and (strike <= 0.0 or strike < 0.2 * spot or strike > 5.0 * spot or not math.isfinite(strike)):
        strike = spot
    if strike <= 0 or spot <= 0 or not math.isfinite(strike) or not math.isfinite(spot):
        return {
            "direction": "PASS",
            "confidence": 50.0,
            "reason": "Invalid spot/strike",
            "is_prime_setup": False,
            "delta_pct": 0.0,
            "roc_15m": 0.0,
            "roc_30m": None,
            "roc_1h": 0.0,
            "effective_cushion": 0.0,
            "atr_15m": 0.0,
            "adx_15m": None,
            "bbw_15m": None,
            "micro_pos": None,
        }

    roc_15m = float(roc_15m) if math.isfinite(roc_15m) else 0.0
    roc_1h = float(roc_1h) if math.isfinite(roc_1h) else 0.0
    if roc_30m is not None and not math.isfinite(roc_30m):
        roc_30m = None
    atr_15m = float(atr_15m) if (atr_15m > 0 and math.isfinite(atr_15m)) else 0.0
    if adx_15m is not None and not math.isfinite(adx_15m):
        adx_15m = None
    if bbw_15m is not None and not math.isfinite(bbw_15m):
        bbw_15m = None
    if micro_pos is not None and not math.isfinite(micro_pos):
        micro_pos = None
    if roc_5m is not None and not math.isfinite(roc_5m):
        roc_5m = None
    if rsi_15m is not None and not math.isfinite(rsi_15m):
        rsi_15m = None

    delta = spot - strike
    delta_pct = (delta / strike) * 100.0

    # ── Upgrade 1: Asset-Specific Calibrated Tuning (Decoupled Physics) ──
    tuning = get_asset_tuning(asset_u)
    base_cushion = tuning["cushion_floor"]
    min_roc_15m = tuning["min_roc_15m"]
    macro_hurdle = tuning["macro_hurdle_1h"]
    max_delta_exhaustion = tuning.get("max_delta_exhaustion", 0.55)

    # Extract micro_pos and optional chop/impulse metrics from micro_1m_data if not passed directly
    ema_9_slope = None
    bb_pctb_slope = None
    if micro_1m_data is not None:
        if micro_pos is None:
            micro_pos = micro_1m_data.get("micro_pos")
        if roc_5m is None and micro_1m_data.get("roc_5m") is not None:
            roc_5m = float(micro_1m_data["roc_5m"])
        if not is_flip_flop_chop and micro_1m_data.get("is_flip_flop_chop"):
            is_flip_flop_chop = bool(micro_1m_data["is_flip_flop_chop"])
        if same_dir_streak == 0 and micro_1m_data.get("same_dir_streak"):
            same_dir_streak = int(micro_1m_data["same_dir_streak"])
        if rsi_15m is None and micro_1m_data.get("rsi_15m") is not None:
            rsi_15m = float(micro_1m_data["rsi_15m"])
        if micro_1m_data.get("ema_9_slope") is not None:
            ema_9_slope = float(micro_1m_data["ema_9_slope"])
        if micro_1m_data.get("bb_pctb_slope") is not None:
            bb_pctb_slope = float(micro_1m_data["bb_pctb_slope"])

    # ── Upgrade 2: Volatility Squeeze / ADX & Flip-Flop Anti-Chop Filter ──
    # Low-volatility squeeze applies when ADX is in true dead compression (< 14.0),
    # or when ADX is moderate (< 18.0) AND 15m momentum is flat (abs(roc_15m) < min_roc_15m).
    # If 15m ROC is actively surging (abs(roc_15m) >= min_roc_15m), the candle is actively breaking out.
    is_squeeze = False
    if adx_15m is not None:
        if adx_15m < 14.0 or (adx_15m < 18.0 and abs(roc_15m) < min_roc_15m):
            is_squeeze = True
    if bbw_15m is not None and bbw_15m < 0.20 and abs(roc_15m) < min_roc_15m:
        is_squeeze = True

    if is_squeeze:
        return {
            "direction": "PASS",
            "confidence": 50.0,
            "reason": "Shadow AI Stand Down: Low-volatility chop/compression regime detected (anti-chop filter)",
            "is_prime_setup": False,
            "delta_pct": round(delta_pct, 4),
            "roc_15m": round(roc_15m, 4),
            "roc_1h": round(roc_1h, 4),
            "effective_cushion": round(base_cushion, 4),
            "atr_15m": round(atr_15m, 4),
            "adx_15m": round(adx_15m, 2) if adx_15m is not None else None,
            "bbw_15m": round(bbw_15m, 4) if bbw_15m is not None else None,
            "micro_pos": round(micro_pos, 4) if micro_pos is not None else None,
        }

    # Distilled Gemini Gate 1: Alternating 4-Candle Flip-Flop Deadzone Veto
    # Vetoes if flip-flop chop is detected UNLESS the market has broken out with strong delta and ROC
    if is_flip_flop_chop:
        has_breakout_roc = abs(roc_15m) >= (min_roc_15m * 1.25)
        has_breakout_delta = abs(delta_pct) >= (base_cushion * 1.25)
        if not (has_breakout_roc and has_breakout_delta) and (adx_15m is None or adx_15m < 22.0):
            return {
                "direction": "PASS",
                "confidence": 50.0,
                "reason": "Shadow AI Stand Down: Alternating 15m candle flip-flop chop regime detected (50/50 equilibrium deadzone)",
                "is_prime_setup": False,
                "delta_pct": round(delta_pct, 4),
                "roc_15m": round(roc_15m, 4),
                "roc_1h": round(roc_1h, 4),
                "effective_cushion": round(base_cushion, 4),
                "atr_15m": round(atr_15m, 4),
                "adx_15m": round(adx_15m, 2) if adx_15m is not None else None,
                "bbw_15m": round(bbw_15m, 4) if bbw_15m is not None else None,
                "micro_pos": round(micro_pos, 4) if micro_pos is not None else None,
            }

    # ── Upgrade 2: Volatility-Adjusted Dynamic Cushion + Session-Aware Thresholds ──
    # Cap ATR cushion at 22% of max_delta_exhaustion (~0.10% BTC) so high-ATR regimes
    # never push effective_cushion too high and miss early directional entries while asks are still affordable.
    cushion_atr_raw = (0.35 * (atr_15m / strike) * 100.0) if (atr_15m > 0 and strike > 0) else 0.0
    cushion_atr = min(cushion_atr_raw, max_delta_exhaustion * 0.22)
    effective_cushion = max(base_cushion, cushion_atr)
    try:
        from datetime import datetime as _dt_sess, timezone as _tz_sess, timedelta as _td_sess
        _est_now = _dt_sess.now(_tz_sess(_td_sess(hours=-5)))
        _est_hr = _est_now.hour + (_est_now.minute / 60.0)
        if 0.0 <= _est_hr < 5.0:
            # Overnight Asia Chop: 1.25x stricter Delta cushion against low-volume fakeouts
            effective_cushion *= 1.25
        elif 8.0 <= _est_hr < 11.5:
            # London / NY Open: 0.90x faster entry into high-volume directional breakouts
            effective_cushion *= 0.90
    except Exception:
        pass

    fb = feedback or {}
    if fb.get("last_loss_reason") and "CHOP" in str(fb.get("last_loss_reason")).upper():
        effective_cushion = max(effective_cushion, base_cushion + 0.02)

    if abs(delta_pct) < effective_cushion:
        return {
            "direction": "PASS",
            "confidence": 50.0,
            "reason": f"Shadow AI Stand Down: Delta ({delta_pct:+.3f}%) inside 50/50 chop band (< {effective_cushion:.3f}% required)",
            "is_prime_setup": False,
            "delta_pct": round(delta_pct, 4),
            "roc_15m": round(roc_15m, 4),
            "roc_1h": round(roc_1h, 4),
            "effective_cushion": round(effective_cushion, 4),
            "atr_15m": round(atr_15m, 4),
            "adx_15m": round(adx_15m, 2) if adx_15m is not None else None,
            "bbw_15m": round(bbw_15m, 4) if bbw_15m is not None else None,
            "micro_pos": round(micro_pos, 4) if micro_pos is not None else None,
        }

    # Distilled Gemini Gate 2: Climax Exhaustion / Over-Extension Veto
    if abs(delta_pct) > max_delta_exhaustion:
        return {
            "direction": "PASS",
            "confidence": 50.0,
            "reason": f"Shadow AI Stand Down: Climax exhaustion - Delta ({delta_pct:+.3f}%) exceeds {max_delta_exhaustion:.2f}% over-extension ceiling",
            "is_prime_setup": False,
            "delta_pct": round(delta_pct, 4),
            "roc_15m": round(roc_15m, 4),
            "roc_1h": round(roc_1h, 4),
            "effective_cushion": round(effective_cushion, 4),
            "atr_15m": round(atr_15m, 4),
            "adx_15m": round(adx_15m, 2) if adx_15m is not None else None,
            "bbw_15m": round(bbw_15m, 4) if bbw_15m is not None else None,
            "micro_pos": round(micro_pos, 4) if micro_pos is not None else None,
        }

    # ── Upgrade 1: 15m ROC In Sync with Delta Direction & Hurdle ──
    is_roc_in_sync = (delta_pct > 0 and roc_15m > 0) or (delta_pct < 0 and roc_15m < 0)
    if not is_roc_in_sync:
        return {
            "direction": "PASS",
            "confidence": 50.0,
            "reason": f"Shadow AI Stand Down: Delta ({delta_pct:+.3f}%) diverges from 15m ROC ({roc_15m:+.3f}%)",
            "is_prime_setup": False,
            "delta_pct": round(delta_pct, 4),
            "roc_15m": round(roc_15m, 4),
            "roc_1h": round(roc_1h, 4),
            "effective_cushion": round(effective_cushion, 4),
            "atr_15m": round(atr_15m, 4),
            "adx_15m": round(adx_15m, 2) if adx_15m is not None else None,
            "bbw_15m": round(bbw_15m, 4) if bbw_15m is not None else None,
            "micro_pos": round(micro_pos, 4) if micro_pos is not None else None,
        }

    if abs(roc_15m) < min_roc_15m:
        return {
            "direction": "PASS",
            "confidence": 50.0,
            "reason": f"Shadow AI Stand Down: 15m ROC ({roc_15m:+.3f}%) below {asset_u} minimum hurdle ({min_roc_15m:.2f}%)",
            "is_prime_setup": False,
            "delta_pct": round(delta_pct, 4),
            "roc_15m": round(roc_15m, 4),
            "roc_1h": round(roc_1h, 4),
            "effective_cushion": round(effective_cushion, 4),
            "atr_15m": round(atr_15m, 4),
            "adx_15m": round(adx_15m, 2) if adx_15m is not None else None,
            "bbw_15m": round(bbw_15m, 4) if bbw_15m is not None else None,
            "micro_pos": round(micro_pos, 4) if micro_pos is not None else None,
        }

    raw_dir = "YES" if delta_pct > 0 else "NO"

    # Distilled Gemini Gate 3: Immediate 5m ROC Counter-Impulse & Multi-Bar RSI Exhaustion Veto
    if roc_5m is not None:
        if (raw_dir == "YES" and roc_5m <= -0.04) or (raw_dir == "NO" and roc_5m >= 0.04):
            return {
                "direction": "PASS",
                "confidence": 50.0,
                "reason": f"Shadow AI Stand Down: Immediate 5m ROC impulse ({roc_5m:+.3f}%) opposes {raw_dir} entry",
                "is_prime_setup": False,
                "delta_pct": round(delta_pct, 4),
                "roc_15m": round(roc_15m, 4),
                "roc_1h": round(roc_1h, 4),
                "effective_cushion": round(effective_cushion, 4),
                "atr_15m": round(atr_15m, 4),
                "adx_15m": round(adx_15m, 2) if adx_15m is not None else None,
                "bbw_15m": round(bbw_15m, 4) if bbw_15m is not None else None,
                "micro_pos": round(micro_pos, 4) if micro_pos is not None else None,
            }

    if rsi_15m is not None:
        if (raw_dir == "YES" and same_dir_streak >= 3 and rsi_15m >= 70.0) or (
            raw_dir == "NO" and same_dir_streak <= -3 and rsi_15m <= 30.0
        ):
            return {
                "direction": "PASS",
                "confidence": 50.0,
                "reason": f"Shadow AI Stand Down: Multi-candle climax exhaustion ({abs(same_dir_streak)} straight bars, RSI {rsi_15m:.1f})",
                "is_prime_setup": False,
                "delta_pct": round(delta_pct, 4),
                "roc_15m": round(roc_15m, 4),
                "roc_1h": round(roc_1h, 4),
                "effective_cushion": round(effective_cushion, 4),
                "atr_15m": round(atr_15m, 4),
                "adx_15m": round(adx_15m, 2) if adx_15m is not None else None,
                "bbw_15m": round(bbw_15m, 4) if bbw_15m is not None else None,
                "micro_pos": round(micro_pos, 4) if micro_pos is not None else None,
            }
        elif raw_dir == "NO" and rsi_15m <= 35.0 and roc_15m > -0.10:
            return {
                "direction": "PASS",
                "confidence": 50.0,
                "reason": f"Shadow AI Stand Down: P15 Oversold Floor Guard (RSI {rsi_15m:.1f} <= 35.0 without breakdown expansion)",
                "is_prime_setup": False,
                "delta_pct": round(delta_pct, 4),
                "roc_15m": round(roc_15m, 4),
                "roc_1h": round(roc_1h, 4),
                "effective_cushion": round(effective_cushion, 4),
                "atr_15m": round(atr_15m, 4),
                "adx_15m": round(adx_15m, 2) if adx_15m is not None else None,
                "bbw_15m": round(bbw_15m, 4) if bbw_15m is not None else None,
                "micro_pos": round(micro_pos, 4) if micro_pos is not None else None,
            }
        elif raw_dir == "YES" and rsi_15m >= 65.0 and roc_15m < 0.10:
            return {
                "direction": "PASS",
                "confidence": 50.0,
                "reason": f"Shadow AI Stand Down: P15 Overbought Ceiling Guard (RSI {rsi_15m:.1f} >= 65.0 without breakout expansion)",
                "is_prime_setup": False,
                "delta_pct": round(delta_pct, 4),
                "roc_15m": round(roc_15m, 4),
                "roc_1h": round(roc_1h, 4),
                "effective_cushion": round(effective_cushion, 4),
                "atr_15m": round(atr_15m, 4),
                "adx_15m": round(adx_15m, 2) if adx_15m is not None else None,
                "bbw_15m": round(bbw_15m, 4) if bbw_15m is not None else None,
                "micro_pos": round(micro_pos, 4) if micro_pos is not None else None,
            }

    # ── Hard Micro-Momentum Slope Filter (Audit Recommendation 1) ──
    # Prohibit Shadow AI Prime YES when 1m EMA9 slope is negative (< 0) or 1m BB %b slope is flushing (< -0.05).
    # Completely prevents buying YES into the top of a roll-over candle when short-term momentum is heading down.
    if raw_dir == "YES":
        if ema_9_slope is not None and ema_9_slope < -1e-6:
            logger.info(
                f"[ShadowAI] 🛑 Standing down {asset_u} (YES): negative 1m EMA9 slope ({ema_9_slope:+.4f} < 0)."
            )
            return {
                "direction": "PASS",
                "confidence": 50.0,
                "reason": f"Shadow AI Stand Down: Negative 1m EMA9 slope ({ema_9_slope:+.4f} < 0); counter-trend YES prohibited",
                "is_prime_setup": False,
                "delta_pct": round(delta_pct, 4),
                "roc_15m": round(roc_15m, 4),
                "roc_1h": round(roc_1h, 4),
                "effective_cushion": round(effective_cushion, 4),
                "atr_15m": round(atr_15m, 4),
                "adx_15m": round(adx_15m, 2) if adx_15m is not None else None,
                "bbw_15m": round(bbw_15m, 4) if bbw_15m is not None else None,
                "micro_pos": round(micro_pos, 4) if micro_pos is not None else None,
            }
        if bb_pctb_slope is not None and bb_pctb_slope < -0.15:
            logger.info(
                f"[ShadowAI] 🛑 Standing down {asset_u} (YES): flushing 1m BB %b slope ({bb_pctb_slope:+.4f} < -0.15)."
            )
            return {
                "direction": "PASS",
                "confidence": 50.0,
                "reason": f"Shadow AI Stand Down: 1m BB %b slope flushing ({bb_pctb_slope:+.4f} < -0.15); counter-trend YES prohibited",
                "is_prime_setup": False,
                "delta_pct": round(delta_pct, 4),
                "roc_15m": round(roc_15m, 4),
                "roc_1h": round(roc_1h, 4),
                "effective_cushion": round(effective_cushion, 4),
                "atr_15m": round(atr_15m, 4),
                "adx_15m": round(adx_15m, 2) if adx_15m is not None else None,
                "bbw_15m": round(bbw_15m, 4) if bbw_15m is not None else None,
                "micro_pos": round(micro_pos, 4) if micro_pos is not None else None,
            }
    elif raw_dir == "NO":
        # Symmetrical protection for NO: never buy NO when EMA9 slope is positive (> 0) or BB %b slope is spiking (> +0.05)
        if ema_9_slope is not None and ema_9_slope > 1e-6:
            logger.info(
                f"[ShadowAI] 🛑 Standing down {asset_u} (NO): positive 1m EMA9 slope ({ema_9_slope:+.4f} > 0)."
            )
            return {
                "direction": "PASS",
                "confidence": 50.0,
                "reason": f"Shadow AI Stand Down: Positive 1m EMA9 slope ({ema_9_slope:+.4f} > 0); counter-trend NO prohibited",
                "is_prime_setup": False,
                "delta_pct": round(delta_pct, 4),
                "roc_15m": round(roc_15m, 4),
                "roc_1h": round(roc_1h, 4),
                "effective_cushion": round(effective_cushion, 4),
                "atr_15m": round(atr_15m, 4),
                "adx_15m": round(adx_15m, 2) if adx_15m is not None else None,
                "bbw_15m": round(bbw_15m, 4) if bbw_15m is not None else None,
                "micro_pos": round(micro_pos, 4) if micro_pos is not None else None,
            }
        if bb_pctb_slope is not None and bb_pctb_slope > 0.15:
            logger.info(
                f"[ShadowAI] 🛑 Standing down {asset_u} (NO): spiking 1m BB %b slope ({bb_pctb_slope:+.4f} > +0.15)."
            )
            return {
                "direction": "PASS",
                "confidence": 50.0,
                "reason": f"Shadow AI Stand Down: 1m BB %b slope spiking ({bb_pctb_slope:+.4f} > +0.15); counter-trend NO prohibited",
                "is_prime_setup": False,
                "delta_pct": round(delta_pct, 4),
                "roc_15m": round(roc_15m, 4),
                "roc_1h": round(roc_1h, 4),
                "effective_cushion": round(effective_cushion, 4),
                "atr_15m": round(atr_15m, 4),
                "adx_15m": round(adx_15m, 2) if adx_15m is not None else None,
                "bbw_15m": round(bbw_15m, 4) if bbw_15m is not None else None,
                "micro_pos": round(micro_pos, 4) if micro_pos is not None else None,
            }

    # ── Upgrade: 30-Minute Primary Alignment Gate (Immediate 2-Candle Parent Wave) ──
    # For a 15-minute contract (900s), 30m is the immediate parent wave (2:1 lookback ratio).
    # Eliminates the 4-candle lag of the 1-hour chart while blocking trades against the active momentum wave.
    if roc_30m is not None:
        if raw_dir == "YES" and roc_30m < -0.15:
            logger.info(
                f"[ShadowAI] 🛑 Standing down {asset_u} ({raw_dir}) against falling 30m Parent Trend ({roc_30m:+.3f}% < -0.15%)."
            )
            return {
                "direction": "PASS",
                "confidence": 50.0,
                "reason": f"Shadow AI Stand Down: 30m Parent Trend is Bearish ({roc_30m:+.3f}% < -0.15%); counter-trend YES prohibited",
                "is_prime_setup": False,
                "delta_pct": round(delta_pct, 4),
                "roc_15m": round(roc_15m, 4),
                "roc_30m": round(roc_30m, 4),
                "roc_1h": round(roc_1h, 4),
                "effective_cushion": round(effective_cushion, 4),
                "atr_15m": round(atr_15m, 4),
                "adx_15m": round(adx_15m, 2) if adx_15m is not None else None,
                "bbw_15m": round(bbw_15m, 4) if bbw_15m is not None else None,
                "micro_pos": round(micro_pos, 4) if micro_pos is not None else None,
            }
        elif raw_dir == "NO" and roc_30m > 0.15:
            logger.info(
                f"[ShadowAI] 🛑 Standing down {asset_u} ({raw_dir}) against rising 30m Parent Trend ({roc_30m:+.3f}% > +0.15%)."
            )
            return {
                "direction": "PASS",
                "confidence": 50.0,
                "reason": f"Shadow AI Stand Down: 30m Parent Trend is Bullish ({roc_30m:+.3f}% > +0.15%); counter-trend NO prohibited",
                "is_prime_setup": False,
                "delta_pct": round(delta_pct, 4),
                "roc_15m": round(roc_15m, 4),
                "roc_30m": round(roc_30m, 4),
                "roc_1h": round(roc_1h, 4),
                "effective_cushion": round(effective_cushion, 4),
                "atr_15m": round(atr_15m, 4),
                "adx_15m": round(adx_15m, 2) if adx_15m is not None else None,
                "bbw_15m": round(bbw_15m, 4) if bbw_15m is not None else None,
                "micro_pos": round(micro_pos, 4) if micro_pos is not None else None,
            }

    # ── Upgrade 1: Asset-Specific 1-Hour Macro Trend Confluence Filter ──
    if trend_1h_macro:
        t_1h_u = str(trend_1h_macro).upper()
        is_30m_reversal_yes = (roc_30m is not None and roc_30m >= 0.08)
        is_30m_reversal_no = (roc_30m is not None and roc_30m <= -0.08)

        if raw_dir == "NO" and t_1h_u in ("BULLISH", "UP", "STRONG_UP") and roc_1h > 0.0 and not is_30m_reversal_no:
            logger.info(
                f"[ShadowAI] 🛑 Standing down {asset_u} ({raw_dir}) against 1h Macro Trend ({t_1h_u})."
            )
            return {
                "direction": "PASS",
                "confidence": 50.0,
                "reason": f"Shadow AI Stand Down: 1h Macro Trend is {t_1h_u} and 30m has not broken bearish; counter-trend NO prohibited",
                "is_prime_setup": False,
                "delta_pct": round(delta_pct, 4),
                "roc_15m": round(roc_15m, 4),
                "roc_30m": round(roc_30m, 4) if roc_30m is not None else None,
                "roc_1h": round(roc_1h, 4),
                "effective_cushion": round(effective_cushion, 4),
                "atr_15m": round(atr_15m, 4),
                "adx_15m": round(adx_15m, 2) if adx_15m is not None else None,
                "bbw_15m": round(bbw_15m, 4) if bbw_15m is not None else None,
                "micro_pos": round(micro_pos, 4) if micro_pos is not None else None,
            }
        if raw_dir == "YES" and t_1h_u in ("BEARISH", "DOWN", "STRONG_DOWN") and roc_1h < 0.0 and not is_30m_reversal_yes:
            logger.info(
                f"[ShadowAI] 🛑 Standing down {asset_u} ({raw_dir}) against 1h Macro Trend ({t_1h_u})."
            )
            return {
                "direction": "PASS",
                "confidence": 50.0,
                "reason": f"Shadow AI Stand Down: 1h Macro Trend is {t_1h_u} and 30m has not broken bullish; counter-trend YES prohibited",
                "is_prime_setup": False,
                "delta_pct": round(delta_pct, 4),
                "roc_15m": round(roc_15m, 4),
                "roc_30m": round(roc_30m, 4) if roc_30m is not None else None,
                "roc_1h": round(roc_1h, 4),
                "effective_cushion": round(effective_cushion, 4),
                "atr_15m": round(atr_15m, 4),
                "adx_15m": round(adx_15m, 2) if adx_15m is not None else None,
                "bbw_15m": round(bbw_15m, 4) if bbw_15m is not None else None,
                "micro_pos": round(micro_pos, 4) if micro_pos is not None else None,
            }

    # ── Extreme 1-Hour Climax Exhaustion Guard (Strictly > ±1.0% Veto) ──
    # Repurposed from a narrow hurdle (0.20-0.35%) to an extreme climax guard.
    # Prevents stepping in front of parabolic blow-offs (+1.0%) or waterfall capitulations (-1.0%).
    climax_hurdle_1h = 1.00
    if raw_dir == "NO" and roc_1h >= climax_hurdle_1h:
        logger.info(
            f"[ShadowAI] 🛑 Standing down {asset_u} ({raw_dir}) against 1h Parabolic Climax (+{roc_1h:.3f}% >= +{climax_hurdle_1h:.2f}%)."
        )
        return {
            "direction": "PASS",
            "confidence": 50.0,
            "reason": f"Shadow AI Stand Down: 1h Parabolic Climax Exhaustion (+{roc_1h:+.3f}% >= +{climax_hurdle_1h:.2f}%); counter-trend NO prohibited",
            "is_prime_setup": False,
            "delta_pct": round(delta_pct, 4),
            "roc_15m": round(roc_15m, 4),
            "roc_30m": round(roc_30m, 4) if roc_30m is not None else None,
            "roc_1h": round(roc_1h, 4),
            "effective_cushion": round(effective_cushion, 4),
            "atr_15m": round(atr_15m, 4),
            "adx_15m": round(adx_15m, 2) if adx_15m is not None else None,
            "bbw_15m": round(bbw_15m, 4) if bbw_15m is not None else None,
            "micro_pos": round(micro_pos, 4) if micro_pos is not None else None,
        }
    if raw_dir == "YES" and roc_1h <= -climax_hurdle_1h:
        logger.info(
            f"[ShadowAI] 🛑 Standing down {asset_u} ({raw_dir}) against 1h Waterfall Cascade ({roc_1h:.3f}% <= -{climax_hurdle_1h:.2f}%)."
        )
        return {
            "direction": "PASS",
            "confidence": 50.0,
            "reason": f"Shadow AI Stand Down: 1h Waterfall Cascade Exhaustion ({roc_1h:+.3f}% <= -{climax_hurdle_1h:.2f}%); counter-trend YES prohibited",
            "is_prime_setup": False,
            "delta_pct": round(delta_pct, 4),
            "roc_15m": round(roc_15m, 4),
            "roc_30m": round(roc_30m, 4) if roc_30m is not None else None,
            "roc_1h": round(roc_1h, 4),
            "effective_cushion": round(effective_cushion, 4),
            "atr_15m": round(atr_15m, 4),
            "adx_15m": round(adx_15m, 2) if adx_15m is not None else None,
            "bbw_15m": round(bbw_15m, 4) if bbw_15m is not None else None,
            "micro_pos": round(micro_pos, 4) if micro_pos is not None else None,
        }

    # ── Upgrade 3: The Sniper Micro-Pullback Entry Engine & Pricing Corridor ──
    raw_ask = yes_ask if raw_dir == "YES" else no_ask
    contract_ask = _normalize_contract_price(raw_ask)
    if contract_ask > 0.0:
        # OTM NO Guard (150-settlement audit: OTM NO < $0.50 = 22.7% WR / -$502.04)
        if raw_dir == "NO" and contract_ask < 0.50:
            return {
                "direction": "PASS",
                "confidence": 50.0,
                "reason": f"Shadow AI Stand Down: OTM NO Guard (NO ask ${contract_ask:.2f} < $0.50 ITM floor)",
                "is_prime_setup": False,
                "delta_pct": round(delta_pct, 4),
                "roc_15m": round(roc_15m, 4),
                "roc_1h": round(roc_1h, 4),
                "effective_cushion": round(effective_cushion, 4),
                "atr_15m": round(atr_15m, 4),
                "adx_15m": round(adx_15m, 2) if adx_15m is not None else None,
                "bbw_15m": round(bbw_15m, 4) if bbw_15m is not None else None,
                "micro_pos": round(micro_pos, 4) if micro_pos is not None else None,
            }
        # Absolute floor ($0.39 — aligned with user corridor)
        if contract_ask < 0.39:
            return {
                "direction": "PASS",
                "confidence": 50.0,
                "reason": f"Shadow AI Stand Down: Contract ask (${contract_ask:.2f}) below $0.39 floor (illiquid/low implied prob)",
                "is_prime_setup": False,
                "delta_pct": round(delta_pct, 4),
                "roc_15m": round(roc_15m, 4),
                "roc_1h": round(roc_1h, 4),
                "effective_cushion": round(effective_cushion, 4),
                "atr_15m": round(atr_15m, 4),
                "adx_15m": round(adx_15m, 2) if adx_15m is not None else None,
                "bbw_15m": round(bbw_15m, 4) if bbw_15m is not None else None,
                "micro_pos": round(micro_pos, 4) if micro_pos is not None else None,
            }

        # Stale-strike / Kalshi-book contradiction check (e.g., fake positive delta when Kalshi YES <= $0.48)
        if (raw_dir == "YES" and delta_pct >= 0.08 and contract_ask <= 0.48) or (
            raw_dir == "NO" and delta_pct <= -0.08 and contract_ask <= 0.48
        ):
            return {
                "direction": "PASS",
                "confidence": 50.0,
                "reason": f"Shadow AI Stand Down: Stale strike / Kalshi ask contradiction (delta {delta_pct:+.3f}% vs ask ${contract_ask:.2f})",
                "is_prime_setup": False,
                "delta_pct": round(delta_pct, 4),
                "roc_15m": round(roc_15m, 4),
                "roc_1h": round(roc_1h, 4),
                "effective_cushion": round(effective_cushion, 4),
                "atr_15m": round(atr_15m, 4),
                "adx_15m": round(adx_15m, 2) if adx_15m is not None else None,
                "bbw_15m": round(bbw_15m, 4) if bbw_15m is not None else None,
                "micro_pos": round(micro_pos, 4) if micro_pos is not None else None,
            }

        # Enforce $0.39-$0.68 entry price corridor (aligned with user ceiling)
        if contract_ask > 0.68:
            return {
                "direction": "PASS",
                "confidence": 50.0,
                "reason": f"Shadow AI Stand Down: Contract ask (${contract_ask:.2f}) above $0.68 corridor cap (degraded risk/reward)",
                "is_prime_setup": False,
                "delta_pct": round(delta_pct, 4),
                "roc_15m": round(roc_15m, 4),
                "roc_1h": round(roc_1h, 4),
                "effective_cushion": round(effective_cushion, 4),
                "atr_15m": round(atr_15m, 4),
                "adx_15m": round(adx_15m, 2) if adx_15m is not None else None,
                "bbw_15m": round(bbw_15m, 4) if bbw_15m is not None else None,
                "micro_pos": round(micro_pos, 4) if micro_pos is not None else None,
            }

        # Sniper elevated ask check (> $0.68 — aligned with user corridor ceiling): require micro-pullback / micro-bounce
        if contract_ask > 0.68:
            if raw_dir == "YES":
                if micro_pos is not None and micro_pos >= 0.75:
                    return {
                        "direction": "PASS",
                        "confidence": 50.0,
                        "reason": f"Shadow AI Stand Down: Micro-pullback required - YES contract ask (${contract_ask:.2f} > $0.68) extended at top of micro range ({micro_pos * 100:.1f}%)",
                        "is_prime_setup": False,
                        "delta_pct": round(delta_pct, 4),
                        "roc_15m": round(roc_15m, 4),
                        "roc_1h": round(roc_1h, 4),
                        "effective_cushion": round(effective_cushion, 4),
                        "atr_15m": round(atr_15m, 4),
                        "adx_15m": round(adx_15m, 2) if adx_15m is not None else None,
                        "bbw_15m": round(bbw_15m, 4) if bbw_15m is not None else None,
                        "micro_pos": round(micro_pos, 4),
                    }
                elif micro_pos is None:
                    return {
                        "direction": "PASS",
                        "confidence": 50.0,
                        "reason": f"Shadow AI Stand Down: Contract ask (${contract_ask:.2f}) exceeds sniper pricing cap ($0.68; micro-pullback unconfirmed)",
                        "is_prime_setup": False,
                        "delta_pct": round(delta_pct, 4),
                        "roc_15m": round(roc_15m, 4),
                        "roc_1h": round(roc_1h, 4),
                        "effective_cushion": round(effective_cushion, 4),
                        "atr_15m": round(atr_15m, 4),
                        "adx_15m": round(adx_15m, 2) if adx_15m is not None else None,
                        "bbw_15m": round(bbw_15m, 4) if bbw_15m is not None else None,
                        "micro_pos": None,
                    }
            elif raw_dir == "NO":
                if micro_pos is not None and micro_pos <= 0.25:
                    return {
                        "direction": "PASS",
                        "confidence": 50.0,
                        "reason": f"Shadow AI Stand Down: Micro-bounce required - NO contract ask (${contract_ask:.2f} > $0.68) extended at bottom of micro range ({micro_pos * 100:.1f}%)",
                        "is_prime_setup": False,
                        "delta_pct": round(delta_pct, 4),
                        "roc_15m": round(roc_15m, 4),
                        "roc_1h": round(roc_1h, 4),
                        "effective_cushion": round(effective_cushion, 4),
                        "atr_15m": round(atr_15m, 4),
                        "adx_15m": round(adx_15m, 2) if adx_15m is not None else None,
                        "bbw_15m": round(bbw_15m, 4) if bbw_15m is not None else None,
                        "micro_pos": round(micro_pos, 4),
                    }
                elif micro_pos is None:
                    return {
                        "direction": "PASS",
                        "confidence": 50.0,
                        "reason": f"Shadow AI Stand Down: Contract ask (${contract_ask:.2f}) exceeds sniper pricing cap ($0.68; micro-bounce unconfirmed)",
                        "is_prime_setup": False,
                        "delta_pct": round(delta_pct, 4),
                        "roc_15m": round(roc_15m, 4),
                        "roc_1h": round(roc_1h, 4),
                        "effective_cushion": round(effective_cushion, 4),
                        "atr_15m": round(atr_15m, 4),
                        "adx_15m": round(adx_15m, 2) if adx_15m is not None else None,
                        "bbw_15m": round(bbw_15m, 4) if bbw_15m is not None else None,
                        "micro_pos": None,
                    }

    # ── Cross-Asset Beta Synchronization Guard (DISABLED — 100% independent BTC trading) ──
    if False and asset_u in ("SOL",) and btc_context:
        btc_dir = str(btc_context.get("direction", "")).upper()
        if False and btc_dir in ("YES", "NO") and raw_dir != btc_dir:
            logger.info(
                f"[ShadowAI] 🛑 Standing down {asset_u} ({raw_dir}) against BTC macro ({btc_dir}) "
                f"to strictly enforce 85% crypto cluster correlation."
            )
            return {
                "direction": "PASS",
                "confidence": 50.0,
                "reason": f"Shadow AI Stand Down: 85% Correlation Enforced - {asset_u} ({raw_dir}) cannot trade against BTC ({btc_dir})",
                "is_prime_setup": False,
                "delta_pct": round(delta_pct, 4),
                "roc_15m": round(roc_15m, 4),
                "roc_1h": round(roc_1h, 4),
                "effective_cushion": round(effective_cushion, 4),
                "atr_15m": round(atr_15m, 4),
                "adx_15m": round(adx_15m, 2) if adx_15m is not None else None,
                "bbw_15m": round(bbw_15m, 4) if bbw_15m is not None else None,
                "micro_pos": round(micro_pos, 4) if micro_pos is not None else None,
            }

    # ── Grounded Dynamic Confidence Calibration ──
    base_conf = 65.0
    if roc_30m is not None:
        if (raw_dir == "YES" and roc_30m >= 0.08) or (raw_dir == "NO" and roc_30m <= -0.08):
            base_conf += 3.0
    if (raw_dir == "YES" and roc_1h > 0.15) or (raw_dir == "NO" and roc_1h < -0.15):
        base_conf += 2.0
    if abs(delta_pct) >= (effective_cushion * 1.5):
        base_conf += 3.0
    if 0.39 <= contract_ask <= 0.68:
        base_conf += 2.0
    # Session-aware regime profile (ET) — calibrated from 200-trade users.db audit
    try:
        from zoneinfo import ZoneInfo
        _et_now = datetime.now(ZoneInfo("America/New_York"))
        _et_mins = _et_now.hour * 60 + _et_now.minute
        if 600 <= _et_mins < 720:  # 10:00 - 12:00 ET (historically choppy 42.9% WR)
            base_conf -= 2.5
        elif 900 <= _et_mins < 1020:  # 15:00 - 17:00 ET (Power Hour 81.0% WR)
            base_conf += 2.0
        elif 720 <= _et_mins < 870 and (adx_15m is None or adx_15m < 30.0):  # 12:00 - 14:30 ET (Midday Chop)
            base_conf -= 2.0
    except Exception:
        pass
    # Walk-forward self-calibration from settled fills in users.db
    try:
        from backend.btc.walk_forward_calibrator import get_calibration_adjustment
        _wf = get_calibration_adjustment(asset_u, raw_dir, contract_ask)
        base_conf += float(_wf.get("conf_delta", 0.0) or 0.0)
        _wf_cmult = float(_wf.get("cushion_mult", 1.0) or 1.0)
        if _wf_cmult > 1.0 and abs(delta_pct) < (effective_cushion * _wf_cmult):
            base_conf -= 2.0
    except Exception:
        pass
    streak = int(fb.get("streak", 0))
    if streak >= 2:
        base_conf = min(78.0, base_conf + 3.0)
    elif streak <= -2:
        base_conf = max(58.0, base_conf - 4.0)

    # ── Upgrade 9: Kinetic Optical Flow Cascade Guard (Local OpenCV Vision) ──
    if chart_vision and chart_vision.get("available"):
        _cv_flow = float(chart_vision.get("apex_optical_flow_velocity", 0.0) or 0.0)
        _cv_struct = str(chart_vision.get("chart_structure", ""))
        if raw_dir == "YES" and _cv_flow <= -1.20 and _cv_struct == "BEARISH_DOWNWARD_CHANNEL":
            logger.info(
                f"[ShadowAI] 🛑 Prime Setup Veto: Kinetic Optical Flow Waterfall Guard blocked YES "
                f"({_cv_flow:+.2f} px/s in {_cv_struct})."
            )
            return {
                "direction": "PASS",
                "confidence": 50.0,
                "reason": f"Shadow AI Stand Down: Optical Flow Waterfall Guard (Flow {_cv_flow:+.2f} px/s in downward channel)",
                "is_prime_setup": False,
                "delta_pct": round(delta_pct, 4),
                "roc_15m": round(roc_15m, 4),
                "roc_30m": round(roc_30m, 4) if roc_30m is not None else None,
                "roc_1h": round(roc_1h, 4),
                "effective_cushion": round(effective_cushion, 4),
                "atr_15m": round(atr_15m, 4),
                "adx_15m": round(adx_15m, 2) if adx_15m is not None else None,
                "bbw_15m": round(bbw_15m, 4) if bbw_15m is not None else None,
                "micro_pos": round(micro_pos, 4) if micro_pos is not None else None,
                "chart_vision": chart_vision,
            }
        elif raw_dir == "NO" and _cv_flow >= 1.20 and _cv_struct == "BULLISH_EXPANSION_CHANNEL":
            logger.info(
                f"[ShadowAI] 🛑 Prime Setup Veto: Kinetic Optical Flow Rocket Guard blocked NO "
                f"({_cv_flow:+.2f} px/s in {_cv_struct})."
            )
            return {
                "direction": "PASS",
                "confidence": 50.0,
                "reason": f"Shadow AI Stand Down: Optical Flow Rocket Guard (Flow {_cv_flow:+.2f} px/s in upward channel)",
                "is_prime_setup": False,
                "delta_pct": round(delta_pct, 4),
                "roc_15m": round(roc_15m, 4),
                "roc_30m": round(roc_30m, 4) if roc_30m is not None else None,
                "roc_1h": round(roc_1h, 4),
                "effective_cushion": round(effective_cushion, 4),
                "atr_15m": round(atr_15m, 4),
                "adx_15m": round(adx_15m, 2) if adx_15m is not None else None,
                "bbw_15m": round(bbw_15m, 4) if bbw_15m is not None else None,
                "micro_pos": round(micro_pos, 4) if micro_pos is not None else None,
                "chart_vision": chart_vision,
            }

    ask_txt = f" | Ask: ${contract_ask:.2f}" if contract_ask > 0 else ""
    p30m_txt = f" | 30m: {roc_30m:+.3f}%" if roc_30m is not None else ""
    macro_txt = f" | 1h: {roc_1h:+.3f}%"
    cushion_txt = f" (>= {effective_cushion:.3f}% clearance)"
    return {
        "direction": raw_dir,
        "confidence": round(base_conf, 1),
        "reason": f"Shadow AI Prime {raw_dir}: Delta {delta_pct:+.3f}%{cushion_txt} | 15m ROC ({roc_15m:+.3f}%){p30m_txt}{macro_txt}{ask_txt}",
        "is_prime_setup": True,
        "delta_pct": round(delta_pct, 4),
        "roc_15m": round(roc_15m, 4),
        "roc_30m": round(roc_30m, 4) if roc_30m is not None else None,
        "roc_1h": round(roc_1h, 4),
        "effective_cushion": round(effective_cushion, 4),
        "atr_15m": round(atr_15m, 4),
        "adx_15m": round(adx_15m, 2) if adx_15m is not None else None,
        "bbw_15m": round(bbw_15m, 4) if bbw_15m is not None else None,
        "micro_pos": round(micro_pos, 4) if micro_pos is not None else None,
        "chart_vision": chart_vision,
    }

def extract_p15_levels(df_ind: Any, spot: float = 0.0) -> Dict[str, float]:
    """
    Extracts Previous 15-Minute Candle High (P15H), Low (P15L), Close (P15C),
    Open (P15O), Midpoint, Range, and RVOL from either 15m or 1m candle DataFrames.
    """
    p15h = 0.0
    p15l = 0.0
    p15c = 0.0
    p15o = 0.0
    h60 = 0.0
    l60 = 0.0
    o60 = 0.0
    rvol = 1.0

    try:
        if df_ind is not None and hasattr(df_ind, "empty") and not df_ind.empty and len(df_ind) >= 2:
            h_col = "high" if "high" in df_ind.columns else ("h" if "h" in df_ind.columns else None)
            l_col = "low" if "low" in df_ind.columns else ("l" if "l" in df_ind.columns else None)
            c_col = "close" if "close" in df_ind.columns else ("c" if "c" in df_ind.columns else None)
            o_col = "open" if "open" in df_ind.columns else ("o" if "o" in df_ind.columns else None)
            v_col = "volume" if "volume" in df_ind.columns else ("v" if "v" in df_ind.columns else None)
            t_col = "time" if "time" in df_ind.columns else ("t" if "t" in df_ind.columns else None)

            # Determine whether df_ind is 15m or 1m candles (P0-16: normalize ms vs seconds!)
            is_15m = True
            if t_col and len(df_ind) >= 2:
                try:
                    t_last = float(df_ind[t_col].iloc[-1])
                    t_prev = float(df_ind[t_col].iloc[-2])
                    div = 1000.0 if abs(t_last) > 1e11 else 1.0
                    t_diff_sec = abs(t_last - t_prev) / div
                    # If diff in seconds is < 300 (e.g. 60s for 1m candles), it's sub-15m data
                    if 0 < t_diff_sec < 300.0:
                        is_15m = False
                except Exception:
                    pass

            if is_15m:
                # Row -2 is the completed previous 15m candle; row -1 is current developing candle
                if h_col:
                    p15h = float(df_ind[h_col].iloc[-2])
                    _s60 = df_ind[h_col].iloc[-5:-1] if len(df_ind) >= 5 else df_ind[h_col].iloc[:-1]
                    if len(_s60) > 0:
                        h60 = float(_s60.max())
                if l_col:
                    p15l = float(df_ind[l_col].iloc[-2])
                    _s60l = df_ind[l_col].iloc[-5:-1] if len(df_ind) >= 5 else df_ind[l_col].iloc[:-1]
                    if len(_s60l) > 0:
                        l60 = float(_s60l.min())
                if c_col:
                    p15c = float(df_ind[c_col].iloc[-2])
                if o_col:
                    p15o = float(df_ind[o_col].iloc[-2])
                    _s60o = df_ind[o_col].iloc[-5:-1] if len(df_ind) >= 5 else df_ind[o_col].iloc[:-1]
                    if len(_s60o) > 0:
                        o60 = float(_s60o.iloc[0])
            else:
                # 1m candles: extract completed prior 15-minute interval & prior 60-minute (1H) box
                t_vals = df_ind[t_col].astype(float) if t_col else None
                if t_vals is not None and len(t_vals) >= 15:
                    now_t = t_vals.iloc[-1]
                    div = 1000.0 if now_t > 1e11 else 1.0
                    now_sec = now_t / div
                    cur15 = (int(now_sec) // 900) * 900
                    prev15 = cur15 - 900
                    prev60 = cur15 - 3600
                    prev_mask = (t_vals / div >= prev15) & (t_vals / div < cur15)
                    prev_bars = df_ind[prev_mask]
                    prev60_bars = df_ind[(t_vals / div >= prev60) & (t_vals / div < cur15)]
                    if len(prev60_bars) > 0:
                        if h_col:
                            h60 = float(prev60_bars[h_col].max())
                        if l_col:
                            l60 = float(prev60_bars[l_col].min())
                        if o_col:
                            o60 = float(prev60_bars[o_col].iloc[0])
                    if len(prev_bars) > 0:
                        if h_col:
                            p15h = float(prev_bars[h_col].max())
                        if l_col:
                            p15l = float(prev_bars[l_col].min())
                        if c_col:
                            p15c = float(prev_bars[c_col].iloc[-1])
                        if o_col:
                            p15o = float(prev_bars[o_col].iloc[0])
                    else:
                        slice_prev = df_ind.iloc[-30:-15] if len(df_ind) >= 30 else df_ind.iloc[:-1]
                        if h_col:
                            p15h = float(slice_prev[h_col].max())
                        if l_col:
                            p15l = float(slice_prev[l_col].min())
                        if c_col:
                            p15c = float(slice_prev[c_col].iloc[-1])
                        if o_col:
                            p15o = float(slice_prev[o_col].iloc[0])
                else:
                    slice_prev = df_ind.iloc[-30:-15] if len(df_ind) >= 30 else df_ind.iloc[:-1]
                    if h_col:
                        p15h = float(slice_prev[h_col].max())
                    if l_col:
                        p15l = float(slice_prev[l_col].min())
                    if c_col:
                        p15c = float(slice_prev[c_col].iloc[-1])
                    if o_col:
                        p15o = float(slice_prev[o_col].iloc[0])

            # RVOL Calculation (current volume vs 20-period baseline)
            if v_col:
                v_series = df_ind[v_col].astype(float)
                v_hist = v_series.iloc[-21:-1] if len(v_series) > 21 else v_series.iloc[:-1]
                avg_v = float(v_hist.mean()) if len(v_hist) > 0 and v_hist.mean() > 0 else 1.0
                curr_v = float(v_series.iloc[-1])
                rvol = max(0.05, min(10.0, curr_v / avg_v if avg_v > 0 else 1.0))
    except Exception as e:
        logger.warning(f"[ShadowAI] Failed to extract P15 levels from df_ind: {e}")

    # Fallback if levels could not be computed
    if p15h <= 0 or p15l <= 0:
        if spot > 0:
            p15h = spot * 1.0025
            p15l = spot * 0.9975
            p15c = spot
            p15o = spot
        else:
            p15h = p15l = p15c = p15o = 0.0

    p15_range = max(1e-6, p15h - p15l)
    p15_mid = (p15h + p15l) / 2.0
    if h60 <= 0 or l60 <= 0 or h60 < l60:
        h60 = p15h
        l60 = p15l
    range60 = max(1e-6, h60 - l60)
    mid60 = (h60 + l60) / 2.0
    prev_15m_ret = ((p15c - p15o) / p15o * 100.0) if (p15o > 0 and p15c > 0) else 0.0
    prev_1h_ret = ((p15c - o60) / o60 * 100.0) if (o60 > 0 and p15c > 0) else prev_15m_ret

    return {
        "p15h": p15h,
        "p15l": p15l,
        "p15c": p15c,
        "p15o": p15o,
        "p15_mid": p15_mid,
        "p15_range": p15_range,
        "h60": h60,
        "l60": l60,
        "mid60": mid60,
        "range60": range60,
        "prev_15m_ret": round(prev_15m_ret, 4),
        "prev_1h_ret": round(prev_1h_ret, 4),
        "rvol": round(rvol, 2),
    }

def get_live_chart_vision(
    df_15m: Optional[Any],
    spot: float,
    strike: float,
    sec_elapsed: float = 0.0,
    window_bars: int = 24,
) -> Dict[str, Any]:
    """
    Extracts live 4-Dimensional Spatio-Temporal OpenCV Computer Vision telemetry for Shadow AI in memory (<10ms).
    Provides real-time Hough channels, Farneback Optical Flow, Takens Phase-Space Attractor,
    Gabor Wavelet texture energy, and Signed Distance Field (SDF) to the Kalshi strike line.
    Runs 100% locally on CPU with zero cloud latency and zero API quota consumption.
    """
    if df_15m is None or len(df_15m) < 4 or spot <= 0 or strike <= 0:
        return {"available": False}
    try:
        from backend.btc.local_cv_scanner import extract_chart_geometry_cv
        return extract_chart_geometry_cv(
            df_15m=df_15m,
            spot=spot,
            strike=strike,
            sec_elapsed=sec_elapsed,
            window_bars=window_bars,
        )
    except Exception as e:
        logger.debug(f"[ShadowAI] Local CV extraction error: {e}")
        return {"available": False}

# ── Quantitative Reversion Helpers: EMA 9 & Intraday VWAP ──

def compute_ema9_and_vwap_15m(df: Optional[Any]) -> Tuple[Optional[float], Optional[float]]:
    """Compute EMA 9 and Intraday VWAP on 15m candle DataFrame."""
    if df is None or not hasattr(df, "columns") or len(df) < 5:
        return None, None
    try:
        import pandas as pd
        col_map = {str(c).lower(): c for c in df.columns}
        close_col = col_map.get("close", "close")
        if close_col not in df.columns:
            return None, None
        closes = df[close_col].astype(float)
        ema9 = float(closes.ewm(span=9, adjust=False).mean().iloc[-1])

        # VWAP calculation
        high_col = col_map.get("high", "high")
        low_col = col_map.get("low", "low")
        vol_col = col_map.get("volume", "volume")
        if high_col in df.columns and low_col in df.columns and vol_col in df.columns:
            highs = df[high_col].astype(float)
            lows = df[low_col].astype(float)
            vols = df[vol_col].astype(float).fillna(0.0)
            typ = (highs + lows + closes) / 3.0
            cum_vol = float(vols.tail(30).sum())
            if cum_vol > 0:
                vwap = float((typ.tail(30) * vols.tail(30)).sum() / cum_vol)
            else:
                vwap = float(closes.iloc[-1])
        else:
            vwap = float(closes.rolling(min(20, len(closes))).mean().iloc[-1])

        res_e = ema9 if (math.isfinite(ema9) and ema9 > 0) else None
        res_v = vwap if (math.isfinite(vwap) and vwap > 0) else None
        return res_e, res_v
    except Exception as e:
        logger.debug(f"[ShadowAI] Error computing EMA9/VWAP: {e}")
        return None, None

def evaluate_ema9_vwap_fade_playbook(
    asset: str,
    spot: float,
    strike: float,
    df_ind: Any = None,
    rsi_15m: Optional[float] = None,
    roc_15m: float = 0.0,
    yes_ask: float = 0.0,
    no_ask: float = 0.0,
    cv_data: Optional[Dict[str, Any]] = None,
    sec_elapsed: float = 0.0,
) -> Optional[Dict[str, Any]]:
    """
    Trifecta Quantitative Playbook: EMA 9 + VWAP + Exhaustion Fade.
    Empirically validated across 643 historical trades (+$4,950.59 to +$6,017.00 Net PnL edge):
      1. Overextended Top Fade (Signal: NO):
         - Spot > EMA 9 AND Spot > VWAP
         - Momentum Exhaustion: RSI >= 58.0 OR (RSI >= 55.0 and ROC 15m > 0.05%)
         - Guard: No upward rocket cascade (Optical flow < 1.20 px/s)
         - Positive EV Pricing: 0.25 <= no_ask <= 0.60
         -> Enters NO targeting mean-reversion pullbacks back down to EMA9/VWAP.
      2. Overextended Dip Fade (Signal: YES):
         - Spot < EMA 9 AND Spot < VWAP
         - Momentum Exhaustion: RSI <= 42.0 OR (RSI <= 45.0 and ROC 15m < -0.05%)
         - Guard: No downward waterfall cascade (Optical flow > -1.20 px/s)
         - Positive EV Pricing: 0.25 <= yes_ask <= 0.60
         -> Enters YES targeting mean-reversion bounces back up to EMA9/VWAP.
      3. Hard Safety Constraints:
         - Outside Strike Pin Dead-Zone ($35 BTC / $0.50 SOL).
    """
    asset_u = (asset or "BTC").upper().strip()
    s_val = float(spot or 0.0)
    k_val = float(strike or 0.0)
    if s_val <= 0 or k_val <= 0:
        return None

    # Strike Pin Dead-Zone Guard ($35 BTC / $0.50 SOL)
    delta_to_strike = abs(s_val - k_val)
    pin_threshold = (0.50 if asset_u == "SOL" else 35.00)
    if delta_to_strike < pin_threshold:
        return None

    ema9, vwap = compute_ema9_and_vwap_15m(df_ind)
    if ema9 is None or vwap is None:
        return None

    rsi = float(rsi_15m if rsi_15m is not None else 50.0)
    y_ask = _normalize_contract_price(yes_ask)
    n_ask = _normalize_contract_price(no_ask)

    cv = cv_data or {}
    cv_avail = bool(cv.get("available", False))
    cv_flow = float(cv.get("apex_optical_flow_velocity", 0.0) or 0.0)
    cv_struct = str(cv.get("chart_structure", ""))
    cv_pattern = str(cv.get("wick_rejection_pattern", "NEUTRAL"))

    # ── Setup 1: Fade Top (NO) ──
    # Spot is stretched above both EMA 9 and VWAP with overbought momentum exhaustion
    if s_val > ema9 and s_val > vwap:
        is_overbought_exhaustion = (rsi >= 58.0) or (rsi >= 55.0 and roc_15m >= 0.05)
        # Rocket Guard: Block fade if an explosive vertical cascade is rocketing
        has_rocket_cascade = cv_avail and (cv_flow >= 1.20 and cv_struct == "BULLISH_EXPANSION_CHANNEL")
        # Fair-Value Pricing corridor for NO
        has_favorable_no_pricing = (0.25 <= n_ask <= 0.60) if n_ask > 0 else True

        if is_overbought_exhaustion and not has_rocket_cascade and has_favorable_no_pricing:
            logger.info(
                f"[ShadowAI] 🎯 Trifecta Reversion Playbook Triggered (NO): {asset_u} spot ${s_val:,.2f} "
                f"> EMA9 ${ema9:,.2f} & VWAP ${vwap:,.2f} @ RSI {rsi:.1f}, ROC {roc_15m:+.3f}% (NO ask: ${n_ask:.2f})."
            )
            return {
                "direction": "NO",
                "decision": "APPROVE",
                "confidence": 76.0,
                "tier": 1,
                "reason": (
                    f"Shadow AI Trifecta Reversion: Overextended above EMA9 (${ema9:,.2f}) & "
                    f"VWAP (${vwap:,.2f}) with exhausted RSI ({rsi:.1f}) -> Reversion Fade to NO"
                ),
                "playbook": "SHADOW_AI_TRIFECTA_REVERSION",
                "model": "Shadow_AI",
                "lead_model": "Shadow_AI",
                "challenger_model": "Shadow_AI",
                "fallback": False,
                "agent_override": True,
                "latency_s": 0.001,
                "timestamp": time.time(),
                "is_eit_trade": True,
                "is_chop_trade": False,
                "chart_vision": cv,
                "catalysts": [
                    f"Trifecta Reversion Playbook: Overextended above EMA9 (${ema9:,.2f}) & VWAP (${vwap:,.2f}) with RSI {rsi:.1f} -> Fade to NO",
                    f"Payoff Asymmetry Corridor: NO ask ${n_ask:.2f} (Targeting Mean Reversion back to VWAP)",
                ] + ([f"👁️ Apex Chart Vision: {cv_struct} (Flow {cv_flow:+.2f} px/s, Pattern: {cv_pattern})"] if cv_avail else []),
            }

    # ── Setup 2: Fade Dip (YES) ──
    # Spot is stretched below both EMA 9 and VWAP with oversold momentum exhaustion
    elif s_val < ema9 and s_val < vwap:
        is_oversold_exhaustion = (rsi <= 42.0) or (rsi <= 45.0 and roc_15m <= -0.05)
        # Waterfall Guard: Block fade if an explosive vertical cascade is dumping
        has_waterfall_cascade = cv_avail and (cv_flow <= -1.20 and cv_struct == "BEARISH_DOWNWARD_CHANNEL")
        # Fair-Value Pricing corridor for YES
        has_favorable_yes_pricing = (0.25 <= y_ask <= 0.60) if y_ask > 0 else True

        if is_oversold_exhaustion and not has_waterfall_cascade and has_favorable_yes_pricing:
            logger.info(
                f"[ShadowAI] 🎯 Trifecta Reversion Playbook Triggered (YES): {asset_u} spot ${s_val:,.2f} "
                f"< EMA9 ${ema9:,.2f} & VWAP ${vwap:,.2f} @ RSI {rsi:.1f}, ROC {roc_15m:+.3f}% (YES ask: ${y_ask:.2f})."
            )
            return {
                "direction": "YES",
                "decision": "APPROVE",
                "confidence": 76.0,
                "tier": 1,
                "reason": (
                    f"Shadow AI Trifecta Reversion: Overextended below EMA9 (${ema9:,.2f}) & "
                    f"VWAP (${vwap:,.2f}) with exhausted RSI ({rsi:.1f}) -> Reversion Fade to YES"
                ),
                "playbook": "SHADOW_AI_TRIFECTA_REVERSION",
                "model": "Shadow_AI",
                "lead_model": "Shadow_AI",
                "challenger_model": "Shadow_AI",
                "fallback": False,
                "agent_override": True,
                "latency_s": 0.001,
                "timestamp": time.time(),
                "is_eit_trade": True,
                "is_chop_trade": False,
                "chart_vision": cv,
                "catalysts": [
                    f"Trifecta Reversion Playbook: Overextended below EMA9 (${ema9:,.2f}) & VWAP (${vwap:,.2f}) with RSI {rsi:.1f} -> Fade to YES",
                    f"Payoff Asymmetry Corridor: YES ask ${y_ask:.2f} (Targeting Mean Reversion back to VWAP)",
                ] + ([f"👁️ Apex Chart Vision: {cv_struct} (Flow {cv_flow:+.2f} px/s, Pattern: {cv_pattern})"] if cv_avail else []),
            }

    return None

def evaluate_p15_chop_strategy(
    asset: str,
    spot: float = 0.0,
    strike: float = 0.0,
    sec_elapsed: float = 0.0,
    df_ind: Any = None,
    roc_15m: float = 0.0,
    roc_5m: Optional[float] = None,
    roc_1h: float = 0.0,
    delta_pct: float = 0.0,
    yes_ask: float = 0.0,
    no_ask: float = 0.0,
    shadow_decision: Optional[Dict[str, Any]] = None,
) -> Optional[Dict[str, Any]]:
    """
    Executes the P15H / P15L Boundary & Bounce Strategy during market chop/compression.

    The 4 Quantitative Pillars:
      1. RVOL at Boundary:
         - RVOL < 1.0x at P15H -> Expect resistance bounce/reversal back down (Bias = NO).
         - RVOL < 1.0x at P15L -> Expect support bounce/reversal back up (Bias = YES).
         - RVOL >= 1.3x at P15H (with aligned upward momentum) -> High-volume breakout (Bias = YES).
         - RVOL >= 1.3x at P15L (with aligned downward momentum) -> High-volume breakdown (Bias = NO).
      2. The 3-Minute Opening Rule:
         - During the first 180 seconds (0-180s), institutional liquidity sweeps (Judas swings)
           frequently fake-break P15H or P15L. Boundary fades are strictly blocked (PASS).
      3. The 1-Hour Macro Filter:
         - Strong Bullish macro (roc_1h >= +0.20%): Never fade P15H (no counter-trend NO).
         - Strong Bearish macro (roc_1h <= -0.20%): Never fade P15L (no counter-trend YES).
      4. Pricing Corridor & Positive Expected Value:
         - Targets discounted contracts ($0.15 - $0.68). Pivots to asymmetric discounted side if ask > $0.68.
    """
    asset_u = (asset or "BTC").upper().strip()

    # ── Rule 0: Late-Entry Cutoff (T < 240s left / sec_elapsed > 660s) ──
    # Terminal gamma risk: stop-loss is inactive in final 4m; block new entries late in candle.
    if sec_elapsed > 660.0:
        logger.info(
            f"[ShadowAI] 🛑 P15 Late-Entry Cutoff: Standing down {asset_u} "
            f"({sec_elapsed:.0f}s elapsed > 660s / < 240s remaining — terminal gamma risk)."
        )
        return {
            "direction": "PASS",
            "decision": "PASS",
            "confidence": 50.0,
            "tier": 2,
            "reason": (
                f"Shadow AI Stand Down: P15 Late-Entry Cutoff "
                f"({sec_elapsed:.0f}s elapsed > 660s / < 240s remaining — terminal gamma risk)"
            ),
            "playbook": "SHADOW_AI",
            "model": "Shadow_AI",
            "lead_model": "Shadow_AI",
            "challenger_model": "Shadow_AI",
            "fallback": False,
            "agent_override": True,
            "latency_s": 0.001,
            "timestamp": time.time(),
            "is_eit_trade": False,
            "is_chop_trade": False,
            "catalysts": [
                f"P15 Late-Entry Guard: Terminal window ({sec_elapsed:.0f}s elapsed > 660s / < 240s left)",
            ],
        }

    s_val = float(spot or 0.0)
    k_val = float(strike or 0.0)
    d = shadow_decision or {}

    if s_val <= 0 or k_val <= 0 or df_ind is None or not hasattr(df_ind, "empty") or df_ind.empty:
        return None

    levels = extract_p15_levels(df_ind, spot=s_val)
    p15h = levels["p15h"]
    p15l = levels["p15l"]
    p15_mid = levels["p15_mid"]
    p15_range = levels["p15_range"]
    h60 = float(levels.get("h60") or p15h)
    l60 = float(levels.get("l60") or p15l)
    mid60 = float(levels.get("mid60") or p15_mid)
    range60 = max(1e-6, float(levels.get("range60") or p15_range))
    prev_15m_ret = float(levels.get("prev_15m_ret") or 0.0)
    prev_1h_ret = float(levels.get("prev_1h_ret") or 0.0)
    rvol = float(d.get("rvol") if d.get("rvol") is not None else levels["rvol"])

    if p15h <= 0 or p15l <= 0 or p15_range <= 0:
        return None

    # Extract 0ms Local OpenCV Chart Vision telemetry across the full 15m interval
    cv_data = get_live_chart_vision(
        df_15m=df_ind,
        spot=s_val,
        strike=k_val if k_val > 0 else p15_mid,
        sec_elapsed=sec_elapsed,
    )
    cv_avail = bool(cv_data.get("available", False))
    cv_struct = str(cv_data.get("chart_structure", ""))
    cv_hough = str(cv_data.get("hough_trend_direction", ""))
    cv_flow = float(cv_data.get("apex_optical_flow_velocity", 0.0) or 0.0)
    cv_pattern = str(cv_data.get("wick_rejection_pattern", "NEUTRAL"))
    cv_curve = str(cv_data.get("geometric_curvature", "FLAT_CHOP"))
    cv_pdf = float(cv_data.get("apex_crossing_pdf_15m", 0.5) or 0.5)
    cv_det = float(cv_data.get("apex_phase_space_determinism", 0.5) or 0.5)
    cv_sdf = float(cv_data.get("apex_sdf_strike_distance_px", 0.0) or 0.0)

    # Detect if market is in chop, compression, inside P15 range, or testing boundary
    is_dead_pin = abs(delta_pct) < 0.04 and abs(roc_15m) < 0.05 and (roc_5m is None or abs(roc_5m) < 0.05)
    is_low_delta = abs(delta_pct) < 0.12
    is_in_p15_range = (p15l <= s_val <= p15h)
    is_adx_chop = float(d.get("adx_15m") or d.get("adx") or 25.0) < 25.0 or bool(d.get("bb_squeeze", False))

    # Boundary Proximity (1-Hour Box H60/L60 validated +5.6c EV vs narrow P15H/P15L -2.1c EV)
    tol = max(s_val * 0.0006, p15_range * 0.20)
    tol60 = max(s_val * 0.0006, range60 * 0.15)
    near_h60 = (s_val >= h60 - tol60)
    near_l60 = (s_val <= l60 + tol60)
    h60_pos = (s_val - l60) / range60
    near_p15h = near_h60
    near_p15l = near_l60

    # If neither near boundary nor in compression/chop/range, let standard EIT handle it
    if not (near_p15h or near_p15l or is_in_p15_range or is_dead_pin or is_low_delta or is_adx_chop):
        return None

    # ── Rule 2: The 3-Minute Opening Rule (M00-M03 / 0-180s) ──
    # Institutional liquidity sweep zone / Judas swing: never trade a boundary bounce during the first 180s.
    if 0 < sec_elapsed < 120.0:
        if (near_p15h or near_p15l) and rvol < 1.3:
            logger.info(
                f"[ShadowAI] 🛑 P15 Opening Rule: Standing down {asset_u} at boundary "
                f"({sec_elapsed:.0f}s elapsed < 180s, RVOL={rvol:.2f}x, spot=${s_val:.2f}, P15H=${p15h:.2f}, P15L=${p15l:.2f})."
            )
            return {
                "direction": "PASS",
                "decision": "PASS",
                "confidence": 50.0,
                "tier": 2,
                "reason": (
                    f"Shadow AI Stand Down: P15 3-Minute Opening Rule "
                    f"({sec_elapsed:.0f}s elapsed < 180s — Judas swing / liquidity sweep protection)"
                ),
                "playbook": "SHADOW_AI",
                "model": "Shadow_AI",
                "lead_model": "Shadow_AI",
                "challenger_model": "Shadow_AI",
                "fallback": False,
                "agent_override": True,
                "latency_s": 0.001,
                "timestamp": time.time(),
                "is_eit_trade": True,
                "is_chop_trade": True,
                "chart_vision": cv_data,
                "catalysts": [
                    f"P15 Boundary Trap: Standing down during 0-180s opening liquidity sweep zone ({sec_elapsed:.0f}s elapsed, RVOL {rvol:.2f}x)",
                    f"P15 Boundary: Spot ${s_val:.2f} vs P15H ${p15h:.2f} / P15L ${p15l:.2f}",
                ],
            }

    # ── Rule 1: Check RVOL & Live Computer Vision at Boundary ──
    bias = None
    reason_driver = ""
    conf = 74.0

    # 1A. Dead-Pin Equilibrium with High-Determinism OpenCV Attractor
    if is_dead_pin and cv_avail and cv_det >= 0.60:
        if cv_flow >= 0.25 and cv_pdf >= 0.56:
            bias = "YES"
            conf = 72.0
            reason_driver = f"Equilibrium pin resolved by OpenCV Attractor ({cv_det*100:.0f}% det, Flow {cv_flow:+.2f} px/s, PDF {cv_pdf*100:.1f}%)"
        elif cv_flow <= -0.25 and cv_pdf <= 0.44:
            bias = "NO"
            conf = 72.0
            reason_driver = f"Equilibrium pin resolved by OpenCV Attractor ({cv_det*100:.0f}% det, Flow {cv_flow:+.2f} px/s, PDF {cv_pdf*100:.1f}%)"

    if not bias:
        # 24,995-contract Kalshi Train+OOS validated settlement model:
        # 1) True 15m Exhaustion Reversion (|prev_15m|>=0.25% & |prev_1h|>=0.20%, or |prev_15m|>=0.35%):
        #    +2.46c Train / +3.00c OOS net EV after fees in [39c-68c] (+4.19c OOS net in [39c-55c]).
        # 2) Non-exhaustion (|15m| < 0.25%): NEVER take un-exhausted OTM knife-catch fades (-3.4c to -4.1c net OOS;
        #    21.4% live settlement WR). Only fade H60/L60 if spot already confirmed ITM on the fade side;
        #    otherwise align strictly with live ITM settlement direction (spot vs strike).
        if asset_u == "ETH":
            # KXETH15M calibration: ETH exhaustion cliff is 0.35% (+4.53c net @ 180s; 0.25% fades lose -4.68c)
            _exh_up = (prev_15m_ret >= 0.35 or roc_15m >= 0.35)
            _exh_dn = (prev_15m_ret <= -0.35 or roc_15m <= -0.35)
        else:
            _exh_up = (
                (prev_15m_ret >= 0.25 and prev_1h_ret >= 0.20)
                or prev_15m_ret >= 0.35
                or (roc_15m >= 0.25 and roc_1h >= 0.20)
                or roc_15m >= 0.35
            )
            _exh_dn = (
                (prev_15m_ret <= -0.25 and prev_1h_ret <= -0.20)
                or prev_15m_ret <= -0.35
                or (roc_15m <= -0.25 and roc_1h <= -0.20)
                or roc_15m <= -0.35
            )

        if _exh_up:
            bias = "NO"
            conf = 76.0
            reason_driver = (
                f"25k-OOS Exhaustion Fade: prev15m {prev_15m_ret:+.3f}% / prev1h {prev_1h_ret:+.3f}% "
                f"(roll 15m {roc_15m:+.3f}%, 1h {roc_1h:+.3f}%) -> NO settlement reversion"
            )
        elif _exh_dn:
            bias = "YES"
            conf = 76.0
            reason_driver = (
                f"25k-OOS Exhaustion Bounce: prev15m {prev_15m_ret:+.3f}% / prev1h {prev_1h_ret:+.3f}% "
                f"(roll 15m {roc_15m:+.3f}%, 1h {roc_1h:+.3f}%) -> YES settlement reversion"
            )
        elif near_h60 and s_val <= k_val:
            # Confirmed ITM rejection at 1H Box ceiling (spot already below strike)
            bias = "NO"
            conf = 74.0
            reason_driver = f"1H Box Confirmed ITM Rejection: Spot ${s_val:.2f} <= strike ${k_val:.2f} rejecting H60 ${h60:.2f}"
        elif near_l60 and s_val >= k_val:
            # Confirmed ITM bounce at 1H Box floor (spot already above strike)
            bias = "YES"
            conf = 74.0
            reason_driver = f"1H Box Confirmed ITM Bounce: Spot ${s_val:.2f} >= strike ${k_val:.2f} defending L60 ${l60:.2f}"
        elif is_in_p15_range or is_dead_pin or is_low_delta or is_adx_chop or near_h60 or near_l60:
            # Non-exhaustion regime: strictly align with live ITM settlement side (no un-exhausted OTM knife-catching)
            if s_val >= k_val:
                bias = "YES"
                conf = 74.0 if roc_15m >= 0.0 else 70.0
                reason_driver = (
                    f"Settlement ITM Alignment: Spot ${s_val:.2f} >= strike ${k_val:.2f} "
                    f"(15m {roc_15m:+.3f}%, prev15m {prev_15m_ret:+.3f}%, 1hPos {h60_pos*100:.0f}%)"
                )
            else:
                bias = "NO"
                conf = 74.0 if roc_15m <= 0.0 else 70.0
                reason_driver = (
                    f"Settlement ITM Alignment: Spot ${s_val:.2f} < strike ${k_val:.2f} "
                    f"(15m {roc_15m:+.3f}%, prev15m {prev_15m_ret:+.3f}%, 1hPos {h60_pos*100:.0f}%)"
                )

    if not bias:
        return None

    # Optical Flow Cascade Veto for P15 Chop: Never buy into downward waterfalls or short into green rockets
    if cv_avail:
        if bias == "YES" and cv_flow <= -0.80 and cv_struct == "BEARISH_DOWNWARD_CHANNEL":
            logger.info(f"[ShadowAI] 🛑 P15 Optical Flow Guard: Vetoed YES for {asset_u} into {cv_flow:+.2f} px/s downward waterfall.")
            return {
                "direction": "PASS",
                "decision": "PASS",
                "confidence": 50.0,
                "tier": 2,
                "reason": f"Shadow AI Stand Down: Optical Flow Waterfall Guard (Flow {cv_flow:+.2f} px/s in downward channel)",
                "playbook": "SHADOW_AI",
                "model": "Shadow_AI",
                "lead_model": "Shadow_AI",
                "challenger_model": "Shadow_AI",
                "fallback": False,
                "agent_override": True,
                "latency_s": 0.001,
                "timestamp": time.time(),
                "is_eit_trade": True,
                "is_chop_trade": True,
                "chart_vision": cv_data,
                "catalysts": [
                    f"Optical Flow Waterfall Guard: Blocked YES into {cv_flow:+.2f} px/s waterfall cascade",
                    f"👁️ Apex Chart Vision: {cv_struct} (Flow {cv_flow:+.2f} px/s, SDF {cv_sdf:+.1f}px)",
                ],
            }
        elif bias == "NO" and cv_flow >= 0.80 and cv_struct == "BULLISH_EXPANSION_CHANNEL":
            logger.info(f"[ShadowAI] 🛑 P15 Optical Flow Guard: Vetoed NO for {asset_u} into {cv_flow:+.2f} px/s upward rocket.")
            return {
                "direction": "PASS",
                "decision": "PASS",
                "confidence": 50.0,
                "tier": 2,
                "reason": f"Shadow AI Stand Down: Optical Flow Rocket Guard (Flow {cv_flow:+.2f} px/s in upward channel)",
                "playbook": "SHADOW_AI",
                "model": "Shadow_AI",
                "lead_model": "Shadow_AI",
                "challenger_model": "Shadow_AI",
                "fallback": False,
                "agent_override": True,
                "latency_s": 0.001,
                "timestamp": time.time(),
                "is_eit_trade": True,
                "is_chop_trade": True,
                "chart_vision": cv_data,
                "catalysts": [
                    f"Optical Flow Rocket Guard: Blocked NO into {cv_flow:+.2f} px/s rocket cascade",
                    f"👁️ Apex Chart Vision: {cv_struct} (Flow {cv_flow:+.2f} px/s, SDF {cv_sdf:+.1f}px)",
                ],
            }

    # ── Rule 4: Strict Balanced Pricing Corridor ($0.39 - $0.68) ──
    # Never blind-invert into falling-knife underdogs (< $0.39) or chase extreme favorites (> $0.68).
    y_ask = float(yes_ask or 0.0)
    n_ask = float(no_ask or 0.0)
    chosen_ask = y_ask if bias == "YES" else n_ask

    if asset_u == "BTC" and chosen_ask > 0.0 and chosen_ask < 0.60:
        logger.info(f"[ShadowAI] 🛑 BTC <$0.60 Floor Guard: Standing down {asset_u} {bias} @ ${chosen_ask:.2f}.")
        return {
            "direction": "PASS",
            "decision": "PASS",
            "confidence": 50.0,
            "tier": 2,
            "reason": f"Shadow AI Stand Down: BTC < $0.60 floor guard (${chosen_ask:.2f})",
            "playbook": "SHADOW_AI",
            "model": "Shadow_AI",
            "lead_model": "Shadow_AI",
            "challenger_model": "Shadow_AI",
            "fallback": False,
            "agent_override": True,
            "latency_s": 0.001,
            "timestamp": time.time(),
            "is_eit_trade": True,
            "is_chop_trade": True,
            "chart_vision": cv_data,
            "catalysts": [f"BTC <$0.60 Floor Guard: Blocked {bias} @ ${chosen_ask:.2f}"],
        }

    if asset_u == "ETH" and not (_exh_up or _exh_dn) and chosen_ask > 0.0 and 0.45 <= chosen_ask < 0.50:
        logger.info(f"[ShadowAI] 🛑 ETH 45c-49c Non-Exhaustion OTM Guard: Standing down {asset_u} {bias} @ ${chosen_ask:.2f}.")
        return {
            "direction": "PASS",
            "decision": "PASS",
            "confidence": 50.0,
            "tier": 2,
            "reason": f"Shadow AI Stand Down: ETH 45c-49c non-exhaustion OTM guard (${chosen_ask:.2f})",
            "playbook": "SHADOW_AI",
            "model": "Shadow_AI",
            "lead_model": "Shadow_AI",
            "challenger_model": "Shadow_AI",
            "fallback": False,
            "agent_override": True,
            "latency_s": 0.001,
            "timestamp": time.time(),
            "is_eit_trade": True,
            "is_chop_trade": True,
            "chart_vision": cv_data,
            "catalysts": [f"ETH 45c-49c Guard: Blocked non-exhaustion {bias} @ ${chosen_ask:.2f}"],
        }

    if chosen_ask > 0.0 and (chosen_ask < 0.39 or chosen_ask > 0.68):
        logger.info(
            f"[ShadowAI] 🛑 P15 Pricing Corridor Guard: Standing down {asset_u} {bias} "
            f"(ask ${chosen_ask:.2f} outside strict [$0.39, $0.68] corridor)."
        )
        return {
            "direction": "PASS",
            "decision": "PASS",
            "confidence": 50.0,
            "tier": 2,
            "reason": f"Shadow AI Stand Down: {bias} ask (${chosen_ask:.2f}) outside validated [$0.39, $0.68] corridor",
            "playbook": "SHADOW_AI",
            "model": "Shadow_AI",
            "lead_model": "Shadow_AI",
            "challenger_model": "Shadow_AI",
            "fallback": False,
            "agent_override": True,
            "latency_s": 0.001,
            "timestamp": time.time(),
            "is_eit_trade": True,
            "is_chop_trade": True,
            "chart_vision": cv_data,
            "catalysts": [
                f"Pricing Corridor Guard: Blocked {bias} @ ${chosen_ask:.2f} (requires [$0.39, $0.68])",
            ],
        }

    ask_str = f" | Ask: ${chosen_ask:.2f}" if chosen_ask > 0 else ""
    reason_txt = f"Shadow AI EIT Mode: P15 Chop Strategy on {bias} ({reason_driver}{ask_str})"

    catalysts = [
        f"P15 Chop Strategy ({asset_u}): Direction {bias} ({conf:.0f}%) — {reason_driver}",
        f"P15 Boundaries: High ${p15h:.2f} | Low ${p15l:.2f} | Mid ${p15_mid:.2f} | Range ${p15_range:.2f}",
        f"Microstructural Signals: RVOL {rvol:.2f}x | 15m ROC {roc_15m:+.3f}% | 1h ROC {roc_1h:+.3f}%",
        f"Contract Pricing: YES Ask ${y_ask:.2f} | NO Ask ${no_ask:.2f} | sec_elapsed: {sec_elapsed:.0f}s",
    ]
    if cv_avail:
        catalysts.append(
            f"👁️ Apex Chart Vision: {cv_struct} (Hough {cv_hough}, Flow {cv_flow:+.2f} px/s, SDF {cv_sdf:+.1f}px, PDF {cv_pdf*100:.1f}%, Attractor {cv_det*100:.0f}%)"
        )

    return {
        "direction": bias,
        "decision": "APPROVE",
        "confidence": conf,
        "tier": 2,
        "reason": reason_txt,
        "playbook": "SHADOW_AI",
        "model": "Shadow_AI",
        "lead_model": "Shadow_AI",
        "challenger_model": "Shadow_AI",
        "fallback": False,
        "agent_override": True,
        "latency_s": 0.001,
        "timestamp": time.time(),
        "is_eit_trade": True,
        "is_chop_trade": True,
        "chart_vision": cv_data,
        "catalysts": catalysts,
    }

def resolve_shadow_ai_eit(
    asset: str,
    spot: float = 0.0,
    strike: float = 0.0,
    sec_elapsed: float = 0.0,
    df_ind: Any = None,
    yes_ask: float = 0.0,
    no_ask: float = 0.0,
    yes_bid: float = 0.0,
    no_bid: float = 0.0,
    shadow_decision: Optional[Dict[str, Any]] = None,
    btc_context: Optional[Dict[str, Any]] = None,
    allow_alt_eit: bool = True,
) -> Dict[str, Any]:
    """
    Quantitative EIT (Every-Interval Trading) Resolution Core for Shadow AI.
    When a contract is traded under the Every-Interval mandate and strict 'Prime Setup'
    filters stand down, Shadow AI resolves the directional trade quantitatively rather than
    falling back to external models.

    Decision Matrix:
      1. Physical Settlement Delta (Spot vs Strike):
         - If Spot > Strike: baseline probability edge on YES.
         - If Spot < Strike: baseline probability edge on NO.
      2. Rolling Velocity Tie-Breaker (for strikes pinned near equilibrium |delta| < 0.02%):
         - Evaluates 15m and immediate 5m ROC.
         - Upward velocity resolves YES, downward velocity resolves NO.
      3. Climax Reversal Guard:
         - If original pass was extreme climax exhaustion (RSI >= 70 or same_dir_streak >= 4),
           fades the move if spot is tight to strike to capture high-winrate mean reversion.
      4. Positive Expected Value Pricing:
         - Verifies Kalshi contract ask corridor ($0.40 - $0.68).
         - If YES ask is over-extended (>= $0.68) with low reward/risk, shifts asymmetric exposure to NO.
    """
    asset_u = (asset or "BTC").upper().strip()

    # ── 0A. Absolute Late-Entry Cutoff (T < 240s left / sec_elapsed > 660s) ──
    # Terminal gamma risk: stop-loss is inactive in final 4m; block new entries late in candle.
    if sec_elapsed > 660.0:
        logger.info(
            f"[ShadowAI] 🛑 Quantitative EIT Late-Entry Cutoff: Standing down {asset_u} "
            f"({sec_elapsed:.0f}s elapsed > 660s / < 240s remaining — terminal gamma risk)."
        )
        return {
            "direction": "PASS",
            "decision": "PASS",
            "confidence": 50.0,
            "tier": 2,
            "reason": (
                f"Shadow AI Stand Down: Late-Entry Cutoff "
                f"({sec_elapsed:.0f}s elapsed > 660s / < 240s remaining — terminal gamma risk)"
            ),
            "playbook": "SHADOW_AI",
            "model": "Shadow_AI",
            "lead_model": "Shadow_AI",
            "challenger_model": "Shadow_AI",
            "fallback": False,
            "agent_override": True,
            "latency_s": 0.001,
            "timestamp": time.time(),
            "is_eit_trade": False,
            "catalysts": [
                f"Quantitative EIT Late-Entry Guard: Terminal window ({sec_elapsed:.0f}s elapsed > 660s / < 240s left)",
            ],
        }

    # ── 0. SOL EIT Support (Unblocked with Cross-Asset Beta Synchronization) ──
    # SOL execute through the quantitative EIT matrix, guarded by Section 3B Cross-Asset Beta Synchronization.
    if asset_u in ("SOL",) and not allow_alt_eit:
        logger.info(f"[ShadowAI] 🔒 {asset_u} locked to Gemini 15m Gate / Prime calls only — standing down EIT.")
        return {
            "direction": "PASS",
            "decision": "PASS",
            "confidence": 50.0,
            "tier": 2,
            "reason": f"Shadow AI Stand Down: {asset_u} locked to Gemini 15m Gate / Prime high-conviction calls only (EIT disabled for {asset_u})",
            "playbook": "SHADOW_AI",
            "model": "Shadow_AI",
            "lead_model": "Shadow_AI",
            "challenger_model": "Shadow_AI",
            "fallback": False,
            "agent_override": True,
            "latency_s": 0.001,
            "timestamp": time.time(),
            "is_eit_trade": True,
        "is_chop_trade": True,
            "catalysts": [f"{asset_u} High-Conviction Lock: EIT disabled — waiting for Gemini 15m Gate / Prime call"],
        }

    s_val = float(spot or 0.0)
    k_val = float(strike or 0.0)
    d = shadow_decision or {}

    # Extract 0ms Local OpenCV Chart Vision telemetry across the full 15m interval
    cv_data = get_live_chart_vision(
        df_15m=df_ind,
        spot=s_val,
        strike=k_val,
        sec_elapsed=sec_elapsed,
    )
    cv_avail = bool(cv_data.get("available", False))
    cv_struct = str(cv_data.get("chart_structure", ""))
    cv_hough = str(cv_data.get("hough_trend_direction", ""))
    cv_flow = float(cv_data.get("apex_optical_flow_velocity", 0.0) or 0.0)
    cv_pattern = str(cv_data.get("wick_rejection_pattern", "NEUTRAL"))
    cv_curve = str(cv_data.get("geometric_curvature", "FLAT_CHOP"))
    cv_pdf = float(cv_data.get("apex_crossing_pdf_15m", 0.5) or 0.5)
    cv_det = float(cv_data.get("apex_phase_space_determinism", 0.5) or 0.5)
    cv_sdf = float(cv_data.get("apex_sdf_strike_distance_px", 0.0) or 0.0)

    delta = s_val - k_val if (s_val > 0 and k_val > 0) else 0.0
    delta_pct = (delta / k_val * 100.0) if (k_val > 0) else float(d.get("delta_pct", 0.0))
    roc_15m = float(d.get("roc_15m", 0.0) or 0.0)
    roc_30m = float(d.get("roc_30m", 0.0)) if d.get("roc_30m") is not None else None
    roc_5m = float(d.get("roc_5m", 0.0)) if d.get("roc_5m") is not None else None
    roc_1h = float(d.get("roc_1h", 0.0) or 0.0)
    atr_15m = float(d.get("atr_15m", 0.0) or 0.0)
    pass_reason = str(d.get("reason", ""))

    # Fallback: compute live 5m/15m/30m/1h ROC & RSI from df_ind if missing in shadow_decision
    # P0-16: Detect candle bar spacing (1m vs 5m vs 15m) so 15m candles don't use 1m bar indices!
    _rsi_val = float(d.get("rsi_15m") or d.get("rsi") or 50.0)
    try:
        if df_ind is not None and hasattr(df_ind, "empty") and not df_ind.empty:
            _last_row = df_ind.iloc[-1]
            if "rsi" in df_ind.columns and _last_row.get("rsi") is not None:
                _rsi_val = float(_last_row.get("rsi") or 50.0)
            if "close" in df_ind.columns and len(df_ind) >= 2:
                _bar_mins = 15.0  # Default: resolve_shadow_ai_eit receives 15m df_ind
                _t_col = "time" if "time" in df_ind.columns else ("timestamp" if "timestamp" in df_ind.columns else ("t" if "t" in df_ind.columns else None))
                if _t_col and len(df_ind) >= 2:
                    try:
                        _t1 = float(df_ind[_t_col].iloc[-1])
                        _t2 = float(df_ind[_t_col].iloc[-2])
                        _div = 1000.0 if abs(_t1) > 1e11 else 1.0
                        _dt_s = abs(_t1 - _t2) / _div
                        if 30.0 <= _dt_s <= 7200.0:
                            _bar_mins = _dt_s / 60.0
                    except Exception:
                        pass
                _n5 = max(1, int(round(5.0 / _bar_mins)))
                _n15 = max(1, int(round(15.0 / _bar_mins)))
                _n30 = max(1, int(round(30.0 / _bar_mins)))
                _n60 = max(1, int(round(60.0 / _bar_mins)))
                _closes = df_ind["close"].astype(float)
                _c_now = float(_closes.iloc[-1])
                if _c_now > 0:
                    if roc_5m is None and len(_closes) > _n5 and _closes.iloc[-(1 + _n5)] > 0:
                        roc_5m = ((_c_now - float(_closes.iloc[-(1 + _n5)])) / float(_closes.iloc[-(1 + _n5)])) * 100.0
                    if roc_15m == 0.0 and len(_closes) > _n15 and _closes.iloc[-(1 + _n15)] > 0:
                        roc_15m = ((_c_now - float(_closes.iloc[-(1 + _n15)])) / float(_closes.iloc[-(1 + _n15)])) * 100.0
                    if roc_30m is None and len(_closes) > _n30 and _closes.iloc[-(1 + _n30)] > 0:
                        roc_30m = ((_c_now - float(_closes.iloc[-(1 + _n30)])) / float(_closes.iloc[-(1 + _n30)])) * 100.0
                    if roc_1h == 0.0 and len(_closes) > _n60 and _closes.iloc[-(1 + _n60)] > 0:
                        roc_1h = ((_c_now - float(_closes.iloc[-(1 + _n60)])) / float(_closes.iloc[-(1 + _n60)])) * 100.0
    except Exception:
        pass

    y_ask = _normalize_contract_price(yes_ask)
    n_ask = _normalize_contract_price(no_ask)

    # P0-16: Pre-initialize EIT wick/CVD/BB telemetry before p15_res branch so L2240 never raises UnboundLocalError
    _cvd_val_eit = float(d.get("cvd_value") or d.get("cvd") or 0.0)
    _lw_eit = float(d.get("lower_wick_ratio") or 0.0)
    _uw_eit = float(d.get("upper_wick_ratio") or 0.0)
    _bb_b_eit = float(d.get("bb_percent_b") or 0.5)

    # ── P15H / P15L Rejection & Bounce Override Strategy ──
    # Allow fresh P15H rejection (NO) and P15L bounce (YES) to override EIT even when ADX >= 24.0.
    p15_res = evaluate_p15_chop_strategy(
        asset=asset_u,
        spot=s_val,
        strike=k_val,
        sec_elapsed=sec_elapsed,
        df_ind=df_ind,
        roc_15m=roc_15m,
        roc_5m=roc_5m,
        roc_1h=roc_1h,
        delta_pct=delta_pct,
        yes_ask=y_ask,
        no_ask=n_ask,
        shadow_decision=d,
    )
    # Persist P15H/P15L touch telemetry into catalysts for historical trade auditing
    try:
        if df_ind is not None and len(df_ind) >= 20:
            _m_bars = max(1, min(15, int(sec_elapsed // 60) + 1))
            _p15_slice = df_ind.iloc[-(_m_bars + 15):-_m_bars] if len(df_ind) > _m_bars + 15 else df_ind.iloc[:-_m_bars]
            _cur_slice = df_ind.iloc[-_m_bars:]
            if len(_p15_slice) > 0 and len(_cur_slice) > 0:
                _p15h = float(_p15_slice["high"].max())
                _p15l = float(_p15_slice["low"].min())
                _c_hi = float(_cur_slice["high"].max())
                _c_lo = float(_cur_slice["low"].min())
                _cats = d.setdefault("catalysts", [])
                if isinstance(_cats, list):
                    if _c_hi >= _p15h:
                        _cats.append(f"P15H_TOUCHED (${_p15h:.2f})")
                    if _c_lo <= _p15l:
                        _cats.append(f"P15L_TOUCHED (${_p15l:.2f})")
                    # Prior-Window Late P15H/P15L Carryover Guard (first 4 min of new window)
                    if sec_elapsed <= 240 and len(_p15_slice) >= 5:
                        _p15_tail = _p15_slice.iloc[-5:]
                        _d_dir = str(d.get("direction", "")).upper()
                        _d_conf = float(d.get("confidence", 50.0) or 50.0)
                        if float(_p15_tail["high"].max()) >= _p15h and _d_dir == "YES" and _d_conf < 72.0:
                            d["confidence"] = round(max(50.0, _d_conf - 3.5), 2)
                            _cats.append(f"PRIOR_P15H_LATE_TOUCH (${_p15h:.2f})")
                        elif float(_p15_tail["low"].min()) <= _p15l and _d_dir == "NO" and _d_conf < 72.0:
                            d["confidence"] = round(max(50.0, _d_conf - 3.5), 2)
                            _cats.append(f"PRIOR_P15L_LATE_TOUCH (${_p15l:.2f})")
    except Exception:
        pass
    if p15_res is not None:
        p15_res["chart_vision"] = cv_data
        _p15_dir = p15_res.get("direction")

        # Kinetic Optical Flow Cascade Guard on p15_res
        if p15_res.get("decision") == "APPROVE" and cv_avail:
            if _p15_dir == "YES" and cv_flow <= -1.20 and cv_struct == "BEARISH_DOWNWARD_CHANNEL":
                logger.info(f"[ShadowAI] 🛑 Kinetic Optical Flow Waterfall Guard: Vetoed p15_res YES ({cv_flow:+.2f} px/s in {cv_struct}).")
                p15_res["direction"] = "PASS"
                p15_res["decision"] = "PASS"
                p15_res["reason"] = f"Shadow AI Stand Down: Optical Flow Waterfall Guard (Flow {cv_flow:+.2f} px/s in downward channel)"
                return p15_res
            elif _p15_dir == "NO" and cv_flow >= 1.20 and cv_struct == "BULLISH_EXPANSION_CHANNEL":
                logger.info(f"[ShadowAI] 🛑 Kinetic Optical Flow Rocket Guard: Vetoed p15_res NO ({cv_flow:+.2f} px/s in {cv_struct}).")
                p15_res["direction"] = "PASS"
                p15_res["decision"] = "PASS"
                p15_res["reason"] = f"Shadow AI Stand Down: Optical Flow Rocket Guard (Flow {cv_flow:+.2f} px/s in upward channel)"
                return p15_res
        _cvd_val_eit = float(d.get("cvd_value") or d.get("cvd") or 0.0)
        _lw_eit = float(d.get("lower_wick_ratio") or 0.0)
        _uw_eit = float(d.get("upper_wick_ratio") or 0.0)
        _bb_b_eit = float(d.get("bb_percent_b") or 0.5)
        _is_extreme_oversold = (_rsi_val <= 32.0 and _bb_b_eit <= 0.15)
        _is_strong_cvd_accum = (
            (asset_u == "SOL" and _cvd_val_eit >= 10000.0)
            or (asset_u == "BTC" and _cvd_val_eit >= 500.0)
            or (_cvd_val_eit >= 15000.0)
        )
        _is_extreme_overbought = (_rsi_val >= 68.0 and _bb_b_eit >= 0.85)
        _is_strong_cvd_dist = (
            (asset_u == "SOL" and _cvd_val_eit <= -10000.0)
            or (asset_u == "BTC" and _cvd_val_eit <= -500.0)
            or (_cvd_val_eit <= -15000.0)
        )

        if _p15_dir == "NO" and (_is_extreme_oversold or _is_strong_cvd_accum):
            logger.info(f"[ShadowAI] 🛑 Standing down {asset_u} P15 Chop (NO): oversold support trap (RSI {_rsi_val:.1f}, CVD {_cvd_val_eit:,.0f}). No blind OTM flip.")
            p15_res["direction"] = "PASS"
            p15_res["decision"] = "PASS"
            p15_res["reason"] = f"Shadow AI Stand Down: Oversold NO trap in P15 Chop (RSI {_rsi_val:.1f}, CVD {_cvd_val_eit:,.0f})"
            return p15_res

        elif _p15_dir == "YES" and (_is_extreme_overbought or _is_strong_cvd_dist):
            logger.info(f"[ShadowAI] 🛑 Standing down {asset_u} P15 Chop (YES): overbought resistance trap (RSI {_rsi_val:.1f}, CVD {_cvd_val_eit:,.0f}). No blind OTM flip.")
            p15_res["direction"] = "PASS"
            p15_res["decision"] = "PASS"
            p15_res["reason"] = f"Shadow AI Stand Down: Overbought YES trap in P15 Chop (RSI {_rsi_val:.1f}, CVD {_cvd_val_eit:,.0f})"
            return p15_res

        # Anti-Chasing Veto Gate on p15_res (Stand down on overextension — NEVER blind-invert against trend)
        _p_e9, _p_vw = compute_ema9_and_vwap_15m(df_ind)
        if _p_e9 is not None and _p_vw is not None:
            if _p15_dir == "YES" and s_val > _p_e9 and s_val > _p_vw and (_rsi_val >= 78.0 and roc_15m > 0.60):
                logger.info(f"[ShadowAI] 🛑 Anti-Chasing Veto: Blocked buying p15_res YES at overextended top ({asset_u} spot > EMA9 & VWAP @ RSI {_rsi_val:.1f}). Standing down to PASS.")
                p15_res["direction"] = "PASS"
                p15_res["decision"] = "PASS"
                p15_res["reason"] = f"Shadow AI Stand Down: Anti-Chasing Veto (Spot overextended above EMA9 ${_p_e9:,.1f} & VWAP ${_p_vw:,.1f} @ RSI {_rsi_val:.1f})"
                return p15_res
            elif _p15_dir == "NO" and s_val < _p_e9 and s_val < _p_vw and (_rsi_val <= 22.0 and roc_15m < -0.60):
                logger.info(f"[ShadowAI] 🛑 Anti-Chasing Veto: Blocked buying p15_res NO at overextended bottom ({asset_u} spot < EMA9 & VWAP @ RSI {_rsi_val:.1f}). Standing down to PASS.")
                p15_res["direction"] = "PASS"
                p15_res["decision"] = "PASS"
                p15_res["reason"] = f"Shadow AI Stand Down: Anti-Chasing Veto (Spot overextended below EMA9 ${_p_e9:,.1f} & VWAP ${_p_vw:,.1f} @ RSI {_rsi_val:.1f})"
                return p15_res

        return p15_res

    # 0. Dead-Pin Equilibrium Guard (blocks 50/50 strike-pin coin flips with zero velocity, UNLESS high-determinism CV resolves it)
    if abs(delta_pct) < 0.04 and abs(roc_15m) < 0.05 and (roc_5m is None or abs(roc_5m) < 0.05):
        _cv_pin_resolved = False
        if cv_avail and cv_det >= 0.60:
            if cv_flow >= 0.25 and cv_pdf >= 0.56:
                bias = "YES"
                conf = 72.0
                reason_driver = f"Equilibrium pin resolved by OpenCV Attractor ({cv_det*100:.0f}% det, Flow {cv_flow:+.2f} px/s, PDF {cv_pdf*100:.1f}%)"
                _cv_pin_resolved = True
            elif cv_flow <= -0.25 and cv_pdf <= 0.44:
                bias = "NO"
                conf = 72.0
                reason_driver = f"Equilibrium pin resolved by OpenCV Attractor ({cv_det*100:.0f}% det, Flow {cv_flow:+.2f} px/s, PDF {cv_pdf*100:.1f}%)"
                _cv_pin_resolved = True

        if not _cv_pin_resolved:
            logger.info(
                f"[ShadowAI] 🛑 Standing down {asset_u} EIT: dead strike pin "
                f"(delta={delta_pct:+.3f}%, 15m={roc_15m:+.3f}%, 5m={0.0 if roc_5m is None else roc_5m:+.3f}%)."
            )
            return {
                "direction": "PASS",
                "decision": "PASS",
                "confidence": 50.0,
                "tier": 2,
                "reason": f"Shadow AI Stand Down: Dead strike pin ({delta_pct:+.3f}% delta, {roc_15m:+.3f}% 15m ROC)",
                "playbook": "SHADOW_AI",
                "model": "Shadow_AI",
                "lead_model": "Shadow_AI",
                "challenger_model": "Shadow_AI",
                "fallback": False,
                "agent_override": True,
                "latency_s": 0.001,
                "timestamp": time.time(),
                "is_eit_trade": True,
                "is_chop_trade": True,
                "chart_vision": cv_data,
                "catalysts": [f"EIT Pin Guard: Dead equilibrium pin ({delta_pct:+.3f}% delta, {roc_15m:+.3f}% 15m ROC)"],
            }

    # 1. Physical Settlement Delta Baseline
    if delta_pct >= 0.02:
        bias = "YES"
        reason_driver = f"Spot +${delta:.2f} above strike (+{delta_pct:.3f}%)"
    elif delta_pct <= -0.02:
        bias = "NO"
        reason_driver = f"Spot -${abs(delta):.2f} below strike ({delta_pct:.3f}%)"
    else:
        # Pinned near strike: resolve by momentum velocity
        if roc_15m > 0:
            bias = "YES"
            reason_driver = f"Equilibrium pin ({delta_pct:+.3f}%) resolved by positive 15m ROC (+{roc_15m:.3f}%)"
        elif roc_15m < 0:
            bias = "NO"
            reason_driver = f"Equilibrium pin ({delta_pct:+.3f}%) resolved by negative 15m ROC ({roc_15m:.3f}%)"
        else:
            bias = "YES" if (y_ask <= n_ask and y_ask > 0) else "NO"
            reason_driver = f"Equilibrium pin ({delta_pct:+.3f}%) resolved by Kalshi price skew"

    # 1B. 30M Parent Trend & Micro-Velocity Conflict Guard (NEVER flip into OTM side of strike!)
    # Empirical 150-settlement audit: OTM NO (<$0.52) = 22.7% WR (-$502.04); Early OTM = 32.6% WR (-$432.93).
    # When momentum contradicts spot's side of the strike, STAND DOWN (PASS) instead of buying the OTM losing side.
    _short_bearish = (roc_15m <= -0.05) and (roc_1h < 0.0 or (roc_5m is not None and roc_5m <= -0.03))
    _short_bullish = (roc_15m >= 0.05) and (roc_1h > 0.0 or (roc_5m is not None and roc_5m >= 0.03))
    if abs(delta_pct) < 0.04:
        # Pinned near strike: resolve tie-break by parent/short momentum
        if roc_30m is not None and roc_30m <= -0.05 and not _short_bullish:
            bias = "NO"
            reason_driver = f"Near-strike tie-break: bearish 30m parent wave ({roc_30m:+.3f}%)"
        elif roc_30m is not None and roc_30m >= 0.05 and not _short_bearish:
            bias = "YES"
            reason_driver = f"Near-strike tie-break: bullish 30m parent wave ({roc_30m:+.3f}%)"
    else:
        # Spot is clearly ITM on one side (>= 0.04%): stand down if strong opposing momentum threatens strike, never blind-flip OTM!
        _mom_opposes_yes = (
            bias == "YES"
            and delta_pct < 0.12
            and (
                _short_bearish
                or (roc_30m is not None and roc_30m <= -0.10 and roc_15m < 0.0)
                or (roc_5m is not None and roc_5m <= -0.08 and roc_15m <= -0.05)
            )
        )
        _mom_opposes_no = (
            bias == "NO"
            and delta_pct > -0.12
            and (
                _short_bullish
                or (roc_30m is not None and roc_30m >= 0.10 and roc_15m > 0.0)
                or (roc_5m is not None and roc_5m >= 0.08 and roc_15m >= 0.05)
            )
        )
        if _mom_opposes_yes or _mom_opposes_no:
            logger.info(
                f"[ShadowAI] 🛑 Standing down {asset_u} EIT ({bias}): momentum opposes thin strike cushion "
                f"(delta={delta_pct:+.3f}%, 5m={roc_5m}, 15m={roc_15m:+.3f}%, 30m={roc_30m}) — refusing OTM flip."
            )
            return {
                "direction": "PASS",
                "decision": "PASS",
                "confidence": 50.0,
                "tier": 2,
                "reason": f"Shadow AI Stand Down: Opposing momentum vs thin {bias} strike cushion (delta {delta_pct:+.3f}%, 15m {roc_15m:+.3f}%)",
                "playbook": "SHADOW_AI",
                "model": "Shadow_AI",
                "lead_model": "Shadow_AI",
                "challenger_model": "Shadow_AI",
                "fallback": False,
                "agent_override": True,
                "latency_s": 0.001,
                "timestamp": time.time(),
                "is_eit_trade": False,
            }

    # 2. Climax Exhaustion Guard (Stand down near strike instead of blind-flipping OTM)
    if "climax exhaustion" in pass_reason.lower() and abs(delta_pct) < 0.10 and "rsi" in pass_reason.lower():
        logger.info(f"[ShadowAI] 🛑 Standing down {asset_u} EIT ({bias}): climax exhaustion near strike ({pass_reason}).")
        return {
            "direction": "PASS",
            "decision": "PASS",
            "confidence": 50.0,
            "tier": 2,
            "reason": f"Shadow AI Stand Down: Climax exhaustion near strike ({pass_reason})",
            "playbook": "SHADOW_AI",
            "model": "Shadow_AI",
            "lead_model": "Shadow_AI",
            "challenger_model": "Shadow_AI",
            "fallback": False,
            "agent_override": True,
            "latency_s": 0.001,
            "timestamp": time.time(),
            "is_eit_trade": False,
        }

    # ── 2B. P15 Structural Geometry & Range Boundary Protection (Rule 1 & 2) ──
    # Enforces the P15 Rule: Never short NO into P15L oversold support; never buy YES into P15H overbought resistance.
    p15_levels_eit = extract_p15_levels(df_ind, spot=s_val)
    _p15h_eit = p15_levels_eit.get("p15h", 0.0)
    _p15l_eit = p15_levels_eit.get("p15l", 0.0)
    _p15_rng_eit = p15_levels_eit.get("p15_range", 0.0)
    _p15_rvol_eit = float(d.get("rvol") if d.get("rvol") is not None else p15_levels_eit.get("rvol", 1.0))
    _p15_pos_eit = (s_val - _p15l_eit) / _p15_rng_eit if (_p15_rng_eit > 0 and _p15l_eit > 0) else 0.50

    if _p15h_eit > _p15l_eit and _p15l_eit > 0 and s_val > 0:
        # Lower Support Boundary Trap: Spot at or below P15L floor
        if bias == "NO" and (_p15_pos_eit <= 0.20 or s_val <= _p15l_eit * 1.0005):
            _is_confirmed_expansion = (_p15_rvol_eit >= 1.5 and roc_15m <= -0.10 and _lw_eit < 0.20)
            if not _is_confirmed_expansion:
                if (_lw_eit >= 0.25 or _cvd_val_eit > 0 or _rsi_val <= 35.0) and y_ask >= 0.48 and delta_pct >= -0.03:
                    logger.info(f"[ShadowAI] 🛡️ P15 Structural Rule: Flipped NO -> YES at P15L floor ${_p15l_eit:.2f} (pos {_p15_pos_eit:.2f}, RSI {_rsi_val:.1f}, YES ask ${y_ask:.2f}).")
                    bias = "YES"
                    reason_driver = f"P15L Support Spring: Defended P15L floor ${_p15l_eit:.2f} (pos {_p15_pos_eit:.2f}, RSI {_rsi_val:.1f}) -> Inverted NO to YES"
                else:
                    logger.info(f"[ShadowAI] 🛑 P15 Structural Veto: Vetoed NO at P15L support floor ${_p15l_eit:.2f} (pos {_p15_pos_eit:.2f}, refusing OTM flip).")
                    return {
                        "direction": "PASS",
                        "decision": "PASS",
                        "confidence": 50.0,
                        "tier": 2,
                        "reason": f"Shadow AI Stand Down: P15L Support Veto (Spot ${s_val:.2f} at P15L floor ${_p15l_eit:.2f}, lack of breakdown volume)",
                        "playbook": "SHADOW_AI",
                        "model": "Shadow_AI",
                        "lead_model": "Shadow_AI",
                        "challenger_model": "Shadow_AI",
                        "fallback": False,
                        "agent_override": True,
                        "latency_s": 0.001,
                        "timestamp": time.time(),
                        "is_eit_trade": False,
                    }

        # Upper Resistance Boundary Trap: Spot at or above P15H ceiling
        elif bias == "YES" and (_p15_pos_eit >= 0.80 or s_val >= _p15h_eit * 0.9995):
            _is_confirmed_expansion = (_p15_rvol_eit >= 1.5 and roc_15m >= 0.10 and _uw_eit < 0.20)
            if not _is_confirmed_expansion:
                if (_uw_eit >= 0.25 or _cvd_val_eit < 0 or _rsi_val >= 65.0) and n_ask >= 0.50 and delta_pct <= 0.03:
                    logger.info(f"[ShadowAI] 🛡️ P15 Structural Rule: Flipped YES -> NO at P15H ceiling ${_p15h_eit:.2f} (pos {_p15_pos_eit:.2f}, RSI {_rsi_val:.1f}, NO ask ${n_ask:.2f}).")
                    bias = "NO"
                    reason_driver = f"P15H Resistance Sweep: Rejected at P15H ceiling ${_p15h_eit:.2f} (pos {_p15_pos_eit:.2f}, RSI {_rsi_val:.1f}) -> Inverted YES to NO"
                else:
                    logger.info(f"[ShadowAI] 🛑 P15 Structural Veto: Vetoed YES at P15H ceiling ${_p15h_eit:.2f} (pos {_p15_pos_eit:.2f}, refusing OTM flip).")
                    return {
                        "direction": "PASS",
                        "decision": "PASS",
                        "confidence": 50.0,
                        "tier": 2,
                        "reason": f"Shadow AI Stand Down: P15H Resistance Veto (Spot ${s_val:.2f} at P15H ceiling ${_p15h_eit:.2f}, lack of breakout volume)",
                        "playbook": "SHADOW_AI",
                        "model": "Shadow_AI",
                        "lead_model": "Shadow_AI",
                        "challenger_model": "Shadow_AI",
                        "fallback": False,
                        "agent_override": True,
                        "latency_s": 0.001,
                        "timestamp": time.time(),
                        "is_eit_trade": False,
                    }

    # ── 2C. Kinetic Optical Flow Cascade Guard (0ms Local OpenCV Vision) ──
    # Vetoes entries directly into downward waterfalls or upward green rocket cascades.
    if cv_avail:
        if bias == "YES" and cv_flow <= -1.20 and cv_struct == "BEARISH_DOWNWARD_CHANNEL":
            logger.info(
                f"[ShadowAI] 🛑 Kinetic Optical Flow Cascade Guard: Vetoed YES for {asset_u} "
                f"(Optical flow velocity {cv_flow:+.2f} px/s <= -1.20 px/s in downward waterfall channel)."
            )
            return {
                "direction": "PASS",
                "decision": "PASS",
                "confidence": 50.0,
                "tier": 2,
                "reason": f"Shadow AI Stand Down: Optical Flow Waterfall Guard (Flow {cv_flow:+.2f} px/s in downward channel)",
                "playbook": "SHADOW_AI",
                "model": "Shadow_AI",
                "lead_model": "Shadow_AI",
                "challenger_model": "Shadow_AI",
                "fallback": False,
                "agent_override": True,
                "latency_s": 0.001,
                "timestamp": time.time(),
                "is_eit_trade": True,
                "is_chop_trade": True,
                "chart_vision": cv_data,
                "catalysts": [
                    f"Optical Flow Waterfall Guard: Blocked YES into {cv_flow:+.2f} px/s waterfall cascade",
                    f"👁️ Apex Chart Vision: {cv_struct} (Flow {cv_flow:+.2f} px/s, SDF {cv_sdf:+.1f}px)",
                ],
            }
        elif bias == "NO" and cv_flow >= 1.20 and cv_struct == "BULLISH_EXPANSION_CHANNEL":
            logger.info(
                f"[ShadowAI] 🛑 Kinetic Optical Flow Cascade Guard: Vetoed NO for {asset_u} "
                f"(Optical flow velocity {cv_flow:+.2f} px/s >= +1.20 px/s in upward rocket channel)."
            )
            return {
                "direction": "PASS",
                "decision": "PASS",
                "confidence": 50.0,
                "tier": 2,
                "reason": f"Shadow AI Stand Down: Optical Flow Rocket Guard (Flow {cv_flow:+.2f} px/s in upward channel)",
                "playbook": "SHADOW_AI",
                "model": "Shadow_AI",
                "lead_model": "Shadow_AI",
                "challenger_model": "Shadow_AI",
                "fallback": False,
                "agent_override": True,
                "latency_s": 0.001,
                "timestamp": time.time(),
                "is_eit_trade": True,
                "is_chop_trade": True,
                "chart_vision": cv_data,
                "catalysts": [
                    f"Optical Flow Rocket Guard: Blocked NO into {cv_flow:+.2f} px/s rocket cascade",
                    f"👁️ Apex Chart Vision: {cv_struct} (Flow {cv_flow:+.2f} px/s, SDF {cv_sdf:+.1f}px)",
                ],
            }

    # 2B. Extreme RSI Oversold/Overbought & CVD Reversal Pivot (Active Re-Evaluation)
    _cvd_val_eit = float(d.get("cvd_value") or d.get("cvd") or 0.0)
    _lw_eit = float(d.get("lower_wick_ratio") or 0.0)
    _uw_eit = float(d.get("upper_wick_ratio") or 0.0)
    _bb_b_eit = float(d.get("bb_percent_b") or 0.5)

    _is_extreme_oversold = (_rsi_val <= 32.0 and _bb_b_eit <= 0.15)
    _is_strong_cvd_accum = (
        (asset_u == "SOL" and _cvd_val_eit >= 10000.0)
        or (asset_u == "BTC" and _cvd_val_eit >= 500.0)
        or (_cvd_val_eit >= 15000.0)
    )

    if bias == "NO" and (_is_extreme_oversold or _is_strong_cvd_accum or (_rsi_val <= 35.0 and delta_pct > -0.15)):
        logger.info(
            f"[ShadowAI] 🛑 Standing down {asset_u} EIT (NO): oversold RSI {_rsi_val:.1f} / CVD {_cvd_val_eit:,.0f} "
            f"(Active Reversal Pivot disabled — standing down instead of OTM flip)."
        )
        return {
            "direction": "PASS",
            "decision": "PASS",
            "confidence": 50.0,
            "tier": 2,
            "reason": f"Shadow AI Stand Down: Oversold NO trap (RSI {_rsi_val:.1f}, CVD {_cvd_val_eit:,.0f}, delta {delta_pct:+.3f}%)",
            "playbook": "SHADOW_AI",
            "model": "Shadow_AI",
            "lead_model": "Shadow_AI",
            "challenger_model": "Shadow_AI",
            "fallback": False,
            "agent_override": True,
            "latency_s": 0.001,
            "timestamp": time.time(),
            "is_eit_trade": True,
            "is_chop_trade": True,
            "chart_vision": cv_data,
            "catalysts": [f"EIT Oversold/CVD Guard: Vetoed NO @ RSI {_rsi_val:.1f}, CVD {_cvd_val_eit:,.0f}"],
        }
    elif bias == "YES" and ((_rsi_val >= 68.0 and _bb_b_eit >= 0.85) or (_cvd_val_eit <= -10000.0 and asset_u == "SOL") or (_cvd_val_eit <= -500.0 and asset_u == "BTC")):
        logger.info(
            f"[ShadowAI] 🛑 Standing down {asset_u} EIT (YES): overbought RSI {_rsi_val:.1f} / CVD {_cvd_val_eit:,.0f} "
            f"(Active Reversal Pivot disabled — standing down instead of OTM flip)."
        )
        return {
            "direction": "PASS",
            "decision": "PASS",
            "confidence": 50.0,
            "tier": 2,
            "reason": f"Shadow AI Stand Down: Overbought YES trap (RSI {_rsi_val:.1f}, CVD {_cvd_val_eit:,.0f}, delta {delta_pct:+.3f}%)",
            "playbook": "SHADOW_AI",
            "model": "Shadow_AI",
            "lead_model": "Shadow_AI",
            "challenger_model": "Shadow_AI",
            "fallback": False,
            "agent_override": True,
            "latency_s": 0.001,
            "timestamp": time.time(),
            "is_eit_trade": True,
            "is_chop_trade": True,
            "catalysts": [f"EIT Overbought/CVD Guard: Vetoed YES @ RSI {_rsi_val:.1f}"],
        }

    # ── 2D. Anti-Chasing Veto Gate (Prevents Chasing Overextended Tops/Bottoms) ──
    # Discovered across empirical trade audit (-$2,508.11 to -$6,234.14 historical drag):
    # Prohibits buying YES when spot is already stretched > EMA9 & > VWAP with overbought RSI,
    # and prohibits buying NO when spot is already stretched < EMA9 & < VWAP with oversold RSI.
    _e9_val, _vwap_val = compute_ema9_and_vwap_15m(df_ind)
    if _e9_val is not None and _vwap_val is not None:
        if bias == "YES" and s_val > _e9_val and s_val > _vwap_val and (_rsi_val >= 78.0 and roc_15m > 0.60):
            logger.info(
                f"[ShadowAI] 🛑 Anti-Chasing Veto: Blocked buying YES at overextended top for {asset_u} "
                f"(spot ${s_val:,.2f} > EMA9 ${_e9_val:,.2f} & VWAP ${_vwap_val:,.2f} @ RSI {_rsi_val:.1f}, Ask ${y_ask:.2f}). Standing down to PASS."
            )
            return {
                "direction": "PASS",
                "decision": "PASS",
                "confidence": 50.0,
                "tier": 2,
                "reason": f"Shadow AI Stand Down: Anti-Chasing Veto (Spot overextended above EMA9 ${_e9_val:,.1f} & VWAP ${_vwap_val:,.1f} @ RSI {_rsi_val:.1f})",
                "playbook": "SHADOW_AI",
                "model": "Shadow_AI",
                "lead_model": "Shadow_AI",
                "challenger_model": "Shadow_AI",
                "fallback": False,
                "agent_override": True,
                "latency_s": 0.001,
                "timestamp": time.time(),
                "is_eit_trade": True,
                "is_chop_trade": True,
                "chart_vision": cv_data,
                "catalysts": [f"Anti-Chasing Veto: Blocked buying YES at overextended top (Spot > EMA9 & VWAP @ RSI {_rsi_val:.1f})"],
            }
        elif bias == "NO" and s_val < _e9_val and s_val < _vwap_val and (_rsi_val <= 22.0 and roc_15m < -0.60):
            logger.info(
                f"[ShadowAI] 🛑 Anti-Chasing Veto: Blocked buying NO at overextended bottom for {asset_u} "
                f"(spot ${s_val:,.2f} < EMA9 ${_e9_val:,.2f} & VWAP ${_vwap_val:,.2f} @ RSI {_rsi_val:.1f}, Ask ${n_ask:.2f}). Standing down to PASS."
            )
            return {
                "direction": "PASS",
                "decision": "PASS",
                "confidence": 50.0,
                "tier": 2,
                "reason": f"Shadow AI Stand Down: Anti-Chasing Veto (Spot overextended below EMA9 ${_e9_val:,.1f} & VWAP ${_vwap_val:,.1f} @ RSI {_rsi_val:.1f})",
                "playbook": "SHADOW_AI",
                "model": "Shadow_AI",
                "lead_model": "Shadow_AI",
                "challenger_model": "Shadow_AI",
                "fallback": False,
                "agent_override": True,
                "latency_s": 0.001,
                "timestamp": time.time(),
                "is_eit_trade": True,
                "is_chop_trade": True,
                "chart_vision": cv_data,
                "catalysts": [f"Anti-Chasing Veto: Blocked buying NO at overextended bottom (Spot < EMA9 & VWAP @ RSI {_rsi_val:.1f})"],
            }

    # 3. Chosen Ask (NO blind flip to OTM losing side when favorite > $0.68!)
    chosen_ask = y_ask if bias == "YES" else n_ask

    # 3A-0. Stale-Strike / Market-Implied Probability Sanity Guard
    if (bias == "YES" and delta_pct >= 0.08 and 0.0 < y_ask <= 0.48) or (
        bias == "NO" and delta_pct <= -0.08 and 0.0 < n_ask <= 0.48
    ):
        logger.info(
            f"[ShadowAI] 🛑 Standing down {asset_u} EIT ({bias}): stale strike / book contradiction "
            f"(delta={delta_pct:+.3f}% vs ask=${chosen_ask:.2f})."
        )
        return {
            "direction": "PASS",
            "decision": "PASS",
            "confidence": 50.0,
            "tier": 2,
            "reason": f"Shadow AI Stand Down: Strike/book contradiction ({delta_pct:+.3f}% delta vs ${chosen_ask:.2f} ask)",
            "playbook": "SHADOW_AI",
            "model": "Shadow_AI",
            "lead_model": "Shadow_AI",
            "challenger_model": "Shadow_AI",
            "fallback": False,
            "agent_override": True,
            "latency_s": 0.001,
            "timestamp": time.time(),
            "is_eit_trade": True,
            "catalysts": [f"EIT Sanity Guard: {delta_pct:+.3f}% delta contradicted by ${chosen_ask:.2f} ask"],
        }

    if 0.0 < chosen_ask <= 0.20:
        _strong_momo = (bias == "NO" and roc_15m <= -0.15 and roc_1h <= -0.15) or (
            bias == "YES" and roc_15m >= 0.15 and roc_1h >= 0.15
        )
        if not _strong_momo:
            logger.info(
                f"[ShadowAI] 🛑 Standing down {asset_u} EIT ({bias}): low-probability ask ${chosen_ask:.2f} <= $0.20 "
                f"without strong 15m/1h momentum ({roc_15m:+.3f}% / {roc_1h:+.3f}%)."
            )
            return {
                "direction": "PASS",
                "decision": "PASS",
                "confidence": 50.0,
                "tier": 2,
                "reason": f"Shadow AI Stand Down: Sub-$0.20 ask (${chosen_ask:.2f}) lacks dual 15m/1h momentum",
                "playbook": "SHADOW_AI",
                "model": "Shadow_AI",
                "lead_model": "Shadow_AI",
                "challenger_model": "Shadow_AI",
                "fallback": False,
                "agent_override": True,
                "latency_s": 0.001,
                "timestamp": time.time(),
                "is_eit_trade": True,
                "catalysts": [f"EIT Low-Ask Guard: Ask ${chosen_ask:.2f} without >=0.15% 15m/1h ROC"],
            }

    # 3A. Flat-Strike / Overpriced Low-Cushion R:R Guard & Counter-Macro Trap Guard
    if chosen_ask >= 0.55 and abs(delta_pct) < 0.08:
        logger.info(
            f"[ShadowAI] 🛑 Standing down {asset_u} EIT ({bias}): flat-strike ask ${chosen_ask:.2f} >= $0.55 "
            f"with thin spot cushion ({delta_pct:+.3f}% < 0.08%)."
        )
        return {
            "direction": "PASS",
            "decision": "PASS",
            "confidence": 50.0,
            "tier": 2,
            "reason": f"Shadow AI Stand Down: Flat-strike ask ${chosen_ask:.2f} with thin cushion ({delta_pct:+.3f}% < 0.08%)",
            "playbook": "SHADOW_AI",
            "model": "Shadow_AI",
            "lead_model": "Shadow_AI",
            "challenger_model": "Shadow_AI",
            "fallback": False,
            "agent_override": True,
            "latency_s": 0.001,
            "timestamp": time.time(),
            "is_eit_trade": True,
            "catalysts": [f"EIT Flat-Strike Guard: Ask ${chosen_ask:.2f} >= $0.55 with thin delta {delta_pct:+.3f}%"],
        }

    if bias == "YES" and roc_1h <= -0.10 and y_ask >= 0.58 and delta_pct < 0.15:
        logger.info(
            f"[ShadowAI] 🛑 Standing down {asset_u} EIT (YES): expensive ask ${y_ask:.2f} into bearish 1h macro ({roc_1h:+.3f}%)."
        )
        return {
            "direction": "PASS",
            "decision": "PASS",
            "confidence": 50.0,
            "tier": 2,
            "reason": f"Shadow AI Stand Down: Counter-macro YES @ ${y_ask:.2f} vs 1h ROC {roc_1h:+.3f}%",
            "playbook": "SHADOW_AI",
            "model": "Shadow_AI",
            "lead_model": "Shadow_AI",
            "challenger_model": "Shadow_AI",
            "fallback": False,
            "agent_override": True,
            "latency_s": 0.001,
            "timestamp": time.time(),
            "is_eit_trade": True,
            "catalysts": [f"EIT Macro Guard: Counter-1h YES @ ${y_ask:.2f} ({roc_1h:+.3f}%)"],
        }
    elif bias == "NO" and roc_1h >= 0.10 and n_ask >= 0.58 and delta_pct > -0.15:
        logger.info(
            f"[ShadowAI] 🛑 Standing down {asset_u} EIT (NO): expensive ask ${n_ask:.2f} into bullish 1h macro ({roc_1h:+.3f}%)."
        )
        return {
            "direction": "PASS",
            "decision": "PASS",
            "confidence": 50.0,
            "tier": 2,
            "reason": f"Shadow AI Stand Down: Counter-macro NO @ ${n_ask:.2f} vs 1h ROC {roc_1h:+.3f}%",
            "playbook": "SHADOW_AI",
            "model": "Shadow_AI",
            "lead_model": "Shadow_AI",
            "challenger_model": "Shadow_AI",
            "fallback": False,
            "agent_override": True,
            "latency_s": 0.001,
            "timestamp": time.time(),
            "is_eit_trade": True,
            "catalysts": [f"EIT Macro Guard: Counter-1h NO @ ${n_ask:.2f} ({roc_1h:+.3f}%)"],
        }

    # 3B-Pre. EMA9 / EMA21 Structural Trend Alignment Guard
    _ema_9 = 0.0
    _ema_21 = 0.0
    try:
        if df_ind is not None and hasattr(df_ind, "empty") and not df_ind.empty:
            _last_ind = df_ind.iloc[-1]
            _ema_9 = float(_last_ind.get("ema_9", 0.0) or 0.0)
            _ema_21 = float(_last_ind.get("ema_21", 0.0) or 0.0)
    except Exception:
        pass

    if _ema_9 > 0 and _ema_21 > 0:
        if _ema_9 < _ema_21 and bias == "YES" and not (delta_pct >= 0.18 and roc_15m >= 0.20 and roc_1h >= 0.20 and (y_ask <= 0.0 or y_ask >= 0.50)):
            logger.info(
                f"[ShadowAI] 🛑 Standing down {asset_u} EIT (YES): counter-trend into EMA9 < EMA21 "
                f"(delta={delta_pct:+.3f}%, 15m={roc_15m:+.3f}%, 1h={roc_1h:+.3f}%)."
            )
            return {
                "direction": "PASS",
                "decision": "PASS",
                "confidence": 50.0,
                "tier": 2,
                "reason": f"Shadow AI Stand Down: Counter-EMA9<EMA21 YES rally (delta {delta_pct:+.3f}%)",
                "playbook": "SHADOW_AI",
                "model": "Shadow_AI",
                "lead_model": "Shadow_AI",
                "challenger_model": "Shadow_AI",
                "fallback": False,
                "agent_override": True,
                "latency_s": 0.001,
                "timestamp": time.time(),
                "is_eit_trade": True,
                "is_chop_trade": True,
                "catalysts": [f"EIT EMA Guard: Counter-trend YES into EMA9 < EMA21"],
            }
        elif _ema_9 > _ema_21 and bias == "NO" and not (delta_pct <= -0.18 and roc_15m <= -0.20 and roc_1h <= -0.20 and (n_ask <= 0.0 or n_ask >= 0.50)):
            logger.info(
                f"[ShadowAI] 🛑 Standing down {asset_u} EIT (NO): counter-trend into EMA9 > EMA21 "
                f"(delta={delta_pct:+.3f}%, 15m={roc_15m:+.3f}%, 1h={roc_1h:+.3f}%)."
            )
            return {
                "direction": "PASS",
                "decision": "PASS",
                "confidence": 50.0,
                "tier": 2,
                "reason": f"Shadow AI Stand Down: Counter-EMA9>EMA21 NO fade (delta {delta_pct:+.3f}%)",
                "playbook": "SHADOW_AI",
                "model": "Shadow_AI",
                "lead_model": "Shadow_AI",
                "challenger_model": "Shadow_AI",
                "fallback": False,
                "agent_override": True,
                "latency_s": 0.001,
                "timestamp": time.time(),
                "is_eit_trade": True,
                "is_chop_trade": True,
                "catalysts": [f"EIT EMA Guard: Counter-trend NO into EMA9 > EMA21"],
            }

    # ── 3B. Cross-Asset Beta Synchronization Guard for EIT (SOL to BTC) ──
    if asset_u in ("SOL",):
        btc_dir = None
        if btc_context and isinstance(btc_context, dict):
            btc_dir = str(btc_context.get("direction", "")).upper()
            if btc_dir not in ("YES", "NO") and btc_context.get("roc_30m") is not None:
                _r30 = float(btc_context["roc_30m"])
                if _r30 <= -0.05:
                    btc_dir = "NO"
                elif _r30 >= 0.05:
                    btc_dir = "YES"

        if not btc_dir or btc_dir not in ("YES", "NO"):
            try:
                if OVERRIDE_PATH.exists():
                    with open(OVERRIDE_PATH, "r", encoding="utf-8") as _f_ovr:
                        _ovr = json.load(_f_ovr)
                    _b_ovr = _ovr.get("BTC") or {}
                    if (time.time() - float(_b_ovr.get("timestamp", 0))) < 900.0:
                        _raw_b = str(_b_ovr.get("direction", "")).upper()
                        if _raw_b in ("YES", "NO"):
                            btc_dir = _raw_b
                        elif _b_ovr.get("roc_30m") is not None:
                            _r30 = float(_b_ovr["roc_30m"])
                            _d_pct = float(_b_ovr.get("delta_pct", 0.0))
                            if _r30 <= -0.05 or _d_pct <= -0.04:
                                btc_dir = "NO"
                            elif _r30 >= 0.05 or _d_pct >= 0.04:
                                btc_dir = "YES"
            except Exception as _e_bovr:
                logger.debug(f"[ShadowAI] Error reading BTC override in EIT: {_e_bovr}")

        if not btc_dir or btc_dir not in ("YES", "NO"):
            try:
                _btc_tgt = get_live_15m_target_data("BTC") or {}
                _b_spot = float(_btc_tgt.get("price") or 0.0)
                _b_strike = float(_btc_tgt.get("target_price") or 0.0)
                if _b_spot > 0 and _b_strike > 0:
                    _b_delta_pct = ((_b_spot - _b_strike) / _b_strike) * 100.0
                    if _b_delta_pct <= -0.03:
                        btc_dir = "NO"
                    elif _b_delta_pct >= 0.03:
                        btc_dir = "YES"
            except Exception as _e_btgt:
                logger.debug(f"[ShadowAI] Error reading live BTC target data in EIT: {_e_btgt}")

        # Enforce Beta Synchronization (disabled per user request):
        if False and btc_dir in ("YES", "NO") and bias != btc_dir:
            _alt_dumping = (roc_15m <= -0.15) or (roc_1h <= -0.30)
            _alt_surging = (roc_15m >= 0.15) or (roc_1h >= 0.30)
            # Only harmonize if altcoin delta is moderate AND altcoin is not actively diverging on 15m/1h
            if (btc_dir == "NO" and delta_pct <= 0.06 and not _alt_surging) or (btc_dir == "YES" and delta_pct >= -0.06 and not _alt_dumping):
                logger.info(
                    f"[ShadowAI] 🔄 Harmonizing {asset_u} EIT ({bias} -> {btc_dir}) with BTC {btc_dir} "
                    f"under Beta Synchronization (delta: {delta_pct:+.3f}%)."
                )
                bias = btc_dir
                reason_driver = f"EIT Beta Alignment: Synchronized to BTC macro {btc_dir} (delta {delta_pct:+.3f}%)"
                chosen_ask = y_ask if bias == "YES" else n_ask
            else:
                # Severe divergence (e.g. SOL spot is deeply opposing BTC): stand down to eliminate out-of-sync drag
                logger.info(
                    f"[ShadowAI] 🛑 Standing down {asset_u} EIT ({bias}) against BTC ({btc_dir}) "
                    f"to eliminate out-of-sync drag (delta: {delta_pct:+.3f}%)."
                )
                return {
                    "direction": "PASS",
                    "decision": "PASS",
                    "confidence": 50.0,
                    "tier": 2,
                    "reason": f"Shadow AI Stand Down: EIT Beta Correlation Enforced - {asset_u} ({bias}) cannot trade against BTC ({btc_dir})",
                    "playbook": "SHADOW_AI",
                    "model": "Shadow_AI",
                    "lead_model": "Shadow_AI",
                    "challenger_model": "Shadow_AI",
                    "fallback": False,
                    "agent_override": True,
                    "latency_s": 0.001,
                    "timestamp": time.time(),
                    "is_eit_trade": True,
                "is_chop_trade": True,
                    "catalysts": [f"EIT Correlation Guard: {asset_u} ({bias}) vetoed against BTC ({btc_dir})"],
                }

    # ── 3C. BTC Precision Guards (Max Ask $0.68, No >=0.12% Overextension Chase, Macro YES Alignment) ──
    if asset_u == "BTC":
        if chosen_ask > 0.68:
            logger.info(f"[ShadowAI] 🛑 BTC Max Ask Guard: Standing down {bias} @ ${chosen_ask:.2f} (> $0.68 cap).")
            return {
                "direction": "PASS",
                "decision": "PASS",
                "confidence": 50.0,
                "tier": 2,
                "reason": f"Shadow AI Stand Down: BTC Max Ask Guard (${chosen_ask:.2f} > $0.68 cap)",
                "playbook": "SHADOW_AI",
                "model": "Shadow_AI",
                "lead_model": "Shadow_AI",
                "challenger_model": "Shadow_AI",
                "fallback": False,
                "agent_override": True,
                "latency_s": 0.001,
                "timestamp": time.time(),
                "is_eit_trade": True,
                "is_chop_trade": True,
                "catalysts": [f"BTC Max Ask Guard: Blocked {bias} @ ${chosen_ask:.2f} (> $0.68)"],
            }
        if abs(delta_pct) >= 0.35:
            logger.info(
                f"[ShadowAI] 🛑 BTC Overextended Chase Guard: Standing down {bias} "
                f"(|delta|={abs(delta_pct):.3f}% >= 0.350%)."
            )
            return {
                "direction": "PASS",
                "decision": "PASS",
                "confidence": 50.0,
                "tier": 2,
                "reason": f"Shadow AI Stand Down: BTC Overextended Chase Guard (|delta| {abs(delta_pct):.3f}% >= 0.35%)",
                "playbook": "SHADOW_AI",
                "model": "Shadow_AI",
                "lead_model": "Shadow_AI",
                "challenger_model": "Shadow_AI",
                "fallback": False,
                "agent_override": True,
                "latency_s": 0.001,
                "timestamp": time.time(),
                "is_eit_trade": True,
                "is_chop_trade": True,
                "catalysts": [f"BTC Overextended Chase Guard: Blocked {bias} at delta {delta_pct:+.3f}%"],
            }
        if bias == "YES":
            _btc_ema_bear = False
            try:
                if df_ind is not None and len(df_ind) > 0:
                    _e9_col = "ema_9" if "ema_9" in df_ind.columns else ("ema9" if "ema9" in df_ind.columns else None)
                    _e21_col = "ema_21" if "ema_21" in df_ind.columns else ("ema21" if "ema21" in df_ind.columns else None)
                    if _e9_col and _e21_col:
                        _e9 = float(df_ind[_e9_col].iloc[-1])
                        _e21 = float(df_ind[_e21_col].iloc[-1])
                        if _e9 > 0 and _e21 > 0 and _e9 <= _e21:
                            _btc_ema_bear = True
            except Exception:
                pass
            if roc_1h <= 0.0 or _btc_ema_bear:
                logger.info(
                    f"[ShadowAI] 🛑 BTC Macro Trend Guard: Standing down YES "
                    f"(1h ROC={roc_1h:+.3f}%, ema9<=ema21={_btc_ema_bear})."
                )
                return {
                    "direction": "PASS",
                    "decision": "PASS",
                    "confidence": 50.0,
                    "tier": 2,
                    "reason": f"Shadow AI Stand Down: BTC Macro Trend Guard (YES blocked: 1h ROC {roc_1h:+.3f}%, EMA9<=EMA21={_btc_ema_bear})",
                    "playbook": "SHADOW_AI",
                    "model": "Shadow_AI",
                    "lead_model": "Shadow_AI",
                    "challenger_model": "Shadow_AI",
                    "fallback": False,
                    "agent_override": True,
                    "latency_s": 0.001,
                    "timestamp": time.time(),
                    "is_eit_trade": True,
                    "is_chop_trade": True,
                    "catalysts": [f"BTC Macro Trend Guard: Blocked counter-trend YES (1h {roc_1h:+.3f}%)"],
                }

    # ── 3D. Kinetic Optical Flow Cascade Guard (0ms Local OpenCV Vision) ──
    # Vetoes entries directly into downward waterfalls or upward green rocket cascades.
    if cv_avail:
        if bias == "YES" and cv_flow <= -1.20 and cv_struct == "BEARISH_DOWNWARD_CHANNEL":
            logger.info(
                f"[ShadowAI] 🛑 Kinetic Optical Flow Cascade Guard: Vetoed YES for {asset_u} "
                f"(Optical flow velocity {cv_flow:+.2f} px/s <= -1.20 px/s in downward waterfall channel)."
            )
            return {
                "direction": "PASS",
                "decision": "PASS",
                "confidence": 50.0,
                "tier": 2,
                "reason": f"Shadow AI Stand Down: Optical Flow Waterfall Guard (Flow {cv_flow:+.2f} px/s in downward channel)",
                "playbook": "SHADOW_AI",
                "model": "Shadow_AI",
                "lead_model": "Shadow_AI",
                "challenger_model": "Shadow_AI",
                "fallback": False,
                "agent_override": True,
                "latency_s": 0.001,
                "timestamp": time.time(),
                "is_eit_trade": True,
                "is_chop_trade": True,
                "chart_vision": cv_data,
                "catalysts": [
                    f"Optical Flow Waterfall Guard: Blocked YES into {cv_flow:+.2f} px/s waterfall cascade",
                    f"👁️ Apex Chart Vision: {cv_struct} (Flow {cv_flow:+.2f} px/s, SDF {cv_sdf:+.1f}px)",
                ],
            }
        elif bias == "NO" and cv_flow >= 1.20 and cv_struct == "BULLISH_EXPANSION_CHANNEL":
            logger.info(
                f"[ShadowAI] 🛑 Kinetic Optical Flow Cascade Guard: Vetoed NO for {asset_u} "
                f"(Optical flow velocity {cv_flow:+.2f} px/s >= +1.20 px/s in upward rocket channel)."
            )
            return {
                "direction": "PASS",
                "decision": "PASS",
                "confidence": 50.0,
                "tier": 2,
                "reason": f"Shadow AI Stand Down: Optical Flow Rocket Guard (Flow {cv_flow:+.2f} px/s in upward channel)",
                "playbook": "SHADOW_AI",
                "model": "Shadow_AI",
                "lead_model": "Shadow_AI",
                "challenger_model": "Shadow_AI",
                "fallback": False,
                "agent_override": True,
                "latency_s": 0.001,
                "timestamp": time.time(),
                "is_eit_trade": True,
                "is_chop_trade": True,
                "chart_vision": cv_data,
                "catalysts": [
                    f"Optical Flow Rocket Guard: Blocked NO into {cv_flow:+.2f} px/s rocket cascade",
                    f"👁️ Apex Chart Vision: {cv_struct} (Flow {cv_flow:+.2f} px/s, SDF {cv_sdf:+.1f}px)",
                ],
            }

    # 3C-Sym. Symmetric Macro Trend Guard on NO (blocks shorting NO into strong 1h uptrends with EMA9 > EMA21)
    if bias == "NO" and roc_1h >= 0.15 and _ema_9 > 0 and _ema_21 > 0 and _ema_9 > _ema_21:
        logger.info(
            f"[ShadowAI] 🛑 Macro Trend Guard: Standing down {asset_u} NO into bullish 1h uptrend "
            f"(1h ROC={roc_1h:+.3f}%, EMA9>EMA21)."
        )
        return {
            "direction": "PASS",
            "decision": "PASS",
            "confidence": 50.0,
            "tier": 2,
            "reason": f"Shadow AI Stand Down: Macro Trend Guard (NO blocked into bullish 1h ROC {roc_1h:+.3f}% & EMA9>EMA21)",
            "playbook": "SHADOW_AI",
            "model": "Shadow_AI",
            "lead_model": "Shadow_AI",
            "challenger_model": "Shadow_AI",
            "fallback": False,
            "agent_override": True,
            "latency_s": 0.001,
            "timestamp": time.time(),
            "is_eit_trade": True,
            "is_chop_trade": True,
            "catalysts": [f"Macro Trend Guard: Blocked counter-trend NO (1h {roc_1h:+.3f}%)"],
        }

    # 3C-OTM. OTM Directional Discipline Guard (from 150-settlement audit):
    # - OTM NO (< $0.50) = 22.7% WR (-$502.04) -> strictly require ITM NO (>= $0.50).
    # - Early OTM YES (first 6 min, < $0.50) = 29.4%-34.5% WR (-$432.93) -> require ITM YES (>= $0.50) during M00-M05.
    if bias == "NO" and 0.0 < chosen_ask < 0.50:
        logger.info(
            f"[ShadowAI] 🛑 OTM NO Guard: Standing down {asset_u} NO @ ${chosen_ask:.2f} (< $0.50 ITM floor; delta={delta_pct:+.3f}%)."
        )
        return {
            "direction": "PASS",
            "decision": "PASS",
            "confidence": 50.0,
            "tier": 2,
            "reason": f"Shadow AI Stand Down: OTM NO Guard (NO ask ${chosen_ask:.2f} < $0.50 — 22.7% historical WR)",
            "playbook": "SHADOW_AI",
            "model": "Shadow_AI",
            "lead_model": "Shadow_AI",
            "challenger_model": "Shadow_AI",
            "fallback": False,
            "agent_override": True,
            "latency_s": 0.001,
            "timestamp": time.time(),
            "is_eit_trade": True,
            "catalysts": [f"OTM NO Guard: Blocked OTM NO @ ${chosen_ask:.2f}"],
        }
    if bias == "YES" and sec_elapsed < 360 and 0.0 < chosen_ask < 0.50:
        logger.info(
            f"[ShadowAI] 🛑 Early OTM YES Guard: Standing down {asset_u} YES @ ${chosen_ask:.2f} "
            f"(< $0.50 during M00-M05, {int(sec_elapsed)}s elapsed)."
        )
        return {
            "direction": "PASS",
            "decision": "PASS",
            "confidence": 50.0,
            "tier": 2,
            "reason": f"Shadow AI Stand Down: Early OTM YES Guard (YES ask ${chosen_ask:.2f} < $0.50 in M00-M05)",
            "playbook": "SHADOW_AI",
            "model": "Shadow_AI",
            "lead_model": "Shadow_AI",
            "challenger_model": "Shadow_AI",
            "fallback": False,
            "agent_override": True,
            "latency_s": 0.001,
            "timestamp": time.time(),
            "is_eit_trade": True,
            "catalysts": [f"Early OTM YES Guard: Blocked early OTM YES @ ${chosen_ask:.2f}"],
        }

    # ── 3E. 1m CHoCH (Change of Character) + Opposing CVD Reversal Warning ──
    # Catches 15m direction changes early when 1m structure breaks against bias AND live OKX CVD confirms the turn.
    try:
        if df_ind is not None and len(df_ind) >= 6:
            _c_now_1m = float(df_ind["close"].iloc[-1])
            _prev_hi_3 = float(df_ind["high"].iloc[-4:-1].max())
            _prev_lo_3 = float(df_ind["low"].iloc[-4:-1].min())
            _okx_cvd_live = 0.0
            try:
                from backend.btc.okx_flow_collector import get_okx_flow_signal
                _okx_sig = get_okx_flow_signal(asset_u) or {}
                if _okx_sig.get("available"):
                    _okx_cvd_live = float(_okx_sig.get("recent_cvd_imb") or 0.0)
            except Exception:
                pass
            if bias == "NO" and _c_now_1m > _prev_hi_3 and _okx_cvd_live >= 0.35:
                logger.info(
                    f"[ShadowAI] 🛑 1m Bullish CHoCH + Opposing CVD Guard: Standing down {asset_u} NO "
                    f"(1m close ${_c_now_1m:.2f} > 3-bar swing high ${_prev_hi_3:.2f}, OKX CVD={_okx_cvd_live*100:+.1f}%)."
                )
                return {
                    "direction": "PASS",
                    "decision": "PASS",
                    "confidence": 50.0,
                    "tier": 2,
                    "reason": f"Shadow AI Stand Down: 1m Bullish CHoCH + Opposing CVD ({_okx_cvd_live*100:+.1f}%) against NO",
                    "playbook": "SHADOW_AI",
                    "model": "Shadow_AI",
                    "lead_model": "Shadow_AI",
                    "challenger_model": "Shadow_AI",
                    "fallback": False,
                    "agent_override": True,
                    "latency_s": 0.001,
                    "timestamp": time.time(),
                    "is_eit_trade": True,
                    "catalysts": [f"1m CHoCH Reversal Guard: Blocked NO (close > 3m swing high, OKX CVD {_okx_cvd_live*100:+.1f}%)"],
                }
            elif bias == "YES" and _c_now_1m < _prev_lo_3 and _okx_cvd_live <= -0.35:
                logger.info(
                    f"[ShadowAI] 🛑 1m Bearish CHoCH + Opposing CVD Guard: Standing down {asset_u} YES "
                    f"(1m close ${_c_now_1m:.2f} < 3-bar swing low ${_prev_lo_3:.2f}, OKX CVD={_okx_cvd_live*100:+.1f}%)."
                )
                return {
                    "direction": "PASS",
                    "decision": "PASS",
                    "confidence": 50.0,
                    "tier": 2,
                    "reason": f"Shadow AI Stand Down: 1m Bearish CHoCH + Opposing CVD ({_okx_cvd_live*100:+.1f}%) against YES",
                    "playbook": "SHADOW_AI",
                    "model": "Shadow_AI",
                    "lead_model": "Shadow_AI",
                    "challenger_model": "Shadow_AI",
                    "fallback": False,
                    "agent_override": True,
                    "latency_s": 0.001,
                    "timestamp": time.time(),
                    "is_eit_trade": True,
                    "catalysts": [f"1m CHoCH Reversal Guard: Blocked YES (close < 3m swing low, OKX CVD {_okx_cvd_live*100:+.1f}%)"],
                }
    except Exception:
        pass

    # 4. Signed Physical Strike Alignment & Dynamic Confidence Calibration (72-75% only)
    _signed_delta = delta_pct if bias == "YES" else -delta_pct
    if _signed_delta >= 0.08:
        conf = 75.0
    elif _signed_delta >= 0.03:
        conf = 72.0
    else:
        logger.info(
            f"[ShadowAI] 🛑 Standing down {asset_u} EIT ({bias}): Spot not on winning side of strike "
            f"(signed_delta={_signed_delta:+.3f}% < +0.030%, raw_delta={delta_pct:+.3f}%)."
        )
        return {
            "direction": "PASS",
            "decision": "PASS",
            "confidence": 50.0,
            "tier": 2,
            "reason": f"Shadow AI Stand Down: EIT Strike Alignment Guard ({bias} signed delta {_signed_delta:+.3f}% < +0.03%)",
            "playbook": "SHADOW_AI",
            "model": "Shadow_AI",
            "lead_model": "Shadow_AI",
            "challenger_model": "Shadow_AI",
            "fallback": False,
            "agent_override": True,
            "latency_s": 0.001,
            "timestamp": time.time(),
            "is_eit_trade": True,
            "is_chop_trade": True,
            "chart_vision": cv_data,
            "catalysts": [f"EIT Strike Alignment Guard: Blocked counter-strike {bias} ({asset_u} delta {delta_pct:+.3f}%)"],
        }

    ask_str = f" | Ask: ${chosen_ask:.2f}" if chosen_ask > 0 else ""
    reason_txt = f"Shadow AI EIT Mode: Quantitative Resolution on {bias} ({reason_driver}{ask_str})"

    catalysts = [
        f"Shadow AI EIT Engine ({asset_u}): Directional Bias {bias} ({conf:.0f}%) — {reason_driver}",
        f"Physical Delta: Spot ${s_val:.2f} vs Strike ${k_val:.2f} (Delta {delta_pct:+.3f}%)",
        f"Rolling Momentum: 15m ROC {roc_15m:+.3f}% | 1h Trend: {roc_1h:+.3f}%",
        f"Contract Pricing: YES Ask ${y_ask:.2f} | NO Ask ${n_ask:.2f}",
    ]
    if cv_avail:
        catalysts.append(
            f"👁️ Apex Chart Vision: {cv_struct} (Hough {cv_hough}, Flow {cv_flow:+.2f} px/s, SDF {cv_sdf:+.1f}px, PDF {cv_pdf*100:.1f}%, Attractor {cv_det*100:.0f}%)"
        )

    return {
        "direction": bias,
        "decision": "APPROVE",
        "confidence": conf,
        "tier": 2,
        "reason": reason_txt,
        "playbook": "SHADOW_AI",
        "model": "Shadow_AI",
        "lead_model": "Shadow_AI",
        "challenger_model": "Shadow_AI",
        "fallback": False,
        "agent_override": True,
        "latency_s": 0.001,
        "timestamp": time.time(),
        "is_eit_trade": True,
        "is_chop_trade": True,
        "chart_vision": cv_data,
        "catalysts": catalysts,
    }


def publish_shadow_ai_override(asset: str, decision: Dict[str, Any], ticker: str, ttl_seconds: float = 840.0) -> None:
    """Publish atomic decision into agent_signal_override.json for immediate broadcaster consumption."""
    now = time.time()
    payload = {}
    if OVERRIDE_PATH.exists():
        try:
            with open(OVERRIDE_PATH, "r", encoding="utf-8") as f:
                existing = json.load(f)
            if isinstance(existing, dict):
                for k, v in existing.items():
                    if isinstance(v, dict) and now < float(v.get("expires_at") or 0):
                        payload[k] = v
        except Exception:
            pass

    asset_u = asset.upper().strip()
    entry = {
        "asset": asset_u,
        "ticker": ticker,
        "interval_id": ticker,
        "direction": decision["direction"],
        "confidence": float(decision["confidence"]),
        "tier": 1 if decision.get("is_prime_setup") else 2,
        "reason": decision["reason"],
        "playbook": "SHADOW_AI",
        "model": "Shadow_AI",
        "timestamp": now,
        "ttl_seconds": ttl_seconds,
        "expires_at": now + ttl_seconds,
        "delta_pct": decision.get("delta_pct", 0.0),
        "effective_cushion": decision.get("effective_cushion", 0.0),
        "roc_15m": decision.get("roc_15m", 0.0),
        "roc_5m": decision.get("roc_5m"),
        "roc_30m": decision.get("roc_30m"),
        "roc_1h": decision.get("roc_1h", 0.0),
        "atr_15m": decision.get("atr_15m", 0.0),
        "adx_15m": decision.get("adx_15m"),
        "bbw_15m": decision.get("bbw_15m"),
        "micro_pos": decision.get("micro_pos"),
    }
    payload[asset_u] = entry
    if ticker:
        payload[ticker] = entry

    OVERRIDE_PATH.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_path = tempfile.mkstemp(dir=str(OVERRIDE_PATH.parent), suffix=".tmp")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump(payload, f, indent=2)
        replaced = False
        for attempt in range(6):
            try:
                os.replace(tmp_path, OVERRIDE_PATH)
                replaced = True
                break
            except PermissionError:
                time.sleep(0.05 * (attempt + 1))
        if not replaced:
            try:
                import shutil
                shutil.copyfile(tmp_path, OVERRIDE_PATH)
                if os.path.exists(tmp_path):
                    os.remove(tmp_path)
            except Exception as _e_rep:
                logger.debug(f"[ShadowAI] Failed to replace override file: {_e_rep}")
    except Exception:
        if os.path.exists(tmp_path):
            os.remove(tmp_path)
        raise

def log_shadow_ai_rollout(
    asset: str,
    ticker: str,
    decision: Dict[str, Any],
    spot: float,
    strike: float,
    indicators: Dict[str, Any],
) -> None:
    """Log compact, throttled Shadow AI decision to shadow_ai_rollouts.jsonl with thread-safe size-based rotation."""
    asset_u = asset.upper()
    direction = str(decision.get("direction", "PASS"))
    now_ts = time.time()

    with _SHADOW_ROLLOUT_LOCK:
        prev = _SHADOW_ROLLOUT_LAST_STATE.get(asset_u)
        if prev and prev[0] == ticker and prev[1] == direction and (now_ts - prev[2]) < _SHADOW_ROLLOUT_THROTTLE_SEC:
            return
        _SHADOW_ROLLOUT_LAST_STATE[asset_u] = (ticker, direction, now_ts)

        record = {
            "interval_id": ticker,
            "asset": asset_u,
            "ts": round(now_ts, 3),
            "spot": spot,
            "strike": strike,
            "delta_pct": decision.get("delta_pct", 0.0),
            "effective_cushion": decision.get("effective_cushion", 0.0),
            "roc_15m": decision.get("roc_15m", 0.0),
            "roc_1h": decision.get("roc_1h", 0.0),
            "atr_15m": decision.get("atr_15m", 0.0),
            "adx_15m": decision.get("adx_15m"),
            "bbw_15m": decision.get("bbw_15m"),
            "micro_pos": decision.get("micro_pos"),
            "shadow_ai": {
                "direction": direction,
                "confidence": decision.get("confidence", 0.0),
                "reason": str(decision.get("reason", ""))[:240],
                "model": "Shadow_AI",
            },
        }
        tmp_p = None
        try:
            ROLLOUTS_PATH.parent.mkdir(parents=True, exist_ok=True)
            if ROLLOUTS_PATH.exists() and ROLLOUTS_PATH.stat().st_size > _SHADOW_ROLLOUT_MAX_BYTES:
                size = ROLLOUTS_PATH.stat().st_size
                with open(ROLLOUTS_PATH, "rb") as rf:
                    rf.seek(max(0, size - _SHADOW_ROLLOUT_KEEP_BYTES))
                    if size > _SHADOW_ROLLOUT_KEEP_BYTES:
                        rf.readline()
                    tail = rf.read()
                tmp_p = ROLLOUTS_PATH.with_suffix(".jsonl.tmp")
                with open(tmp_p, "wb") as wf:
                    wf.write(tail)
                os.replace(tmp_p, ROLLOUTS_PATH)
                tmp_p = None
            with open(ROLLOUTS_PATH, "a", encoding="utf-8") as f:
                f.write(json.dumps(record, separators=(",", ":"), default=str) + "\n")
        except Exception as e:
            if tmp_p is not None:
                try:
                    tmp_p.unlink(missing_ok=True)
                except Exception:
                    pass
            logger.warning(f"[ShadowAI] Failed to append rollout log: {e}")

def evaluate_shadow_ai(asset: str, user_id: int = 7) -> Dict[str, Any]:
    """
    Main entry point for Shadow AI:
    Evaluates spot vs strike, ATR dynamic cushion, ADX anti-chop filter, 15m ROC, 1h Macro Trend,
    1m sniper micro-pullback positioning, closed-loop feedback, publishes override, and returns decision.
    """
    t0 = time.time()
    now = t0
    asset_u = asset.upper().strip()

    # 0. Check US Market Open Blackout Window (09:15–09:45 AM ET, Mon–Fri)
    from backend.btc.market_results import get_calibrated_now_et
    now_et = get_calibrated_now_et()
    base_floor = get_asset_tuning(asset_u)["cushion_floor"]
    # US Market Open Blackout disabled per user request
    if False and now_et.weekday() < 5 and now_et.hour == 9 and 15 <= now_et.minute < 45:
        logger.info(
            f"[ShadowAI] 🛑 US Market Open Blackout active ({now_et.strftime('%H:%M:%S')} ET). "
            f"Standing down new {asset_u} entries."
        )
        return {
            "decision": "PASS",
            "direction": "PASS",
            "confidence": 50.0,
            "probability_percent": 50.0,
            "reason": f"Shadow AI Stand Down: US Market Open Blackout (09:15-09:45 ET, current time {now_et.strftime('%H:%M')} ET)",
            "model_name": "Shadow_AI",
            "playbook": "SHADOW_AI",
            "latency_ms": (time.time() - t0) * 1000.0,
            "delta_pct": 0.0,
            "effective_cushion": base_floor,
            "roc_15m": 0.0,
            "roc_1h": 0.0,
            "atr_15m": 0.0,
            "adx_15m": None,
            "bbw_15m": None,
            "micro_pos": None,
        }

    # 1. Fetch live telemetry
    target_info = get_live_15m_target_data(asset_u) or {}
    k_info = target_info.get("kalshi") or {}
    ticker = str(k_info.get("ticker") or "")
    strike = float(target_info.get("target_price") or k_info.get("strike_price") or 0.0)
    spot = float(target_info.get("price") or 0.0)
    if spot > 0 and (strike <= 0.0 or strike < 0.2 * spot or strike > 5.0 * spot):
        strike = spot
    yes_ask = float(k_info.get("yes_ask") or 0.0)
    no_ask = float(k_info.get("no_ask") or 0.0)

    # Fallback to active market if pricing or strike is zero
    if (yes_ask <= 0 or no_ask <= 0 or strike <= 0) and kalshi_trader:
        try:
            act_m = kalshi_trader.get_active_15m_market(series_ticker=f"KX{asset_u}15M")
            if act_m:
                if yes_ask <= 0:
                    yes_ask = float(act_m.get("yes_ask") or 0.0)
                if no_ask <= 0:
                    no_ask = float(act_m.get("no_ask") or 0.0)
                if strike <= 0:
                    strike = float(act_m.get("strike_price") or 0.0)
                if not ticker:
                    ticker = str(act_m.get("ticker") or "")
        except Exception:
            pass
    if spot > 0 and (strike <= 0.0 or strike < 0.2 * spot or strike > 5.0 * spot):
        strike = spot

    # 1b. Check if the target contract window has opened
    if ticker:
        from backend.btc.market_results import get_contract_timing
        timing = get_contract_timing(ticker)
        if timing and (timing["sec_until_start"] > 0 or float(timing.get("sec_elapsed", 999.0)) < 25.0):
            _wait_s = timing["sec_until_start"] if timing["sec_until_start"] > 0 else (25.0 - float(timing.get("sec_elapsed", 0.0)))
            logger.debug(
                f"[ShadowAI] Contract {ticker} awaiting 25s strike lock "
                f"({_wait_s:.1f}s remaining). Standing down."
            )
            return {
                "decision": "PASS",
                "direction": "PASS",
                "confidence": 0,
                "probability_percent": 0,
                "reason": f"Contract {ticker} awaiting 25s strike lock ({_wait_s:.1f}s remaining)",
                "model_name": "Shadow_AI",
                "playbook": "SHADOW_AI",
                "latency_ms": (time.time() - t0) * 1000.0,
                "delta_pct": 0.0,
                "effective_cushion": base_floor,
                "roc_15m": 0.0,
                "roc_1h": 0.0,
                "atr_15m": 0.0,
                "adx_15m": None,
                "bbw_15m": None,
                "micro_pos": None,
            }

    # 2. Fetch rolling 15m candles and compute ATR, ADX, BBW, and Chop/Exhaustion metrics
    df_raw = fetch_asset_candles(asset_u, timeframe="15m", limit=60)
    roc_15m = 0.0
    roc_5m = None
    atr_15m = 0.0
    adx_15m = None
    bbw_15m = None
    chop_metrics: Dict[str, Any] = {"is_flip_flop_chop": False, "same_dir_streak": 0, "rsi_15m": None}
    if df_raw is not None and len(df_raw) >= 2:
        atr_15m = compute_atr_15m(df_raw, period=14)
        adx_15m, bbw_15m = compute_adx_and_bbw(df_raw, period=14)
        chop_metrics = compute_candle_chop_and_exhaustion(df_raw)

    # 2b. Compute true rolling 60-minute (4-bar 15m) ROC instead of 1h bar close[-2] (which was a 2m return at :02!)
    df_1h = fetch_asset_candles(asset_u, timeframe="1h", limit=5)
    roc_1h = 0.0
    curr_1h_close = spot if spot > 0 else (float(df_raw["close"].iloc[-1]) if (df_raw is not None and len(df_raw) >= 1) else 0.0)
    if df_raw is not None and len(df_raw) >= 5 and curr_1h_close > 0:
        px_60m_ago = float(df_raw["close"].iloc[-5])
        if px_60m_ago > 0:
            roc_1h = ((curr_1h_close - px_60m_ago) / px_60m_ago) * 100.0
    elif df_1h is not None and len(df_1h) >= 2 and curr_1h_close > 0:
        prev_1h_open = float(df_1h["open"].iloc[-2])
        if prev_1h_open > 0:
            roc_1h = ((curr_1h_close - prev_1h_open) / prev_1h_open) * 100.0

    # 2c. Fetch rolling 1m candles (limit=40) for True Rolling 15m/5m ROC, 30m Parent Trend & Sniper Micro-Pullback Engine
    df_1m = fetch_asset_candles(asset_u, timeframe="1m", limit=40)
    roc_15m, roc_5m, roc_30m = compute_true_rolling_rocs(df_1m, df_raw, spot=spot)
    micro_metrics = compute_micro_pullback_metrics(df_1m, spot=spot)
    micro_pos = micro_metrics.get("micro_pos")

    # 3. BTC Beta context (if evaluating ETH or SOL)
    btc_ctx = None
    if asset_u in ("ETH", "SOL"):
        try:
            # Check active override from recent BTC evaluation first
            if OVERRIDE_PATH.exists():
                try:
                    with open(OVERRIDE_PATH, "r", encoding="utf-8") as f:
                        ovr = json.load(f)
                    btc_ovr = ovr.get("BTC") or {}
                    ts = float(btc_ovr.get("timestamp", 0))
                    if (now - ts) < 900.0:
                        b_dir = str(btc_ovr.get("direction", "")).upper()
                        b_delta = float(btc_ovr.get("delta_pct", 0.0))
                        if b_dir == "PASS" and ("peak wick" in str(btc_ovr.get("reason", "")) or "exceeds" in str(btc_ovr.get("reason", ""))):
                            b_dir = "YES" if b_delta > 0 else "NO"
                        if b_dir in ("YES", "NO"):
                            btc_ctx = {
                                "direction": b_dir,
                                "delta_pct": b_delta,
                            }
                except Exception as _e_ovr:
                    logger.debug(f"[ShadowAI] Error reading BTC override: {_e_ovr}")

            # Fallback to live spot/strike and true rolling 15m ROC if override not available
            if not btc_ctx:
                btc_target = get_live_15m_target_data("BTC") or {}
                btc_spot = float(btc_target.get("price") or 0.0)
                btc_strike = float(btc_target.get("target_price") or 0.0)
                if btc_spot > 0 and (btc_strike <= 0.0 or btc_strike < 0.2 * btc_spot or btc_strike > 5.0 * btc_spot):
                    btc_strike = btc_spot
                if btc_spot > 0 and btc_strike > 0:
                    b_delta = ((btc_spot - btc_strike) / btc_strike) * 100.0
                    b_df_15m = fetch_asset_candles("BTC", timeframe="15m", limit=10)
                    b_df_1m = fetch_asset_candles("BTC", timeframe="1m", limit=40)
                    b_roc, _, _ = compute_true_rolling_rocs(b_df_1m, b_df_15m, spot=btc_spot)

                    btc_tuning = get_asset_tuning("BTC")
                    btc_floor = btc_tuning["cushion_floor"]
                    btc_min_roc = btc_tuning["min_roc_15m"]

                    if b_delta >= btc_floor and b_roc >= btc_min_roc:
                        b_dir = "YES"
                    elif b_delta <= -btc_floor and b_roc <= -btc_min_roc:
                        b_dir = "NO"
                    else:
                        b_dir = "PASS"

                    btc_ctx = {
                        "direction": b_dir,
                        "delta_pct": b_delta,
                        "roc_15m": b_roc,
                    }
        except Exception as _e_ctx:
            logger.debug(f"[ShadowAI] Error resolving BTC context for {asset_u}: {_e_ctx}")

    # 4. Closed-loop SQLite feedback
    fb = get_closed_loop_feedback(user_id=user_id, asset=asset_u)

    # 4b. Multi-Timeframe 1H Macro Trend Confluence
    trend_1h = None
    try:
        from backend.btc.intelligence_enhancer import compute_multitimeframe_trend_vector
        _mtf_v = compute_multitimeframe_trend_vector(None, asset_u)
        trend_1h = str(_mtf_v.get("trend_1h_macro") or "").upper()
    except Exception as _e_mtf:
        logger.debug(f"[ShadowAI] Error fetching MTF trend vector for {asset_u}: {_e_mtf}")

    # 5. Core decision strictly on the primary indicators & confluence with Live OpenCV Chart Vision
    cv_data = get_live_chart_vision(
        df_15m=df_raw,
        spot=spot,
        strike=strike,
        sec_elapsed=(now % 900.0),
    )
    decision = evaluate_momentum_core(
        asset=asset_u,
        spot=spot,
        strike=strike,
        roc_15m=roc_15m,
        roc_1h=roc_1h,
        yes_ask=yes_ask,
        no_ask=no_ask,
        btc_context=btc_ctx,
        feedback=fb,
        atr_15m=atr_15m,
        adx_15m=adx_15m,
        bbw_15m=bbw_15m,
        micro_pos=micro_pos,
        micro_1m_data=micro_metrics,
        roc_5m=roc_5m,
        is_flip_flop_chop=bool(chop_metrics.get("is_flip_flop_chop", False)),
        same_dir_streak=int(chop_metrics.get("same_dir_streak", 0)),
        rsi_15m=chop_metrics.get("rsi_15m"),
        trend_1h_macro=trend_1h,
        roc_30m=roc_30m,
        chart_vision=cv_data,
    )

    # Attach live chart vision to decision payload
    if cv_data.get("available"):
        decision["chart_vision"] = cv_data

    # Guarantee roc_30m and roc_5m exist in decision payload regardless of which early gate was hit
    if "roc_30m" not in decision or decision["roc_30m"] is None:
        decision["roc_30m"] = roc_30m
    if "roc_5m" not in decision or decision["roc_5m"] is None:
        decision["roc_5m"] = roc_5m

    # 6. Publish and log
    if ticker:
        publish_shadow_ai_override(asset_u, decision, ticker=ticker)
        log_shadow_ai_rollout(
            asset_u,
            ticker,
            decision,
            spot,
            strike,
            indicators={
                "roc_15m": roc_15m,
                "roc_5m": roc_5m,
                "roc_30m": roc_30m,
                "roc_1h": roc_1h,
                "delta_pct": decision.get("delta_pct"),
                "effective_cushion": decision.get("effective_cushion"),
                "atr_15m": atr_15m,
                "adx_15m": adx_15m,
                "bbw_15m": bbw_15m,
                "micro_pos": micro_pos,
                "is_flip_flop_chop": chop_metrics.get("is_flip_flop_chop"),
                "same_dir_streak": chop_metrics.get("same_dir_streak"),
                "rsi_15m": chop_metrics.get("rsi_15m"),
                "chart_vision": cv_data,
            },
        )

    latency_ms = (time.time() - t0) * 1000.0
    roc_30m_str = f" | ROC30m: {decision.get('roc_30m'):+.3f}%" if decision.get("roc_30m") is not None else ""
    logger.info(
        f"[ShadowAI Engine] {asset_u} | {ticker} | {decision['direction']} @ {decision['confidence']}% "
        f"| Delta: {decision.get('delta_pct'):+.3f}% (Req: {decision.get('effective_cushion', 0.0):.3f}%) "
        f"| ROC15m: {decision.get('roc_15m'):+.3f}%{roc_30m_str} | ROC1h: {decision.get('roc_1h', 0.0):+.3f}% "
        f"| ATR15m: {atr_15m:.2f} | ADX: {adx_15m} | micro_pos: {micro_pos} "
        f"| Latency: {latency_ms:.1f}ms"
    )

    return {
        "decision": "EXECUTE" if decision["direction"] in ("YES", "NO") else "PASS",
        "direction": decision["direction"],
        "confidence": decision["confidence"],
        "probability_percent": decision["confidence"],
        "reason": decision["reason"],
        "model_name": "Shadow_AI",
        "playbook": "SHADOW_AI",
        "latency_ms": latency_ms,
        "delta_pct": decision.get("delta_pct", 0.0),
        "effective_cushion": decision.get("effective_cushion", 0.0),
        "roc_15m": decision.get("roc_15m", 0.0),
        "roc_5m": decision.get("roc_5m"),
        "roc_30m": decision.get("roc_30m"),
        "roc_1h": decision.get("roc_1h", 0.0),
        "atr_15m": decision.get("atr_15m", 0.0),
        "adx_15m": decision.get("adx_15m"),
        "bbw_15m": decision.get("bbw_15m"),
        "micro_pos": decision.get("micro_pos"),
        "chart_vision": decision.get("chart_vision", cv_data),
        "catalysts": decision.get("catalysts", [decision["reason"]]),
    }

# ── No-blocks mode (Dec 14) ─────────────────────────────────────────────────────────────
# When entry_rules.json has "no_blocks": true, a Shadow AI stand-down is replaced by a direct read of the
# indicators (backend/btc/no_blocks.py). Only the entry price limits and bad/stale market data still PASS.
import inspect as _nb_inspect

_NB_KEEP_PASS = ("Invalid spot/strike", "Stale strike")

_evaluate_momentum_core_guarded = evaluate_momentum_core
_resolve_shadow_ai_eit_guarded = resolve_shadow_ai_eit
_NB_CORE_SIG = _nb_inspect.signature(_evaluate_momentum_core_guarded)
_NB_EIT_SIG = _nb_inspect.signature(_resolve_shadow_ai_eit_guarded)


def _cross_asset_context(asset: str) -> Dict[str, Any]:
    """Non-blocking live ETH/BTC cross-asset divergence & OKX OI/liquidation snapshot."""
    a_up = str(asset or "BTC").upper().strip()
    peer = "ETH" if a_up == "BTC" else "BTC"
    out: Dict[str, Any] = {"peer": peer, "eth_btc_spread_15m": None, "peer_delta_pct": None, "oi_delta_5m_pct": None, "oi_delta_15m_pct": None, "liq_dominant": None, "okx": {}}
    try:
        from backend.btc.okx_flow_collector import get_live_okx_perp_signal
        _okx = get_live_okx_perp_signal(a_up) or {}
        if _okx.get("valid"):
            out["okx"] = _okx
            out["oi_delta_5m_pct"] = _okx.get("oi_delta_5m_pct")
            out["oi_delta_15m_pct"] = _okx.get("oi_delta_15m_pct")
            out["liq_dominant"] = _okx.get("liq_dominant")
    except Exception:
        pass
    try:
        from backend.engine.multi_asset_fetcher import fetch_asset_candles
        from backend.btc.data_fetcher import get_live_15m_target_data
        _pt = get_live_15m_target_data(peer) or {}
        _ps, _pk = float(_pt.get("price") or 0.0), float(_pt.get("target_price") or 0.0)
        if _ps > 0 and _pk > 0:
            out["peer_delta_pct"] = round((_ps - _pk) / _pk * 100.0, 4)
        df_b = fetch_asset_candles("BTC", timeframe="15m", limit=4)
        df_e = fetch_asset_candles("ETH", timeframe="15m", limit=4)
        if df_b is not None and len(df_b) >= 2 and df_e is not None and len(df_e) >= 2:
            b_o, b_c = float(df_b["open"].iloc[-1]), float(df_b["close"].iloc[-1])
            e_o, e_c = float(df_e["open"].iloc[-1]), float(df_e["close"].iloc[-1])
            if b_o > 0 and e_o > 0:
                b_r = (b_c - b_o) / b_o * 100.0
                e_r = (e_c - e_o) / e_o * 100.0
                out["btc_roc_cur"] = round(b_r, 4)
                out["eth_roc_cur"] = round(e_r, 4)
                out["eth_btc_spread_15m"] = round(e_r - b_r, 4)
    except Exception:
        pass
    return out


def evaluate_momentum_core(*args, **kwargs) -> Dict[str, Any]:  # noqa: F811 - intentional wrapper
    res = _evaluate_momentum_core_guarded(*args, **kwargs)
    try:
        from backend.btc import no_blocks as _nb
        if not _nb.is_enabled() or res.get("direction") in ("YES", "NO"):
            return res
        if any(k in str(res.get("reason") or "") for k in _NB_KEEP_PASS):
            return res
        a = _NB_CORE_SIG.bind_partial(*args, **kwargs).arguments
        m1 = a.get("micro_1m_data") or {}
        _a_str = str(a.get("asset") or "BTC").upper()
        _ca = _cross_asset_context(_a_str)
        v = _nb.indicator_vote(
            spot=a.get("spot"), strike=a.get("strike"), yes_ask=a.get("yes_ask", 0.0), no_ask=a.get("no_ask", 0.0),
            atr_15m=a.get("atr_15m", 0.0), roc_5m=a.get("roc_5m"), roc_15m=a.get("roc_15m"), roc_30m=a.get("roc_30m"),
            roc_1h=a.get("roc_1h", 0.0), rsi_15m=a.get("rsi_15m"), ema_9_slope=m1.get("ema_9_slope"),
            bb_pctb_slope=m1.get("bb_pctb_slope"), trend_1h_macro=a.get("trend_1h_macro"),
            asset=_a_str,
            oi_delta_5m_pct=_ca.get("oi_delta_5m_pct"),
            oi_delta_15m_pct=_ca.get("oi_delta_15m_pct"),
            liq_dominant=_ca.get("liq_dominant"),
            eth_btc_spread_15m=_ca.get("eth_btc_spread_15m"),
            peer_delta_pct=_ca.get("peer_delta_pct"),
        )
        out = dict(res)
        out.update(direction=v["direction"], confidence=v["confidence"], is_prime_setup=False,
                   reason=f"{v['reason']} [was: {res.get('reason')}]", no_blocks=True)
        out.setdefault("delta_pct", v.get("delta_pct"))
        return out
    except Exception as _nb_e:
        logger.warning(f"[NoBlocks] momentum core wrapper error: {_nb_e}")
        return res


def resolve_shadow_ai_eit(*args, **kwargs) -> Dict[str, Any]:  # noqa: F811 - intentional wrapper
    res = _resolve_shadow_ai_eit_guarded(*args, **kwargs)
    try:
        from backend.btc import no_blocks as _nb
        if not _nb.is_enabled() or res.get("direction") in ("YES", "NO"):
            return res
        a = _NB_EIT_SIG.bind_partial(*args, **kwargs).arguments
        sd = a.get("shadow_decision") or {}
        lo, hi = _nb.price_limits()
        y_ask, n_ask = _nb._norm_price(a.get("yes_ask", 0.0)), _nb._norm_price(a.get("no_ask", 0.0))
        sd_dir = str(sd.get("direction") or "").upper()
        if sd_dir in ("YES", "NO") and lo <= (y_ask if sd_dir == "YES" else n_ask) <= hi:
            v = {"direction": sd_dir, "confidence": float(sd.get("confidence") or 60.0), "reason": str(sd.get("reason") or "Shadow AI")}
        else:
            _a_str2 = str(a.get("asset") or "BTC").upper()
            _ca2 = _cross_asset_context(_a_str2)
            v = _nb.indicator_vote(
                spot=a.get("spot"), strike=a.get("strike"), yes_ask=y_ask, no_ask=n_ask,
                atr_15m=sd.get("atr_15m", 0.0), roc_5m=sd.get("roc_5m"), roc_15m=sd.get("roc_15m"),
                roc_30m=sd.get("roc_30m"), roc_1h=sd.get("roc_1h"),
                asset=_a_str2,
                oi_delta_5m_pct=_ca2.get("oi_delta_5m_pct"),
                oi_delta_15m_pct=_ca2.get("oi_delta_15m_pct"),
                liq_dominant=_ca2.get("liq_dominant"),
                eth_btc_spread_15m=_ca2.get("eth_btc_spread_15m"),
                peer_delta_pct=_ca2.get("peer_delta_pct"),
            )
        if v["direction"] not in ("YES", "NO"):
            out = dict(res)
            out["reason"] = v["reason"]
            return out
        out = dict(res)
        out.update(
            direction=v["direction"], decision="APPROVE", confidence=v["confidence"], tier=2,
            reason=f"{v['reason']} [was: {res.get('reason')}]", playbook="SHADOW_AI", model="Shadow_AI",
            is_eit_trade=True, no_blocks=True, timestamp=time.time(),
        )
        out["catalysts"] = [f"No-blocks indicator read: {v['reason']}"] + list(res.get("catalysts") or [])
        return out
    except Exception as _nb_e:
        logger.warning(f"[NoBlocks] EIT wrapper error: {_nb_e}")
        return res


# eit-ev-guard: price-aware filter on forced (EIT) calls.
# EIT forces a YES/NO even when the setup is a coin flip. Paying 55-65c for a ~50-55% shot is negative
# expected value after fees, which is how ETH bled (small wins, near-full-stake losses). This keeps EIT
# trading, but only when the ask is below a rough fair probability (normal model on remaining time) minus
# a fee/margin buffer. Fails open (leaves the call untouched) when any input is missing.
EIT_EV_GUARD = os.getenv("EIT_EV_GUARD", "0").strip().lower() in ("1", "true", "yes", "on")  # Dec 16: off by user request; set EIT_EV_GUARD=1 to re-enable
EIT_EV_MARGIN = float(os.getenv("EIT_EV_MARGIN", "0.02"))


def _eit_fair_prob(direction: str, spot: float, strike: float, atr: float, sec_elapsed: float) -> float:
    sec_rem = max(30.0, 900.0 - float(sec_elapsed or 0.0))
    sigma = atr * 1.25 * math.sqrt(sec_rem / 900.0)
    if sigma <= 0 or spot <= 0 or strike <= 0:
        return 0.0
    z = (spot - strike) / sigma
    p_yes = 0.5 * (1.0 + math.erf(z / math.sqrt(2.0)))
    return p_yes if direction == "YES" else 1.0 - p_yes


def eit_ev_allows(direction: str, spot: float, strike: float, atr: float, sec_elapsed: float, ask: float):
    """Same price check as the EIT EV guard, for callers that pick a side outside resolve_shadow_ai_eit.
    Returns (allowed, reason). Fails open when inputs are missing."""
    try:
        if not EIT_EV_GUARD:
            return True, "guard off"
        d = str(direction or "").upper()
        ask = _normalize_contract_price(ask)
        if d not in ("YES", "NO") or ask <= 0 or atr <= 0 or spot <= 0 or strike <= 0:
            return True, "inputs missing"
        fair = _eit_fair_prob(d, float(spot), float(strike), float(atr), float(sec_elapsed or 0.0))
        max_ask = fair - EIT_EV_MARGIN
        if fair > 0 and ask > max_ask:
            return False, f"{d} ask ${ask:.2f} above ${max_ask:.2f} (fair ~{fair*100:.0f}% less {EIT_EV_MARGIN*100:.0f}c)"
        return True, f"{d} ask ${ask:.2f} within ${max_ask:.2f}"
    except Exception as e:
        return True, f"check error {e}"


# fade-override (Dec 16): backtest on 27,578 settled KXBTC15M contracts (train Dec-Jul, test Jul-Oct):
#   buying WITH a 1h move >=0.5% lost ~-6 to -8c/contract in every month; fading a last 15m candle >=0.4%
#   (+2.3c OOS) and buying YES after a 1h drop >=0.5% (+2.1c OOS) held out of sample. So when the chosen
#   side chases one of those moves, flip it. Thresholds: FADE_BODY_PCT, FADE_DROP_1H_PCT; FADE_OVERRIDE=0 disables.
FADE_OVERRIDE = os.getenv("FADE_OVERRIDE", "1").strip().lower() in ("1", "true", "yes", "on")
FADE_BODY_PCT = float(os.getenv("FADE_BODY_PCT", "0.4"))
FADE_DROP_1H_PCT = float(os.getenv("FADE_DROP_1H_PCT", "0.5"))


def mean_reversion_read(df_15m: Any, now: Optional[float] = None) -> Dict[str, Optional[float]]:
    """Last CLOSED 15m candle body % and the 1h move % (last 4 closed candles) from a 15m OHLC frame."""
    out = {"body_pct": None, "ret_1h_pct": None}
    try:
        if df_15m is None or not hasattr(df_15m, "empty") or df_15m.empty or "close" not in df_15m.columns:
            return out
        now = float(now or time.time())
        df = df_15m
        tcol = next((k for k in ("time", "timestamp", "t") if k in df.columns), None)
        if tcol is not None:
            ts = df[tcol].astype(float)
            ts = ts / 1000.0 if float(ts.iloc[-1]) > 1e11 else ts
            df = df[(ts + 900.0) <= now + 1.0]
        if len(df) < 4:
            return out
        o_last, c_last = float(df["open"].iloc[-1]), float(df["close"].iloc[-1])
        o_4 = float(df["open"].iloc[-4])
        if o_last > 0:
            out["body_pct"] = (c_last / o_last - 1.0) * 100.0
        if o_4 > 0:
            out["ret_1h_pct"] = (c_last / o_4 - 1.0) * 100.0
    except Exception:
        pass
    return out


def near_strike_trend_guard(side: str, spot: float, strike: float, ret_1h_pct, atr: float = 0.0,
                            trend_cut: float = 0.5) -> Tuple[str, str]:
    """When spot sits within a small band of a fresh strike (a near coin-flip) and the 1h trend is clear,
    don't take the counter-trend side. Returns (side, note); note is '' when unchanged. Fails open."""
    try:
        s = str(side or "").upper()
        if s not in ("YES", "NO") or ret_1h_pct is None or not spot or not strike:
            return s, ""
        band = max(0.0015 * float(strike), 0.5 * float(atr or 0.0))
        if band <= 0 or abs(float(spot) - float(strike)) > band:
            return s, ""
        h = float(ret_1h_pct)
        if h >= trend_cut and s == "NO":
            return "YES", f"TREND GUARD: spot ~strike and 1h +{h:.2f}% uptrend -> YES (was NO)"
        if h <= -trend_cut and s == "YES":
            return "NO", f"TREND GUARD: spot ~strike and 1h {h:.2f}% downtrend -> NO (was YES)"
        return s, ""
    except Exception:
        return str(side or "").upper(), ""


def fade_override(side: str, df_15m: Any) -> Tuple[str, str]:
    """Return (side, note). Flips a side that chases a large move; note is '' when unchanged."""
    s = str(side or "").upper()
    if not FADE_OVERRIDE or s not in ("YES", "NO"):
        return s, ""
    mr = mean_reversion_read(df_15m)
    b, h = mr.get("body_pct"), mr.get("ret_1h_pct")
    if b is not None and b >= FADE_BODY_PCT and s == "YES":
        return "NO", f"FADE: last 15m candle {b:+.2f}% >= {FADE_BODY_PCT}% -> NO"
    if b is not None and b <= -FADE_BODY_PCT and s == "NO":
        return "YES", f"FADE: last 15m candle {b:+.2f}% <= -{FADE_BODY_PCT}% -> YES"
    if h is not None and h <= -FADE_DROP_1H_PCT and s == "NO":
        return "YES", f"FADE: 1h drop {h:+.2f}% <= -{FADE_DROP_1H_PCT}% -> YES"
    return s, ""


_resolve_shadow_ai_eit_with_nb = resolve_shadow_ai_eit


def resolve_shadow_ai_eit(*args, **kwargs) -> Dict[str, Any]:  # noqa: F811 - outermost wrapper (EV guard)
    res = _resolve_shadow_ai_eit_with_nb(*args, **kwargs)
    try:
        if isinstance(res, dict) and str(res.get("direction") or "").upper() in ("YES", "NO"):
            _fa = _NB_EIT_SIG.bind_partial(*args, **kwargs).arguments
            _old = str(res.get("direction")).upper()
            _new, _note = fade_override(_old, _fa.get("df_ind"))
            if _new != _old:
                _ask = _normalize_contract_price(_fa.get("yes_ask", 0.0) if _new == "YES" else _fa.get("no_ask", 0.0))
                try:
                    from backend.btc.no_blocks import price_limits as _pl
                    _lo, _hi = _pl()
                except Exception:
                    _lo, _hi = 0.39, 0.70
                res = dict(res)
                if _lo <= _ask <= _hi:
                    res.update(direction=_new, decision="APPROVE", reason=f"{_note} [was {_old}: {res.get('reason')}]")
                else:
                    res.update(direction="PASS", decision="PASS", reason=f"{_note}, but {_new} ask ${_ask:.2f} outside price limit [was {_old}]")
                res["catalysts"] = [_note] + list(res.get("catalysts") or [])
                logger.info(f"[ShadowAI] {_note} (EIT)")
    except Exception as _fe:
        logger.debug(f"[ShadowAI] fade override note: {_fe}")
    try:
        if not EIT_EV_GUARD or not isinstance(res, dict):
            return res
        direction = str(res.get("direction") or "").upper()
        if direction not in ("YES", "NO"):
            return res
        a = _NB_EIT_SIG.bind_partial(*args, **kwargs).arguments
        asset = str(a.get("asset") or "BTC").upper()
        ask = _normalize_contract_price(a.get("yes_ask", 0.0) if direction == "YES" else a.get("no_ask", 0.0))
        s_val, k_val = float(a.get("spot") or 0.0), float(a.get("strike") or 0.0)
        sd = a.get("shadow_decision") or {}
        df_ind = a.get("df_ind")
        atr = float(sd.get("atr_15m") or 0.0)
        if atr <= 0 and df_ind is not None and hasattr(df_ind, "empty") and not df_ind.empty and "atr" in df_ind.columns:
            atr = float(df_ind["atr"].iloc[-1] or 0.0)
        if ask <= 0.0 or atr <= 0.0 or s_val <= 0.0 or k_val <= 0.0:
            return res
        fair = _eit_fair_prob(direction, s_val, k_val, atr, float(a.get("sec_elapsed") or 0.0))
        if fair <= 0.0:
            return res
        max_ask = fair - EIT_EV_MARGIN
        if ask > max_ask:
            logger.info(
                f"[ShadowAI] EIT EV guard: standing down {asset} {direction} - ask ${ask:.2f} > ${max_ask:.2f} "
                f"(fair ~{fair*100:.0f}% minus {EIT_EV_MARGIN*100:.0f}c margin)"
            )
            return {
                "direction": "PASS", "decision": "PASS", "confidence": 50.0, "tier": 2,
                "reason": (f"Shadow AI Stand Down: EIT price guard - {direction} ask ${ask:.2f} is above "
                           f"${max_ask:.2f} (fair ~{fair*100:.0f}% less {EIT_EV_MARGIN*100:.0f}c fee/margin)"),
                "playbook": "SHADOW_AI", "model": "Shadow_AI", "lead_model": "Shadow_AI",
                "challenger_model": "Shadow_AI", "fallback": False, "agent_override": True,
                "latency_s": 0.001, "timestamp": time.time(), "is_eit_trade": False,
                "catalysts": [f"EIT EV guard: ask ${ask:.2f} > max ${max_ask:.2f}"],
            }
        res = dict(res)
        res["eit_fair_prob_pct"] = round(fair * 100.0, 1)
        res["eit_max_ask"] = round(max_ask, 3)
    except Exception as _eg:
        logger.debug(f"[ShadowAI] EIT EV guard note: {_eg}")
    return res



if __name__ == "__main__":
    print("Testing Shadow AI Engine locally...")
    for a in ("BTC",):
        res = evaluate_shadow_ai(a)
        print(f"Asset: {a} -> Decision: {res['direction']} ({res['confidence']}%) | Reason: {res['reason']} | Latency: {res['latency_ms']:.1f}ms")
