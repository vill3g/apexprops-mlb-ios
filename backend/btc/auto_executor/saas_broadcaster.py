from backend.btc.data_fetcher import get_candle_countdown

import json

import logging

import math

import os

import threading

import time

import uuid

from datetime import datetime

from zoneinfo import ZoneInfo

from typing import Any, Dict, Optional

logger = logging.getLogger(__name__)


# ── Swallowed-error reporting (audit fix #5, 2026-12-18) ─────────────────────────────────
# Handlers below used to `except Exception: pass`, which hid failures such as a skipped
# pre-trade balance check, a vanished veto, or a failed fill push notification. They still
# continue exactly as before; this only reports why, at most once per key every 5 minutes.
_SWALLOWED_LAST: dict = {}


def _log_swallowed(key: str, err: BaseException, level: str = "warning") -> None:
    try:
        import time as _t
        now = _t.time()
        if now - _SWALLOWED_LAST.get(key, 0.0) < 300.0:
            return
        _SWALLOWED_LAST[key] = now
        getattr(logger, level, logger.warning)(
            f"[SaaS Broadcast] swallowed error in {key}: {type(err).__name__}: {err}"
        )
    except Exception:
        pass


def _resolve_1h_exhaustion(cur_side: str, roc60: float, roc15: float, yes_ask: Any, no_ask: Any, asset: str = "BTC") -> tuple:
    """
    28,234-interval Kalshi calibration: chasing stretched 1H+15m moves (|1H| >= 0.30%, |15m| >= 0.20%)
    loses -2.3c to -5.5c/contract, whereas fading into the mean-reversion side inside [$0.39, $0.68] earns +3.2c to +4.8c.
    Returns (action: 'KEEP' | 'FLIP' | 'BLOCK', new_side: str, ask_dollars: float).
    """
    s = str(cur_side or "").upper()
    if s not in ("YES", "NO"):
        return ("KEEP", s, 0.0)
    is_stretched_chase = (s == "NO" and roc60 <= -0.30 and roc15 <= -0.20) or (s == "YES" and roc60 >= 0.30 and roc15 >= 0.20)
    try:
        from backend.btc.loss_analyzer import loss_analyzer
        for _lv in (loss_analyzer.get_loss_regime_vetoes(str(asset or "BTC").upper()) or []):
            if _lv.get("veto_type") == "STRICT_1H_EXHAUSTION_FADE":
                _r60_t = float(_lv.get("roc1h_threshold", 0.25) or 0.25)
                _r15_t = float(_lv.get("roc15m_threshold", 0.15) or 0.15)
                is_stretched_chase = (s == "NO" and roc60 <= -_r60_t and roc15 <= -_r15_t) or (s == "YES" and roc60 >= _r60_t and roc15 >= _r15_t)
                break
    except Exception as _swallowed_e:
        _log_swallowed("loss_veto_1h_exhaustion", _swallowed_e, "warning")
    if not is_stretched_chase:
        return ("KEEP", s, 0.0)
    opp = "YES" if s == "NO" else "NO"
    raw_ask = float((yes_ask if opp == "YES" else no_ask) or 0.0)
    ask_d = (raw_ask / 100.0) if raw_ask > 1.0 else raw_ask
    if 0.39 <= ask_d <= 0.68:
        return ("FLIP", opp, ask_d)
    return ("BLOCK", s, ask_d)


def _detect_dynamic_mean_reversion_regime(df_ind: Any, df_1m: Any, adx_threshold: float = 24.0) -> tuple:
    """
    Dynamic Regime Switcher (Option 1):
    Returns (is_mean_reversion: bool, adx_val: float, rev_count: int, checked_intervals: int).
    Hard ADX ceiling: ONLY activates P15 Mean-Reversion when ADX_15m < 24.0 (never fades an ADX >= 24 trend).
    """
    adx_val = 20.0
    try:
        if df_ind is not None and not getattr(df_ind, "empty", True) and "adx" in df_ind.columns:
            _raw = df_ind["adx"].iloc[-1]
            if _raw is not None and str(_raw) != "nan":
                adx_val = float(_raw)
    except Exception as _swallowed_e:
        _log_swallowed("mean_reversion_adx_read", _swallowed_e, "debug")

    rev_count = 0
    checked = 0
    try:
        import pandas as pd
        if df_1m is not None and not getattr(df_1m, "empty", True) and len(df_1m) >= 35:
            _d = df_1m.copy()
            if "datetime" in _d.columns:
                _ts = pd.to_datetime(_d["datetime"], utc=True)
            elif "time" in _d.columns:
                _ts = pd.to_datetime(_d["time"], unit="s", utc=True)
            else:
                _ts = pd.to_datetime(_d.index, utc=True)
            _d["_bkt"] = _ts.dt.floor("15min") if hasattr(_ts, "dt") else _ts.floor("15min")
            _bkts = sorted(_d["_bkt"].unique())
            # Exclude the current incomplete bucket (last one) and keep complete 15m buckets (>=13 bars)
            _complete = []
            for _b in _bkts[:-1]:
                _g = _d[_d["_bkt"] == _b].reset_index(drop=True)
                if len(_g) >= 13:
                    _complete.append(_g)
            # Check the last 3 completed 15m intervals for mid-interval fakeouts or P15H/P15L snap-backs
            _tail = _complete[-4:]
            for _idx in range(1, len(_tail)):
                _prev = _tail[_idx - 1]
                _cur = _tail[_idx]
                _o_col = "open" if "open" in _cur.columns else "Open"
                _c_col = "close" if "close" in _cur.columns else "Close"
                _h_col = "high" if "high" in _cur.columns else "High"
                _l_col = "low" if "low" in _cur.columns else "Low"
                _strike = float(_cur[_o_col].iloc[0])
                _mid_c = float(_cur[_c_col].iloc[min(7, len(_cur) - 1)])
                _end_c = float(_cur[_c_col].iloc[-1])
                _p15h = float(_prev[_h_col].max())
                _p15l = float(_prev[_l_col].min())
                _touched_h = bool((_cur[_h_col] >= _p15h).any())
                _touched_l = bool((_cur[_l_col] <= _p15l).any())
                _mid_flipped = ((_mid_c > _strike and _end_c < _strike) or (_mid_c < _strike and _end_c > _strike))
                _p15_reverted = (_touched_h and _end_c < _strike) or (_touched_l and _end_c >= _strike)
                checked += 1
                if _mid_flipped or _p15_reverted:
                    rev_count += 1
    except Exception as _swallowed_e:
        _log_swallowed("mean_reversion_1m_features", _swallowed_e, "debug")

    is_mr = (adx_val < adx_threshold) and (adx_val < 18.0 or rev_count >= 1 or checked == 0)
    return (is_mr, round(adx_val, 1), rev_count, checked)


def _resolve_effective_trade_size(user: Dict[str, Any], user_mode: str) -> float:
    """Resolve active BTC trade size in dollars, allocating 100% of the compounded stake to BTC."""
    is_live = str(user_mode or "PAPER").upper() == "LIVE"
    base = max(0.50, float(user.get("trade_size_dollars" if is_live else "paper_trade_size_dollars", 2.0) or 2.0))
    if not bool(user.get("compounding_enabled", 0)):
        return base
    col = "compounding_current_size_live" if is_live else "compounding_current_size_paper"
    cur = float(user.get(col) or 0.0)
    _raw_cap = float(user.get("compounding_max_dollars", 250.0) or 250.0)
    cap = max(base, _raw_cap) if is_live else max(base * 2.0, _raw_cap)
    return round(min(cap, max(base, cur if cur > 0.0 else base)), 2)

# ── OVERSOLD / OVERBOUGHT MEAN-REVERSION GUARD ──────────────────────

# Block NO entries when RSI <= 32 (deep oversold = likely bounce) unless

# spot CVD confirms selling AND spot is below the target.

# Mirror for YES with RSI >= 68. Applies even when Gemini is authoritative.

RSI_OVERSOLD_THRESHOLD = 32.0

RSI_OVERBOUGHT_THRESHOLD = 68.0

ENABLE_BROWNIAN_PIN_VETO = os.getenv("ENABLE_BROWNIAN_PIN_VETO", "true").lower() in ("true", "1", "yes")

# Corridor Maximum Entry Price for 15M contracts (lowered from 0.70 to 0.52 so payoff ratios exceed 0.92)
CORRIDOR_MAX_DEFAULT = 0.70  # Previous legacy ceiling
CORRIDOR_MAX = float(os.getenv("CORRIDOR_MAX", "0.52"))

def _rsi_mean_reversion_guard(direction: str, raw_features: dict, spot: float, target: float) -> str:

    """Returns block reason string if trade should be vetoed, empty string if allowed."""

    if not isinstance(raw_features, dict):

        return ""

    rsi_val = float(raw_features.get("rsi", 50.0))

    cvd_val = float(raw_features.get("cvd_value", 0.0))

    d = (direction or "").upper()

    if d == "NO" and rsi_val <= RSI_OVERSOLD_THRESHOLD:

        if cvd_val < 0 and spot < target:

            return ""

        return f"RSI_OVERSOLD_GUARD: NO blocked at RSI {rsi_val:.1f} (threshold {RSI_OVERSOLD_THRESHOLD}), CVD={cvd_val:.0f}, spot vs target {spot:.2f}/{target:.2f}"

    if d == "YES" and rsi_val >= RSI_OVERBOUGHT_THRESHOLD:

        if cvd_val > 0 and spot > target:

            return ""

        return f"RSI_OVERBOUGHT_GUARD: YES blocked at RSI {rsi_val:.1f} (threshold {RSI_OVERBOUGHT_THRESHOLD}), CVD={cvd_val:.0f}, spot vs target {spot:.2f}/{target:.2f}"

    return ""

import numpy as np

from backend.database.trade_store import TradeStore

try:

    pass

except ImportError:

    pass

import concurrent.futures

from concurrent.futures import ThreadPoolExecutor

from backend.auth.security import decrypt_kalshi_key

from backend.btc.analyzer.contract_eval import evaluate_next_15m_contract

from backend.btc.chop_engine import evaluate_chop_contract

from backend.btc.fees import calculate_realized_edge_cents, kalshi_order_fee, net_pnl

from backend.btc.indicators import add_all_indicators

from backend.btc.io_utils import atomic_json_write as _atomic_json_write

from backend.btc.no_blocks import bypass as _nb_bypass  # Dec 14: "no_blocks" mode in entry_rules.json
from backend.btc.no_blocks import asset_model_choice as _amc  # per-asset model
from backend.btc.no_blocks import shadow_only as _shadow_only  # Dec 15: "shadow_only" mode in entry_rules.json

from backend.btc.kalshi_trader import PAPER_LATENCY_TAX_DOLLARS, KalshiTrader

from backend.btc.kalshi_trader import filled_count as _filled_count

from backend.btc.kalshi_trader import kalshi_trader

from backend.btc.pattern_detector import detect_candlestick_patterns

from backend.database import order_intents

from backend.database.models import (deduct_user_paper_balance,

                                     get_all_active_users, get_db_connection,

                                     get_user_lock)

from backend.engine.multi_asset_fetcher import \
    fetch_asset_candles as fetch_candles

from backend.engine.multi_asset_fetcher import (

                                                is_market_open)

DATA_DIR = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "..", "data")

HISTORY_FILE = os.path.join(DATA_DIR, "trades_history.json")

CONFIG_FILE = os.path.join(DATA_DIR, "trading_config.json")

from .shared import (

    _SAAS_CANDLE_TTL,

    _SAAS_USERS_TTL,

    _saas_candle_cache,

    _saas_candle_cache_lock,

    _saas_users_cache,

    _saas_users_cache_lock,

    _user_last_traded_cache,

    _user_last_traded_lock,

    _user_trader_cache,

    _user_trader_cache_lock,

    classify_auto_regime,

    split_overridden_vetoes,

    get_corridor_bounds,

)

def _edge_model_verdict(ticker, side, price, user):

    """Log-only verdict of the edge model for a placed trade (never blocks; see edge_model.py)."""

    try:

        from backend.btc.edge_model import shadow_evaluate

        return shadow_evaluate(ticker, side, price, float(user.get("min_edge_cents", 0.0) or 0.0))

    except Exception as e:

        return {"mode": "log_only", "available": False, "error": str(e)}

# ── Per-user signal snapshot (read by the dashboard's AI Intelligence panel) ──────────

# The worker evaluates each (trading_style, signal_source) combination that users run.

# The latest result per combination is saved so the web server can show every user the

# same forecast that will drive their own trades.

SIGNAL_SNAPSHOT_PATH = os.path.join(os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))),

                                    "data", "signal_snapshot.json")

SIGNAL_SNAPSHOT_REFRESH_SEC = 15.0

_signal_snapshot: Dict[str, Any] = {}

_signal_snapshot_lock = threading.Lock()

_daily_limit_logged = set()   # (user_id, limit, date) already logged

def _order_flow(df, bars: int = 3):

    """Buy/sell pressure over the last few candles, -1 (all selling) .. +1 (all buying):

    the CVD proxy (volume signed by where each candle closed in its range) divided by volume."""

    try:

        tail = df.tail(bars)

        rng = (tail["high"] - tail["low"]).replace(0, float("nan"))

        signed = (tail["volume"] * (tail["close"] - tail["open"]) / rng).fillna(0).sum()

        vol = float(tail["volume"].sum())

        return round(max(-1.0, min(1.0, float(signed) / vol)), 3) if vol > 0 else 0.0

    except Exception:

        return None

def _snapshot_key(style, source, asset: Optional[str] = None) -> str:
    if asset:
        return f"{str(asset).upper()}|{str(style).upper()}|{str(source).upper()}"
    return f"{str(style).upper()}|{str(source).upper()}"

def _save_signal_snapshot(asset, ticker, strike, sec_left, results):

    """results: {(style, source): (effective_style, forecast, chart_row_dict)}"""

    now = time.time()

    with _signal_snapshot_lock:

        for (style, source), (eff_style, forecast, chart) in results.items():

            if not forecast:

                continue

            snap_entry = {

                "ts": now,

                "asset": asset,

                "ticker": ticker,

                "strike": strike,

                "sec_left": sec_left,

                "effective_style": eff_style,

                "direction": forecast.get("direction", "PASS"),

                "probability_percent": forecast.get("probability_percent", 50.0),

                "ml_prob": forecast.get("ml_prob"),

                "conviction_grade": forecast.get("conviction_grade", ""),

                "pre_gate_direction": forecast.get("pre_gate_direction", ""),

                "pre_gate_prob": forecast.get("pre_gate_prob"),

                "pre_gate_grade": forecast.get("pre_gate_grade", ""),

                "catalysts": [str(c) for c in (forecast.get("catalysts") or [])][:6],

                "chart": chart,

            }

            _signal_snapshot[_snapshot_key(style, source)] = snap_entry
            if asset:
                _signal_snapshot[_snapshot_key(style, source, asset=asset)] = snap_entry

        # drop combinations nobody has refreshed for 10 minutes

        for k in [k for k, v in _signal_snapshot.items() if now - v.get("ts", 0) > 600]:

            _signal_snapshot.pop(k, None)

        data = {"updated": now, "results": dict(_signal_snapshot)}

    try:

        _atomic_json_write(SIGNAL_SNAPSHOT_PATH, data)

    except Exception as e:

        logger.debug(f"[SignalSnapshot] write failed: {e}")

def invalidate_saas_users_cache(user_id: Optional[int] = None):

    """Invalidate cached multi-tenant active-user list so modifications apply instantly."""

    with _saas_users_cache_lock:

        _saas_users_cache["ts"] = 0.0

        _saas_users_cache["users"] = None

    if user_id is not None:

        with _user_last_traded_lock:

            keys_to_del = [k for k in _user_last_traded_cache if k[0] == user_id]

            for k in keys_to_del:

                _user_last_traded_cache.pop(k, None)

def _deduplicate_live_kalshi_keys(users: list) -> list:

    """

    Prevent double-firing when multiple LIVE accounts share the same Kalshi API key.

    Prioritizes primary owner account ('Vill3.G' / id==7 / role=='admin') first,

    then skips any subsequent LIVE account using the same kalshi_key_id.

    PAPER accounts are unaffected.

    """

    if not users:

        return []

    def _priority(u):

        uname = str(u.get("username") or "").strip().lower()

        is_primary = (uname == "vill3.g" or u.get("id") == 7 or str(u.get("role") or "").lower() == "admin")

        return (0 if is_primary else 1, int(u.get("id") or 999999))

    sorted_users = sorted(users, key=_priority)

    seen_live_keys = set()

    deduped = []

    for u in sorted_users:

        mode = str(u.get("crypto_trading_mode") or u.get("trading_mode") or "PAPER").upper()

        key_id = str(u.get("kalshi_key_id") or "").strip()

        if mode == "LIVE" and key_id:

            if key_id in seen_live_keys:

                logger.warning(

                    f"[SaaS Dedup] Skipping duplicate LIVE execution for user '{u.get('username')}' (id={u.get('id')}): "

                    f"Kalshi API key {key_id[:8]}... is already active on primary LIVE account."

                )

                continue

            seen_live_keys.add(key_id)

        deduped.append(u)

    return deduped

# S5 & S9: module-level persistent broadcast pool
from concurrent.futures import ThreadPoolExecutor as _SaaSThreadPoolExecutor
_SAAS_EXEC_POOL = _SaaSThreadPoolExecutor(max_workers=16, thread_name_prefix="SaaSBroadcast")

def get_user_kalshi_trader(user: dict) -> Optional[Any]:

    """Retrieve or construct a cached KalshiTrader instance for a live user to reuse TLS connections."""

    uid = user.get("id")

    if not uid:

        return None

    key_id = user.get("kalshi_key_id")

    priv_enc = user.get("kalshi_priv_key_encrypted")

    if not key_id or not priv_enc:

        return None

    _cred_sig = (str(key_id), str(priv_enc))

    with _user_trader_cache_lock:

        if uid in _user_trader_cache:

            cached_kt, cached_sig = _user_trader_cache[uid]

            if cached_sig == _cred_sig or cached_sig == priv_enc:

                return cached_kt

    try:

        priv_key = decrypt_kalshi_key(priv_enc)

        if not priv_key:

            return None

        kt = KalshiTrader(key_id=key_id, private_key_pem=priv_key)

        if not kt.is_authenticated():

            return None

        with _user_trader_cache_lock:

            _user_trader_cache[uid] = (kt, _cred_sig)

        return kt

    except Exception as e:

        logger.error(f"[KalshiSessionCache] Error creating trader session for user #{uid}: {e}")

        return None

class SaasBroadcasterMixin:

        def _broadcast_trade_to_users(self, ticker: str, side: str, limit_price_dollars: float, pred_info: dict = None):

            if not getattr(self, "broadcast_trades", True):

                logger.info("[SaaS Broadcast] Broadcast disabled via Admin toggle. Skipping trade copy.")

                return

            try:

                users = _deduplicate_live_kalshi_keys(get_all_active_users() or [])

                if not users:

                    return

                logger.info(f"[SaaS Broadcast] Broadcasting {side} on {ticker} to {len(users)} active users.")

                def execute_for_user(user):

                    try:

                        if not user.get('crypto_ai_enabled', user.get('ai_enabled', 1)): return

                        user_mode = user.get('crypto_trading_mode') or user.get('trading_mode', 'PAPER')

                        from backend.btc.market_results import get_calibrated_now_et

                        _now_dt = get_calibrated_now_et()

                        now_est = _now_dt.isoformat()

                        today_str = _now_dt.strftime('%Y-%m-%d')

                        # Never double-enter via legacy broadcast if user is handled by Singularity Every-Interval or GEMINI_REASONING
                        if bool(user.get('gemini_every_interval_enabled', 0)) or str(user.get('trading_style', '')).upper() == 'GEMINI_REASONING' or str(user.get('signal_source', '')).upper() == 'GEMINI_REASONING':
                            return

                        from backend.database.trade_store import TradeStore

                        history = TradeStore.get_recent_trades(user['id'], limit=100)

                        if any(t.get("ticker") == ticker for t in history):
                            return

                        today_trades = [t for t in history if t.get("mode", "PAPER") == user_mode and str(t.get("timestamp", "")).startswith(today_str)]

                        max_trades = int(user.get("max_daily_trades", 10))

                        if len(today_trades) >= max_trades:

                            logger.info(f"[SaaS Broadcast] User {user['username']} skipped: Max daily trades reached ({max_trades})")

                            return

                        max_risk = float(user.get("max_daily_risk", 50.0))

                        today_pnl = sum(float(t.get("pnl", 0.0)) for t in today_trades if t.get("status") in ["CLOSED", "SETTLED"])

                        today_open_cost = sum(float(t.get("entry_price", 0.0)) * float(t.get("count", 0.0)) for t in today_trades if t.get("status") == "OPEN")

                        effective_risk = today_pnl - today_open_cost

                        if effective_risk <= -abs(max_risk):

                            logger.info(f"[SaaS Broadcast] User {user['username']} skipped: Max daily risk reached (${max_risk})")

                            return

                        from backend.btc.edge_model import corridor_bounds
                        _bc_min, _bc_max = corridor_bounds()
                        if not (_bc_min <= float(limit_price_dollars) <= _bc_max):

                            logger.warning(f"[SaaS Broadcast] User {user['username']} skipped: ask ${float(limit_price_dollars):.2f} outside the ${_bc_min:.2f}-${_bc_max:.2f} entry corridor")

                            return

                        bcast_slip_buf = min(0.02, max(0.0, round(_bc_max - float(limit_price_dollars), 4)))

                        filled_price = limit_price_dollars

                        contracts = 0

                        trade_id = str(uuid.uuid4())

                        if user_mode == 'LIVE':

                            if not user.get('kalshi_key_id') or not user.get('kalshi_priv_key_encrypted'):

                                logger.info(f"[SaaS Broadcast] User {user['username']} skipped LIVE: missing Kalshi credentials")

                                return

                            priv_key = decrypt_kalshi_key(user['kalshi_priv_key_encrypted'])

                            if not priv_key:

                                logger.info(f"[SaaS Broadcast] User {user['username']} skipped LIVE: could not decrypt credentials")

                                return

                            kt = KalshiTrader(key_id=user['kalshi_key_id'], private_key_pem=priv_key)

                            if not kt.is_authenticated():

                                logger.info(f"[SaaS Broadcast] User {user['username']} skipped LIVE: Kalshi authentication failed")

                                return

                            bal_res = kt.get_exchange_breakdown()

                            if not bal_res.get('success'):

                                logger.info(f"[SaaS Broadcast] User {user['username']} skipped LIVE: could not fetch Exchange 2 balance")

                                return

                            _ex2_b = [e for e in (bal_res.get('exchanges') or []) if int(e.get('exchange_index', -1)) == 2]
                            avail_bal = float(_ex2_b[0].get('balance', 0.0) or 0.0) if _ex2_b else 0.0

                            if avail_bal < 0.50:

                                logger.info(f"[SaaS Broadcast] User {user['username']} skipped LIVE: balance (${avail_bal:.2f}) < $0.50 minimum")

                                return

                            # Leave 5% buffer for Kalshi fees when using max available balance

                            # SAFEGUARD: Hard ceiling on trade size strictly clamped to user's setting

                            configured_cap = _resolve_effective_trade_size(user, "LIVE")

                            risk_amount = min(configured_cap, avail_bal * 0.95)

                            # Singularity Tier Fractional Kelly Capital Allocation

                            # Higher sizing on Tier 1 cushion locks, low fractional sizing on Tier 5 asymmetric barriers

                            tier = int((pred_info or {}).get("tier") or 3)

                            tier_multipliers = {1: 1.0, 2: 0.75, 3: 0.60, 4: 0.45, 5: 0.35}

                            tier_scale = tier_multipliers.get(tier, 0.50)

                            risk_amount = max(0.50, min(configured_cap, (configured_cap if configured_cap > 0 else avail_bal * 0.95) * tier_scale))

                            # Include clamped slippage buffer in max cost estimation (hard cap <= corridor max, $0.68)

                            max_cost_per_contract = min(limit_price_dollars + bcast_slip_buf, _bc_max)

                            contracts = max(1, int(risk_amount / max(0.01, max_cost_per_contract)))

                            while contracts > 1 and (contracts * max_cost_per_contract + kalshi_order_fee(max_cost_per_contract, contracts)) > risk_amount:

                                contracts -= 1

                            # Absolute hard safety check: contracts * entry must never exceed configured_cap

                            if (contracts * limit_price_dollars) > configured_cap + 0.05:

                                contracts = max(1, int(configured_cap / max(0.01, limit_price_dollars)))

                            # Cross-Asset Inter-Market Correlation & Decoupling Check (disabled)

                            res = kt.place_order(

                                ticker=ticker, side=side, count=contracts, 

                                limit_price_dollars=limit_price_dollars, dry_run=False,

                                slippage_buffer_dollars=bcast_slip_buf, max_fill_price_dollars=_bc_max, min_price_floor_dollars=_bc_min

                            )

                            if not res.get('success'):

                                logger.error(f"[SaaS Broadcast] User {user['username']} LIVE order rejected by Kalshi: {res.get('error')}")

                                return

                            filled_price = res.get('filled_price', limit_price_dollars)

                            trade_id = res.get('client_order_id', trade_id)

                            contracts = _filled_count(res, contracts)  # H1: record the real fill size

                        else:

                            avail_bal = float(user.get('paper_balance', 500.0))

                            if avail_bal < 1.0: return

                            configured_paper_cap = _resolve_effective_trade_size(user, "PAPER")

                            tier = int((pred_info or {}).get("tier") or 3)

                            tier_multipliers = {1: 1.0, 2: 0.75, 3: 0.60, 4: 0.45, 5: 0.35}

                            tier_scale = tier_multipliers.get(tier, 0.50)

                            risk_amount = max(1.0, min(configured_paper_cap, avail_bal * 0.95) * tier_scale)

                            max_cost_per_contract = min(limit_price_dollars + bcast_slip_buf + PAPER_LATENCY_TAX_DOLLARS, _bc_max)

                            contracts = max(1, int(risk_amount / max(0.01, max_cost_per_contract)))

                            while contracts > 1 and (contracts * max_cost_per_contract + kalshi_order_fee(max_cost_per_contract, contracts)) > risk_amount:

                                contracts -= 1

                            if contracts < 1:

                                contracts = 1

                            res = kalshi_trader.place_order(

                                ticker=ticker, side=side, count=contracts,

                                limit_price_dollars=limit_price_dollars, dry_run=True,

                                slippage_buffer_dollars=bcast_slip_buf, max_fill_price_dollars=_bc_max, min_price_floor_dollars=_bc_min,

                                available_balance=avail_bal,

                            )

                            if not res.get('success'):

                                logger.info(f"[SaaS Broadcast] User {user['username']} PAPER order not simulated: {res.get('error')}")

                                return

                            filled_price = res.get('filled_price', limit_price_dollars)

                            contracts = int(res.get('count', contracts))

                            trade_id = res.get('client_order_id', trade_id)

                            # total_cost excludes the exchange fee; add it, same as the main SaaS path.

                            cost = float(res.get('total_cost', contracts * filled_price)) + kalshi_order_fee(filled_price, contracts)

                            # Atomic deduction (was a read-modify-write that could lose updates)

                            if not deduct_user_paper_balance(user['id'], cost):

                                return

                        logger.info(f'[SaaS Broadcast] Successfully traded for User {user["username"]} ({contracts} contracts in {user_mode})')

                        import json

                        from backend.database.trade_store import TradeStore

                        market_snapshot = {}

                        if pred_info and isinstance(pred_info, dict):

                            market_snapshot = pred_info.get("market_snapshot", {

                                "price": pred_info.get("spot", 0),

                                "target": pred_info.get("strike", 0)

                            })

                        trade_record = {

                                "id": trade_id,

                                "timestamp": now_est,

                                "ticker": ticker,

                                "direction": side.upper(),

                                "side": side.upper(),

                                "prediction_direction": side.upper(),

                                "probability_percent": pred_info.get('prob', 50) if pred_info else 50,

                                "entry_price": filled_price,

                                "count": contracts,

                                "status": "OPEN",

                                "mode": user_mode,

                                "pnl": 0.0,

                                "reason": "AI_SIGNAL",

                                "trading_style": user.get('trading_style', 'AUTO'),

                                "signal_source": user.get('signal_source', 'BLEND'),

                                "strike": pred_info.get("strike", 0) if pred_info else 0.0,

                                "market_snapshot": json.dumps(market_snapshot)

                            }

                        TradeStore.insert_trade(user['id'], trade_record)
                        try:
                            from backend.push_service import send_push_to_user
                            _ep = float(trade_record.get("entry_price") or 0.0)
                            _conf_pct = round(float(trade_record.get("probability_percent") or trade_record.get("confidence") or 0))
                            send_push_to_user(
                                user['id'],
                                f"{self.asset} {side.upper()} Filled",
                                f"Entry @ ${_ep:.2f} • Conf {_conf_pct}% • {user_mode}",
                            )
                        except Exception as _swallowed_e:
                            _log_swallowed("fill_push_notification", _swallowed_e, "warning")

                    except Exception as e:

                        logger.error(f'[SaaS Broadcast] Error executing for user {user.get("username")}: {e}')

                with concurrent.futures.ThreadPoolExecutor(max_workers=5) as executor:

                    executor.map(execute_for_user, users)

            except Exception as e:

                logger.error(f"[SaaS Broadcast] Critical error during broadcast: {e}")

        def evaluate_and_execute_saas_users(self) -> None:

            '''

            Isolated multi-tenant orchestrator for SaaS users.

            Runs concurrently alongside the Master bot.

            '''

            if not getattr(self, "broadcast_trades", True):

                return

            # Retired assets (GOLD, SOL, DOGE, ...) are rejected before any Kalshi call:
            # no market polling, no forecast, no paper or live entries. BTC is the only active asset.
            from backend.config import is_active_financial_asset
            if not is_active_financial_asset(self.asset):
                return

            if not self._saas_eval_lock.acquire(blocking=False):

                return

            lock_held = True

            try:

                now_ts = time.time()

                if (now_ts - self._last_saas_eval_time) < 1.0:

                    return

                self._last_saas_eval_time = now_ts

                if not is_market_open(self.asset):

                    return

                countdown_info = get_candle_countdown(timeframe="15m", asset=getattr(self, "asset", "BTC"))

                sec_left = countdown_info.get("seconds_left", 900)

                sec_elapsed = 900 - sec_left

                # In Every-Interval Trading (EIT), allow execution down to 15s before candle expiration

                # Check if EIT is active globally or specifically for this asset
                eit_active_any_user = any(
                    bool(u.get('gemini_every_interval_enabled', 0)) and (
                        not str(u.get('eit_enabled_assets') or '').strip() or
                        self.asset in [a.strip().upper() for a in str(u.get('eit_enabled_assets') or '').split(',') if a.strip()]
                    )
                    for u in (get_all_active_users() or [])
                )

                qwen_live_active = (
                    os.getenv("QWEN_CLOUD_GATE_ENABLED", "0").strip().lower() in ("1", "true", "yes", "on")
                    and self.asset in ("BTC", "SOL")
                )

                min_sec_cutoff = 15 if (eit_active_any_user or qwen_live_active) else 120

                if sec_left < min_sec_cutoff:

                    return

                # Allow synthetic markets so PAPER trading works for GOLD

                active_m = kalshi_trader.get_active_15m_market(series_ticker=f"KX{self.asset}15M", allow_synthetic=True, min_seconds_left=15, require_window_open=True)

                if not active_m: return

                current_interval_id = active_m.get("ticker") or active_m.get("event_ticker", "")

                if not current_interval_id: return

                # Strict contract window timing check:
                # Prevent premature entry before the 15-minute candle officially opens
                from backend.btc.market_results import get_contract_timing
                timing = get_contract_timing(current_interval_id, active_m)
                if timing:
                    if timing["sec_until_start"] > 0:
                        logger.debug(
                            f"[SaaS Multitenant] Contract {current_interval_id} window has not opened yet "
                            f"({timing['sec_until_start']:.1f}s until candle start). Holding execution."
                        )
                        return
                    sec_left = max(0.0, timing["sec_left"])
                    sec_elapsed = max(0.0, timing["sec_elapsed"])

                # US Market Open Blackout Filter (09:15–09:45 AM ET, Mon–Fri)
                # User Decision 2 & Empirical Audit: Stand down 15M crypto entries during
                # high-volatility opening bell whipsaws to eliminate the worst-performing session hour.
                if self.asset in ("BTC", "SOL"):
                    from backend.btc.market_results import get_calibrated_now_et
                    _now_dt = get_calibrated_now_et()
                    # US Market Open Blackout disabled per user request
                    if False and _now_dt.weekday() < 5 and _now_dt.hour == 9 and 15 <= _now_dt.minute < 45:
                        logger.info(
                            f"[SaaS Multitenant] 🛑 US Market Open Blackout active ({_now_dt.strftime('%H:%M:%S')} ET). "
                            f"Standing down new 15M {self.asset} entries during high-volatility opening bell."
                        )
                        if not _nb_bypass("L972 US market-open blackout"): return

                try:

                    strike = float(active_m.get("strike_price") or 0.0)

                except (ValueError, TypeError) as e:

                    logger.warning(f"Error parsing strike: {e}")

                    strike = 0.0

                if strike <= 0:
                    try:
                        from backend.engine.multi_asset_fetcher import get_multi_asset_ticker
                        live_tk_init = get_multi_asset_ticker(self.asset)
                        if live_tk_init and float(live_tk_init.get("price") or 0.0) > 0:
                            strike = float(live_tk_init["price"])
                            active_m["strike_price"] = strike
                    except Exception as _swallowed_e:
                        _log_swallowed("strike_from_live_ticker_init", _swallowed_e, "debug")

                if strike <= 0: return

                # ── P1: Cached active-users (15s TTL) — avoids new DB connection every 4s ──

                _now = time.time()

                with _saas_users_cache_lock:

                    if _saas_users_cache["users"] is None or (_now - _saas_users_cache["ts"]) > _SAAS_USERS_TTL:

                        _saas_users_cache["users"] = get_all_active_users() or []

                        _saas_users_cache["ts"] = _now

                    users = list(_saas_users_cache["users"])

                # Dedicated BTC & ETH execution: GOLD, NDQ, SOL, and DOGE remain retired.
                if self.asset.upper() not in ("BTC", "ETH"):
                    return

                active_users = _deduplicate_live_kalshi_keys([

                    u for u in users

                    if u.get('crypto_ai_enabled', u.get('ai_enabled', 1))

                    and (self.asset.upper() in [x.strip() for x in u.get('target_asset', 'BTC').upper().split(',')]

                         or 'ALL' in [x.strip() for x in u.get('target_asset', 'BTC').upper().split(',')])

                ])

                if not users: return  # users with AUTO off still get a dashboard forecast (no trades)

                # 1. Filter out users who have ALREADY traded this interval.

                #    Fast in-memory cache check avoids repeated disk I/O every 4s.

                users_to_trade = []

                user_hist_cache: dict = {}  # uid -> (path, hist_list)

                from backend.btc import inflight_orders

                for u in active_users:

                    uid = u['id']

                    u_source = str(u.get('signal_source', '')).upper().strip()

                    is_scalper = (u_source == "RL_SCALPER")

                    with _user_last_traded_lock:

                        if not is_scalper and _user_last_traded_cache.get((uid, self.asset)) == current_interval_id:

                            continue

                    from backend.database.trade_store import TradeStore

                    loaded_hist = TradeStore.get_recent_trades(uid, limit=50)

                    has_traded = False

                    # Check if user has traded or is currently trading this interval

                    if not is_scalper:

                        if inflight_orders.has_inflight(uid, current_interval_id):

                            has_traded = True

                        else:

                            interval_trades = [
                                t for t in loaded_hist
                                if t.get("ticker") == current_interval_id and not str(t.get("id", "")).endswith("-p1")
                            ]

                            if any(str(t.get("status", "")).upper() == "OPEN" for t in interval_trades):

                                # An active position is currently open on this contract

                                has_traded = True

                            elif len(interval_trades) >= 2:

                                # Maximum 2 entries per 15-minute candle reached

                                has_traded = True

                                with _user_last_traded_lock:

                                    _user_last_traded_cache[(uid, self.asset)] = current_interval_id

                            elif interval_trades:

                                # All trades on this contract are closed and len < 2. Check newest closed trade:

                                from backend.btc.auto_executor.remediations import (
                                    SECOND_ENTRY_MAX_TRADES,
                                    classify_exit_for_reentry,
                                )

                                last_t = interval_trades[0]

                                last_exit = str(last_t.get("exit_reason") or last_t.get("reason") or "").upper()

                                last_pnl = float(last_t.get("pnl") or 0.0)

                                _exit_cls = classify_exit_for_reentry(last_exit, last_pnl)

                                is_manual_close = _exit_cls["is_manual_close"]

                                is_stop_exit = _exit_cls["is_stop_exit"]

                                is_take_profit = _exit_cls["is_profit_harvest"]

                                reentry_sl_on = bool(u.get("reentry_after_stop_loss", 0))

                                can_reenter = (
                                    (not is_manual_close)
                                    and bool(u.get("second_entry_enabled", 0))
                                    and (len(interval_trades) < SECOND_ENTRY_MAX_TRADES)
                                    and (is_take_profit or (is_stop_exit and reentry_sl_on))
                                )

                                if can_reenter:

                                    has_traded = False  # Bot is allowed to re-enter!

                                else:

                                    has_traded = True

                                    with _user_last_traded_lock:

                                        _user_last_traded_cache[(uid, self.asset)] = current_interval_id

                    user_hist_cache[uid] = (None, loaded_hist)

                    if is_scalper or not has_traded:

                        users_to_trade.append(u)

                # Combinations whose dashboard snapshot is getting old are re-evaluated even

                # if no user needs to trade them right now (e.g. everyone already traded).

                _now_snap = time.time()

                with _signal_snapshot_lock:

                    snapshot_combos = set()

                    for u in users:

                        combo = (str(u.get('trading_style', 'AUTO')).upper(), str(u.get('signal_source', 'RL_DQN')).upper())

                        snap = _signal_snapshot.get(_snapshot_key(*combo))

                        if not snap or snap.get("ticker") != current_interval_id or _now_snap - snap.get("ts", 0) > SIGNAL_SNAPSHOT_REFRESH_SEC:

                            snapshot_combos.add(combo)

                if users_to_trade:

                    logger.debug(f"===> Users in users_to_trade: {[u['username'] for u in users_to_trade]}")

                else:

                    logger.debug(f"===> users_to_trade is EMPTY!")

                if not eit_active_any_user and sec_left < 120:
                    users_to_trade = []

                if not users_to_trade and not snapshot_combos and not qwen_live_active:

                    return

                # 2. Group by configurations

                required_evals = set()

                for u in users_to_trade:

                    u_style = str(u.get('trading_style', 'AUTO')).upper()

                    u_source = str(u.get('signal_source', 'RL_DQN')).upper()

                    required_evals.add((u_style, u_source))

                required_evals |= snapshot_combos

                # ── P1: Cached 15m candle data (8s TTL per asset) — avoids Coinbase HTTP hit every 4s ──

                _now2 = time.time()

                with _saas_candle_cache_lock:

                    entry = _saas_candle_cache.get(self.asset)

                    if entry is None or (_now2 - entry["ts"]) > _SAAS_CANDLE_TTL or "df_1m" not in entry:

                        try:

                            _df_fresh = fetch_candles(self.asset, timeframe="15m", limit=350)

                            _df_ind_fresh = add_all_indicators(_df_fresh)

                            try:
                                _df_1m_fresh = fetch_candles(self.asset, timeframe="1m", limit=60)
                            except Exception as _1m_fetch_err:
                                logger.debug(f"[SaaS Broadcast] 1m candle fetch error for {self.asset}: {_1m_fetch_err}")
                                _df_1m_fresh = None

                            _saas_candle_cache[self.asset] = {

                                "df": _df_fresh,

                                "df_ind": _df_ind_fresh,

                                "df_1m": _df_1m_fresh,

                                "ts": _now2

                            }

                        except Exception as _candle_err:

                            logger.error(f"[SaaS Broadcast] Candle fetch/indicator failed for {self.asset}, skipping cycle: {_candle_err}")

                            return

                    df_base = _saas_candle_cache[self.asset]["df"]

                    df_ind_base = _saas_candle_cache[self.asset]["df_ind"]

                    df_1m_base = _saas_candle_cache[self.asset].get("df_1m")

                if df_base is None or df_ind_base is None:

                    return

                eval_results = {}

                _chart_rows = {}

                for req_style, req_source in required_evals:

                    try:

                        effective_style = req_style

                        auto_regime_info = None

                        is_pure_rl = str(req_source).upper().strip() in ["RL_DQN", "RL", "DQN", "DEEP_Q_NETWORK"]

                        if effective_style == "AUTO":

                            auto_regime_info = classify_auto_regime(df_ind_base, sec_left=sec_left, asset=self.asset)

                            effective_style = auto_regime_info["style"]

                            logger.info(

                                f"[SaaS Broadcast] Auto 2.0 Regime: {auto_regime_info['regime']} -> Routed to {effective_style} "

                                f"({auto_regime_info['reason']})"

                            )

                        if effective_style == "MOMENTUM_SURFER":

                            df_target = fetch_candles(self.asset, timeframe="1m", limit=350)

                            df_ind_target = add_all_indicators(df_target)

                        else:

                            df_ind_target = df_ind_base

                        patterns = []

                        if effective_style not in ["MOMENTUM_SURFER", "CAPITAL_GUARD"]:

                            try:

                                patterns = detect_candlestick_patterns(df_ind_target)

                            except Exception as e:

                                logger.warning(f"Error detecting candlestick patterns: {e}")

                                patterns = []

                        if effective_style == "CAPITAL_GUARD":

                            forecast = {

                                "recommendation": "PASS / CHOP DEADZONE (CAPITAL GUARD)",

                                "direction": "PASS",

                                "action_type": "PASS",

                                "probability_percent": 50.0,

                                "predicted_probability": 0.5,

                                "ml_prob": 0.5,

                                "pre_gate_direction": "PASS",

                                "pre_gate_prob": 50.0,

                                "pre_gate_grade": "GRADE C / PASS",

                                "conviction_grade": "PASS / CHOP DEADZONE (CAPITAL GUARD)",

                                "conviction_badge": "🛡️ CAPITAL GUARD (PASS)",

                                "target_settlement_zone": "--",

                                "primary_edge": "Low-volatility compression deadzone (ADX < 18, Vol < 0.85). Preserving capital for high-edge expansion.",

                                "catalysts": ["Capital Guard active: zero edge detected"],

                                "raw_features": {},

                                "auto_regime": auto_regime_info,

                            }

                        elif not is_pure_rl and effective_style == "CHOP":

                            forecast = evaluate_chop_contract(df_ind_target, target_price=strike, kalshi_m=active_m)

                        else:

                            forecast = evaluate_next_15m_contract(

                                df_ind_target, target_price=strike, patterns=patterns, kalshi_m=active_m, trading_style=effective_style, signal_isolation=req_source, asset=self.asset

                            )

                            if auto_regime_info:

                                forecast["auto_regime"] = auto_regime_info

                        if req_source == "TECHNICAL_ONLY":

                            forecast["conviction_grade"] = "TECHNICAL_ONLY"

                            if forecast.get("probability_percent", 50) > 50:

                                forecast["probability_percent"] = 75.0

                        eval_results[(req_style, req_source)] = (effective_style, forecast)

                        try:

                            _last = df_ind_target.iloc[-1]

                            _chart_rows[(req_style, req_source)] = {

                                "open": float(_last["open"]), "close": float(_last["close"]),

                                "ema9": float(_last.get("ema_9", _last["close"])), "ema21": float(_last.get("ema_21", _last["close"])),

                                "flow": _order_flow(df_ind_target),

                            }

                        except Exception:

                            _chart_rows[(req_style, req_source)] = None

                    except Exception as e:

                        logger.error(f"[SaaS Eval] Error evaluating {req_style}/{req_source}: {e}")

                        eval_results[(req_style, req_source)] = (req_style, None)

                try:

                    _save_signal_snapshot(self.asset, current_interval_id, strike, sec_left,

                                          {k: (v[0], v[1], _chart_rows.get(k)) for k, v in eval_results.items()})

                except Exception as _snap_err:

                    logger.debug(f"[SignalSnapshot] {_snap_err}")


                # S6: Cycle-scoped cache shared across all users in this broadcast pass
                _cycle_shared_cache: Dict[str, Any] = {}
                _cycle_shared_lock = threading.Lock()

                def _get_cycle_candles(tf_str: str, lim: int = 75):
                    ck = f"{tf_str}:{lim}"
                    with _cycle_shared_lock:
                        if ck in _cycle_shared_cache:
                            return _cycle_shared_cache[ck]
                    df_res = fetch_candles(self.asset, tf_str, lim)
                    with _cycle_shared_lock:
                        _cycle_shared_cache[ck] = df_res
                    return df_res

                def _get_cycle_btc_mtf():
                    with _cycle_shared_lock:
                        if "btc_mtf" in _cycle_shared_cache:
                            return _cycle_shared_cache["btc_mtf"]
                    from backend.btc.intelligence_enhancer import compute_multitimeframe_trend_vector
                    mtf_res = compute_multitimeframe_trend_vector(None, "BTC")
                    with _cycle_shared_lock:
                        _cycle_shared_cache["btc_mtf"] = mtf_res
                    return mtf_res

                if qwen_live_active:
                    try:
                        from backend.btc.gemini_15m_gate import prefetch_master_decision_async
                        _pref_spot = float(df_ind_base.iloc[-1]["close"]) if (df_ind_base is not None and not df_ind_base.empty and "close" in df_ind_base.columns) else float(strike)
                        prefetch_master_decision_async(
                            asset=self.asset,
                            interval_id=current_interval_id,
                            strike=strike,
                            spot=_pref_spot,
                            sec_elapsed=sec_elapsed,
                            active_m=active_m,
                            forecast=forecast,
                            df_ind=df_ind_base,
                            allow_pass=True,
                        )
                    except Exception as _q_mon_err:
                        logger.debug(f"[SaaS Broadcast] Qwen live monitor prefetch error: {_q_mon_err}")

                if not users_to_trade:

                    return

                # 3. Route to users in parallel for maximum execution speed and zero slippage

                def _execute_single_user_trade(user, strike=strike, _cycle_sec_left=sec_left):

                    try:

                        _shadow_side = None  # Dec 15 shadow-only: Shadow AI's own YES/NO for this window

                        _dc_score = 0.0

                        _dir_conf_res = {}

                        is_unanimous = None

                        g_reason = ""

                        # Fix A: a synthetic (_SYNTH) market has fabricated 50c prices and no real

                        # contract to settle against, so paper trades on it can't mirror live.

                        # Skip it in every mode, exactly like LIVE always has.

                        if active_m.get("is_synthetic") or "_SYNTH" in str(active_m.get("ticker", "")).upper():

                            return

                        u_style = str(user.get('trading_style', 'AUTO')).upper()

                        u_source = str(user.get('signal_source', 'RL_DQN')).upper()

                        if u_source == "RL_SCALPER":

                            # The scalper places orders only when a training run validated it on

                            # held-out markets. Until then RL_SCALPER users get NO trades (it used to

                            # fall through to the generic signal with no once-per-market limit).

                            try:

                                from backend.btc.rl_scalper import (

                                    get_rl_scalper, scalper_live_enabled)

                                if not scalper_live_enabled():

                                    return

                                # Trained only on the first 4 minutes of each market (see train_rl_scalper.py);

                                # later positions are held to settlement / normal stop-loss & take-profit.

                                if (900 - float(_cycle_sec_left)) > 240:

                                    logger.info(f"[SaaS Scalper] User {user.get('username')} skipped: sec_elapsed={900 - float(_cycle_sec_left):.0f} > 240s limit")

                                    return

                                from backend.btc.rl_priced import (

                                    _interval_index, kalshi_fee,

                                    market_features)

                                from backend.database.models import \
                                    credit_user_paper_balance

                                from backend.database.trade_store import \
                                    TradeStore

                                agent = get_rl_scalper()

                                user_mode = str(user.get('crypto_trading_mode') or user.get('trading_mode', 'PAPER')).upper()

                                uid = user['id']

                                history = TradeStore.get_recent_trades(uid, limit=50)

                                this_market = [t for t in history if t.get("ticker") == current_interval_id]

                                open_trade = next((t for t in this_market if t.get("status") == "OPEN"

                                                   and str(t.get("mode", "PAPER")).upper() == user_mode), None)

                                pos_type, entry_price = 0.0, 0.0

                                if open_trade:

                                    pos_type = 1.0 if str(open_trade.get("side", "")).upper() == "YES" else -1.0

                                    entry_price = float(open_trade.get("entry_price", 0.0) or 0.0)

                                # Kalshi prices are already in dollars (0.52), not cents

                                yes_ask = float(active_m.get("yes_ask") or 0.0)

                                yes_bid = float(active_m.get("yes_bid") or 0.0)

                                no_ask = float(active_m.get("no_ask") or (1.0 - yes_bid))

                                no_bid = float(active_m.get("no_bid") or (1.0 - yes_ask))

                                if not (0.0 < yes_bid < yes_ask < 1.0):

                                    return

                                unrealized_pnl = 0.0

                                if pos_type == 1.0:

                                    unrealized_pnl = yes_bid - entry_price - kalshi_fee(yes_bid)

                                elif pos_type == -1.0:

                                    unrealized_pnl = no_bid - entry_price - kalshi_fee(no_bid)

                                # Same feature construction as training: the candle that opens this

                                # interval, with windows ending before it (index -1 made the "24h"

                                # windows span the whole candle history).

                                interval_start = int(time.time() // 900 * 900)

                                df_feat, fi = _interval_index(df_ind_base, interval_start)

                                if fi is None or fi < 300:

                                    return

                                base_feats = market_features(df_feat, fi)

                                keys = sorted(base_feats.keys())

                                vec = [base_feats[k] for k in keys]

                                vec.extend([pos_type, unrealized_pnl, yes_ask, yes_bid, no_ask, no_bid, float(_cycle_sec_left)])

                                state = np.array(vec, dtype=np.float32)

                                if agent.state_dim != len(state):

                                    logger.warning(f"[SaaS Scalper] Model expects {agent.state_dim} inputs, got {len(state)}; no trade.")

                                    return

                                valid = [0, 3] if pos_type != 0.0 else [0, 1, 2]

                                action = agent.select_action(state, exploit=True, valid_actions=valid)

                                logger.info(f"[SaaS Scalper] {user.get('username')} pos={pos_type:+.0f} pnl={unrealized_pnl:+.3f} action={action}")

                                if action == 0:

                                    return

                                if action == 3:

                                    side_l = "yes" if pos_type == 1.0 else "no"

                                    count = float(open_trade.get("count", 0) or 0)

                                    exit_price = yes_bid if pos_type == 1.0 else no_bid

                                    if user_mode == "LIVE":

                                        kt = get_user_kalshi_trader(user)

                                        if not kt:

                                            return

                                        c_res = kt.close_position(ticker=current_interval_id, purchased_side=side_l,

                                                                  count=count, dry_run=False)

                                        if not c_res.get("success"):

                                            logger.error(f"[SaaS Scalper] LIVE close failed for {user.get('username')}: {c_res.get('error')}")

                                            return

                                        exit_price = float(c_res.get("exit_price", exit_price))

                                        count = float(c_res.get("filled_count", count) or count)

                                    closed = TradeStore.close_if_open(uid, open_trade, {

                                        "exit_reason": "SCALPER_CLOSE",

                                        "exit_price": round(exit_price, 4),

                                        "pnl": net_pnl(entry_price, exit_price, count),

                                        "settled_at": time.time(),

                                    })

                                    if closed and user_mode == "PAPER":

                                        credit_user_paper_balance(uid, count * exit_price - kalshi_order_fee(exit_price, count))

                                    return

                                # Entries: never while a position is open, at most 3 per market

                                if open_trade is not None or len(this_market) >= 3:

                                    return

                                forecast = {"direction": "yes" if action == 1 else "no", "probability_percent": 50.0,

                                            "catalysts": ["RL scalper entry"], "raw_features": []}

                                eff_style = "SCALPER"

                            except Exception as scale_err:

                                logger.error(f"[SaaS Scalper] Error: {scale_err}")

                                return

                        if u_source != "RL_SCALPER":

                            eff_style, forecast = eval_results.get((u_style, u_source), (u_style, None))

                        if not forecast: return

                        direction = forecast.get("direction", "PASS")

                        conf = forecast.get("probability_percent", 50.0)

                        is_user_rl = str(u_source).upper().strip() in ["RL_DQN", "RL", "DQN", "DEEP_Q_NETWORK"]

                        is_gemini_style = bool(str(eff_style).upper() in ("GEMINI_REASONING", "QWEN_REASONING") or str(u_source).upper() in ("GEMINI_REASONING", "QWEN_REASONING"))

                        is_auto_force = False

                        is_ignore_pass_tech = False

                        is_one_shot = bool(user.get("one_shot_ai", 0))

                        # Per-Asset EIT Resolution:
                        _global_eit = bool(user.get("gemini_every_interval_enabled", 0))
                        _user_eit_assets = [a.strip().upper() for a in str(user.get("eit_enabled_assets") or "").split(",") if a.strip()]
                        if _user_eit_assets:
                            is_gemini_every_interval = bool(_global_eit and (self.asset in _user_eit_assets))
                        else:
                            is_gemini_every_interval = _global_eit
                        is_pure_ai = bool(user.get("pure_ai_mode", 0))

                        is_eit_pullback_sniper = False  # Retired: conflicts with $0.45-$0.70 corridor & Tier 1 freshness

                        eit_sniper_wait_min = int(user.get("eit_sniper_max_wait_minutes", 0) or 0)

                        is_eit_family = bool(is_gemini_every_interval or is_eit_pullback_sniper)

                        is_test_market = bool("ADV-" in str(current_interval_id) or "TEST" in str(current_interval_id) or str(current_interval_id).endswith("_SYNTH") or (active_m and active_m.get("is_synthetic")))

                        # ── 65s OPENING DELAY & GEMINI MASTER DECISION ENGINE ─────────────────

                        # 1. Local AI gathers all stats (candles, opening drive, indicators, ML/Ensemble probs, orderbook).

                        # 2. Hold fire during the first 65 seconds of a new 15m contract (0-65s opening noise).

                        # 3. Starting at T+35s, prefetch Gemini's analysis in the background (0ms latency at T+65s).

                        # 4. At T+65s+, Gemini acts as Head Trader and makes the authoritative YES / NO / PASS call.

                        gemini_authoritative = False
                        _is_decision_model = False  # decision-final: a Gemini Decision pick owns its side; no downstream flip

                        c_eval_top = df_ind_base.iloc[-1]

                        c_close_top = float(c_eval_top["close"])

                        try:

                            from backend.engine.multi_asset_fetcher import get_multi_asset_ticker

                            live_tk = get_multi_asset_ticker(self.asset)

                            if live_tk and float(live_tk.get("price") or 0.0) > 0:

                                c_close_top = float(live_tk["price"])

                        except Exception as _swallowed_e:

                            _log_swallowed("close_from_live_ticker", _swallowed_e, "debug")

                        if c_close_top > 0 and (strike <= 0.0 or strike < 0.2 * c_close_top or strike > 5.0 * c_close_top):
                            logger.warning(
                                f"[SaaS Multitenant] ⚠️ Strike sanity clamp triggered for {self.asset}: "
                                f"strike={strike:.2f} was out of bounds against spot={c_close_top:.2f}. Clamping strike to spot."
                            )
                            strike = c_close_top
                            if active_m:
                                active_m["strike_price"] = strike

                        # Check if this is an initial entry or a 2nd/3rd re-entry on this contract

                        _user_sec_left = max(0, int(900 - sec_elapsed)) if 'sec_elapsed' in locals() else 450

                        sec_left = _user_sec_left

                        _prior_for_window = [

                            t for t in user_hist_cache.get(user['id'], (None, []))[1]

                            if t.get("ticker") == current_interval_id

                        ]

                        _is_initial_entry = (len(_prior_for_window) == 0)

                        # Always define live Kalshi quotes (previously only set in the RL_SCALPER branch -> UnboundLocalError in chop block)

                        yes_ask = float(active_m.get("yes_ask") or 0.0)

                        yes_bid = float(active_m.get("yes_bid") or 0.0)

                        no_ask = float(active_m.get("no_ask") or (1.0 - yes_bid))

                        no_bid = float(active_m.get("no_bid") or (1.0 - yes_ask))

                        if u_source != "RL_SCALPER":

                            from backend.btc.gemini_15m_gate import (

                                get_or_create_master_decision,

                                prefetch_master_decision_async,

                            )

                            # Per-Asset EIT Resolution:
                            _global_eit = bool(user.get("gemini_every_interval_enabled", 0))
                            _user_eit_assets = [a.strip().upper() for a in str(user.get("eit_enabled_assets") or "").split(",") if a.strip()]
                            if _user_eit_assets:
                                is_gemini_every_interval = bool(_global_eit and (self.asset in _user_eit_assets))
                            else:
                                is_gemini_every_interval = _global_eit
                            is_pure_ai = bool(user.get("pure_ai_mode", 0))

                            is_eit_pullback_sniper = False  # Retired: conflicts with $0.45-$0.70 corridor & Tier 1 freshness

                            eit_sniper_wait_min = int(user.get("eit_sniper_max_wait_minutes", 0) or 0)

                            is_eit_family = bool(is_gemini_every_interval or is_eit_pullback_sniper)

                            _user_allow_pass = not bool(is_auto_force or is_one_shot or is_eit_family)

                            _u_model_c = str(_amc(user, self.asset, "")).strip().lower()
                            _is_shadow_ai_exec = (
                                _u_model_c in ("shadow-ai", "shadow_ai")
                                or (os.getenv("SHADOW_AI_MODE", "").strip().lower() in ("1", "true", "yes", "on") and not _u_model_c)
                            )
                            if forecast is None:
                                forecast = {}
                            else:
                                forecast = dict(forecast)
                            if _u_model_c:
                                forecast["model_choice"] = _u_model_c

                            # Empirical 15M Timing Floor: hold past the M00-M04 noise trap (300s)
                            # unless user clicked manual one-shot. Prime confirmation runs M05-M09 (300s-540s).
                            # Opening floor: M02 (120s) per user request so Shadow AI catches the [$0.35, $0.68] corridor early
                            min_entry_elapsed = 0 if is_one_shot else 120

                            if sec_elapsed < min_entry_elapsed and not is_test_market:

                                if sec_elapsed >= 210:

                                    prefetch_master_decision_async(

                                        asset=self.asset,

                                        interval_id=current_interval_id,

                                        strike=strike,

                                        spot=c_close_top,

                                        sec_elapsed=sec_elapsed,

                                        active_m=active_m,

                                        forecast={**(forecast or {}), "model_choice": _amc(user, self.asset, "")},

                                        df_ind=df_ind_base,

                                        allow_pass=_user_allow_pass,

                                    )

                                logger.debug(

                                    f"[SaaS Multitenant] User {user.get('username')} holding for opening confirmation "

                                    f"(sec_elapsed={sec_elapsed:.0f}s < {min_entry_elapsed}s) on {current_interval_id}"

                                )

                                return  # Dec 15: 2-minute opening wait kept in no-blocks mode

                            # Late-Entry Cutoff: Block new entries when seconds_left < 240s (sec_elapsed > 660s) across all modes
                            if _is_initial_entry and (sec_elapsed > 660 or (900 - sec_elapsed) < 240):
                                logger.debug(
                                    f"[SaaS Multitenant] 🛑 LATE-ENTRY CUTOFF: User {user.get('username')} skipped late-candle initial entry "
                                    f"(sec_elapsed={sec_elapsed:.0f}s > 660s / < 240s remaining) on {current_interval_id} to eliminate terminal gamma risk."
                                )
                                if not _nb_bypass("L1842 LATE-ENTRY CUTOFF: User  skipped late"): return

                            # Prime Window Cutoff: standard M05-M09 (300s-540s); M04 (240s-300s) & M10 (540s-600s) allowed strictly for A+ setups (P>=75%, edge>=+4¢)
                            if _is_initial_entry and sec_elapsed > 600 and not (is_auto_force or is_one_shot):
                                logger.debug(
                                    f"[SaaS Multitenant] 🛑 PRIME WINDOW ELAPSED: User {user.get('username')} skipped late entry "
                                    f"(sec_elapsed={sec_elapsed:.0f}s > 600s / 10.0m) on {current_interval_id}."
                                )
                                if not _nb_bypass("L1850 PRIME WINDOW ELAPSED: User  skipped la"): return

                            _is_extended_a_plus_window = bool(_is_initial_entry and (sec_elapsed > 540) and not (is_auto_force or is_one_shot))

                            _has_swarm_pre = bool((forecast or {}).get("agent_override")) or ("swarm" in str((forecast or {}).get("model", "")).lower()) or bool(qwen_live_active)

                            gemini_decision = get_or_create_master_decision(

                                asset=self.asset,

                                interval_id=current_interval_id,

                                strike=strike,

                                spot=c_close_top,

                                sec_elapsed=sec_elapsed,

                                active_m=active_m,

                                forecast={**(forecast or {}), "model_choice": _amc(user, self.asset, "")},

                                df_ind=df_ind_base,

                                sync_if_missing=(sec_elapsed <= 600 or is_eit_family or _has_swarm_pre),

                                allow_pass=_user_allow_pass,

                            )

                            if gemini_decision:

                                g_dir = str(gemini_decision.get("direction", "PASS")).upper().strip()
                                if _shadow_only(self.asset, user) and g_dir in ("YES", "NO"):
                                    # Shadow-only: other models' calls are ignored; Shadow AI decides below.
                                    g_dir = "PASS"

                                g_conf = float(gemini_decision.get("confidence", 50.0) or 50.0)

                                g_reason = str(gemini_decision.get("reason", ""))

                                g_model = str(gemini_decision.get("model", "gemini"))
                                # decision-attribution: a Gemini Decision call owns the trade unless another path replaces it later.
                                if str(gemini_decision.get("playbook", "")) == "GEMINI_DECISION" and g_dir in ("YES", "NO"):
                                    forecast = dict(forecast or {})
                                    forecast["playbook"] = "GEMINI_DECISION"
                                    forecast["model"] = g_model
                                    _is_decision_model = True  # decision-final

                                if (
                                    bool(gemini_decision.get("swarm_wait"))
                                    or str(gemini_decision.get("playbook", "")) == "SWARM_ONLY_WAIT"
                                    or (
                                        os.getenv("SWARM_ONLY_MODE", "").strip().lower() in ("1", "true", "yes", "on")
                                        and not bool(gemini_decision.get("agent_override"))
                                        and str(gemini_decision.get("playbook", "")) != "SWARM_DESK"
                                    )
                                ):
                                    logger.info(
                                        f"[SaaS Multitenant] ⏳ SWARM_ONLY_MODE: holding {self.asset} {current_interval_id} "
                                        f"for {user.get('username')} until Swarm Desk publishes override."
                                    )
                                    if not _shadow_only(self.asset, user): return

                                # ── Empirical 15M Calibration Model Gate (14-Day Walk-Forward v2.1.0 + >= +2¢ Edge Engine, shared 3s cache across users) ──
                                if not (is_one_shot or is_test_market):
                                    try:
                                        from backend.btc.empirical_15m_model import score_15m_setup
                                        _emp_y_ask = float(yes_ask or 0.50)
                                        _emp_n_ask = float(no_ask or 0.50)
                                        _emp_spot_f = float(c_close_top or strike)
                                        _emp_cache_key = (self.asset, current_interval_id, int(sec_elapsed // 3), round(_emp_y_ask, 2), round(_emp_n_ask, 2))
                                        _emp_cache_store = getattr(self, "_emp15m_cycle_cache", None)
                                        if _emp_cache_store is None:
                                            _emp_cache_store = {}
                                            self._emp15m_cycle_cache = _emp_cache_store
                                        _emp_res = _emp_cache_store.get(_emp_cache_key)
                                        if _emp_res is None:
                                            _emp_df1m = df_1m_base if ('df_1m_base' in locals() and df_1m_base is not None and not getattr(df_1m_base, "empty", False)) else fetch_candles(self.asset, "1m", limit=75)
                                            _emp_res = score_15m_setup(
                                                asset=self.asset,
                                                candles_1m=_emp_df1m,
                                                spot_price=_emp_spot_f,
                                                strike_price=float(strike),
                                                sec_left=float(max(0.0, 900.0 - sec_elapsed)),
                                                kalshi_yes_ask=_emp_y_ask,
                                                kalshi_no_ask=_emp_n_ask,
                                                min_edge_cents=2.0,
                                            )
                                            if len(_emp_cache_store) > 32:
                                                _emp_cache_store.clear()
                                            if isinstance(_emp_res, dict):
                                                _emp_res = dict(_emp_res)
                                                _emp_res["_ts"] = time.time()
                                                _emp_res["_interval_id"] = str(current_interval_id)
                                                _emp_res["_strike"] = float(strike)
                                            _emp_cache_store[_emp_cache_key] = _emp_res
                                        _emp_p_true = float(_emp_res.get("p_true_pct") or 50.0)
                                        _emp_edge = float(_emp_res.get("edge_cents") or 0.0)
                                        _emp_side = str(_emp_res.get("side", "PASS")).upper()
                                        _emp_ask = float(_emp_res.get("kalshi_ask") or 0.50)
                                        gemini_decision["empirical_p_true"] = _emp_p_true
                                        gemini_decision["empirical_edge_cents"] = _emp_edge
                                        gemini_decision["empirical_confluence"] = _emp_res.get("confluence")
                                        if isinstance(forecast, dict):
                                            forecast["empirical_p_true"] = _emp_p_true
                                            forecast["empirical_edge_cents"] = _emp_edge

                                        # Promote high-conviction positive-EV setups when Shadow AI stands flat:
                                        # - Standard M5-M9: Empirical15M allow=True, P_true >= 66% & edge >= +3¢ inside [$0.45, $0.68]
                                        # - High-Conviction 3/4 Confluence (M4-M10): >=3/4 flags (EMA9/VWAP/3m/P15), P_true >= 75% & edge >= +5¢ inside [$0.45, $0.68]
                                        # - Confirmed P15H/P15L Body-Break + Volume Boost (M4-M10): confirmed 1m body break + RVOL>=1.5x, P>=70% & edge>=+3¢ (83-85% WR)
                                        _emp_conf_d = _emp_res.get("confluence") or {}
                                        _emp_conf_hits = sum(1 for _ck in ("ema9", "vwap", "d3", "p15_breakout") if bool(_emp_conf_d.get(_ck)))
                                        _emp_p15_double_tap_brk = (
                                            (_emp_side == "YES" and bool(_emp_conf_d.get("p15h_double_tap_break", False)))
                                            or (_emp_side == "NO" and bool(_emp_conf_d.get("p15l_double_tap_break", False)))
                                        )
                                        _emp_p15_vol_boost = (
                                            (
                                                (bool(_emp_conf_d.get("p15_breakout")) and float(_emp_conf_d.get("rvol", 0.0) or 0.0) >= 1.5)
                                                or _emp_p15_double_tap_brk
                                            )
                                            and _emp_p_true >= 70.0
                                            and _emp_edge >= 3.0
                                            and (0.35 <= _emp_ask <= 0.68)
                                        )
                                        _emp_is_a_plus = (_emp_p_true >= 75.0 and _emp_edge >= 4.0 and (0.35 <= _emp_ask <= 0.68)) or _emp_p15_vol_boost
                                        _emp_can_promote_std = (not _is_extended_a_plus_window) and _emp_res.get("allow", False) and _emp_p_true >= 66.0 and _emp_edge >= 3.0
                                        _emp_can_promote_3of4 = (_emp_conf_hits >= 3 and _emp_p_true >= 75.0 and _emp_edge >= 5.0)
                                        _emp_roc15 = float(_emp_conf_d.get("roc_15m", 0.0) or 0.0)
                                        _emp_delta_pct = ((float(_emp_spot_f) - float(strike)) / float(strike) * 100.0) if (strike and float(strike) > 0) else 0.0
                                        _is_asymmetric_fade = False
                                        if g_dir == "PASS":
                                            if (_emp_can_promote_std or _emp_can_promote_3of4 or _emp_p15_vol_boost) and _emp_side in ("YES", "NO") and (0.35 <= _emp_ask <= 0.68):
                                                if abs(_emp_delta_pct) < 0.08 and _emp_ask >= 0.55:
                                                    if _emp_side == "YES" and _emp_ask >= 0.62 and _emp_roc15 <= -0.05 and _emp_n_ask and 0.15 <= float(_emp_n_ask) <= 0.40:
                                                        g_dir = "NO"
                                                        g_conf = 62.0
                                                        _is_asymmetric_fade = True
                                                        g_reason = (
                                                            f"Asymmetric Flat-Strike Fade: Blocked overpriced YES ({_emp_ask*100:.0f}¢) -> "
                                                            f"Flipped to NO ({float(_emp_n_ask)*100:.0f}¢) on flat delta ({_emp_delta_pct:+.3f}%) & bearish ROC15m ({_emp_roc15:+.3f}%)"
                                                        )
                                                        logger.info(f"[SaaS Multitenant] 🔄 {user.get('username')} {self.asset} {g_reason}")
                                                    else:
                                                        logger.info(
                                                            f"[SaaS Multitenant] 🛡️ Empirical15M Flat-Strike Guard blocked {user.get('username')} {self.asset} {_emp_side} "
                                                            f"(ask={_emp_ask*100:.0f}¢ >= 55¢, delta={_emp_delta_pct:+.3f}% < 0.08%, roc15m={_emp_roc15:+.3f}%)."
                                                        )
                                                else:
                                                    g_dir = _emp_side
                                                    g_conf = _emp_p_true
                                                    g_reason = _emp_res.get("reason", g_reason)
                                                    _promo_tag = "P15+RVOL" if (not _emp_can_promote_std and _emp_p15_vol_boost) else ("A+ 3/4" if not _emp_can_promote_std else "PRIME")
                                                    logger.info(
                                                        f"[SaaS Multitenant] 🚀 Empirical15M v2.1 Promoted ({_promo_tag}) {self.asset} -> {g_dir} "
                                                        f"(P={_emp_p_true:.1f}%, ask={_emp_ask*100:.0f}¢, edge={_emp_edge:+.1f}¢, conf={_emp_conf_hits}/4, p15={_emp_conf_d.get('p15_status')}): {g_reason}"
                                                    )
                                        # ── Dynamic Regime Switcher (Option 1): P15 Mean-Reversion in Chop/Fakeout Regimes, Trend-Following in Trends ──
                                        _emp_df1m_reg = df_1m_base if ('df_1m_base' in locals() and df_1m_base is not None and not getattr(df_1m_base, "empty", False)) else None
                                        _is_mr_regime, _dyn_adx, _dyn_rev_cnt, _dyn_rev_n = _detect_dynamic_mean_reversion_regime(
                                            df_ind_base if 'df_ind_base' in locals() else None,
                                            _emp_df1m_reg,
                                            adx_threshold=24.0,
                                        )
                                        _p15_last_touch = str(_emp_conf_d.get("p15_last_touch") or "NONE").upper()
                                        if not _is_decision_model and _is_mr_regime and _p15_last_touch == "P15H":
                                            g_dir = "NO"
                                            g_conf = 68.0
                                            _is_asymmetric_fade = True
                                            g_reason = f"P15 Mean-Reversion (Dynamic: ADX={_dyn_adx:.1f}, Rev={_dyn_rev_cnt}/{_dyn_rev_n}): Last touch P15H -> Trading NO"
                                            logger.info(f"[SaaS Multitenant] 🔄 {user.get('username')} {self.asset} {g_reason}")
                                        elif not _is_decision_model and _is_mr_regime and _p15_last_touch == "P15L":
                                            g_dir = "YES"
                                            g_conf = 68.0
                                            _is_asymmetric_fade = True
                                            g_reason = f"P15 Mean-Reversion (Dynamic: ADX={_dyn_adx:.1f}, Rev={_dyn_rev_cnt}/{_dyn_rev_n}): Last touch P15L -> Trading YES"
                                            logger.info(f"[SaaS Multitenant] 🔄 {user.get('username')} {self.asset} {g_reason}")
                                        elif not _is_decision_model and not _is_mr_regime and g_dir in ("YES", "NO") and _p15_last_touch in ("P15H", "P15L"):
                                            # ── SHADOW_SURFER P15H/P15L Boundary Resolution (Directional Flip First, Breakout Confirmation Required) ──
                                            # Never buy YES right into an unconfirmed P15H touch (or NO into P15L); flip to rejection side when ITM ($0.50-$0.68),
                                            # or wait for a confirmed 1m candle close beyond P15H/P15L before chasing continuation.
                                            _p15_hi = float(_emp_conf_d.get("p15_high") or 0.0)
                                            _p15_lo = float(_emp_conf_d.get("p15_low") or 0.0)
                                            _p15_brk_ok = bool(_emp_conf_d.get("p15_breakout", False))
                                            _p15_st_u = str(_emp_conf_d.get("p15_status") or "").upper()
                                            _p15_spot = float(c_close_top or 0.0)
                                            _p15_y_ask = (float(yes_ask) / 100.0) if float(yes_ask or 0.0) > 1.0 else float(yes_ask or 0.0)
                                            _p15_n_ask = (float(no_ask) / 100.0) if float(no_ask or 0.0) > 1.0 else float(no_ask or 0.0)
                                            if g_dir == "YES" and _p15_last_touch == "P15H":
                                                _confirmed_p15h_break = bool(_p15_brk_ok and _p15_hi > 0 and _p15_spot > _p15_hi and "FAILED" not in _p15_st_u)
                                                if not _confirmed_p15h_break:
                                                    if 0.39 <= _p15_n_ask <= 0.68:
                                                        g_dir = "NO"
                                                        direction = "NO"
                                                        g_conf = max(68.0, float(g_conf or 68.0))
                                                        g_reason = f"P15H Surfer Rejection Flip (P15H=${_p15_hi:,.2f}, spot=${_p15_spot:,.2f}) -> Trading NO @ ${_p15_n_ask:.2f}"
                                                        logger.info(f"[SaaS Multitenant] 🔄 {user.get('username')} {self.asset} {g_reason}")
                                                    else:
                                                        logger.info(
                                                            f"[SaaS Multitenant] 🛡️ P15H Surfer Boundary Guard: Standing down {user.get('username')} {self.asset} YES "
                                                            f"(touched P15H=${_p15_hi:,.2f} without confirmed close breakout; spot=${_p15_spot:,.2f}, NO ask=${_p15_n_ask:.2f})."
                                                        )
                                                        if not _nb_bypass("L2045 P15H Surfer Boundary Guard: Standing down"): return
                                            elif g_dir == "NO" and _p15_last_touch == "P15L":
                                                _confirmed_p15l_break = bool(_p15_brk_ok and _p15_lo > 0 and _p15_spot < _p15_lo and "FAILED" not in _p15_st_u)
                                                if not _confirmed_p15l_break:
                                                    if 0.39 <= _p15_y_ask <= 0.68:
                                                        g_dir = "YES"
                                                        direction = "YES"
                                                        g_conf = max(68.0, float(g_conf or 68.0))
                                                        g_reason = f"P15L Surfer Spring Flip (P15L=${_p15_lo:,.2f}, spot=${_p15_spot:,.2f}) -> Trading YES @ ${_p15_y_ask:.2f}"
                                                        logger.info(f"[SaaS Multitenant] 🔄 {user.get('username')} {self.asset} {g_reason}")
                                                    else:
                                                        logger.info(
                                                            f"[SaaS Multitenant] 🛡️ P15L Surfer Boundary Guard: Standing down {user.get('username')} {self.asset} NO "
                                                            f"(touched P15L=${_p15_lo:,.2f} without confirmed close breakdown; spot=${_p15_spot:,.2f}, YES ask=${_p15_y_ask:.2f})."
                                                        )
                                                        if not _nb_bypass("L2060 P15L Surfer Boundary Guard: Standing down"): return
                                        # Enforce calibrated +2¢ positive EV, 1H macro trend alignment, M4/M10 A+ requirement, anti-fade P15 guard, & side alignment
                                        _emp_roc60 = float(_emp_conf_d.get("roc_60m", 0.0) or 0.0)
                                        _emp_opp_p15_brk = bool(_emp_conf_d.get("p15_opp_body_confirmed", False))
                                        # Hard directional safety guards for P15 Mean-Reversion fades (_is_asymmetric_fade=True):
                                        # Pillar 1 (90s CVD Divergence ±0.55), and 1H Macro Trend Veto (±0.30%)
                                        # (Non-fade trades run Empirical15M + Live CVD Consensus Override FIRST inside the block below.)
                                        if g_dir in ("YES", "NO") and _is_asymmetric_fade:
                                            try:
                                                from backend.btc.institutional_15m_alphas import get_live_cvd_metrics
                                                _cvd_m_all = get_live_cvd_metrics(self.asset, window_sec=90.0)
                                                if _cvd_m_all.get("ready"):
                                                    _cvd_r_all = float(_cvd_m_all.get("cvd_ratio", 0.0))
                                                    if (g_dir == "YES" and _cvd_r_all <= -0.55) or (g_dir == "NO" and _cvd_r_all >= 0.55):
                                                        logger.info(
                                                            f"[SaaS Multitenant] 🛡️ CVD Divergence Veto blocked {user.get('username')} {self.asset} {g_dir}: "
                                                            f"90s aggressive CVD={_cvd_r_all:+.2f} ({_cvd_m_all.get('trade_count')} trades, threshold ±0.55) strongly opposes {g_dir}."
                                                        )
                                                        if not _nb_bypass("L2078 CVD Divergence Veto blocked"): return
                                            except Exception as _swallowed_e:
                                                _log_swallowed("cvd_divergence_veto_a", _swallowed_e, "warning")
                                            _exh_act, _exh_side, _exh_ask = _resolve_1h_exhaustion(g_dir, _emp_roc60, _emp_roc15, yes_ask, no_ask, asset=self.asset)
                                            if _exh_act == "FLIP" and not _is_decision_model:
                                                logger.info(
                                                    f"[SaaS Multitenant] 🔄 1H Exhaustion Reversal Flip for {user.get('username')} {self.asset}: "
                                                    f"{g_dir} -> {_exh_side} @ ${_exh_ask:.2f} (1H ROC={_emp_roc60:+.2f}%, 15m={_emp_roc15:+.2f}%)."
                                                )
                                                g_dir = _exh_side
                                                direction = _exh_side
                                                g_reason = f"1H+15m Exhaustion Reversal ({g_dir} @ ${_exh_ask:.2f}, 1H={_emp_roc60:+.2f}%, 15m={_emp_roc15:+.2f}%)"
                                            elif _exh_act == "BLOCK":
                                                logger.info(
                                                    f"[SaaS Multitenant] 🛡️ 1H Exhaustion Guard blocked stretched chase for {user.get('username')} {self.asset} {g_dir}: "
                                                    f"1H={_emp_roc60:+.2f}%, 15m={_emp_roc15:+.2f}% (fade ask ${_exh_ask:.2f} outside [$0.39, $0.68])."
                                                )
                                                if not _nb_bypass("L2095 1H Exhaustion Guard blocked stretched chase for"): return
                                        if g_dir in ("YES", "NO") and not _is_asymmetric_fade:
                                            # Run Empirical15M + Live 90s CVD Consensus Override FIRST before directional vetoes,
                                            # so stale AI direction isn't killed by CVD/1H vetoes before flipping to the live consensus side.
                                            if g_dir != _emp_side:
                                                _cvd_consensus = False
                                                _cvd_val_c = 0.0
                                                try:
                                                    from backend.btc.institutional_15m_alphas import get_live_cvd_metrics
                                                    _cm_c = get_live_cvd_metrics(self.asset, window_sec=90.0)
                                                    _cvd_val_c = float(_cm_c.get("cvd_ratio", 0.0))
                                                    if (
                                                        _cm_c.get("ready")
                                                        and _emp_side in ("YES", "NO")
                                                        and _emp_p_true >= 65.0
                                                        and _emp_edge >= 3.0
                                                        and (0.35 <= _emp_ask <= 0.68)
                                                        and ((_emp_side == "YES" and _cvd_val_c >= 0.25) or (_emp_side == "NO" and _cvd_val_c <= -0.25))
                                                    ):
                                                        _cvd_consensus = True
                                                except Exception as _swallowed_e:
                                                    _log_swallowed("cvd_consensus_check", _swallowed_e, "warning")
                                                if _cvd_consensus and not _is_decision_model:
                                                    logger.info(
                                                        f"[SaaS Multitenant] 🚀 Empirical15M + Live CVD Consensus Override for {user.get('username')} on {self.asset}: "
                                                        f"AI={g_dir} -> Flipped to {_emp_side} (P={_emp_p_true:.1f}%, edge={_emp_edge:+.1f}¢, 90s CVD={_cvd_val_c:+.2f})."
                                                    )
                                                    g_dir = _emp_side
                                                    g_conf = _emp_p_true
                                                    g_reason = f"Empirical15M + Live CVD Consensus ({_emp_side}, P={_emp_p_true:.1f}%, CVD={_cvd_val_c:+.2f})"
                                                elif _emp_p_true >= 65.0:
                                                    logger.info(
                                                        f"[SaaS Multitenant] 🛡️ Empirical15M v2.1 Side Conflict for {user.get('username')} on {self.asset}: "
                                                        f"AI={g_dir} vs Empirical={_emp_side} (P={_emp_p_true:.1f}% >= 65.0%, edge={_emp_edge:+.1f}¢). Standing down."
                                                    )
                                                    if not _nb_bypass("L2130 Empirical15M v2.1 Side Conflict for  o"): return
                                                else:
                                                    logger.info(
                                                        f"[SaaS Multitenant] ⚡ Empirical15M v2.1 Soft Conflict Bypassed for {user.get('username')} on {self.asset}: "
                                                        f"AI={g_dir} vs Empirical={_emp_side} (P={_emp_p_true:.1f}% < 65.0% threshold). Proceeding with AI={g_dir}."
                                                    )
                                            if sec_elapsed >= 300 and _emp_opp_p15_brk and "P15 Mean-Reversion" not in str(g_reason or ""):
                                                logger.info(
                                                    f"[SaaS Multitenant] 🛡️ Anti-Fade P15H/L Guard blocked {user.get('username')} {self.asset} {g_dir}: "
                                                    f"confirmed 1m body break already closed on opposite P15 boundary after M5 (81-89% continuation WR). Refusing to fade."
                                                )
                                                if not _nb_bypass("L2141 Anti-Fade P15H/L Guard blocked"): return
                                            if (g_dir == "YES" and bool(_emp_conf_d.get("p15h_double_top_reject", False))) or (g_dir == "NO" and bool(_emp_conf_d.get("p15l_double_bottom_reject", False))):
                                                logger.info(
                                                    f"[SaaS Multitenant] 🛡️ P15 Double-Tap Rejection Guard blocked {user.get('username')} {self.asset} {g_dir}: "
                                                    f"2+ taps rejected at {'P15H (double-top)' if g_dir == 'YES' else 'P15L (double-bottom)'}. Refusing to chase."
                                                )
                                                if not _nb_bypass("L2147 P15 Double-Tap Rejection Guard blocked"): return
                                            _p15_st = str(_emp_conf_d.get("p15_status") or "")
                                            if (g_dir == "NO" and _p15_st == "P15L_RECLAIM_BOUNCE") or (g_dir == "YES" and _p15_st == "P15H_FAILED_BREAKOUT"):
                                                logger.info(
                                                    f"[SaaS Multitenant] 🛡️ P15 Reclaim/Failed-Breakout Guard blocked {user.get('username')} {self.asset} {g_dir}: "
                                                    f"p15_status={_p15_st}. Refusing to chase failed boundary break."
                                                )
                                                if not _nb_bypass("L2154 P15 Reclaim/Failed-Breakout Guard blocked"): return
                                            # Pillar 1: True Multi-Exchange CVD Divergence Veto (Coinbase + Bitstamp 90s aggressive flow)
                                            try:
                                                from backend.btc.institutional_15m_alphas import get_live_cvd_metrics
                                                _cvd_m = get_live_cvd_metrics(self.asset, window_sec=90.0)
                                                if _cvd_m.get("ready"):
                                                    _cvd_r = float(_cvd_m.get("cvd_ratio", 0.0))
                                                    if (g_dir == "YES" and _cvd_r <= -0.55) or (g_dir == "NO" and _cvd_r >= 0.55):
                                                        logger.info(
                                                            f"[SaaS Multitenant] 🛡️ CVD Divergence Veto blocked {user.get('username')} {self.asset} {g_dir}: "
                                                            f"90s aggressive CVD={_cvd_r:+.2f} ({_cvd_m.get('trade_count')} trades, threshold ±0.55) strongly opposes {g_dir}."
                                                        )
                                                        if not _nb_bypass("L2166 CVD Divergence Veto blocked"): return
                                            except Exception as _swallowed_e:
                                                _log_swallowed("cvd_divergence_veto_b", _swallowed_e, "warning")
                                            if _is_extended_a_plus_window and not _emp_is_a_plus:
                                                logger.debug(
                                                    f"[SaaS Multitenant] 🛡️ M4/M10 A+ Window Gate blocked {user.get('username')} {self.asset} {g_dir}: "
                                                    f"sec={sec_elapsed:.0f}s requires P>=75% & edge>=+4¢ (or P15+RVOL>=1.5x); got P={_emp_p_true:.1f}%, edge={_emp_edge:+.1f}¢."
                                                )
                                                if not _nb_bypass("L2174 M4/M10 A+ Window Gate blocked"): return
                                            _exh_act, _exh_side, _exh_ask = _resolve_1h_exhaustion(g_dir, _emp_roc60, _emp_roc15, yes_ask, no_ask, asset=self.asset)
                                            if _exh_act == "FLIP" and not _is_decision_model:
                                                logger.info(
                                                    f"[SaaS Multitenant] 🔄 1H Exhaustion Reversal Flip for {user.get('username')} {self.asset}: "
                                                    f"{g_dir} -> {_exh_side} @ ${_exh_ask:.2f} (1H ROC={_emp_roc60:+.2f}%, 15m={_emp_roc15:+.2f}%)."
                                                )
                                                g_dir = _exh_side
                                                direction = _exh_side
                                                g_reason = f"1H+15m Exhaustion Reversal ({g_dir} @ ${_exh_ask:.2f}, 1H={_emp_roc60:+.2f}%, 15m={_emp_roc15:+.2f}%)"
                                            elif _exh_act == "BLOCK":
                                                logger.info(
                                                    f"[SaaS Multitenant] 🛡️ 1H Exhaustion Guard blocked stretched chase for {user.get('username')} {self.asset} {g_dir}: "
                                                    f"1H={_emp_roc60:+.2f}%, 15m={_emp_roc15:+.2f}% (fade ask ${_exh_ask:.2f} outside [$0.39, $0.68])."
                                                )
                                                if not _nb_bypass("L2189 1H Exhaustion Guard blocked stretched chase for"): return
                                            if False and _emp_edge < 2.0:
                                                logger.info(
                                                    f"[SaaS Multitenant] 🛡️ Empirical15M v2.1 Edge Gate blocked {user.get('username')} {self.asset} {g_dir}: "
                                                    f"P_true={_emp_p_true:.1f}% vs Ask={_emp_ask*100:.0f}¢ "
                                                    f"(edge={_emp_edge:+.1f}¢ < +2.0¢ min). Avoiding negative-EV coin flip."
                                                )
                                                return
                                            if not _emp_res.get("allow", False) and not (is_eit_family or _emp_can_promote_3of4 or _emp_p15_vol_boost):
                                                logger.info(
                                                    f"[SaaS Multitenant] 🛡️ {user.get('username')} {self.asset} {current_interval_id}: "
                                                    f"{_emp_res.get('reason')} (P={_emp_p_true:.1f}%, edge={_emp_edge:+.1f}¢)"
                                                )
                                                if not _nb_bypass("L2202 Empirical15M allow=False"): return
                                            logger.info(
                                                f"[SaaS Multitenant] ✅ Empirical15M v2.1 Edge Confirmed on {self.asset} {g_dir}: "
                                                f"P_true={_emp_p_true:.1f}%, edge={_emp_edge:+.1f}¢ ({_emp_res.get('latency_ms')}ms)"
                                            )
                                    except Exception as _emp_ex:
                                        logger.warning(f"[SaaS Multitenant] Empirical15M gate skipped: {_emp_ex}")

                                # Check User's Regime Mode & Specialized Chop Engine Routing

                                u_regime_mode = str(user.get("regime_mode", "AUTO_ADAPTIVE") or "AUTO_ADAPTIVE").upper()

                                u_chop_enabled = bool(user.get("chop_engine_enabled", 1))
                                _u_model_c = str(_amc(user, self.asset, "")).strip().lower()
                                _is_shadow_ai_exec = (
                                    _u_model_c in ("shadow-ai", "shadow_ai")
                                    or "shadow_ai" in str(g_model).lower()
                                    or (os.getenv("SHADOW_AI_MODE", "").strip().lower() in ("1", "true", "yes", "on") and not _u_model_c)
                                )
                                if _is_shadow_ai_exec:
                                    u_chop_enabled = False  # Strict Shadow AI Tri-Core: stand down on chop, never override with auxiliary oscillators

                                _g_model_low = g_model.lower()
                                _g_reason_low = g_reason.lower()
                                _is_hard_pass_gate = bool(gemini_decision.get("fallback")) or any(
                                    tok in _g_model_low
                                    for tok in ("dcs_guard", "macro_gate", "degraded", "opening_window_guard")
                                ) or any(
                                    tok in _g_reason_low
                                    for tok in ("confluenc", "veto", "degraded", "unavailable", "exhausted", "blackout", "api_error")
                                )

                                # If directional (YES or NO), Swarm/AI decision is 100% sovereign - proceed without chop intervention.
                                # If PASS, check if user enabled Chop Engine to hunt for asymmetric boundary discount in neutral chop.
                                if g_dir not in ("YES", "NO") and not is_auto_force:

                                    # Consult Chop Engine when PASS reflects neutral equilibrium / chop deadzone
                                    # (never override hard safety vetoes or degraded fallback).
                                    if not _is_hard_pass_gate and u_chop_enabled and u_regime_mode in ("AUTO_ADAPTIVE", "CHOP_ONLY"):

                                        try:

                                            from backend.btc.chop_engine import evaluate_chop_trade

                                            sec_left = max(0, int(900 - sec_elapsed))

                                            c_eval_chop = df_ind_base.iloc[-1]

                                            c_rsi_1m = float(c_eval_chop.get("rsi_1m") or c_eval_chop.get("rsi") or 50.0)

                                            c_rsi_5m = float(c_eval_chop.get("rsi_5m") or c_eval_chop.get("rsi") or 50.0)

                                            c_bbu = float(c_eval_chop.get("bb_upper") or (c_close_top * 1.002))

                                            c_bbl = float(c_eval_chop.get("bb_lower") or (c_close_top * 0.998))

                                            c_bbm = float(c_eval_chop.get("bb_middle") or c_close_top)

                                            chop_setup = evaluate_chop_trade(

                                                asset=self.asset,

                                                spot_price=c_close_top,

                                                strike_price=strike,

                                                kalshi_yes_ask=float(yes_ask or 0.50),

                                                kalshi_no_ask=float(no_ask or 0.50),

                                                kalshi_yes_bid=float(yes_bid or 0.48),

                                                kalshi_no_bid=float(no_bid or 0.48),

                                                rsi_1m=c_rsi_1m,

                                                rsi_5m=c_rsi_5m,

                                                bb_upper_1m=c_bbu,

                                                bb_lower_1m=c_bbl,

                                                bb_middle_1m=c_bbm,

                                                seconds_to_expiry=sec_left,

                                            )

                                            if chop_setup:

                                                gemini_authoritative = True

                                                direction = chop_setup["side"]

                                                conf = float(chop_setup["confidence"])

                                                forecast = dict(forecast)

                                                forecast["direction"] = direction

                                                forecast["probability_percent"] = conf

                                                forecast["predicted_probability"] = (conf / 100.0) if direction == "YES" else ((100.0 - conf) / 100.0)

                                                forecast["model"] = f"chop_engine:{chop_setup.get('strategy', 'FADE')}"

                                                g_model = forecast["model"]

                                                forecast["is_chop_trade"] = True

                                                forecast["chop_take_profit_cents"] = float(user.get("chop_take_profit_cents", 12.0) or 12.0)

                                                forecast["catalysts"] = [f"Chop Engine: {chop_setup['reason']}"] + list(forecast.get("catalysts") or [])

                                                logger.info(

                                                    f"[SaaS Multitenant] 🧊 Specialized Chop Engine Triggered for {user.get('username')} "

                                                    f"on {current_interval_id}: {direction} @ ${chop_setup['target_price']:.2f} ({chop_setup['strategy']})"

                                                )

                                                g_dir = direction

                                        except Exception as e:

                                            logger.warning(f"[SaaS Multitenant] Chop evaluation error for {user.get('username')}: {e}")

                                    if _shadow_only(self.asset, user) and g_dir in ("YES", "NO"):
                                        logger.info(f"[ShadowOnly] ignoring non-Shadow pick {g_dir} ({g_model}) on {current_interval_id}; asking Shadow AI")
                                        g_dir = "PASS"
                                    if g_dir not in ("YES", "NO"):
                                        if _is_shadow_ai_exec or is_eit_family:
                                            from backend.btc.shadow_ai_engine import evaluate_shadow_ai, resolve_shadow_ai_eit

                                            # If not in EIT, check if Shadow AI momentum core has a natural prime setup
                                            _sh_eval = evaluate_shadow_ai(self.asset, user_id=user.get("id", 7))
                                            if _is_shadow_ai_exec and not is_eit_family and _sh_eval and _sh_eval.get("direction") in ("YES", "NO"):
                                                g_dir = _sh_eval["direction"]
                                                g_conf = float(_sh_eval.get("confidence", 68.0) or 68.0)
                                                g_reason = _sh_eval.get("reason", "Shadow AI Momentum Core")
                                                gemini_decision["tier"] = 1 if _sh_eval.get("is_prime_setup") else 2
                                                gemini_decision["playbook"] = "SHADOW_AI"
                                                gemini_decision["model"] = "Shadow_AI"
                                                g_model = "Shadow_AI"
                                                direction = g_dir
                                                conf = g_conf
                                                forecast = dict(forecast)
                                                forecast["direction"] = g_dir
                                                forecast["model"] = "Shadow_AI"
                                                forecast["playbook"] = "SHADOW_AI"
                                                forecast["catalysts"] = _sh_eval.get("catalysts") or [g_reason]
                                                if _sh_eval.get("chart_vision"):
                                                    forecast["chart_vision"] = _sh_eval["chart_vision"]
                                                gemini_authoritative = True
                                                logger.info(
                                                    f"[SaaS Multitenant] ⚡ Shadow AI Prime Setup Activated on {current_interval_id} "
                                                    f"for {user.get('username')}: {g_dir} @ {g_conf:.1f}% ({g_reason})"
                                                )
                                            elif is_eit_family:
                                                _sh_res = resolve_shadow_ai_eit(
                                                    asset=self.asset,
                                                    spot=c_close_top,
                                                    strike=strike,
                                                    sec_elapsed=sec_elapsed,
                                                    df_ind=df_ind_base,
                                                    yes_ask=float(yes_ask or 0.0),
                                                    no_ask=float(no_ask or 0.0),
                                                    yes_bid=float(yes_bid or 0.0),
                                                    no_bid=float(no_bid or 0.0),
                                                    shadow_decision=_sh_eval or gemini_decision,
                                                )
                                                g_dir = _sh_res["direction"]
                                                g_conf = _sh_res["confidence"]
                                                g_reason = _sh_res["reason"]
                                                gemini_decision["tier"] = _sh_res.get("tier", 2)
                                                gemini_decision["playbook"] = "SHADOW_AI"
                                                gemini_decision["model"] = "Shadow_AI"
                                                g_model = "Shadow_AI"
                                                direction = g_dir
                                                conf = g_conf
                                                forecast = dict(forecast)
                                                forecast["direction"] = g_dir
                                                forecast["model"] = "Shadow_AI"
                                                forecast["playbook"] = "SHADOW_AI"
                                                forecast["catalysts"] = _sh_res.get("catalysts", [])
                                                if _sh_res.get("chart_vision"):
                                                    forecast["chart_vision"] = _sh_res["chart_vision"]
                                                if _sh_res.get("is_eit_trade"):
                                                    forecast["is_eit_trade"] = True
                                                if _sh_res.get("is_chop_trade"):
                                                    forecast["is_chop_trade"] = True
                                                if _sh_res.get("agent_override"):
                                                    forecast["agent_override"] = True
                                                gemini_authoritative = True
                                            else:
                                                g_dir = "PASS"
                                                g_reason = (_sh_eval or {}).get("reason", g_reason)
                                            _shadow_side = g_dir if g_dir in ("YES", "NO") else None

                                            # Post-EIT / Post-ShadowAI Gate: Never let EIT or ShadowAI fallback bypass Empirical15M v2.1 (+2¢ EV, side alignment), M4/M10 A+ guard, Anti-Fade P15, or 1H Macro Trend Veto
                                            if g_dir in ("YES", "NO") and not (is_one_shot or is_test_market) and ('_emp_res' in locals() and isinstance(_emp_res, dict)):
                                                if sec_elapsed >= 300 and bool((_emp_res.get("confluence") or {}).get("p15_opp_body_confirmed", False)) and "P15 Mean-Reversion" not in str(g_reason or ""):
                                                    logger.info(
                                                        f"[SaaS Multitenant] 🛡️ Post-EIT Anti-Fade P15H/L Guard blocked {user.get('username')} {self.asset} {g_dir}: "
                                                        f"opposite P15 boundary already confirmed by closed 1m body after M5. Standing down."
                                                    )
                                                    if not _nb_bypass("L2405 Post-EIT Anti-Fade P15H/L Guard blocked"): return
                                                if _is_extended_a_plus_window and not (_emp_is_a_plus if '_emp_is_a_plus' in locals() else (_emp_p_true >= 75.0 and _emp_edge >= 4.0 and (0.35 <= _emp_ask <= 0.68))):
                                                    logger.debug(
                                                        f"[SaaS Multitenant] 🛡️ Post-EIT M4/M10 A+ Window Gate blocked {user.get('username')} {self.asset} {g_dir}: "
                                                        f"sec={sec_elapsed:.0f}s requires P>=75% & edge>=+4¢ (got P={_emp_p_true:.1f}%, edge={_emp_edge:+.1f}¢)."
                                                    )
                                                    if not _nb_bypass("L2411 Post-EIT M4/M10 A+ Window Gate blocked"): return
                                                _exh_act_pe, _exh_side_pe, _exh_ask_pe = _resolve_1h_exhaustion(g_dir, _emp_roc60, _emp_roc15, yes_ask, no_ask, asset=self.asset)
                                                if _exh_act_pe == "FLIP":
                                                    logger.info(
                                                        f"[SaaS Multitenant] 🔄 Post-EIT 1H Exhaustion Reversal Flip for {user.get('username')} {self.asset}: "
                                                        f"{g_dir} -> {_exh_side_pe} @ ${_exh_ask_pe:.2f} (1H ROC={_emp_roc60:+.2f}%, 15m={_emp_roc15:+.2f}%)."
                                                    )
                                                    g_dir = _exh_side_pe
                                                    direction = _exh_side_pe
                                                elif _exh_act_pe == "BLOCK":
                                                    logger.info(
                                                        f"[SaaS Multitenant] 🛡️ Post-EIT 1H Exhaustion Guard blocked {user.get('username')} {self.asset} {g_dir}: "
                                                        f"1H ROC={_emp_roc60:+.2f}% (15m={_emp_roc15:+.2f}%). Standing down."
                                                    )
                                                    if not _nb_bypass("L2425 Post-EIT 1H Exhaustion Guard blocked"): return
                                                if g_dir != _emp_side and _emp_p_true >= 65.0:
                                                    logger.info(
                                                        f"[SaaS Multitenant] 🛡️ Post-EIT Empirical15M v2.1 Side Conflict blocked {user.get('username')} {self.asset}: "
                                                        f"EIT/Shadow={g_dir} vs Empirical={_emp_side} (P={_emp_p_true:.1f}% >= 65.0%, edge={_emp_edge:+.1f}¢). Standing down."
                                                    )
                                                    if not _nb_bypass("L2431 Post-EIT Empirical15M v2.1 Side Conflict blocked"): return
                                                if False and _emp_edge < 2.0:
                                                    logger.info(
                                                        f"[SaaS Multitenant] 🛡️ Post-EIT Empirical15M v2.1 Edge Gate blocked {user.get('username')} {self.asset} {g_dir}: "
                                                        f"P_true={_emp_p_true:.1f}% vs Ask={_emp_ask*100:.0f}¢ (edge={_emp_edge:+.1f}¢ < +2.0¢ min). Standing down."
                                                    )
                                                    return
                                                logger.info(
                                                    f"[SaaS Multitenant] ✅ Post-EIT Empirical15M v2.1 Edge Confirmed on {self.asset} {g_dir}: "
                                                    f"P_true={_emp_p_true:.1f}%, edge={_emp_edge:+.1f}¢"
                                                )

                                        _is_ai_pass = (
                                            g_dir not in ("YES", "NO")
                                            and not is_auto_force
                                            and (
                                                _is_shadow_ai_exec
                                                or (
                                                    not is_eit_family
                                                    and (
                                                        is_pure_ai
                                                        or _user_allow_pass
                                                        or str(gemini_decision.get("playbook", "")) in ("QWEN_QLORA_GATE", "SWARM_DESK")
                                                        or any(k in g_model.lower() for k in ("qwen", "shadow_ai", "swarm"))
                                                    )
                                                )
                                            )
                                        )

                                        if _is_ai_pass:
                                            # Chop Mean-Reversion (BTC): ADX < 20 + P15H/P15L extreme + RSI >= 68 / <= 32 inside [$0.50, $0.68]
                                            _chop_promoted = False
                                            try:
                                                if self.asset.upper() == "BTC" and 120.0 <= float(sec_elapsed or 0.0) <= 660.0 and df_ind_base is not None and not getattr(df_ind_base, "empty", True):
                                                    _c_adx = float(df_ind_base["adx"].iloc[-1]) if "adx" in df_ind_base.columns else 99.0
                                                    _c_rsi = float(df_ind_base["rsi"].iloc[-1]) if "rsi" in df_ind_base.columns else 50.0
                                                    _c_p15 = str((_emp_conf_d.get("p15_status") if ("_emp_conf_d" in locals() and isinstance(_emp_conf_d, dict)) else None) or (forecast or {}).get("p15_status") or "").upper()
                                                    _c_touch = str((_emp_conf_d.get("p15_last_touch") if ("_emp_conf_d" in locals() and isinstance(_emp_conf_d, dict)) else None) or (forecast or {}).get("p15_last_touch") or "").upper()
                                                    _c_yes = (float(yes_ask) / 100.0) if float(yes_ask or 0.0) > 1.0 else float(yes_ask or 0.0)
                                                    _c_no = (float(no_ask) / 100.0) if float(no_ask or 0.0) > 1.0 else float(no_ask or 0.0)
                                                    _chop_side = None
                                                    if ("P15H" in _c_p15 or _c_touch == "P15H") and _c_rsi >= 68.0 and 0.39 <= _c_no <= 0.68 and _c_adx < 20.0:
                                                        _chop_side = "NO"
                                                    elif ("P15L" in _c_p15 or _c_touch == "P15L") and _c_rsi <= 32.0 and 0.39 <= _c_yes <= 0.68 and _c_adx < 20.0:
                                                        _chop_side = "YES"
                                                    if _chop_side:
                                                        g_dir = _chop_side
                                                        direction = _chop_side
                                                        g_conf = 68.0
                                                        conf = 68.0
                                                        g_reason = f"Chop Mean-Reversion ({_c_touch or _c_p15}, ADX={_c_adx:.1f}, RSI={_c_rsi:.1f})"
                                                        _chop_promoted = True
                                                        logger.info(
                                                            f"[SaaS Multitenant] 🔄 CHOP MEAN-REVERSION promoted for {user.get('username')} on {current_interval_id}: "
                                                            f"{_chop_side} @ ${_c_no if _chop_side == 'NO' else _c_yes:.2f} (ADX={_c_adx:.1f}, RSI={_c_rsi:.1f})"
                                                        )
                                            except Exception as _chop_err:
                                                logger.debug(f"[SaaS Multitenant] Chop Mean-Reversion check skipped: {_chop_err}")
                                            if not _chop_promoted:
                                                logger.info(
                                                    f"[SaaS Multitenant] 🛡️ User {user.get('username')} honoring AI/Swarm PASS verdict on {current_interval_id}: {g_reason}"
                                                )
                                                if not _nb_bypass("L2493 User  honoring AI/Swarm PASS verdict o"): return

                                        if not _is_shadow_ai_exec and g_dir not in ("YES", "NO"):
                                            from backend.btc.gemini_15m_gate import resolve_5_tier_authority

                                            _t_res = resolve_5_tier_authority(forecast or {}, spot=c_close_top, strike=strike, sec_elapsed=sec_elapsed, df_ind=df_ind_base)

                                            g_dir = _t_res["direction"]
                                            g_conf = _t_res["confidence"]
                                            g_reason = _t_res["reason"]
                                            gemini_decision["tier"] = _t_res["tier"]
                                            g_model = str(_t_res.get("model") or "singularity-5-tier-tree")
                                            direction = g_dir
                                            conf = g_conf
                                            forecast = dict(forecast)
                                            forecast["direction"] = g_dir

                                            forecast["model"] = g_model

                                elif g_dir in ("YES", "NO"):

                                    gemini_authoritative = True

                                    direction = g_dir

                                    conf = g_conf

                                    forecast = dict(forecast)

                                    forecast["direction"] = g_dir

                                    forecast["model"] = g_model
                                    if gemini_decision.get("agent_override"):
                                        forecast["agent_override"] = True
                                    if gemini_decision.get("playbook"):
                                        forecast["playbook"] = str(gemini_decision.get("playbook"))

                                    forecast["probability_percent"] = g_conf

                                    forecast["predicted_probability"] = (

                                        (g_conf / 100.0) if g_dir == "YES" else ((100.0 - g_conf) / 100.0)

                                    )

                                    if not (_is_shadow_ai_exec or is_eit_family) or not forecast.get("catalysts"):
                                        from backend.btc.gemini_15m_gate import format_singularity_5_tier_catalysts
                                        _singularity_cats = gemini_decision.get("singularity_catalysts") or format_singularity_5_tier_catalysts(
                                            spot=c_close_top, strike=strike, sec_elapsed=sec_elapsed, df_ind=df_ind_base, active_m=active_m, asset=self.asset
                                        )
                                        forecast["catalysts"] = [
                                            f"Singularity Head Trader ({g_model}): {g_dir} ({g_conf:.0f}%) — {g_reason}"
                                        ] + list(_singularity_cats)

                                    _gd_unanimous = gemini_decision.get("is_unanimous")

                                    if _gd_unanimous is None and isinstance(gemini_decision.get("consensus"), dict):

                                        _gd_unanimous = gemini_decision["consensus"].get("is_unanimous")

                                    if _gd_unanimous is not None:

                                        is_unanimous = bool(_gd_unanimous)

                                        forecast["is_unanimous"] = is_unanimous

                                    # Calculate Singularity Tier dynamic Kelly scaling factor

                                    _t_num = int(gemini_decision.get("tier") or 3)

                                    _t_mults = {1: 1.0, 2: 0.75, 3: 0.60, 4: 0.45, 5: 0.35}

                                    _t_scale = _t_mults.get(_t_num, 0.50)

                                    forecast["dynamic_sizing_factor"] = _t_scale

                                    forecast["tier"] = _t_num

                                    forecast["conviction_grade"] = f"GRADE A SETUP [TIER {_t_num}]"

                                    logger.info(

                                        f"[SaaS Multitenant] 🧠 Gemini Master Decision for {user.get('username')} "

                                        f"on {current_interval_id}: {g_dir} @ {g_conf:.1f}% — {g_reason} [model={g_model}]"

                                    )

                                    # ── STRICT CONVICTION FLOOR GATE (>= 65%) ──
                                    # Fading 50-59% coin-flips dramatically improves true settlement accuracy.
                                    if g_conf < 65.0 and not is_one_shot:
                                        logger.warning(
                                            f"[SaaS Multitenant] 🛑 CONVICTION FLOOR VETO: User {user.get('username')} "
                                            f"on {current_interval_id}: {g_dir} conviction {g_conf:.1f}% < 65.0% threshold. "
                                            f"Skipping coin-flip entry to protect settlement win rate."
                                        )
                                        if not _nb_bypass("L2589 CONVICTION FLOOR VETO: User"): return

                                elif is_eit_family and g_dir not in ("YES", "NO") and not (
                                    str(gemini_decision.get("playbook", "")) == "QWEN_QLORA_GATE"
                                    or ("qwen" in g_model.lower())
                                    or ("shadow_ai" in g_model.lower())
                                ):

                                    # Institutional tie-breaker: Gemini Vision wicks first, then spot cushion, then orderbook

                                    c_info = (gemini_decision.get("council") or {}).get("claude", {})

                                    c_dir_active = str(c_info.get("direction", "")).upper()

                                    c_conf_active = float(c_info.get("confidence", 50.0) or 50.0)

                                    if c_dir_active in ("YES", "NO"):

                                        _fallback_dir = c_dir_active

                                        _fallback_conf = max(58.0, c_conf_active)

                                        _fallback_src = f"Singularity Head Trader ({_fallback_conf:.0f}%)"

                                    else:

                                        c_sum = (df_ind_base.iloc[-1] if df_ind_base is not None and len(df_ind_base) > 0 else {})

                                        c_open = float(c_sum.get("open") or c_close_top)

                                        c_high = float(c_sum.get("high") or c_close_top)

                                        c_low = float(c_sum.get("low") or c_close_top)

                                        c_range = max(1.0, c_high - c_low)

                                        c_up_wick = (c_high - max(c_open, c_close_top)) / c_range

                                        c_dn_wick = (min(c_open, c_close_top) - c_low) / c_range

                                        _c_e9 = float(c_sum.get("ema_9", c_close_top) or c_close_top)

                                        _c_e21 = float(c_sum.get("ema_21", c_close_top) or c_close_top)

                                        _c_vwap = float(c_sum.get("vwap", 0.0) or 0.0)

                                        _c_rsi = float(c_sum.get("rsi", 50.0) or 50.0)

                                        _is_macro_bull = (_c_e9 > _c_e21 and _c_e21 > 0) and (_c_vwap == 0.0 or c_close_top >= _c_vwap)

                                        _is_macro_bear = (_c_e9 < _c_e21 and _c_e21 > 0) and (_c_vwap == 0.0 or c_close_top <= _c_vwap)

                                        # ?? CRITICAL: COMPRESSION DEADZONE BREAKDOWN CONTINUATION GUARD ??

                                        # When spot is trapped below strike within compression zone (for BTC)

                                        # and CVD is negative (aggressive selling pressure), NEVER bet on an unconfirmed wick bounce!

                                        # Always default to NO (momentum breakdown continuation).

                                        comp_zone = 60.0

                                        delta_to_strike = c_close_top - strike

                                        _c_cvd = float(c_sum.get("cvd_value", 0.0) or 0.0)

                                        if delta_to_strike < 0 and abs(delta_to_strike) <= comp_zone and _c_cvd < 0:

                                            _fallback_dir = "NO"

                                            _fallback_src = f"Compression Deadzone Breakdown (Spot - < Strike, CVD {_c_cvd:.0f} negative)"

                                            _fallback_conf = 72.0

                                        elif delta_to_strike > 0 and abs(delta_to_strike) <= comp_zone and _c_cvd > 0:

                                            _fallback_dir = "YES"

                                            _fallback_src = f"Compression Deadzone Expansion (Spot + > Strike, CVD {_c_cvd:.0f} positive)"

                                            _fallback_conf = 72.0

                                        elif c_up_wick >= 0.45 and c_dn_wick < 0.40:

                                            _fallback_dir = "NO"

                                            _fallback_src = f"Gemini Vision wick fade (upper wick {c_up_wick*100:.0f}%)"

                                            _fallback_conf = 62.0

                                        elif c_dn_wick >= 0.45 and c_up_wick < 0.40 and (_c_cvd >= 0 or delta_to_strike > 0):

                                            _fallback_dir = "YES"

                                            _fallback_src = f"Gemini Vision wick bounce (lower wick {c_dn_wick*100:.0f}%)"

                                            _fallback_conf = 62.0

                                        elif _is_macro_bull and _c_rsi < 72.0:

                                            _fallback_dir = "YES"

                                            _fallback_src = f"Bullish Trend Continuation (EMA9 > EMA21, Spot > VWAP)"

                                            _fallback_conf = 68.0

                                        elif _is_macro_bear and _c_rsi > 28.0:

                                            _fallback_dir = "NO"

                                            _fallback_src = f"Bearish Trend Continuation (EMA9 < EMA21, Spot < VWAP)"

                                            _fallback_conf = 68.0

                                        elif c_close_top >= strike:

                                            _fallback_dir = "YES"

                                            _fallback_src = f"Structural delta cushion (+${c_close_top - strike:.1f})"

                                            _fallback_conf = 58.0

                                        else:

                                            _fallback_dir = "NO"

                                            _fallback_src = f"Structural delta cushion (-${strike - c_close_top:.1f})"

                                            _fallback_conf = 58.0

                                    gemini_authoritative = True

                                    direction = _fallback_dir

                                    conf = _fallback_conf

                                    forecast = dict(forecast)

                                    forecast["direction"] = _fallback_dir

                                    forecast["model"] = "singularity-eit-fallback"

                                    forecast["probability_percent"] = _fallback_conf

                                    forecast["predicted_probability"] = (

                                        (_fallback_conf / 100.0) if _fallback_dir == "YES" else ((100.0 - _fallback_conf) / 100.0)

                                    )

                                    from backend.btc.gemini_15m_gate import format_singularity_5_tier_catalysts
                                    _singularity_cats = format_singularity_5_tier_catalysts(
                                        spot=c_close_top, strike=strike, sec_elapsed=sec_elapsed, df_ind=df_ind_base, active_m=active_m, asset=self.asset
                                    )
                                    forecast["catalysts"] = [
                                        f"Singularity Head Trader: {_fallback_dir} ({_fallback_conf:.0f}%) — {_fallback_src}"
                                    ] + list(_singularity_cats)

                                    logger.info(

                                        f"[SaaS Multitenant] 🎯 Every-Interval forced resolution for {user.get('username')} "

                                        f"on {current_interval_id}: {_fallback_dir} @ {_fallback_conf:.1f}% ({_fallback_src})"

                                    )

                        # ── DEDICATED SHADOW AI REGIME ROUTER (SHADOW_SNIPER / SHADOW_SURFER) ──
                        if _is_shadow_ai_exec:
                            _sh_reason_str = str((g_reason if 'g_reason' in locals() else "") or forecast.get("reason") or "")
                            _is_sh_mr = "P15 Mean-Reversion" in _sh_reason_str
                            _sh_adx = float((_dyn_adx if '_dyn_adx' in locals() and _dyn_adx is not None else 0.0) or 0.0)
                            _sh_rvol = float(((_emp_conf_d.get("rvol") or _emp_conf_d.get("rvol_5m")) if '_emp_conf_d' in locals() and isinstance(_emp_conf_d, dict) else 1.0) or 1.0)
                            if not _is_sh_mr and (_sh_adx >= 24.0 or _sh_rvol >= 1.3):
                                eff_style = "SHADOW_SURFER"
                            else:
                                eff_style = "SHADOW_SNIPER"
                            logger.info(
                                f"[SaaS Multitenant] 🎯 Shadow AI Regime for {user.get('username')} on {self.asset}: "
                                f"Routed to {eff_style} (MR={_is_sh_mr}, ADX={_sh_adx:.1f}, RVOL={_sh_rvol:.2f}x)"
                            )

                        min_conf = 60.0
                        _is_swarm_model = bool(forecast.get("agent_override")) or ("swarm" in str(forecast.get("model", "")).lower())

                        if eff_style == "MOMENTUM_SURFER" and not is_user_rl:

                            if sec_left < 240 and not (is_auto_force or is_ignore_pass_tech or is_one_shot or is_eit_family or _is_swarm_model):

                                # Time Decay block (unless force trade is active)

                                if not _nb_bypass("L2779 Shadow AI Regime for  on"): return

                            # Opening window is 65s-150s (first 85s after 65s confirmation delay)

                            min_conf = 60.0 if sec_elapsed <= 150 else 72.0

                            conf = max(conf, 100.0 - conf)

                            if conf < min_conf and not (is_auto_force or is_ignore_pass_tech or is_one_shot or is_eit_family or _is_swarm_model):

                                if not _nb_bypass("L2789 min confidence floor"): return

                        elif eff_style == "PREDICTION":

                            # Wait up to 1m 30s (90s) from interval open so it does not enter blindly

                            if sec_elapsed < 90 and not (is_auto_force or is_ignore_pass_tech or is_one_shot or is_eit_family or _is_swarm_model):

                                logger.debug(f"[SaaS Broadcast] User {user.get('username')} PREDICTION waiting for 1m 30s open (sec_elapsed={sec_elapsed:.0f}s < 90s)")

                                return  # Dec 15: 2-minute opening wait kept in no-blocks mode

                            if sec_left < 15:

                                return

                            actual_win_conf = max(conf, 100.0 - conf)

                            if actual_win_conf < 58.0 and not (is_auto_force or is_ignore_pass_tech or is_one_shot or is_eit_family):

                                logger.debug(f"[SaaS Broadcast] User {user.get('username')} PREDICTION skipped: conf {actual_win_conf:.1f}% < 58.0%")

                                if not _nb_bypass("L2811 User  PREDICTION skipped: conf"): return

                        dir_clean = str(direction).upper().strip()

                        if dir_clean in ["ABOVE", "UP", "YES", "BUY YES", "BID YES", "STRONG BULLISH (UP)", "BULLISH (UP)"]:

                            side = "yes"

                        elif dir_clean in ["BELOW", "DOWN", "NO", "BUY NO", "BID NO", "STRONG BEARISH (DOWN)", "BEARISH (DOWN)"]:

                            side = "no"

                        else:

                            side = None

                        # AI Head Trader & Council predictions are authoritative and must NEVER be inverted.

                        is_ai_mandated = gemini_authoritative or is_gemini_style or float(conf or 0) >= 65.0 or bool(forecast.get("is_gemini_lead"))

                        # ── HARD RSI OVERSOLD / OVERBOUGHT MEAN-REVERSION GUARD ──

                        # Applies unconditionally across all trading modes, styles, and Gemini reasoning.

                        # Blocks NO entries when 15m RSI <= 32 (deep oversold) unless CVD confirms negative

                        # volume AND spot is already below target strike. Mirror for YES with RSI >= 68.

                        _ms_raw = forecast.get("raw_features", {}) if isinstance(forecast, dict) else {}

                        if not isinstance(_ms_raw, dict):

                            _ms_raw = {}

                        if not _ms_raw and c_eval_top is not None:

                            try:

                                _ms_raw = {

                                    "rsi": float(c_eval_top.get("rsi", 50.0) or 50.0),

                                    "cvd_value": float(c_eval_top.get("cvd_value", 0.0) or 0.0),

                                }

                            except Exception:

                                _ms_raw = {}

                        _cur_spot = float(c_eval_top["close"]) if (c_eval_top is not None and "close" in c_eval_top) else float(strike)

                        _cur_tgt = float(strike)

                        _guard_block = _rsi_mean_reversion_guard(side, _ms_raw, _cur_spot, _cur_tgt)

                        if _guard_block:

                            if is_ai_mandated:

                                logger.info(f"[SaaS Multitenant] 🎯 AI Mandated: Preserving {side.upper()} without RSI mean-reversion flip for {user.get('username')} on {current_interval_id}")

                            elif is_pure_ai:
                                logger.info(f"[SaaS Multitenant] 🧠 Pure AI Execution: Preserving {side.upper()} without RSI mean-reversion flip for {user.get('username')} on {current_interval_id}")
                            elif is_gemini_every_interval and not _is_decision_model:

                                # Every-Interval Mandate: Never pass/block. Flip to align with mean reversion!

                                _old_side = side.upper()

                                side = "yes" if _old_side == "NO" else "no"

                                direction = side.upper()

                                forecast = dict(forecast)

                                forecast["direction"] = direction

                                logger.info(f"[SaaS Multitenant] 🔄 Every-Interval RSI Mean-Reversion Flip: {_old_side} -> {direction} for {user.get('username')} on {current_interval_id} ({_guard_block})")

                            else:

                                logger.info(f"[SaaS Broadcast] {_guard_block} — trade blocked for {user.get('username')} on {current_interval_id}")

                                if not _nb_bypass("L2895 _guard_block} — trade blocked for  on"): return

                        consume_one_shot = bool(is_one_shot and side in ("yes", "no"))

                        # Check if the analyzer issued an explicit safety veto

                        # NOTE: When Gemini Head Trader is authoritative, legacy ML Veto is strictly bypassed to let Gemini's higher edge drive trades!

                        cats_joined = " ".join(str(c) for c in (forecast.get("catalysts") or []))

                        veto_list = [

                            "Trend Alignment Block",

                            "Sniper Counter-Strike Block",

                            "Momentum Surfer Counter-Strike Block",

                            "Sniper Longshot Block",

                            "Momentum Surfer Longshot Block",

                            "AMBUSH Longshot Block",

                            "Prediction Longshot Block",

                            "Chop Corridor Block",

                            "Capital Guard active",

                            "Dead zone filter",

                            "STRIKE PIN",

                            "No technical chart setup fired",

                            "Model edge too weak",

                            "Loss Guard Veto",

                            "PASS (LOSS GUARD)",

                        ]

                        if not gemini_authoritative:

                            veto_list.append("ML Veto")

                        has_hard_safety_veto = any(v in cats_joined for v in veto_list)

                        # Check user override preferences if market evaluation resulted in PASS

                        if not side:

                            if eff_style == "CAPITAL_GUARD" and not (is_one_shot or is_eit_family or gemini_authoritative or is_pure_ai):

                                logger.info(f"[SaaS Broadcast] User {user.get('username')} skipping: CAPITAL GUARD strictly blocks trades in zero-edge chop.")

                                if not _nb_bypass("L2953 User  skipping: CAPITAL GUARD strictly"): return

                            if has_hard_safety_veto and not (is_one_shot or is_auto_force or is_eit_family or gemini_authoritative or is_pure_ai):

                                logger.info(f"[SaaS Broadcast] User {user.get('username')} skipping: Explicit safety veto active in catalysts ({cats_joined[:80]}).")

                                if not _nb_bypass("L2959 User  skipping: Explicit safety veto a"): return

                            if is_auto_force or is_one_shot or is_eit_family:

                                raw_ml_prob = float(forecast.get("ml_prob", 0.50))

                                if raw_ml_prob > 0.50:

                                    side = "yes"

                                    conf = max(51.0, raw_ml_prob * 100.0)

                                elif raw_ml_prob < 0.50:

                                    side = "no"

                                    conf = max(51.0, (1.0 - raw_ml_prob) * 100.0)

                                else:

                                    pg_dir = str(forecast.get("pre_gate_direction", "")).upper()

                                    if pg_dir in ["ABOVE", "YES"]:

                                        side = "yes"

                                        conf = float(forecast.get("pre_gate_prob", 51.0))

                                    elif pg_dir in ["BELOW", "NO"]:

                                        side = "no"

                                        conf = float(forecast.get("pre_gate_prob", 51.0))

                                    else:

                                        # Extreme fallback: look at physical chart trend and short-term momentum

                                        c_eval = df_ind_target.iloc[-1]

                                        c_close = float(c_eval["close"])

                                        ema_9 = float(c_eval.get("ema_9", c_close))

                                        ema_21 = float(c_eval.get("ema_21", c_close))

                                        trend = str(c_eval.get("trend_1h", "FLAT")).upper()

                                        if trend in ["UP", "BULLISH"] or (ema_9 > ema_21 and ema_21 > 0):

                                            side = "yes"

                                        elif trend in ["DOWN", "BEARISH"] or (ema_9 < ema_21 and ema_21 > 0):

                                            side = "no"

                                        else:

                                            side = None  # Blocked by 60% conviction filter (Fix 5)

                                        conf = 51.0

                                # The 1-shot is used up just before the order, once every check has passed

                                consume_one_shot = bool(is_one_shot and side)

                            elif is_ignore_pass_tech:

                                pg_dir = str(forecast.get("pre_gate_direction", "")).upper()

                                if pg_dir in ["ABOVE", "YES"]:

                                    side = "yes"

                                    conf = float(forecast.get("pre_gate_prob", 60.0))

                                elif pg_dir in ["BELOW", "NO"]:

                                    side = "no"

                                    conf = float(forecast.get("pre_gate_prob", 60.0))

                                else:

                                    raw_ml_prob = float(forecast.get("ml_prob", 0.50))

                                    if raw_ml_prob > 0.50:

                                        side = "yes"

                                        conf = max(55.0, raw_ml_prob * 100.0)

                                    elif raw_ml_prob < 0.50:

                                        side = "no"

                                        conf = max(55.0, (1.0 - raw_ml_prob) * 100.0)

                                    else:

                                        c_eval = df_ind_target.iloc[-1]

                                        c_close = float(c_eval["close"])

                                        ema_9 = float(c_eval.get("ema_9", c_close))

                                        ema_21 = float(c_eval.get("ema_21", c_close))

                                        trend = str(c_eval.get("trend_1h", "FLAT")).upper()

                                        if trend in ["UP", "BULLISH"] or (ema_9 > ema_21 and ema_21 > 0):

                                            side = "yes"

                                        elif trend in ["DOWN", "BEARISH"] or (ema_9 < ema_21 and ema_21 > 0):

                                            side = "no"

                                        else:

                                            side = None  # Blocked by 60% conviction filter (Fix 5)

                                        conf = 55.0

                        if not side:

                            logger.info(f"[SaaS Broadcast] User {user.get('username')} skipping: direction is {direction} (conf: {conf}%)")

                            return


                        # Deterministic Programmatic Guard: Contested Brownian Pin Zone (Asset-Scaled!)
                        _is_swarm_pin_exempt = bool(forecast.get("agent_override")) or str(forecast.get("playbook", "")) in ("SWARM_DESK", "SHADOW_AI")
                        if ENABLE_BROWNIAN_PIN_VETO and not is_one_shot and not _is_swarm_pin_exempt:
                            _cur_spot_dist = abs(float(c_close_top) - float(strike))
                            _asset_pin = str(self.asset).upper()
                            _cur_eval = df_ind_target.iloc[-1] if df_ind_target is not None and len(df_ind_target) > 0 else {}
                            _pin_atr = float(_cur_eval.get("atr", max(strike * 0.0015, 1e-4)) or max(strike * 0.0015, 1e-4))
                            _pin_thresh = max(40.0 if _asset_pin == "BTC" else (0.30), 0.15 * _pin_atr)
                            # When under 600s (10m left) and spot is within pin zone, forbid unless conviction >= 80%
                            if _cur_spot_dist < _pin_thresh and sec_left < 600 and float(conf or 0.0) < 80.0:
                                logger.warning(
                                    f"[SaaS Multitenant] 🛡️ PIN-RISK CUSHION VETO on {current_interval_id} for user {user.get('username')}: "
                                    f"Contested {_asset_pin} cushion ${_cur_spot_dist:.2f} < ${_pin_thresh:.2f} with {sec_left}s remaining and sub-80% conviction ({conf:.1f}%). Trade aborted."
                                )
                                if not _nb_bypass("L3104 PIN-RISK CUSHION VETO on  for user"): return

                        # Hard Directional Veto Enforcement:

                        # If the technical analyzer issued an explicit directional veto ("Blocked BELOW (NO)" or "Blocked ABOVE (YES)"),

                        # that specific direction is strictly forbidden, regardless of model confidence or force mode.

                        if side == "no" and "Blocked BELOW (NO)" in cats_joined and not (is_auto_force or is_one_shot):

                            _c_eval_pre = df_ind_base.iloc[-1]

                            _rsi_pre = float(_ms_raw.get("rsi", _c_eval_pre.get("rsi", 50.0)) or 50.0)

                            _cvd_div_pre = float(_ms_raw.get("cvd_divergence", 0.0) or 0.0)

                            _cvd_val_pre = float(_ms_raw.get("cvd_value", _ms_raw.get("cvd", 0.0)) or 0.0)

                            _is_cvd_neg_pre = (_cvd_div_pre < -2.0 or _cvd_val_pre < 0.0)

                            if _rsi_pre > 64.0 and _is_cvd_neg_pre:

                                logger.info(f"[SaaS Multitenant] 🛡️ Retained BID NO on Overbought CVD Divergence (RSI={_rsi_pre:.1f}, CVD neg) despite Trend Alignment Block for {user.get('username')}.")

                            elif is_ai_mandated:

                                logger.info(f"[SaaS Multitenant] 🎯 AI Mandated: Honoring pure NO despite Trend Alignment Block for {user.get('username')}.")

                            elif is_gemini_every_interval and not _is_decision_model:

                                logger.info(f"[SaaS Multitenant] 🔄 Every-Interval Trend Alignment: Flipped Blocked BELOW (NO) -> YES for {user.get('username')}.")

                                side = "yes"

                                direction = "YES"

                                conf = 68.0

                            else:

                                logger.warning(

                                    f"[SaaS Multitenant] 🛑 User {user.get('username')} trade blocked: "

                                    f"Explicit Trend Alignment Block against NO ({cats_joined[:90]})."

                                )

                                if not _nb_bypass("L3152 User  trade blocked"): return

                        if side == "yes" and "Blocked ABOVE (YES)" in cats_joined and not (is_auto_force or is_one_shot):

                            if is_ai_mandated:

                                logger.info(f"[SaaS Multitenant] 🎯 AI Mandated: Honoring pure YES despite Trend Alignment Block for {user.get('username')}.")

                            elif is_gemini_every_interval and not _is_decision_model:

                                logger.info(f"[SaaS Multitenant] 🔄 Every-Interval Trend Alignment: Flipped Blocked ABOVE (YES) -> NO for {user.get('username')}.")

                                side = "no"

                                direction = "NO"

                                conf = 68.0

                            else:

                                logger.warning(

                                    f"[SaaS Multitenant] 🛑 User {user.get('username')} trade blocked: "

                                    f"Explicit Trend Alignment Block against YES ({cats_joined[:90]})."

                                )

                                if not _nb_bypass("L3180 User  trade blocked"): return

                        # Enforce explicit safety veto even when side was set in standard (non-forced) mode

                        if has_hard_safety_veto and not (is_one_shot or is_auto_force or is_eit_family or gemini_authoritative or is_pure_ai):

                            logger.info(f"[SaaS Broadcast] User {user.get('username')} skipping: Explicit safety veto active on {side.upper()} ({cats_joined[:80]}).")

                            if not _nb_bypass("L3188 User  skipping: Explicit safety veto a"): return

                        # ── 7-FACTOR MULTI-CONFLUENCE DIRECTIONAL INDICATOR GUARD / FLIPPER ──

                        # Discovered across 2,522 historical trades (and 539 GEMINI_REASONING trades):

                        # Combines (1) Spot vs Strike in ATR, (2) Kalshi Implied Odds, (3) BB %b 2-bar slope,

                        # (4) EMA 9 vs 21, (5) 15m ROC, (6) 1h ROC, and (7) Orderbook Imbalance.

                        # When the 7-factor score strongly opposes the chosen side (|score| >= 2.5), historical

                        # contrarian entries had only a 37.5%-41.8% win rate, whereas flipping to the indicator-aligned

                        # direction achieved a 58.2%-62.7% win rate.

                        try:

                            from backend.btc.analyzer.confluence import compute_directional_confluence_score

                            _c_last = df_ind_base.iloc[-1]

                            _c_prev2 = df_ind_base.iloc[-3] if len(df_ind_base) >= 3 else _c_last

                            _bb_u = float(_c_last.get("bb_upper", 0) or 0)

                            _bb_l = float(_c_last.get("bb_lower", 0) or 0)

                            _bb_b0 = ((float(c_close_top) - _bb_l) / max(1e-9, _bb_u - _bb_l)) if (_bb_u > _bb_l) else 0.50

                            _bb_u2 = float(_c_prev2.get("bb_upper", 0) or 0)

                            _bb_l2 = float(_c_prev2.get("bb_lower", 0) or 0)

                            _bb_b2 = ((float(_c_prev2.get("close", c_close_top)) - _bb_l2) / max(1e-9, _bb_u2 - _bb_l2)) if (_bb_u2 > _bb_l2) else _bb_b0

                            _k_yes_mid = ((yes_bid + yes_ask) / 2.0 * 100.0) if (yes_bid > 0 and yes_ask > 0) else float(_ms_raw.get("kalshi_yes_prob", 50.0) or 50.0)

                            _dir_conf_res = compute_directional_confluence_score(

                                spot_price=float(c_close_top),

                                strike_price=float(strike),

                                atr=float(_c_last.get("atr", 0.0) or 0.0),

                                kalshi_yes_prob=_k_yes_mid,

                                bb_percent_b=_bb_b0,

                                bb_percent_b_lag_2=_bb_b2,

                                ema_9=float(_c_last.get("ema_9", c_close_top) or c_close_top),

                                ema_21=float(_c_last.get("ema_21", c_close_top) or c_close_top),

                                roc_15m=float(_ms_raw.get("roc_15m", _c_last.get("roc_15m", 0.0)) or 0.0),

                                roc_1h=float(_ms_raw.get("roc_1h", _c_last.get("roc_1h", 0.0)) or 0.0),

                                orderbook_imbalance=float(_ms_raw.get("orderbook_imbalance", 0.0) or 0.0),

                                raw_features=_ms_raw,

                            )

                            _dc_score = float(_dir_conf_res.get("score", 0.0))

                            _dc_opposed = (side == "yes" and _dc_score <= -2.5) or (side == "no" and _dc_score >= 2.5)

                            if _dc_opposed and not is_test_market:

                                # Strict Veto Enforcement: Prevent 7-Factor Confluence from overriding Loss Guard Veto

                                # or ML Conflict Veto into YES when RSI > 64 and CVD is negative.

                                _rsi_cur = float(_ms_raw.get("rsi", _c_last.get("rsi", 50.0)) or 50.0)

                                _cvd_div_cur = float(_ms_raw.get("cvd_divergence", 0.0) or 0.0)

                                _cvd_val_cur = float(_ms_raw.get("cvd_value", _ms_raw.get("cvd", 0.0)) or 0.0)

                                _is_neg_cvd = (_cvd_div_cur < -2.0 or _cvd_val_cur < 0.0)

                                _cats_list = list(forecast.get("catalysts") or [])

                                _has_no_veto_or_conviction = any(

                                    "ML Veto (Conflict)" in str(c)

                                    or "Loss Guard Veto" in str(c)

                                    or "Model agrees with BID NO" in str(c)

                                    or "Voting Ensemble predicts DOWN" in str(c)

                                    or "Head Trader: NO" in str(c)

                                    or ("Head Trader" in str(c) and "): NO" in str(c))

                                    for c in _cats_list

                                )

                                if side == "no" and _dc_score >= 2.5 and _rsi_cur > 64.0 and _is_neg_cvd and (_has_no_veto_or_conviction or _bb_b0 > 0.95):

                                    logger.info(

                                        f"[SaaS Multitenant] 🛡️ Strict Veto Enforcement: Suppressed 7-Factor Confluence flip NO->YES for {user.get('username')}. "

                                        f"RSI={_rsi_cur:.1f} > 64, CVD neg (div={_cvd_div_cur:.1f}, val={_cvd_val_cur:.0f}), BB %b={_bb_b0:.2f}. Retaining BID NO."

                                    )

                                    forecast["catalysts"] = [

                                        f"🛡️ Strict Veto Guard: Suppressed 7-Factor Confluence flip NO->YES (RSI={_rsi_cur:.1f}>64, CVD neg, BB %b={_bb_b0:.2f}). Retained BID NO."

                                    ] + list(forecast.get("catalysts") or [])

                                else:

                                    if is_ai_mandated and not (is_gemini_every_interval and not gemini_authoritative):

                                        logger.info(f"[SaaS Multitenant] 🎯 AI Mandated: Preserving pure {side.upper()} against 7-Factor flip for {user.get('username')}.")

                                        _council_unanimous_high = True

                                    else:

                                        _council_unanimous_high = bool(is_unanimous and float(conf or 0) >= 75.0)

                                    if not _council_unanimous_high:

                                        # EIT Upgrade 1: Tier 1 Trend Expansion Immunity
                                        # When Tier 1 conviction / Brownian survival >= 82% or Tier 1 lock, do NOT flip into contrarian chop
                                        _t1_surv = float((forecast.get("brownian") or {}).get("first_passage_survival_prob", 0.0) or 0.0)
                                        _has_trend_immunity = (_t1_surv >= 0.82) or (int(forecast.get("tier", 5) or 5) == 1)

                                        if _has_trend_immunity:
                                            logger.info(
                                                f"[SaaS Multitenant] 🛡️ EIT Trend Expansion Immunity: Suppressed 7-Factor contrarian flip on {side.upper()} "
                                                f"(Survival P: {_t1_surv*100:.1f}%, Tier={forecast.get('tier')}) for {user.get('username')} on {current_interval_id}"
                                            )
                                        elif is_pure_ai:
                                            logger.info(f"[SaaS Multitenant] 🧠 Pure AI Execution: Suppressed 7-Factor contrarian flip on {side.upper()} for {user.get('username')} on {current_interval_id}")
                                        elif (is_gemini_every_interval or is_auto_force or is_one_shot) and not _is_decision_model:

                                            _old_side = side.upper()

                                            side = "no" if side == "yes" else "yes"

                                            direction = side.upper()

                                            forecast = dict(forecast)

                                            forecast["direction"] = direction

                                            forecast["catalysts"] = [

                                                f"7-Factor Confluence Flip ({_old_side}->{direction}, score={_dc_score:+.1f}): {', '.join(_dir_conf_res.get('factors', [])[:4])}"

                                            ] + list(forecast.get("catalysts") or [])

                                            logger.info(

                                                f"[SaaS Multitenant] 🔄 7-Factor Directional Confluence flipped contrarian {_old_side} -> {direction} "

                                                f"(score={_dc_score:+.1f}) for {user.get('username')} on {current_interval_id}"

                                            )

                                        else:

                                            logger.info(

                                                f"[SaaS Multitenant] 🛑 7-Factor Directional Confluence vetoed contrarian {side.upper()} "

                                                f"(score={_dc_score:+.1f}) for {user.get('username')} on {current_interval_id}"

                                            )

                                            if not _nb_bypass("L3370 7-Factor Directional Confluence vetoed contrarian"): return

                            # Always ensure 7-Factor Confluence factors are recorded in catalysts (for legacy non-Singularity styles only)
                            if forecast and _dir_conf_res and not gemini_authoritative:

                                forecast = dict(forecast)

                                _existing_cats = list(forecast.get("catalysts") or [])

                                if not any("7-Factor Confluence" in str(c) for c in _existing_cats):

                                    _conf_factors = _dir_conf_res.get("factors", [])

                                    _conf_str = f"7-Factor Confluence (score={_dc_score:+.1f}): {', '.join(_conf_factors[:3])}" if _conf_factors else f"7-Factor Confluence (score={_dc_score:+.1f})"

                                    forecast["catalysts"] = _existing_cats + [_conf_str]

                        except Exception as _dc_err:

                            logger.debug(f"[SaaS Multitenant] Directional confluence check skipped: {_dc_err}")

                        # ── COSMIC UPGRADE: 3-TIMEFRAME VECTOR ALIGNMENT GUARD ──

                        try:

                            from backend.btc.vector_alignment import compute_3tf_vector_alignment

                            _df_1m_vec = _get_cycle_candles("1m", 60)

                            _df_5m_vec = _get_cycle_candles("5m", 30)

                            _df_15m_vec = _get_cycle_candles("15m", 30)

                            _vec_res = compute_3tf_vector_alignment(

                                df_1m=_df_1m_vec,

                                df_5m=_df_5m_vec,

                                df_15m=_df_15m_vec,

                                strike_price=float(strike),

                                candidate_direction=direction,

                            )

                            if _vec_res.get("is_hard_conflict"):

                                _rec = _vec_res.get("recommended_side")

                                if is_ai_mandated:
                                    logger.info(
                                        f"[SaaS Multitenant] 🎯 AI Mandated: Preserving pure {direction} against 3-TF Vector Flip for {user.get('username')}."
                                    )
                                elif is_gemini_every_interval and not _is_decision_model:

                                    logger.info(

                                        f"[SaaS Multitenant] 🌌 3-TF Vector Alignment flipped {direction} -> {_rec} "

                                        f"for {user.get('username')} (score={_vec_res.get('concordance_score')}, reasons={_vec_res.get('reasons')})"

                                    )

                                    direction = _rec

                                    side = _rec.lower()

                                    forecast["direction"] = direction

                                    forecast["catalysts"] = [

                                        f"🌌 3-TF Vector Concordance ({_vec_res.get('vector_verdict')})"

                                    ] + list(forecast.get("catalysts") or [])

                                else:

                                    logger.warning(

                                        f"[SaaS Multitenant] 🛑 3-TF Vector Alignment blocked {direction} for {user.get('username')}: "

                                        f"Hard conflict with macro momentum (score={_vec_res.get('concordance_score')})"

                                    )

                                    if not _nb_bypass("L3457 3-TF Vector Alignment blocked  for"): return

                        except Exception as _vec_err:

                            logger.debug(f"[SaaS Multitenant] Vector alignment check skipped: {_vec_err}")

                        # Physical Chart Direction Guard & Strike-Pin Deadzone Guard for SaaS user trades

                        _rsi_val_pre = float(_ms_raw.get("rsi", df_ind_base.iloc[-1].get("rsi", 50.0)) or 50.0)

                        _cvd_div_pre = float(_ms_raw.get("cvd_divergence", 0.0) or 0.0)

                        _cvd_val_pre = float(_ms_raw.get("cvd_value", _ms_raw.get("cvd", 0.0)) or 0.0)

                        is_oversold_bounce = (

                            "Absorption Hammer" in str(forecast.get("catalysts", []))

                            or "Oversold Spring" in str(forecast.get("catalysts", []))

                            or "Bullish Liquidity Sweep" in str(forecast.get("catalysts", []))

                            or (bool(is_unanimous) and _rsi_val_pre <= 30.0)

                        )

                        is_overbought_fade = (

                            "Rejection Pin" in str(forecast.get("catalysts", []))

                            or "Overbought Exhaustion" in str(forecast.get("catalysts", []))

                            or "Bearish Liquidity Sweep" in str(forecast.get("catalysts", []))

                            or (_rsi_val_pre > 64.0 and (_bb_b0 > 0.95 or _cvd_div_pre < -2.0 or _cvd_val_pre < 0.0))

                            or (bool(is_unanimous) and _rsi_val_pre >= 70.0)

                        )

                        c_eval = df_ind_base.iloc[-1]

                        c_open = float(c_eval["open"])

                        c_close = float(c_close_top)

                        c_ema9 = float(c_eval.get("ema_9", c_close))

                        c_ema21 = float(c_eval.get("ema_21", c_close))

                        c_atr = float(c_eval.get("atr", max(strike * 0.0015, 1e-4)) or max(strike * 0.0015, 1e-4))

                        delta_strike = c_close - strike

                        # Hard Strike-Pin Deadzone Gate ($35.00 BTC)
                        _asset_up = str(self.asset).upper()

                        if _asset_up == "BTC":

                            _dz_tol = 35.0


                        elif _asset_up == "SOL":

                            _dz_tol = 0.08

                        elif _asset_up == "DOGE":

                            _dz_tol = 0.0001

                        elif _asset_up in ("EURUSD", "GBPUSD", "AUDUSD"):

                            _dz_tol = 0.00008

                        elif _asset_up == "USDJPY":

                            _dz_tol = 0.015

                        else:

                            _dz_tol = max(strike * 0.00025, 0.0001)

                        # ── DUAL-EXCHANGE ORDERBOOK WALL & CONTESTED CUSHION INVERSION (Rule #2) ──
                        # If trade is inside the contested zone (|delta| <= _dz_tol), examine Coinbase Prime + Kraken composite books
                        # instead of letting AI gamble on out-of-the-money reversals against orderbook liquidity.
                        if strike > 0 and abs(delta_strike) <= _dz_tol and not _is_decision_model and not (is_pure_ai or is_ai_mandated or is_auto_force or is_test_market or is_eit_family):
                            try:
                                from backend.btc.intelligence_enhancer import fetch_external_spot_orderbook_depth
                                _ob_depth = fetch_external_spot_orderbook_depth(self.asset, strike, c_close) or {}
                                _wall_type = str(_ob_depth.get("strike_shield_wall", "NEUTRAL")).upper()
                                _def_ratio = float(_ob_depth.get("defense_ratio", 1.0) or 1.0)
                                _obi_pct = float(_ob_depth.get("orderbook_imbalance_pct", _ob_depth.get("composite_obi_pct", 0.0)) or 0.0)
                                _bid_qty = float(_ob_depth.get("bid_wall_quantity", 0.0) or 0.0)
                                _ask_qty = float(_ob_depth.get("ask_wall_quantity", 0.0) or 0.0)

                                # INVERSION CASE A: AI wants YES, but heavy composite Ask Wall caps strike AND OBI confirms selling pressure
                                if side == "yes" and (_wall_type in ("ASK_WALL_CAPPING_STRIKE", "STRONG_COMPOSITE_ASK_WALL_CAPPING_STRIKE") or _def_ratio < 0.65 or _obi_pct <= -25.0) and _obi_pct <= 10.0:
                                    if _ask_qty > 0 or _obi_pct <= -20.0:
                                        logger.info(
                                            f"[SaaS Multitenant] 🔄 CONTESTED ORDERBOOK INVERSION: Flipped YES -> NO for {user.get('username')} on {_asset_up}. "
                                            f"Spot ${c_close:,.2f} vs Strike ${strike:,.2f} (|delta|=${abs(delta_strike):.2f}). "
                                            f"Orderbook Wall: {_wall_type} (Ask Qty: {_ask_qty:.2f}, Def Ratio: {_def_ratio:.2f}x, OBI: {_obi_pct:+.1f}%). Bidding NO with defense wall!"
                                        )
                                        side = "no"
                                        direction = "NO"
                                        conf = max(72.0, float(conf or 72.0))
                                        forecast = dict(forecast)
                                        forecast["direction"] = "NO"
                                        forecast["probability_percent"] = conf
                                        forecast["catalysts"] = [
                                            f"🔄 Contested Wall Inversion: Flipped YES -> NO. Composite Ask Wall defending strike at ${_ob_depth.get('microprice', strike):.2f} (OBI: {_obi_pct:+.1f}%, DefRatio: {_def_ratio:.2f}x)"
                                        ] + list(forecast.get("catalysts") or [])

                                # INVERSION CASE B: AI wants NO, but heavy composite Bid Wall defends strike AND OBI confirms buying pressure
                                elif side == "no" and (_wall_type in ("BID_WALL_DEFENDING_STRIKE", "STRONG_COMPOSITE_BID_WALL_DEFENDING_STRIKE") or _def_ratio > 1.50 or _obi_pct >= 25.0) and _obi_pct >= -10.0:
                                    if _bid_qty > 0 or _obi_pct >= 20.0:
                                        logger.info(
                                            f"[SaaS Multitenant] 🔄 CONTESTED ORDERBOOK INVERSION: Flipped NO -> YES for {user.get('username')} on {_asset_up}. "
                                            f"Spot ${c_close:,.2f} vs Strike ${strike:,.2f} (|delta|=${abs(delta_strike):.2f}). "
                                            f"Orderbook Wall: {_wall_type} (Bid Qty: {_bid_qty:.2f}, Def Ratio: {_def_ratio:.2f}x, OBI: {_obi_pct:+.1f}%). Bidding YES with defense wall!"
                                        )
                                        side = "yes"
                                        direction = "YES"
                                        conf = max(72.0, float(conf or 72.0))
                                        forecast = dict(forecast)
                                        forecast["direction"] = "YES"
                                        forecast["probability_percent"] = conf
                                        forecast["catalysts"] = [
                                            f"🔄 Contested Wall Inversion: Flipped NO -> YES. Composite Bid Wall defending strike at ${_ob_depth.get('microprice', strike):.2f} (OBI: {_obi_pct:+.1f}%, DefRatio: {_def_ratio:.2f}x)"
                                        ] + list(forecast.get("catalysts") or [])
                                else:
                                    logger.info(
                                        f"[SaaS Multitenant] 🛑 User {user.get('username')} trade blocked by Strike-Pin Deadzone (Neutral Wall): "
                                        f"{_asset_up} spot ${c_close:,.4f} vs strike ${strike:,.4f} (|delta|=${abs(delta_strike):.4f} <= ${_dz_tol:.4f})."
                                    )
                                    if not _nb_bypass("L3592 User  trade blocked by Strike-Pin Dead"): return
                            except Exception as _ob_err:
                                logger.warning(f"[SaaS Multitenant] Orderbook wall inversion check fallback to deadzone block: {_ob_err}")
                                if not (is_pure_ai or is_auto_force or is_one_shot):
                                    if not _nb_bypass("L3596 Orderbook wall inversion check fallback to deadzon"): return

                        # Scale conflict thresholds proportionally for BTC, SOL, DOGE, GOLD, and Forex

                        moderate_conflict_tol = max(c_atr * 0.25, strike * (25.0 / 60000.0))

                        severe_conflict_tol = max(c_atr * 0.40, strike * (40.0 / 60000.0))

                        # Extract local candle wicks, trend, and VWAP metrics

                        c_high = float(c_eval.get("high", c_close))

                        c_low = float(c_eval.get("low", c_close))

                        c_range = max(1.0, c_high - c_low)

                        c_up_wick = (c_high - max(c_open, c_close)) / c_range

                        c_dn_wick = (min(c_open, c_close) - c_low) / c_range

                        c_trend_1h = str(c_eval.get("trend_1h") or forecast.get("trend_1h", "FLAT")).upper()

                        vwap_val = float(c_eval.get("vwap", 0.0) or 0.0)

                        rsi_val = float(c_eval.get("rsi", 50.0) or 50.0)

                        is_bullish_trend = (c_trend_1h in ["UP", "BULLISH"]) or (c_ema9 > c_ema21 and c_ema21 > 0)

                        if vwap_val > 0 and c_close > vwap_val:

                            is_bullish_trend = is_bullish_trend or (c_ema9 >= c_ema21)

                        is_bullish_uptrend = is_bullish_trend

                        is_bearish_trend = (c_trend_1h in ["DOWN", "BEARISH"]) or (c_ema9 < c_ema21 and c_ema21 > 0)

                        if vwap_val > 0 and c_close < vwap_val:

                            is_bearish_trend = is_bearish_trend or (c_ema9 <= c_ema21)

                        # Permit Trend Continuation Entries on Pullbacks

                        # In a bullish trend (EMA9 > EMA21 & price > VWAP), buying YES when spot is within 0.35 ATR of strike is a valid trend continuation entry!

                        is_trend_continuation_yes = is_bullish_trend and (abs(delta_strike) <= moderate_conflict_tol or abs(delta_strike) <= (c_atr * 0.35)) and not (c_up_wick >= 0.45)

                        is_trend_continuation_no = is_bearish_trend and (abs(delta_strike) <= moderate_conflict_tol or abs(delta_strike) <= (c_atr * 0.35)) and not (c_dn_wick >= 0.45)

                        # ── REMEDIATION RULE 1: Spot-Above-Strike Guard ──

                        _bb_slope_cur = float(_c_last.get("bb_b_slope", 0.0) or _c_last.get("bb_slope", 0.0) or (_bb_b0 - _bb_b2))

                        if side == "no" and delta_strike > (0.15 * c_atr) and _bb_slope_cur >= 0.0 and not is_overbought_fade:

                            if is_ai_mandated:

                                logger.info(

                                    f"[SaaS Multitenant] 🎯 AI Prediction Preserved: Spot-Above-Strike Guard honoring AI NO conviction ({float(conf or 0):.0f}%) without flip for {user.get('username')}."

                                )

                            elif (is_gemini_every_interval or is_auto_force or is_one_shot) and not _is_decision_model:

                                logger.info(

                                    f"[SaaS Multitenant] 🛑 Spot-Above-Strike Guard: Blocked NO entry for {user.get('username')} (Spot +${delta_strike:.2f} > 0.15 ATR, BB slope +{_bb_slope_cur:.2f})."

                                )

                                if not _nb_bypass("L3666 Spot-Above-Strike Guard: Blocked NO entry for"): return

                            else:

                                logger.warning(

                                    f"[SaaS Multitenant] 🛑 Spot-Above-Strike Guard: Blocked NO entry for {user.get('username')}. "

                                    f"Spot is +${delta_strike:,.2f} above strike with positive BB slope."

                                )

                                if not _nb_bypass("L3678 Spot-Above-Strike Guard: Blocked NO entry for"): return

                        # ── 3-OF-3 CORE DIRECTIONAL FLIP (Upstream — BEFORE chart_conflict / corridor blocks) ──
                        # Tightened: Only flip when all 3 core factors show REAL directional strength (not flat noise):
                        #   1) Spot ITM by >= max(0.08 ATR, 0.03%)
                        #   2) Kalshi favorite >= $0.54 (and <= $0.68)
                        #   3) 15m ROC >= 0.08% in flip direction (no +0.010% flat chop overrides)
                        #   4) Not flipping into an unconfirmed P15H/P15L touch, P15 upper/lower 25% zone, or opposing 1H macro trend
                        try:
                            _c3_spot = float(c_close_top or c_close or strike or 0.0)
                            _c3_strike = float(strike or 0.0)
                            _c3_r15 = float(_ms_raw.get("roc_15m", 0.0) or 0.0) if isinstance(_ms_raw, dict) else 0.0
                            _c3_y_ask = (float(yes_ask) / 100.0) if float(yes_ask or 0.0) > 1.0 else float(yes_ask or 0.0)
                            _c3_n_ask = (float(no_ask) / 100.0) if float(no_ask or 0.0) > 1.0 else float(no_ask or 0.0)
                            _c3_min_roc15 = 0.08
                            _c3_max_roc15 = 0.25
                            _c3_min_cushion = max(0.08 * float(c_atr or 0.0), _c3_strike * 0.0003) if _c3_strike > 0 else 0.0
                            if _c3_spot > 0 and _c3_strike > 0 and _c3_min_roc15 <= abs(_c3_r15) < _c3_max_roc15 and abs(_c3_spot - _c3_strike) >= _c3_min_cushion and (_c3_y_ask > 0 or _c3_n_ask > 0):
                                _s_spot = "YES" if _c3_spot > _c3_strike else "NO"
                                _s_fav = "YES" if _c3_y_ask >= 0.54 else ("NO" if _c3_n_ask >= 0.54 else None)
                                _s_r15 = "YES" if _c3_r15 >= _c3_min_roc15 else "NO"
                                if _s_fav and _s_spot == _s_fav == _s_r15 and _s_spot != str(side).upper():
                                    # Respect unconfirmed P15H/P15L touches, P15 upper/lower 25% zones, and mild opposing 1H drift
                                    _c3_has_emp = ("_emp_conf_d" in locals() and isinstance(_emp_conf_d, dict))
                                    _c3_p15_touch = str((_emp_conf_d.get("p15_last_touch") if _c3_has_emp else "") or "").upper()
                                    _c3_p15_brk = bool(_emp_conf_d.get("p15_breakout", False)) if _c3_has_emp else False
                                    _c3_p15_hi = float(_emp_conf_d.get("p15_high", 0.0) or 0.0) if _c3_has_emp else 0.0
                                    _c3_p15_lo = float(_emp_conf_d.get("p15_low", 0.0) or 0.0) if _c3_has_emp else 0.0
                                    _c3_p15_pos = ((_c3_spot - _c3_p15_lo) / (_c3_p15_hi - _c3_p15_lo)) if (_c3_p15_hi > _c3_p15_lo > 0) else 0.5
                                    _c3_r60 = float(_emp_conf_d.get("roc_60m", 0.0) or 0.0) if _c3_has_emp else 0.0
                                    _c3_p15_trap = (
                                        (_s_spot == "YES" and not _c3_p15_brk and (_c3_p15_touch == "P15H" or _c3_p15_pos >= 0.75 or (_c3_has_emp and bool(_emp_conf_d.get("p15h_double_top_reject", False)))))
                                        or (_s_spot == "NO" and not _c3_p15_brk and (_c3_p15_touch == "P15L" or _c3_p15_pos <= 0.25 or (_c3_has_emp and bool(_emp_conf_d.get("p15l_double_bottom_reject", False)))))
                                    )
                                    # Mild 1H headwind blocks counter-trend flip; beyond ±0.25%, 1H is overextended and bounce/rejection is favored
                                    _c3_macro_headwind = (abs(_c3_r60) < 0.25) and ((_s_spot == "YES" and _c3_r60 <= -0.15) or (_s_spot == "NO" and _c3_r60 >= 0.15))
                                    _c3_ask = _c3_y_ask if _s_spot == "YES" else _c3_n_ask
                                    if (not _c3_p15_trap) and (not _c3_macro_headwind) and 0.54 <= _c3_ask <= 0.68:
                                        logger.info(
                                            f"[SaaS Multitenant] 🔄 3-OF-3 CORE FLIP (Upstream) for {user.get('username')} on {self.asset}: "
                                            f"{str(side).upper()} -> {_s_spot} @ ${_c3_ask:.2f} (Spot ITM ${_c3_spot - _c3_strike:+.2f} + Kalshi Fav + 15m ROC {_c3_r15:+.3f}% unanimous)."
                                        )
                                        side = _s_spot.lower()
                                        direction = _s_spot
                                        market_price = _c3_ask
                                        if isinstance(forecast, dict):
                                            forecast = dict(forecast)
                                            forecast["direction"] = _s_spot
                                            forecast["side"] = _s_spot
                                            forecast["prediction_direction"] = _s_spot
                                    else:
                                        logger.info(
                                            f"[SaaS Multitenant] 🛡️ 3-OF-3 CORE FLIP Suppressed for {user.get('username')} on {self.asset}: "
                                            f"kept {str(side).upper()} (opp={_s_spot} @ ${_c3_ask:.2f}, roc15={_c3_r15:+.3f}%, roc60={_c3_r60:+.3f}%, p15_pos={_c3_p15_pos:.2f}, trap={_c3_p15_trap}, macro_hw={_c3_macro_headwind})."
                                        )
                        except Exception as _c3_err:
                            logger.debug(f"[SaaS Multitenant] Upstream 3-of-3 Core Flip check skipped: {_c3_err}")

                        # ── REMEDIATION RULE 2: Oversold Shorting Ban & Active Reversal Pivot ──

                        _cvd_val = float(_ms_raw.get("cvd", 0.0) or _c_last.get("cvd", 0.0) or 0.0)
                        _ema_9_val = float(_c_last.get("ema_9", 0.0) or 0.0)
                        _ema_21_val = float(_c_last.get("ema_21", 0.0) or 0.0)
                        _is_downtrend = (_ema_9_val > 0 and _ema_21_val > 0 and _ema_9_val < _ema_21_val)
                        _asset_upper = str(self.asset or "").upper()
                        _rvol_broadcaster = float(_c_last.get("volume_15m_ratio", 1.0) or _c_last.get("rvol", 1.0) or 1.0)

                        _y_ask_val = (yes_ask / 100.0) if yes_ask > 1.0 else yes_ask
                        if _y_ask_val <= 0:
                            _y_ask_val = 0.50

                        _is_extreme_oversold = (rsi_val < 32.0 and _bb_b0 < 0.15 and _rvol_broadcaster < 1.5)
                        _is_strong_cvd_accum = (
                            (_asset_upper == "SOL" and _cvd_val >= 10000.0)
                            or (_asset_upper == "BTC" and _cvd_val >= 500.0)
                            or (_cvd_val >= 15000.0)
                        )

                        if side == "no" and not _is_shadow_ai_exec and not _is_decision_model and (_is_extreme_oversold or _is_strong_cvd_accum or (rsi_val < 42.0 and _bb_b0 < 0.15 and _cvd_val > -15000.0)):
                            _delta_pct = (delta_strike / strike) * 100.0 if strike > 0 else 0.0
                            _can_clear_yes = (delta_strike >= -0.50 * c_atr and delta_strike <= (c_atr * 0.35 or moderate_conflict_tol)) or (-0.10 <= _delta_pct <= 0.08)
                            _has_buyer_flow = (c_dn_wick >= 0.35 or _cvd_val > 0.0 or _is_strong_cvd_accum)
                            _is_discount_yes = (0.25 <= _y_ask_val <= 0.58)

                            if _can_clear_yes and _has_buyer_flow and _is_discount_yes:
                                logger.info(
                                    f"[SaaS Multitenant] 🔄 Active Reversal Pivot: Flipping NO -> YES for {user.get('username')} on {_asset_upper}. "
                                    f"Reason: {'Extreme Oversold (RSI ' + f'{rsi_val:.1f}' + ' < 32, BB %b ' + f'{_bb_b0:.2f}' + ')' if _is_extreme_oversold else 'Strong CVD Accumulation (+' + f'{_cvd_val:,.0f}' + ')'} "
                                    f"absorbed near strike (delta=${delta_strike:+.2f}, LW={c_dn_wick*100:.0f}%, YES ask=${_y_ask_val:.2f})."
                                )
                                side = "yes"
                                direction = "YES"
                                conf = max(72.0, float(conf or 72.0))
                                is_oversold_bounce = True
                                forecast = dict(forecast)
                                forecast["direction"] = "YES"
                                forecast["side"] = "YES"
                                forecast["prediction_direction"] = "YES"
                                forecast["probability_percent"] = conf
                                forecast["catalysts"] = [
                                    f"Active Reversal Pivot: Flipped NO -> YES ({'Oversold RSI ' + f'{rsi_val:.1f}' if _is_extreme_oversold else 'CVD Accumulation +' + f'{_cvd_val:,.0f}'}, YES ask ${_y_ask_val:.2f})"
                                ] + list(forecast.get("catalysts") or [])
                            elif _is_extreme_oversold or _is_strong_cvd_accum:
                                logger.info(
                                    f"[SaaS Multitenant] 🛑 Oversold/CVD Guard: Vetoed NO entry for {user.get('username')} "
                                    f"into {'oversold support (RSI=' + f'{rsi_val:.1f}' + ', BB %b=' + f'{_bb_b0:.2f}' + ')' if _is_extreme_oversold else 'CVD accumulation (+' + f'{_cvd_val:,.0f}' + ')'}. "
                                    f"Re-evaluation for YES failed (clear={_can_clear_yes}, buyers={_has_buyer_flow}, discount_yes={_is_discount_yes}). Standing down."
                                )
                                if not _nb_bypass("L3786 Oversold/CVD Guard: Vetoed NO entry for"): return
                            elif is_ai_mandated or _is_downtrend:
                                logger.info(f"[SaaS Multitenant] 🎯 AI/Trend Mandated: Honoring pure physical NO (downtrend={_is_downtrend}) at moderate oversold levels for {user.get('username')}.")
                            elif (is_gemini_every_interval or is_auto_force or is_one_shot) and not _is_decision_model:
                                logger.info(
                                    f"[SaaS Multitenant] 🔄 Oversold Shorting Ban: Flipping NO -> YES for {user.get('username')}. "
                                    f"Market at oversold support (RSI={rsi_val:.1f} < 42, BB %b={_bb_b0:.2f} < 0.15, CVD={_cvd_val:,.0f})."
                                )
                                side = "yes"
                                direction = "YES"
                                conf = 68.0
                                is_oversold_bounce = True
                                forecast = dict(forecast)
                                forecast["direction"] = "YES"
                                forecast["catalysts"] = [
                                    f"Oversold Shorting Ban: Flipped NO -> YES (RSI {rsi_val:.1f} < 42, BB %b {_bb_b0:.2f} < 0.15)"
                                ] + list(forecast.get("catalysts") or [])
                            else:
                                logger.warning(
                                    f"[SaaS Multitenant] 🛑 Oversold Shorting Ban: Blocked NO entry for {user.get('username')} "
                                    f"into oversold support (RSI={rsi_val:.1f}, BB %b={_bb_b0:.2f})."
                                )
                                if not _nb_bypass("L3808 Oversold Shorting Ban: Blocked NO entry for"): return

                        # ── RULE 2: CVD Hard Inversion & Active Reversal Pivot ──

                        # When spot CVD divergence is negative (< -2.0) and price is at the upper Bollinger ceiling (%b > 0.95),
                        # or extreme overbought / severe CVD distribution, evaluate reversal pivot to NO.

                        _cvd_div_gate = float(_ms_raw.get("cvd_divergence", 0.0) or 0.0)
                        _cvd_val_gate = float(_ms_raw.get("cvd_value", _ms_raw.get("cvd", 0.0)) or 0.0)
                        _rsi_gate = float(_ms_raw.get("rsi", _c_last.get("rsi", 50.0)) or 50.0)

                        _n_ask_val = (no_ask / 100.0) if no_ask > 1.0 else no_ask
                        if _n_ask_val <= 0:
                            _n_ask_val = (1.0 - _y_ask_val)

                        _is_extreme_overbought = (_rsi_gate >= 68.0 and _bb_b0 >= 0.85)
                        _emp_p_check = float((forecast or {}).get("empirical_p_true", 0.0) or (gemini_decision or {}).get("empirical_p_true", 0.0) or 0.0)
                        _emp_e_check = float((forecast or {}).get("empirical_edge_cents", 0.0) or (gemini_decision or {}).get("empirical_edge_cents", 0.0) or 0.0)
                        _emp_v21_confirmed = (_emp_p_check >= 66.0 and _emp_e_check >= 2.0)
                        _is_strong_cvd_dist = (
                            not _emp_v21_confirmed
                            and (
                                (_asset_upper == "SOL" and _cvd_val <= -10000.0)
                                or (_asset_upper == "BTC" and _cvd_val <= -500.0)
                                or (_cvd_val <= -15000.0)
                            )
                        )
                        _is_severely_overbought_cvd = (_bb_b0 > 0.95 and (_cvd_div_gate < -2.0 or (_cvd_val_gate < 0.0 and _rsi_gate > 64.0)))

                        if side == "yes" and not _is_shadow_ai_exec and not _is_decision_model and (_is_extreme_overbought or _is_strong_cvd_dist or (_is_severely_overbought_cvd and not is_test_market)):
                            _delta_pct = (delta_strike / strike) * 100.0 if strike > 0 else 0.0
                            _can_clear_no = (delta_strike <= 0.35 * (c_atr or 100.0)) or (_delta_pct <= 0.15)
                            _has_seller_flow = (c_up_wick >= 0.25 or _cvd_val < 0.0 or _is_strong_cvd_dist or _cvd_div_gate < -2.0)
                            _is_discount_no = (0.20 <= _n_ask_val <= 0.78)

                            if _can_clear_no and _has_seller_flow and _is_discount_no:
                                logger.info(
                                    f"[SaaS Multitenant] 🔄 Active Reversal Pivot: Flipping YES -> NO for {user.get('username')} on {_asset_upper}. "
                                    f"Reason: {'Extreme Overbought (RSI ' + f'{_rsi_gate:.1f}' + ' >= 68, BB %b ' + f'{_bb_b0:.2f}' + ')' if _is_extreme_overbought else 'Strong CVD Distribution (' + f'{_cvd_val:,.0f}' + ')'} "
                                    f"rejected near strike (delta=${delta_strike:+.2f}, UW={c_up_wick*100:.0f}%, NO ask=${_n_ask_val:.2f})."
                                )
                                side = "no"
                                direction = "NO"
                                conf = max(72.0, float(conf or 72.0))
                                is_overbought_fade = True
                                forecast = dict(forecast)
                                forecast["direction"] = "NO"
                                forecast["side"] = "NO"
                                forecast["prediction_direction"] = "NO"
                                forecast["probability_percent"] = conf
                                forecast["catalysts"] = [
                                    f"Active Reversal Pivot: Flipped YES -> NO ({'Overbought RSI ' + f'{_rsi_gate:.1f}' if _is_extreme_overbought else 'CVD Distribution ' + f'{_cvd_val:,.0f}'}, NO ask ${_n_ask_val:.2f})"
                                ] + list(forecast.get("catalysts") or [])
                            elif _is_extreme_overbought or _is_strong_cvd_dist:
                                logger.info(
                                    f"[SaaS Multitenant] 🛑 Overbought/CVD Guard: Vetoed YES entry for {user.get('username')} "
                                    f"into {'overbought resistance (RSI=' + f'{_rsi_gate:.1f}' + ', BB %b=' + f'{_bb_b0:.2f}' + ')' if _is_extreme_overbought else 'CVD distribution (' + f'{_cvd_val:,.0f}' + ')'}. "
                                    f"Re-evaluation for NO failed (clear={_can_clear_no}, sellers={_has_seller_flow}, discount_no={_is_discount_no}). Standing down."
                                )
                                if not _nb_bypass("L3867 Overbought/CVD Guard: Vetoed YES entry for"): return
                            else:
                                _cats_all = list(forecast.get("catalysts") or [])
                                _ml_favors_no = (
                                    float(forecast.get("ml_prob", 0.50)) < 0.50
                                    or any(
                                        "Model agrees with BID NO" in str(c)
                                        or "Voting Ensemble predicts DOWN" in str(c)
                                        or "ML Veto (Conflict)" in str(c)
                                        or ("Head Trader" in str(c) and "): NO" in str(c))
                                        for c in _cats_all
                                    )
                                )
                                if _ml_favors_no:
                                    logger.info(
                                        f"[SaaS Multitenant] 🎯 CVD Hard Inversion: Prohibited YES entry at BB %b ceiling ({_bb_b0:.2f}) "
                                        f"with negative CVD (div={_cvd_div_gate:.1f}, val={_cvd_val_gate:.0f}). Inverting to ML mean-reversion BID NO for {user.get('username')}."
                                    )
                                    side = "no"
                                    direction = "NO"
                                    conf = max(60.0, float(conf or 60.0))
                                    forecast = dict(forecast)
                                    forecast["direction"] = "NO"
                                    is_overbought_fade = True
                                    forecast["catalysts"] = [
                                        f"🎯 CVD Hard Inversion: Prohibited YES entry at BB %b ceiling ({_bb_b0:.2f}) with negative CVD. Executed ML mean-reversion BID NO."
                                    ] + list(forecast.get("catalysts") or [])
                                else:
                                    logger.warning(
                                        f"[SaaS Multitenant] 🛑 CVD Overbought Kill-Gate: Blocked YES entry at BB %b ceiling ({_bb_b0:.2f}) "
                                        f"with negative CVD (div={_cvd_div_gate:.1f}, val={_cvd_val_gate:.0f}) and RSI={_rsi_gate:.1f} for {user.get('username')}. "
                                        f"No confirmed ML NO consensus to invert — standing down to preserve bankroll."
                                    )
                                    if not _nb_bypass("L3900 CVD Overbought Kill-Gate: Blocked YES entry at BB "): return

                        chart_conflict = False

                        if side == "yes":

                            if delta_strike < 0 and not (is_oversold_bounce or is_trend_continuation_yes):

                                chart_conflict = True

                                conflict_reason = f"Spot ${c_close:,.4f} is ${abs(delta_strike):.4f} below strike ${strike:,.4f} when buying YES"

                            elif ((delta_strike < -moderate_conflict_tol and (c_close < c_open) and (c_ema9 < c_ema21)) or (delta_strike < -severe_conflict_tol and (c_close < c_open))) and not (is_oversold_bounce or is_trend_continuation_yes):

                                chart_conflict = True

                                conflict_reason = f"Spot ${c_close:,.4f} is ${abs(delta_strike):.4f} below strike ${strike:,.4f} with red candle"

                        elif side == "no":

                            if delta_strike > 0 and not (is_overbought_fade or is_trend_continuation_no):

                                chart_conflict = True

                                conflict_reason = f"Spot ${c_close:,.4f} is ${delta_strike:.4f} above strike ${strike:,.4f} when buying NO"

                            elif ((delta_strike > moderate_conflict_tol and (c_close > c_open) and (c_ema9 > c_ema21)) or (delta_strike > severe_conflict_tol and (c_close > c_open))) and not (is_overbought_fade or is_trend_continuation_no):

                                chart_conflict = True

                                conflict_reason = f"Spot ${c_close:,.4f} is ${delta_strike:.4f} above strike ${strike:,.4f} with green candle"

                        _is_p15_mr_trade = "P15 Mean-Reversion" in str(g_reason or forecast.get("reason") or "")
                        if chart_conflict:
                            if is_ignore_pass_tech or is_auto_force or is_one_shot or is_pure_ai or _is_p15_mr_trade:
                                logger.info(f"[SaaS Multitenant] [WARN] User {user.get('username')} bypassed chart conflict ({conflict_reason}) due to {'P15 Mean-Reversion' if _is_p15_mr_trade else 'force_trade'} setting.")
                            else:
                                logger.warning(
                                    f"[SaaS Multitenant] [BLOCKED] User {user.get('username')} trade blocked: Side {side.upper()} conflicts with physical chart trend ({conflict_reason})."
                                )
                                if not _nb_bypass("L3940 [BLOCKED] User  trade blocked: Side"): return

                        # ── STRICT SYMMETRIC PHYSICAL TREND ALIGNMENT GATE ──

                        # AI Head Trader predictions are authoritative and must NEVER be inverted.

                        is_ai_mandated = gemini_authoritative or is_gemini_style or float(conf or 0) >= 65.0 or bool(forecast.get("is_gemini_lead"))

                        if side == "no" and is_bullish_trend and not is_overbought_fade:
                            # Strict Trend Changing/Uptrend Guard: block <70% conviction NO fades when EMA9 > EMA21 and 1h ROC > +0.15% (or 1h UP/BULLISH)
                            _roc1h_ctn = float(_emp_roc60 or 0.0) if '_emp_roc60' in locals() else 0.0
                            _hard_ct_no = bool(c_ema9 > c_ema21 and c_ema21 > 0 and (_roc1h_ctn > 0.15 or c_trend_1h in ("UP", "BULLISH")) and float(conf or 0) < 70.0)
                            if not (is_pure_ai or is_auto_force or is_one_shot or _is_swarm_model):
                                logger.warning(
                                    f"[SaaS Multitenant] 🛑 User {user.get('username')} counter-trend NO BLOCKED by Trend-Reversal Guard: "
                                    f"Market in established bullish uptrend/reversal (1h={c_trend_1h}, roc1h={_roc1h_ctn:+.2f}%, EMA9={c_ema9:.2f} > EMA21={c_ema21:.2f}, "
                                    f"Spot vs VWAP, RSI={rsi_val:.1f}, conf={float(conf or 0):.1f}%)."
                                )
                                if _hard_ct_no or not _nb_bypass("L3956 User  counter-trend NO BLOCKED by Tren"): return

                        elif side == "yes" and is_bearish_trend and not is_oversold_bounce:
                            # Strict Trend Changing/Downtrend Guard: block <70% conviction YES fades when EMA9 < EMA21 and 1h ROC < -0.15% (or 1h DOWN/BEARISH)
                            _roc1h_ct = float(_emp_roc60 or 0.0) if '_emp_roc60' in locals() else 0.0
                            _hard_ct_yes = bool(c_ema9 < c_ema21 and c_ema21 > 0 and (_roc1h_ct < -0.15 or c_trend_1h in ("DOWN", "BEARISH")) and float(conf or 0) < 70.0)
                            if not (is_pure_ai or is_auto_force or is_one_shot or _is_swarm_model):
                                logger.warning(
                                    f"[SaaS Multitenant] 🛑 User {user.get('username')} counter-trend YES BLOCKED by Trend-Reversal Guard: "
                                    f"Market in established bearish downtrend/breakdown (1h={c_trend_1h}, roc1h={_roc1h_ct:+.2f}%, EMA9={c_ema9:.2f} < EMA21={c_ema21:.2f}, "
                                    f"Spot vs VWAP, RSI={rsi_val:.1f}, conf={float(conf or 0):.1f}%)."
                                )
                                if _hard_ct_yes or not _nb_bypass("L3966 User  counter-trend YES BLOCKED by Tre"): return

                        # 3-Phase Time-Decay Engine Check: Pin Risk Veto in Phase 3

                        from backend.btc.time_phase_engine import classify_15m_time_phase

                        phase_info = classify_15m_time_phase(

                            sec_left=float(sec_left),

                            spot_price=c_close,

                            strike_price=strike,

                            atr=c_atr,

                            asset=self.asset

                        )

                        # Dynamic Strike ATR Distance Gating: Protect against 1-second noise and late candle fades (Asset-Scaled!)
                        _asset_atr_floor = 10.0 if str(self.asset).upper() == "BTC" else ((2.0 if str(self.asset).upper() == "NDQ" else (0.50 if str(self.asset).upper() == "GOLD" else 0.10)))
                        _min_strike_atr_buffer = 0.20 * max(_asset_atr_floor, float(c_atr or _asset_atr_floor))
                        _is_strike_pinned = abs(float(delta_strike or 0.0)) < _min_strike_atr_buffer
                        if (_is_strike_pinned or phase_info.get("is_pin_risk")) and not (is_pure_ai or is_ignore_pass_tech or is_auto_force or is_one_shot or is_test_market):
                            if is_eit_pullback_sniper:
                                logger.info(
                                    f"[SaaS Multitenant] 🎯 EIT Strike Noise Buffer Active: Delta ${abs(delta_strike):.2f} < ${_min_strike_atr_buffer:.2f} (0.20 ATR). "
                                    f"Restricting execution to Pullback Sniper limit orders for {user.get('username')}."
                                )
                            elif is_eit_family:
                                logger.info(
                                    f"[SaaS Multitenant] 🎯 EIT Active: Market in strike noise zone (${abs(delta_strike):.2f} < ${_min_strike_atr_buffer:.2f}). Proceeding with disciplined corridor evaluation."
                                )
                            else:
                                logger.info(
                                    f"[SaaS Multitenant] 🛑 User {user.get('username')} trade blocked: Strike Pinned in Noise Buffer "
                                    f"(Delta ${abs(delta_strike):.2f} < ${_min_strike_atr_buffer:.2f} ATR noise threshold)."
                                )
                                if not _nb_bypass("L4005 User  trade blocked: Strike Pinned in"): return

                        # Direction Prediction Enhancement: 3-Model Voting Ensemble Consensus Gating

                        # Only applies when Gemini Master Decision is on fallback; when Gemini is authoritative,

                        # Gemini has already ingested and weighed the Voting Ensemble telemetry in its dossier.

                        consensus_obj = forecast.get("consensus") if forecast else None

                        if not gemini_authoritative and consensus_obj and isinstance(consensus_obj, dict) and not (is_ignore_pass_tech or is_auto_force or is_one_shot or is_eit_family):

                            agree_r = float(consensus_obj.get("agreement_ratio", 1.0) or 1.0)

                            model_spread = float(consensus_obj.get("spread", 0.0) or 0.0)

                            cons_dir = str(consensus_obj.get("consensus_direction", "")).upper()

                            # Disagreement veto: less than 2/3 agreement or extreme probability spread

                            if agree_r < 0.67 or model_spread > 0.25:

                                logger.info(

                                    f"[SaaS Multitenant] 🛑 User {user.get('username')} trade blocked: "

                                    f"Voting Ensemble consensus divergence (agreement: {agree_r*100:.0f}%, spread: {model_spread:.2f})."

                                )

                                if not _nb_bypass("L4035 User  trade blocked"): return

                            # Direction clash veto: if ensemble consensus direction strongly contradicts candidate side

                            if cons_dir in ("DOWN", "BELOW", "NO") and side == "yes":

                                logger.info(

                                    f"[SaaS Multitenant] 🛑 User {user.get('username')} trade blocked: "

                                    f"Side YES contradicts Voting Ensemble consensus {cons_dir}."

                                )

                                if not _nb_bypass("L4049 User  trade blocked"): return

                            elif cons_dir in ("UP", "ABOVE", "YES") and side == "no":

                                logger.info(

                                    f"[SaaS Multitenant] 🛑 User {user.get('username')} trade blocked: "

                                    f"Side NO contradicts Voting Ensemble consensus {cons_dir}."

                                )

                                if not _nb_bypass("L4061 User  trade blocked"): return

                        # Volatility Squeeze Deadzone Veto

                        # When Bollinger Bands are compressing inside Keltner Channels (bb_squeeze is True)

                        # and ATR percentile is low (< 0.20), entering directional binary contracts is coin-flip chop.

                        # Veto directional entries unless trading style is specifically CHOP.

                        is_squeeze = bool(c_eval.get("bb_squeeze", False))

                        atr_pctile = float(c_eval.get("atr_percentile", 0.50) or 0.50)

                        if is_squeeze and atr_pctile < 0.20 and eff_style not in ["CHOP", "CAPITAL_GUARD"] and not (is_ignore_pass_tech or is_auto_force or is_one_shot or is_eit_family):

                            logger.info(

                                f"[SaaS Multitenant] 🛑 User {user.get('username')} trade blocked: "

                                f"Volatility squeeze deadzone active (bb_squeeze=True, atr_percentile={atr_pctile:.2f}). Capital preserved."

                            )

                            if not _nb_bypass("L4085 User  trade blocked"): return

                        # ── USER TOGGLE: EXECUTE OPPOSITE (FADE AI) ──
                        if bool(user.get("execute_opposite", 0)) and side in ("yes", "no") and not _is_decision_model:
                            _orig_side = side.upper()
                            side = "no" if side.lower() == "yes" else "yes"
                            direction = side.upper()
                            logger.info(
                                f"[SaaS Multitenant] 🔄 Execute Opposite TRIGGERED for {user.get('username')}: "
                                f"Inverting AI trade {_orig_side} -> {direction} on {current_interval_id}"
                            )
                            if forecast:
                                forecast = dict(forecast)
                                forecast["direction"] = direction
                                _opp_catalyst = f"🔄 Execute Opposite: Inverted AI trade from {_orig_side} to {direction}"
                                forecast["catalysts"] = [_opp_catalyst] + list(forecast.get("catalysts") or [])

                        raw_ask = active_m.get(f"{side}_ask")

                        market_price = float(raw_ask) if raw_ask is not None else 0.0

                        # ── TIME-IN-CANDLE DISCIPLINE GUARD ──────────────────────────────────
                        # Historical audit proves initial entries after T+300s (5m) suffer severe theta decay
                        # (25.0% WR vs 50.0% in opening 3m). Initial entries are strictly confined to the first 300s!
                        _is_chop_trade_pre = bool(forecast.get("is_chop_trade", False))
                        _is_eit_pre = is_eit_family or bool(forecast.get("is_eit_trade", False)) or _is_chop_trade_pre
                        _is_swarm_override_pre = (
                            not _is_eit_pre
                            and (
                                bool(forecast.get("agent_override"))
                                or ("swarm" in str(forecast.get("model", "")).lower())
                                or str(forecast.get("playbook", "")) == "SWARM_DESK"
                            )
                        )
                        if _is_swarm_override_pre and _is_initial_entry and sec_elapsed > 240:
                            logger.info(
                                f"[SaaS Multitenant] 🛑 SWARM EARLY-ENTRY WINDOW BLOCK: {current_interval_id} is at T+{sec_elapsed:.0f}s (> 240s max). "
                                f"Skipping late pullback fill for {user.get('username')} to prevent adverse selection."
                            )
                            if not _nb_bypass("L4124 SWARM EARLY-ENTRY WINDOW BLOCK:  is at"): return
                        _is_live_mode_pre = str(user.get("crypto_trading_mode") or "PAPER").upper().strip() == "LIVE"
                        if _is_swarm_override_pre and _is_live_mode_pre and float(conf or 0.0) < 74.0:
                            logger.info(
                                f"[SaaS Multitenant] 🛑 SWARM LIVE CONVICTION FLOOR: {current_interval_id} conf={float(conf or 0.0):.1f}% < 74.0% "
                                f"for {user.get('username')} (LIVE). Standing down."
                            )
                            if not _nb_bypass("L4131 SWARM LIVE CONVICTION FLOOR:  conf="): return
                        # Absolute Late-Entry Cutoff: Block all new entries when seconds_left < 240s (sec_elapsed > 660s)
                        if _is_initial_entry and (sec_elapsed > 660 or (900 - sec_elapsed) < 240):
                            logger.info(
                                f"[SaaS Multitenant] 🛑 LATE-INTERVAL ENTRY CUTOFF: {current_interval_id} is at T+{sec_elapsed:.0f}s (< 240s left). "
                                f"Blocking entry for {user.get('username')} to eliminate unprotected terminal gamma risk."
                            )
                            if not _nb_bypass("L4138 LATE-INTERVAL ENTRY CUTOFF:  is at T+"): return
                        if _is_initial_entry and sec_elapsed > 300 and not (is_pure_ai or is_auto_force or is_one_shot or is_eit_family or _is_swarm_override_pre or _is_chop_trade_pre or _is_eit_pre):
                            logger.info(
                                f"[SaaS Multitenant] 🛑 LATE-INTERVAL ENTRY GUARD: {current_interval_id} is at T+{sec_elapsed:.0f}s (> 300s max opening window). "
                                f"Skipping stale entry for {user.get('username')} to prevent late-candle theta decay."
                            )
                            if not _nb_bypass("L4144 LATE-INTERVAL ENTRY GUARD:  is at T+"): return

                        # ── EMPIRICAL ENTRY CORRIDOR ENFORCEMENT ──────────────────────────────

                        # Derived from forensic audit of 2,455 bot trades:

                        #   < 35¢  → 20.5% WR,  -$369 net PnL  (total anchor drag)

                        #   35–46¢ → 33.1% WR, -$1,341 net PnL  (biggest single loss pool)

                        #   46–55¢ → 37.8% WR,  -$480 net PnL  (edge of profitability)

                        #   56–65¢ → 49.9% WR,   -$49 net PnL  (near-breakeven)

                        #   ≥ 66¢  → 63.6% WR,   -$41 net PnL  (wins but fee drag kills it)

                        # HARD FLOOR: 0.46 default; 0.56 Strict Momentum for Users 4 (Prep109) & 5 (Mattroccett).

                        # HARD CEILING: $0.62 default cap to ensure favorable risk/reward asymmetry.

                        # Forbid buying contracts priced above $0.62 unless conviction is exceptional (>85% or Grade A+).

                        # ── STRICT USER MANDATE: ITM ENTRY CORRIDOR $0.50-$0.68 (entry_rules.json) ──
                        from backend.btc.edge_model import corridor_bounds
                        _corridor_min, _corridor_max = corridor_bounds()
                        MINIMUM_CORRIDOR_FLOOR = _corridor_min

                        sniper_discount_authorized = False

                        if market_price < MINIMUM_CORRIDOR_FLOOR:
                            # Never blindly flip < $0.50 OTM contracts to the opposite side; block cleanly.
                            logger.warning(
                                f"[SaaS Multitenant] 🛑 SUB-{int(MINIMUM_CORRIDOR_FLOOR * 100)}¢ FLOOR BLOCK for {current_interval_id} "
                                f"(user={user.get('username')}): {direction} ask ${market_price:.2f} < ${MINIMUM_CORRIDOR_FLOOR:.2f}. "
                                f"Blind OTM side flipping disabled."
                            )
                            return

                        # ── EIT PULLBACK SNIPER STALKER EVALUATION ────────────────────────────

                        if is_eit_pullback_sniper and _is_initial_entry:

                            try:

                                from backend.btc.eit_pullback_sniper import evaluate_pullback_sniper_tick

                                cur_side_ask = yes_ask if side == "yes" else no_ask

                                _sniper_df1m = _get_cycle_candles("1m", 60)
                                sniper_res = evaluate_pullback_sniper_tick(

                                    user_id=int(user.get("id") or 0),

                                    interval_id=str(current_interval_id),

                                    asset=self.asset,

                                    target_side=direction,

                                    current_ask=float(cur_side_ask or market_price),

                                    current_spot=c_close_top,

                                    strike=strike,

                                    sec_elapsed=sec_elapsed,

                                    df_ind_1m=_sniper_df1m,

                                    df_ind_15m=df_ind_base,

                                    user_max_wait_minutes=eit_sniper_wait_min,

                                )

                                s_action = sniper_res.get("action", "WAIT")

                                if s_action == "WAIT":

                                    logger.info(

                                        f"[SaaS Multitenant] 🎯 EIT Pullback Sniper STALKING for {user.get('username')}: "

                                        f"{sniper_res.get('reason')}"

                                    )

                                    if not _nb_bypass("L4231 EIT Pullback Sniper STALKING for"): return

                                elif s_action == "BLOCK_THESIS_BROKEN":

                                    logger.warning(

                                        f"[SaaS Multitenant] 🛑 EIT Pullback Sniper BLOCKED for {user.get('username')}: "

                                        f"{sniper_res.get('reason')}"

                                    )

                                    if not _nb_bypass("L4243 EIT Pullback Sniper BLOCKED for"): return

                                elif s_action in ("FIRE_SNIPE", "FIRE_DEADLINE"):

                                    sniper_discount_authorized = True

                                    side = str(sniper_res.get("target_side", direction)).lower()

                                    direction = side.upper()

                                    raw_ask = active_m.get(f"{side}_ask")

                                    market_price = float(raw_ask) if raw_ask is not None else market_price

                                    forecast["catalysts"] = [sniper_res.get("reason")] + list(forecast.get("catalysts") or [])

                                    logger.info(

                                        f"[SaaS Multitenant] ⚡ EIT Pullback Sniper EXECUTING for {user.get('username')}: "

                                        f"{sniper_res.get('reason')}"

                                    )

                            except Exception as _snip_err:

                                logger.error(f"[SaaS Multitenant] EIT Pullback Sniper error (proceeding normal): {_snip_err}")

                        _uid = int(user.get("id") or 0)

                        is_chop_trade = bool(forecast.get("is_chop_trade", False))
                        is_eit_active = is_eit_family or bool(forecast.get("is_eit_trade", False)) or is_chop_trade
                        _is_swarm_override = (
                            not is_eit_active
                            and (
                                bool(forecast.get("agent_override"))
                                or ("swarm" in str(forecast.get("model", "")).lower())
                                or str(forecast.get("playbook", "")) == "SWARM_DESK"
                            )
                        )

                        # Tradable corridor strictly capped at $0.50 - $0.68 (entry_rules.json; hard max fill cap)
                        EMPIRICAL_FLOOR = _corridor_min
                        effective_ceiling = _corridor_max

                        _eff_user_mode = str(user.get('crypto_trading_mode') or user.get('trading_mode', 'PAPER')).upper()

                        if market_price > effective_ceiling:

                            logger.warning(

                                f"[SaaS Multitenant] 🛑 ABOVE-{int(effective_ceiling * 100)}¢ MAX FILL CAP BLOCK ({_eff_user_mode}) for {current_interval_id} (user={user.get('username')}): "

                                f"ask ${market_price:.2f} exceeds strict ${effective_ceiling:.2f} ceiling."

                            )

                            return

                        if market_price < EMPIRICAL_FLOOR or market_price > effective_ceiling:

                            logger.warning(

                                f"[SaaS Multitenant] EMPIRICAL CORRIDOR BLOCK for {current_interval_id} (user={user.get('username')}): "

                                f"ask ${market_price:.2f} outside validated range "

                                f"[${EMPIRICAL_FLOOR:.2f}, ${effective_ceiling:.2f}] for {eff_style}."

                            )

                            return

                        # ── SCENARIO 2: CLAUDE HAIKU 5.5 SENTINEL RADAR MID-INTERVAL VERIFICATION ──

                        # If entering after the initial opening window (sec_elapsed >= 120s up to 600s),

                        # invoke Claude Haiku 5.5 to verify trend confirmation, lack of adverse wick rejection,

                        # and corridor safety before firing the entry!

                        if is_gemini_every_interval and not gemini_authoritative and sec_elapsed >= 300 and sec_elapsed <= 540:

                            try:

                                from backend.btc.haiku_sentinel import evaluate_sentinel_reentry

                                sentinel_res = evaluate_sentinel_reentry(

                                    asset=self.asset,

                                    interval_id=current_interval_id,

                                    strike=strike,

                                    spot=c_close_top,

                                    sec_elapsed=sec_elapsed,

                                    active_m=active_m,

                                    df_ind=df_ind_base,

                                    candidate_side=side,

                                    candidate_ask=market_price,

                                    corridor_floor=EMPIRICAL_FLOOR,

                                    corridor_ceiling=effective_ceiling,

                                )

                                if sentinel_res.get("approved"):

                                    logger.info(

                                        f"[SaaS Multitenant] ⚡ Claude Haiku 5.5 Sentinel APPROVED mid-interval re-entry for {user.get('username')} "

                                        f"on {current_interval_id}: BUY {side.upper()} @ ${market_price:.2f} ({sentinel_res.get('confidence', 65):.0f}%) — "

                                        f"{sentinel_res.get('reason')} [model={sentinel_res.get('model')}, latency={sentinel_res.get('latency_s', 0):.2f}s]"

                                    )

                                    forecast["catalysts"] = [

                                        f"Claude Haiku 5.5 Sentinel ({sentinel_res.get('confidence', 65):.0f}%): {sentinel_res.get('reason')}"

                                    ] + list(forecast.get("catalysts") or [])

                                else:

                                    # Under Every-Interval Mandate, never drop the trade on WAIT.

                                    # Use Sentinel's directional bias or ride spot momentum.

                                    s_dir = str(sentinel_res.get("direction", "")).upper()

                                    if s_dir in ("YES", "NO"):

                                        side = s_dir.lower()

                                        direction = s_dir

                                        raw_ask = active_m.get(f"{side}_ask")

                                        if raw_ask is not None: market_price = float(raw_ask)

                                    logger.info(

                                        f"[SaaS Multitenant] ⚡ Every-Interval Active Fire: Sentinel returned {sentinel_res.get('action')}, "

                                        f"forcing execution on {side.upper()} @ ${market_price:.2f} for {user.get('username')}"

                                    )

                            except Exception as _sentinel_err:

                                logger.warning(f"[SaaS Multitenant] Claude Haiku 5.5 Sentinel error (proceeding with corridor check): {_sentinel_err}")

                            if market_price < EMPIRICAL_FLOOR or market_price > effective_ceiling:

                                logger.warning(

                                    f"[SaaS Multitenant] 🛑 ENTRY CORRIDOR BLOCK (post-Sentinel) for {current_interval_id} (user={user.get('username')}): "

                                    f"ask ${market_price:.2f} outside strict [${EMPIRICAL_FLOOR:.2f}, ${effective_ceiling:.2f}] corridor."

                                )

                                return

                        # ── BID-ASK SPREAD & ORDERBOOK LIQUIDITY GATE ─────────────────────────

                        # Prevents entering illiquid 15m contracts (e.g. AUDUSD/GOLD with a 53c spread)

                        # where a $0.57 ask sits above a $0.04 bid, causing an instant -89% mark-to-market stop-loss.

                        raw_bid = active_m.get(f"{side}_bid")

                        bid_price = float(raw_bid) if raw_bid is not None else 0.0

                        if bid_price <= 0.0:

                            other_ask = active_m.get("no_ask" if side == "yes" else "yes_ask")

                            if other_ask is not None and float(other_ask) > 0.0:

                                bid_price = round(1.0 - float(other_ask), 4)

                        book_spread = round(market_price - bid_price, 4) if bid_price > 0 else 0.99

                        # Strict orderbook spread guard: In LIVE trading, never cross a spread > $0.05
                        # to prevent giving away 10c-15c of immediate edge to Kalshi market makers upon entry.
                        _max_allowed_spread = 0.05 if _eff_user_mode == "LIVE" else 0.10

                        if (bid_price < 0.10 or book_spread > _max_allowed_spread) and not (is_auto_force or is_one_shot or _is_swarm_override):

                            logger.warning(

                                f"[SaaS Multitenant] ILLIQUID SPREAD BLOCK ({_eff_user_mode}) for {current_interval_id} (user={user.get('username')}): "

                                f"{side.upper()} bid=${bid_price:.2f} / ask=${market_price:.2f} (spread=${book_spread:.2f} > ${_max_allowed_spread:.2f} max)."

                            )

                            return

                        # Multi-entry / DCA Discipline Guard (maximum 2 entries on same contract)

                        prior_entries = [
                            t for t in user_hist_cache.get(user['id'], (None, []))[1]
                            if t.get("ticker") == current_interval_id and not str(t.get("id", "")).endswith("-p1")
                        ]

                        entry_num = len(prior_entries) + 1

                        if entry_num > 2 and u_source != "RL_SCALPER":

                            logger.info(f"[SaaS Multitenant] User {user.get('username')} skipped re-entry #{entry_num}: maximum 2 entries per 15m candle reached.")

                            return

                        if entry_num > 1 and u_source != "RL_SCALPER":

                            from backend.btc.auto_executor.remediations import (
                                SECOND_ENTRY_CORRIDOR_MAX,
                                evaluate_second_entry_gate,
                            )

                            if isinstance(_dir_conf_res, dict) and "score" in _dir_conf_res:
                                _dc_reentry = float(_dc_score or 0.0)
                            elif isinstance(forecast, dict) and "directional_confluence_score" in (forecast.get("raw_features") or {}):
                                try:
                                    _dc_reentry = float((forecast.get("raw_features") or {}).get("directional_confluence_score") or 0.0)
                                except (TypeError, ValueError):
                                    _dc_reentry = None
                            else:
                                _dc_reentry = None

                            _cvd_reentry = None
                            try:
                                if df_ind_target is not None and len(df_ind_target) > 0:
                                    _last_ind_re = df_ind_target.iloc[-1]
                                    if hasattr(_last_ind_re, "get"):
                                        _cvd_reentry = _last_ind_re.get("cvd_acceleration")
                                if _cvd_reentry is None and isinstance(forecast, dict):
                                    _cvd_reentry = (forecast.get("raw_features") or {}).get("cvd_acceleration")
                            except Exception:
                                _cvd_reentry = None

                            _re_gate = evaluate_second_entry_gate(
                                side=side,
                                entry_num=entry_num,
                                market_price=market_price,
                                sec_left=sec_left,
                                last_trade=prior_entries[0] if prior_entries else None,
                                dc_score=_dc_reentry,
                                cvd_acceleration=_cvd_reentry,
                                empirical_floor=EMPIRICAL_FLOOR,
                                reentry_max_ask=float(user.get("second_entry_max_ask", SECOND_ENTRY_CORRIDOR_MAX) or SECOND_ENTRY_CORRIDOR_MAX),
                                effective_ceiling=effective_ceiling,
                                reentry_after_stop_loss=bool(user.get("reentry_after_stop_loss", 0)),
                                has_open_prior=any(str(pt.get("status", "")).upper() == "OPEN" for pt in prior_entries),
                                is_auto_force=bool(is_auto_force),
                                is_ignore_pass_tech=bool(is_ignore_pass_tech),
                                is_one_shot=bool(is_one_shot),
                            )
                            if not _re_gate["allowed"]:
                                logger.info(
                                    f"[SaaS Multitenant] User {user.get('username')} skipped re-entry #{entry_num}: {_re_gate['reason']}"
                                )
                                return

                        # Daily limits & Global Circuit Breaker (S7: share ONE get_today_activity call)
                        from backend.database.trade_store import TradeStore, daily_limit_reason
                        _lim_mode = user.get('crypto_trading_mode') or user.get('trading_mode', 'PAPER')
                        _today_act_shared = TradeStore.get_today_activity(user['id'], _lim_mode)

                        limit_reason = daily_limit_reason(user, _lim_mode, today_activity=_today_act_shared)

                        if limit_reason:

                            _log_key = (user['id'], limit_reason.split(' (')[0], datetime.now().date())

                            if _log_key not in _daily_limit_logged:

                                _daily_limit_logged.add(_log_key)

                                logger.info(f"[SaaS Multitenant] {user.get('username')}: {limit_reason}. No more bot trades today.")

                            return

                        # Global Cross-Universe Circuit Breaker

                        from backend.engine.portfolio_governor import get_portfolio_governor

                        governor = get_portfolio_governor()

                        tripped, trip_reason = governor.check_global_circuit_breaker(user, mode=_lim_mode, today_activity=_today_act_shared)

                        if tripped:

                            _log_key = (user['id'], "GLOBAL_CIRCUIT_BREAKER", datetime.now().date())

                            if _log_key not in _daily_limit_logged:

                                _daily_limit_logged.add(_log_key)

                                logger.warning(f"[SaaS Multitenant] {user.get('username')}: Global Circuit Breaker Tripped ({trip_reason}). Halting all universe execution.")

                            return

                        # Entry rules (audit #4): only the allowed assets, at or above the minimum entry

                        # price - see backend/btc/edge_model.py and backend/data/entry_rules.json.

                        # The old probability-based Edge Guard stays removed: the forecast % carries no

                        # information beyond the price. No exemptions: one-shot, the RL scalper and Gemini
                        # every-interval entries are held to the same rules.
                        from backend.btc.edge_model import check_edge_gate, check_entry_rules
                        _rules_ok, _rules_why = check_entry_rules(current_interval_id, market_price)
                        if not _rules_ok:
                            _log_key = (user['id'], current_interval_id, "ENTRY_RULES")
                            if _log_key not in _daily_limit_logged:
                                _daily_limit_logged.add(_log_key)
                                logger.info(f"[SaaS Multitenant] Entry rules: {user.get('username')} skipped {side.upper()} "
                                            f"@ {market_price:.2f} on {current_interval_id}: {_rules_why}")
                            return

                        if not is_one_shot and not _is_swarm_override and u_source != "RL_SCALPER":

                            if not is_auto_force and not is_pure_ai and bool(user.get("edge_gate_enabled", 1)):

                                _edge_ok, _edge_why, _ = check_edge_gate(
                                    current_interval_id,
                                    side,
                                    market_price,
                                    min_edge_cents=float(user.get("min_edge_cents", 0.0) or 0.0),
                                )

                                if not _edge_ok:

                                    _log_key = (user['id'], current_interval_id, "EDGE_GATE")

                                    if _log_key not in _daily_limit_logged:

                                        _daily_limit_logged.add(_log_key)

                                        logger.info(f"[SaaS Multitenant] Edge model gate: {user.get('username')} skipped {side.upper()} "

                                                    f"@ {market_price:.2f} on {current_interval_id}: {_edge_why}")

                                    return

                        _rf_sz = _ms_raw if isinstance(_ms_raw, dict) else {}
                        _c_ind_row = df_ind_target.iloc[-1] if (df_ind_target is not None and len(df_ind_target) > 0) else {}
                        _cvd_acc_val = _rf_sz.get("cvd_acceleration")
                        if _cvd_acc_val is None and hasattr(_c_ind_row, "get"):
                            _cvd_acc_val = _c_ind_row.get("cvd_acceleration")
                        _vol_pct_val = _rf_sz.get("vol_regime_percentile")
                        if _vol_pct_val is None and hasattr(_c_ind_row, "get"):
                            _vol_pct_val = _c_ind_row.get("vol_regime_percentile")
                        if _vol_pct_val is None and isinstance(forecast, dict):
                            _vol_pct_val = forecast.get("vol_regime_percentile")
                        _vp_norm = None
                        if _vol_pct_val is not None:
                            try:
                                _vp_cand = float(_vol_pct_val)
                                if math.isfinite(_vp_cand):
                                    _vp_norm = (_vp_cand / 100.0) if (1.0 < _vp_cand <= 100.0) else max(0.0, min(1.0, _vp_cand))
                            except (TypeError, ValueError):
                                _vp_norm = None

                        # Prophet Quantitative Net-EV & Low-Vol Chop Guard (applies to Pure AI & EIT; only One-Shot/AutoForce override)
                        _side_ev_c = None
                        try:
                            from backend.btc.prophet_engine import compute_prophet_fair_value
                            _c_po = _c_ind_row
                            _po_res = compute_prophet_fair_value(
                                asset=str(self.asset).upper(),
                                spot=float(c_close_top or strike),
                                strike=float(strike),
                                sec_remaining=float(sec_left),
                                yes_ask=float(active_m.get("yes_ask") or 0.0),
                                no_ask=float(active_m.get("no_ask") or 0.0),
                                rsi_15m=float(_ms_raw.get("rsi", _c_po.get("rsi", 50.0)) or 50.0),
                                bb_b_15m=float(_c_po.get("bb_b", 0.50) or 0.50),
                            )
                            _side_ev_c = _po_res.get("ev_yes_cents") if side == "yes" else _po_res.get("ev_no_cents")
                            _side_p_pct = _po_res.get("p_prophet_yes_pct") if side == "yes" else _po_res.get("p_prophet_no_pct")
                            if isinstance(forecast, dict):
                                forecast["prophet_net_ev_cents"] = _side_ev_c
                                forecast["prophet_prob_pct"] = _side_p_pct
                            _bypass_prophet = bool(
                                is_auto_force
                                or is_one_shot
                                or is_pure_ai
                                or ("qwen" in str((forecast or {}).get("model", "")).lower())
                                or ("shadow_ai" in str((forecast or {}).get("model", "")).lower())
                            )
                            if _side_ev_c is not None and float(_side_ev_c) < 0.0 and not _bypass_prophet:
                                logger.info(
                                    f"[SaaS Multitenant] PROPHET NEGATIVE-EV GUARD: {user.get('username')} skipped {side.upper()} @ ${market_price:.2f} "
                                    f"(P_prophet={_side_p_pct}%, NetEV={_side_ev_c}c < 0.0c after Kalshi fee)."
                                )
                                if not _nb_bypass("L4651 PROPHET NEGATIVE-EV GUARD:  skipped"): return
                            if (
                                _vp_norm is not None
                                and _vp_norm < 0.25
                                and _side_ev_c is not None
                                and float(_side_ev_c) < 0.0
                                and not _bypass_prophet
                            ):
                                logger.info(
                                    f"[SaaS Multitenant] PROPHET LOW-VOL NEGATIVE-EV GUARD: {user.get('username')} skipped {side.upper()} @ ${market_price:.2f} "
                                    f"(volPct={_vp_norm:.2f} < 0.25, NetEV={_side_ev_c}c < 0.0c)."
                                )
                                if not _nb_bypass("L4663 PROPHET LOW-VOL NEGATIVE-EV GUARD:  sk"): return
                        except Exception as _po_exec_err:
                            logger.debug(f"[SaaS Multitenant] Prophet EV telemetry skipped: {_po_exec_err}")

                        if (
                            _vp_norm is not None
                            and _vp_norm < 0.15
                            and not (is_auto_force or is_one_shot or is_pure_ai or gemini_authoritative)
                            and not (bool(is_unanimous) and _side_ev_c is not None and float(_side_ev_c) >= 2.0)
                        ):
                            logger.info(
                                f"[SaaS Multitenant] DEAD LOW-VOL CHOP GUARD: {user.get('username')} skipped {side.upper()} @ ${market_price:.2f} "
                                f"(volPct={_vp_norm:.2f} < 0.15 compressed chop)."
                            )
                            if not _nb_bypass("L4677 DEAD LOW-VOL CHOP GUARD:  skipped"): return

                        user_mode = user.get('crypto_trading_mode') or user.get('trading_mode', 'PAPER')
                        from backend.btc.auto_executor.remediations import compute_selective_risk_budget
                        _base_cfg_size = _resolve_effective_trade_size(user, user_mode)
                        _risk_budget = compute_selective_risk_budget(
                            base_size_dollars=_base_cfg_size,
                            asset=self.asset,
                            side=side,
                            entry_price=market_price,
                            confidence=float(conf or 65.0),
                            dc_score=_dc_score,
                            cvd_acceleration=_cvd_acc_val,
                            vol_percentile=_vol_pct_val,
                            delta_strike=delta_strike,
                            is_bullish_uptrend=is_bullish_uptrend,
                            is_one_shot=bool(is_one_shot or is_auto_force or is_pure_ai or gemini_authoritative),
                            price_floor=EMPIRICAL_FLOOR,
                        )
                        if not _risk_budget["allowed"]:
                            logger.warning(
                                f"[SaaS Multitenant] Selective Quality Gate blocked {current_interval_id} for {user.get('username')}: "
                                f"{_risk_budget['block_reason']}"
                            )
                            if not _nb_bypass("L4701 Selective Quality Gate blocked  for"): return

                        if is_pure_ai or gemini_authoritative:
                            _risk_budget["size_multiplier"] = 1.0
                            _risk_budget["reasons"] = ["pure_ai_full_size"]
                            _risk_budget["risk_tier"] = "PURE_AI_FULL"

                        # Macro Downtrend Hard Gate: In a severe macro downtrend (1H Bearish / bottom quartile of 24h range with negative CVD),
                        # never buy YES on any crypto asset into a counter-trend 1m bounce unless local conviction >= 85% OR real-time trend shift confirmed.
                        try:
                            _rf_macro = _ms_raw if isinstance(_ms_raw, dict) and _ms_raw else (forecast.get("raw_features", {}) if isinstance(forecast, dict) else {})
                            _m_1h = str(_rf_macro.get("trend_1h") or "").upper()
                            _r_pos = float(_rf_macro.get("range_24h_pos") if _rf_macro.get("range_24h_pos") is not None else 0.50)
                            _cvd_val = float(_rf_macro.get("cvd_value") or 0.0)
                            _m_rsi = float(_rf_macro.get("rsi") if _rf_macro.get("rsi") is not None else 50.0)
                            _m_obi = float(_rf_macro.get("orderbook_imbalance") if _rf_macro.get("orderbook_imbalance") is not None else 0.0)
                            _m_roc15 = float(_rf_macro.get("roc_15m") or 0.0)
                            _m_cvd_acc = float(_rf_macro.get("cvd_acceleration") or 0.0)
                            _m_k_yes = float(_rf_macro.get("kalshi_yes_prob") or 50.0)
                            _m_e9 = float(_rf_macro.get("ema_9") or 0.0)
                            _m_e21 = float(_rf_macro.get("ema_21") or 0.0)
                            _bull_shift_votes = (
                                int(float(c_close_top) > float(strike) and _m_e9 > _m_e21 > 0)
                                + int(_m_roc15 > 0.08 or _m_cvd_acc > 0.0)
                                + int(_r_pos < 0.10 or _m_rsi < 35.0)
                                + int(_m_k_yes > 52.0 or _m_obi < -5.0)
                            )
                            _is_swarm_desk_auth = bool(forecast.get("agent_override")) or str(forecast.get("playbook", "")) in ("SWARM_DESK", "SHADOW_AI")
                            _is_bull_trend_shift = (_bull_shift_votes >= 3)
                            if not _is_swarm_desk_auth and side.upper() == "YES" and _m_1h in ("BEARISH", "DOWN", "STRONG_DOWN") and (_cvd_val < 0 or _r_pos < 0.25) and not _is_bull_trend_shift:
                                if float(conf or 0.0) < 85.0:
                                    logger.warning(
                                        f"[SaaS Multitenant] 🛑 Macro Downtrend Gate: {user.get('username')} blocked {self.asset} YES "
                                        f"into 1H {_m_1h} downtrend (range_24h={_r_pos:.2f}, cvd={_cvd_val:+.0f}, conf={float(conf or 0):.1f}% < 85%)."
                                    )
                                    if not _nb_bypass("L4736 Macro Downtrend Gate:  blocked"): return
                        except Exception as _macro_gate_err:
                            logger.debug(f"[SaaS Multitenant] Macro gate check skipped: {_macro_gate_err}")

                        # Bottom-5% Range & Negative-OBI Exhaustion Shield:
                        # Avoid shorting (NO) at extreme 24h lows (range_24h_pos < 0.05 & RSI < 25) or into negative L2 OBI (< -5%),
                        # which empirically trigger 60.8%-66.7% mean-reversion bounces unless conviction >= 85%.
                        try:
                            _rf_exh = _ms_raw if isinstance(_ms_raw, dict) and _ms_raw else (forecast.get("raw_features", {}) if isinstance(forecast, dict) else {})
                            _exh_r_pos = float(_rf_exh.get("range_24h_pos") if _rf_exh.get("range_24h_pos") is not None else 0.50)
                            _exh_rsi = float(_rf_exh.get("rsi") if _rf_exh.get("rsi") is not None else 50.0)
                            _exh_obi = float(_rf_exh.get("orderbook_imbalance") if _rf_exh.get("orderbook_imbalance") is not None else 0.0)
                            _is_swarm_desk_exh = bool(forecast.get("agent_override")) or str(forecast.get("playbook", "")) in ("SWARM_DESK", "SHADOW_AI")
                            if not _is_swarm_desk_exh and side.upper() == "NO" and not is_one_shot and float(conf or 0.0) < 85.0:
                                if (_exh_r_pos < 0.05 and _exh_rsi < 25.0) or _exh_obi < -5.0:
                                    logger.warning(
                                        f"[SaaS Multitenant] 🛡️ Exhaustion & Negative-OBI Shield: {user.get('username')} blocked {self.asset} NO "
                                        f"(range_24h={_exh_r_pos:.2f}, rsi={_exh_rsi:.1f}, obi={_exh_obi:+.1f}%, conf={float(conf or 0):.1f}% < 85%)."
                                    )
                                    if not _nb_bypass("L4755 Exhaustion & Negative-OBI Shield:  blo"): return
                        except Exception as _exh_gate_err:
                            logger.debug(f"[SaaS Multitenant] Exhaustion shield check skipped: {_exh_gate_err}")

                        # BTC Self-Macro Alignment / Stretched 1H Exhaustion Resolution (28k Kalshi calibration):
                        # Only follow mild 1H trend (0.05% <= |roc_1h| < 0.25%); beyond ±0.25%, 1H moves mean-revert (+3.2c to +4.8c EV).
                        if self.asset.upper() == "BTC":
                            try:
                                _btc_mtf_v = _get_cycle_btc_mtf()
                                _b_1h_t = str(_btc_mtf_v.get("trend_1h_macro") or "").upper()
                                _b_1h_roc = float(_btc_mtf_v.get("roc_1h") or 0.0)
                                _b_15_roc = float(_btc_mtf_v.get("roc_15m") or 0.0)
                                if abs(_b_1h_roc) < 0.25:
                                    if side.upper() == "YES" and _b_1h_t in ("BEARISH", "DOWN", "STRONG_DOWN") and _b_1h_roc <= -0.05:
                                        _macro_no_ask = (float(no_ask) / 100.0) if float(no_ask or 0.0) > 1.0 else float(no_ask or 0.0)
                                        if 0.39 <= _macro_no_ask <= 0.68:
                                            side = "NO"
                                            market_price = _macro_no_ask
                                            logger.info(
                                                f"[SaaS Multitenant] 🔄 BTC Macro Trend Gate: Flipped {user.get('username')} BTC YES -> NO @ ${_macro_no_ask:.2f} "
                                                f"to align with mild 1H macro trend ({_b_1h_t}, roc_1h={_b_1h_roc:+.3f}%)."
                                            )
                                        else:
                                            logger.warning(
                                                f"[SaaS Multitenant] 🛡️ BTC Macro Trend Gate: {user.get('username')} blocked BTC YES "
                                                f"opposing mild BTC 1H trend ({_b_1h_t}, roc_1h={_b_1h_roc:+.3f}%; macro NO ask ${_macro_no_ask:.2f} outside [$0.39, $0.68])."
                                            )
                                            if not _nb_bypass("L4782 BTC Macro Trend Gate:  blocked BTC YES"): return
                                    elif side.upper() == "NO" and _b_1h_t in ("BULLISH", "UP", "STRONG_UP") and _b_1h_roc >= 0.05:
                                        _macro_yes_ask = (float(yes_ask) / 100.0) if float(yes_ask or 0.0) > 1.0 else float(yes_ask or 0.0)
                                        if 0.39 <= _macro_yes_ask <= 0.68:
                                            side = "YES"
                                            market_price = _macro_yes_ask
                                            logger.info(
                                                f"[SaaS Multitenant] 🔄 BTC Macro Trend Gate: Flipped {user.get('username')} BTC NO -> YES @ ${_macro_yes_ask:.2f} "
                                                f"to align with mild 1H macro trend ({_b_1h_t}, roc_1h={_b_1h_roc:+.3f}%)."
                                            )
                                        else:
                                            logger.warning(
                                                f"[SaaS Multitenant] 🛡️ BTC Macro Trend Gate: {user.get('username')} blocked BTC NO "
                                                f"opposing mild BTC 1H trend ({_b_1h_t}, roc_1h={_b_1h_roc:+.3f}%; macro YES ask ${_macro_yes_ask:.2f} outside [$0.39, $0.68])."
                                            )
                                            if not _nb_bypass("L4797 BTC Macro Trend Gate:  blocked BTC NO"): return
                                else:
                                    _exh_act_m, _exh_side_m, _exh_ask_m = _resolve_1h_exhaustion(side, _b_1h_roc, _b_15_roc, yes_ask, no_ask, asset=self.asset)
                                    if _exh_act_m == "FLIP":
                                        logger.info(
                                            f"[SaaS Multitenant] 🔄 BTC 1H Exhaustion Gate: Flipped {user.get('username')} BTC {side.upper()} -> {_exh_side_m} @ ${_exh_ask_m:.2f} "
                                            f"(stretched 1H={_b_1h_roc:+.3f}%, 15m={_b_15_roc:+.3f}%)."
                                        )
                                        side = _exh_side_m
                                        market_price = _exh_ask_m
                            except Exception as _btc_macro_err:
                                logger.debug(f"[SaaS Multitenant] BTC macro alignment check skipped: {_btc_macro_err}")

                        # Cross-Asset Beta Mandate / High-Beta Satellite Gate (disabled)
                        if False and self.asset.upper() in ("SOL",):
                            try:
                                _iv_parts = str(current_interval_id or "").split("-", 1)
                                if len(_iv_parts) == 2 and _iv_parts[1]:
                                    _win_suffix = _iv_parts[1]
                                    _btc_side = None

                                    # 1. Check user's in-memory trade history cache for active BTC trade in this window
                                    _u_trades = user_hist_cache.get(user['id'], (None, []))[1]
                                    for _pt in reversed(_u_trades):
                                        _pt_ticker = str(_pt.get("ticker") or "")
                                        if _pt_ticker.startswith("KXBTC15M-") and _pt_ticker.endswith(f"-{_win_suffix}") and _pt.get("status") == "OPEN":
                                            _btc_side = str(_pt.get("side") or "").upper()
                                            break

                                    # 2. Check SQLite trades table if not found in memory
                                    if not _btc_side:
                                        with get_db_connection() as _c_beta:
                                            _btc_open = _c_beta.execute(
                                                """
                                                SELECT side FROM trades
                                                WHERE user_id = ? AND status = 'OPEN'
                                                  AND ticker LIKE ? AND ticker LIKE 'KXBTC15M-%'
                                                LIMIT 1
                                                """,
                                                (user['id'], f"%-{_win_suffix}"),
                                            ).fetchone()
                                            if _btc_open and _btc_open[0]:
                                                _btc_side = str(_btc_open[0]).upper()

                                    # 3. If BTC has an open trade, strictly forbid opposing direction (85% correlation mandate)
                                    if _btc_side and side.upper() != _btc_side:
                                        logger.warning(
                                            f"[SaaS Multitenant] 🛡️ High-Beta Satellite Gate: {user.get('username')} blocked {self.asset} {side.upper()} "
                                            f"opposing BTC {_btc_side} in window {_win_suffix} (85% correlation co-directional alignment strictly enforced)."
                                        )
                                        if not _nb_bypass("L4847 High-Beta Satellite Gate:  blocked"): return

                                    # 4. If BTC has not yet traded in this window, check legacy BTC 1H macro trend ONLY when Empirical15M v2.1 has not already confirmed an edge
                                    _eth_emp_edge = float((forecast or {}).get("empirical_edge_cents", 0.0) or 0.0)
                                    if not _btc_side and _eth_emp_edge < 2.0:
                                        from backend.btc.intelligence_enhancer import compute_multitimeframe_trend_vector
                                        _btc_mtf_v = compute_multitimeframe_trend_vector(None, "BTC")
                                        _b_1h_t = str(_btc_mtf_v.get("trend_1h_macro") or "").upper()
                                        if side.upper() == "YES" and _b_1h_t in ("BEARISH", "DOWN", "STRONG_DOWN"):
                                            logger.warning(
                                                f"[SaaS Multitenant] 🛡️ High-Beta Satellite Gate: {user.get('username')} blocked {self.asset} YES "
                                                f"opposing BTC 1H macro trend ({_b_1h_t}) prior to BTC window trade (85% correlation enforced)."
                                            )
                                            if not _nb_bypass("L4860 High-Beta Satellite Gate:  blocked"): return
                                        if side.upper() == "NO" and _b_1h_t in ("BULLISH", "UP", "STRONG_UP"):
                                            logger.warning(
                                                f"[SaaS Multitenant] 🛡️ High-Beta Satellite Gate: {user.get('username')} blocked {self.asset} NO "
                                                f"opposing BTC 1H macro trend ({_b_1h_t}) prior to BTC window trade (85% correlation enforced)."
                                            )
                                            if not _nb_bypass("L4866 High-Beta Satellite Gate:  blocked"): return
                            except Exception as _beta_err:
                                logger.debug(f"[SaaS Multitenant] Cross-asset beta alignment check skipped: {_beta_err}")

                        # Correlated 3-asset exposure scaling: if this user already holds OPEN
                        # same-direction 15m crypto trades in the exact same 15m window (BTC/SOL),
                        # scale down incremental size (2nd asset 0.65x, 3rd+ asset 0.45x).
                        try:
                            _iv_parts = str(current_interval_id or "").split("-", 1)
                            if len(_iv_parts) == 2 and _iv_parts[1]:
                                _win_suffix = _iv_parts[1]
                                with get_db_connection() as _c_corr:
                                    _same_dir_cnt = _c_corr.execute(
                                        """
                                        SELECT COUNT(*) FROM trades
                                        WHERE user_id = ? AND status = 'OPEN' AND side = ?
                                          AND ticker != ? AND ticker LIKE ?
                                          AND (ticker LIKE 'KXBTC15M-%' OR ticker LIKE 'KXSOL15M-%')
                                        """,
                                        (user['id'], side.upper(), current_interval_id, f"%-{_win_suffix}"),
                                    ).fetchone()[0]
                                # Correlated window scaling disabled
                                if False and _same_dir_cnt >= 1 and not _is_swarm_override:
                                    _corr_mult = 0.65 if _same_dir_cnt == 1 else 0.45
                                    _risk_budget["size_multiplier"] = round(_risk_budget["size_multiplier"] * _corr_mult, 4)
                                    _risk_budget["reasons"].append(f"corr_{_same_dir_cnt + 1}of3({_corr_mult:.2f}x)")
                                    if _risk_budget["risk_tier"] == "A_PLUS":
                                        _risk_budget["risk_tier"] = "CORR_SCALED"
                        except Exception as _corr_err:
                            logger.debug(f"[SaaS Multitenant] Correlated window scaling check skipped: {_corr_err}")

                        # ── LIVE 1-MINUTE PRICE-ACTION & STRIKE LOCATION CONFIRMATION GATE ──
                        if not (is_one_shot or is_test_market):
                            try:
                                from backend.btc.price_action_gate import evaluate_price_action_confirmation
                                _pa_candles = df_1m_base if 'df_1m_base' in locals() else None
                                if _pa_candles is None or (hasattr(_pa_candles, "empty") and _pa_candles.empty):
                                    _pa_candles = fetch_candles(self.asset, timeframe="1m", limit=60)

                                _pa_res = evaluate_price_action_confirmation(
                                    side=side,
                                    candles_1m=_pa_candles,
                                    spot_price=float(c_close_top or c_close or strike),
                                    strike_price=float(strike),
                                    c_atr=float(c_atr or 0.0),
                                    sec_elapsed=int(sec_elapsed),
                                )

                                if not _pa_res.get("allowed", True):
                                    logger.info(
                                        f"[SaaS Multitenant] ⏳ AWAITING 1M PRICE-ACTION CONFIRMATION for {user.get('username')} "
                                        f"on {self.asset} ({side.upper()}): {_pa_res.get('reason')}. Holding entry until micro momentum confirms."
                                    )
                                    if not _nb_bypass("L4919 AWAITING 1M PRICE-ACTION CONFIRMATION for"): return
                                else:
                                    logger.info(
                                        f"[SaaS Multitenant] 🎯 PRICE ACTION CONFIRMED for {user.get('username')} on {self.asset}: "
                                        f"{_pa_res.get('reason')}"
                                    )
                                    if forecast:
                                        forecast["catalysts"] = [f"🎯 {_pa_res.get('reason')}"] + list(forecast.get("catalysts") or [])
                                    # ── Opposing Wick + Heavy L2 Depth Guard / Flip ──
                                    # Stops shorting NO into >=60% lower-wick hammers on >=+70% heavy bid walls,
                                    # and stops buying YES into >=35% upper-wick rejections (with <=5% LW) or >=60% UW on <=-70% heavy ask walls.
                                    if not (is_one_shot or is_test_market) and self.asset in ("BTC", "ETH"):
                                        try:
                                            from backend.engine.microstructure_engine import MicrostructureEngine
                                            _micro_pa = _pa_res.get("micro_pa") if isinstance(_pa_res.get("micro_pa"), dict) else {}
                                            _uw_r = float(_micro_pa.get("upper_wick_ratio", 0.0) or 0.0)
                                            _lw_r = float(_micro_pa.get("lower_wick_ratio", 0.0) or 0.0)
                                            _ms_snap = MicrostructureEngine.get_microstructure_snapshot(self.asset) or {}
                                            _d5_imb = float(_ms_snap.get("depth_imbalance_top5", 0.0) or 0.0)
                                            _wd_depth_thr = 0.70
                                            _wd_lw_thr = 0.60
                                            _wd_uw_thr = 0.35
                                            try:
                                                from backend.btc.loss_analyzer import loss_analyzer
                                                for _lv in (loss_analyzer.get_loss_regime_vetoes(self.asset) or []):
                                                    if _lv.get("veto_type") == "TIGHTEN_WICK_DEPTH":
                                                        _wd_depth_thr = float(_lv.get("depth_threshold", 0.55) or 0.55)
                                                        _wd_lw_thr = float(_lv.get("lw_threshold", 0.35) or 0.35)
                                                        _wd_uw_thr = float(_lv.get("uw_threshold", 0.30) or 0.30)
                                                        break
                                            except Exception as _swallowed_e:
                                                _log_swallowed("loss_veto_wick_depth", _swallowed_e, "warning")
                                            _fight_no_bottom = (side.upper() == "NO" and _lw_r >= _wd_lw_thr and _d5_imb >= _wd_depth_thr)
                                            _fight_yes_top = (side.upper() == "YES" and _d5_imb <= -_wd_depth_thr and (_uw_r >= 0.60 or (_uw_r >= _wd_uw_thr and _lw_r <= 0.05)))
                                            if _fight_no_bottom or _fight_yes_top:
                                                _wd_opp = "YES" if side.upper() == "NO" else "NO"
                                                _wd_raw = float((yes_ask if _wd_opp == "YES" else no_ask) or 0.0)
                                                _wd_ask = (_wd_raw / 100.0) if _wd_raw > 1.0 else _wd_raw
                                                if EMPIRICAL_FLOOR <= _wd_ask <= effective_ceiling:
                                                    logger.info(
                                                        f"[SaaS Multitenant] 🔄 WICK+DEPTH FLIP for {user.get('username')} on {self.asset}: "
                                                        f"{side.upper()} -> {_wd_opp} @ ${_wd_ask:.2f} (UW={_uw_r*100:.0f}%, LW={_lw_r*100:.0f}%, Top5Depth={_d5_imb*100:+.0f}%)."
                                                    )
                                                    side = _wd_opp.lower()
                                                    direction = _wd_opp
                                                    market_price = _wd_ask
                                                    if isinstance(forecast, dict):
                                                        forecast = dict(forecast)
                                                        forecast["direction"] = _wd_opp
                                                        forecast["side"] = _wd_opp
                                                        forecast["prediction_direction"] = _wd_opp
                                                else:
                                                    logger.info(
                                                        f"[SaaS Multitenant] 🛡️ WICK+DEPTH GUARD blocked {user.get('username')} on {self.asset} {side.upper()}: "
                                                        f"opposing wick+depth (UW={_uw_r*100:.0f}%, LW={_lw_r*100:.0f}%, Top5Depth={_d5_imb*100:+.0f}%; opp {_wd_opp} ask ${_wd_ask:.2f} outside [${EMPIRICAL_FLOOR:.2f}, ${effective_ceiling:.2f}])."
                                                    )
                                                    if not _nb_bypass("L4975 WICK+DEPTH GUARD blocked  on"): return
                                        except Exception as _wd_err:
                                            logger.debug(f"[SaaS Multitenant] Wick+Depth check skipped: {_wd_err}")
                            except Exception as _pa_err:
                                logger.warning(f"[SaaS Multitenant] Price action confirmation gate error: {_pa_err}")

                        # ── LIVE OKX PERP-TO-SPOT LEAD-LAG & TAKER CVD CONFIRMATION GATE ──
                        if not (is_one_shot or is_test_market) and self.asset in ("BTC", "ETH"):
                            try:
                                from backend.btc.okx_flow_collector import evaluate_okx_perp_confirmation
                                _okx_res = evaluate_okx_perp_confirmation(
                                    side=side,
                                    asset=self.asset,
                                    spot_price=float(c_close_top or c_close or strike),
                                )
                                if not _okx_res.get("allowed", True):
                                    logger.info(
                                        f"[SaaS Multitenant] 🛡️ OKX PERP CVD VETO for {user.get('username')} "
                                        f"on {self.asset} ({side.upper()}): {_okx_res.get('reason')}"
                                    )
                                    if not _nb_bypass("L4995 OKX PERP CVD VETO for"): return
                                elif _okx_res.get("code") == "OKX_PERP_CONFIRMED":
                                    logger.info(
                                        f"[SaaS Multitenant] 📊 {_okx_res.get('reason')} for {user.get('username')}"
                                    )
                                    if forecast:
                                        forecast["catalysts"] = [f"📊 {_okx_res.get('reason')}"] + list(forecast.get("catalysts") or [])
                            except Exception as _okx_err:
                                logger.debug(f"[SaaS Multitenant] OKX perp confirmation gate skipped: {_okx_err}")

                        # ── SYMMETRIC ML-FALLBACK DIRECTIONAL ALIGNMENT GUARD ──
                        # Prevents ML-only fallbacks (when no chart setup fired) from entering against bullish/bearish confluence + OKX 5m taker flow.
                        if not (is_one_shot or is_test_market) and self.asset in ("BTC",) and forecast:
                            try:
                                _cats_txt = " | ".join(str(x) for x in (forecast.get("catalysts") or []))
                                _prim_txt = str(forecast.get("primary_edge") or "")
                                _is_ml_fb = ("falling back to ML signal" in _cats_txt) or ("falling back to ML signal" in _prim_txt)
                                if _is_ml_fb:
                                    _conf_score = float(forecast.get("directional_confluence_score", forecast.get("confluence_score", 0.0)) or 0.0)
                                    _rf = forecast.get("raw_features") if isinstance(forecast.get("raw_features"), dict) else {}
                                    _roc_1h = float(_rf.get("roc_1h", forecast.get("roc_1h", 0.0)) or 0.0)
                                    _t5m = float((_okx_res.get("telemetry") or {}).get("taker_5m_imb", 0.0)) if ('_okx_res' in locals() and isinstance(_okx_res, dict)) else 0.0
                                    if side.upper() == "NO" and (_conf_score >= 1.5 or (_t5m >= 0.10 and _roc_1h >= 0.15)):
                                        logger.info(
                                            f"[SaaS Multitenant] 🛡️ ML-FALLBACK ALIGNMENT VETO for {user.get('username')} on {self.asset} NO: "
                                            f"conf={_conf_score:+.1f}, OKX 5m Taker={_t5m*100:+.1f}%, 1H ROC={_roc_1h:+.2f}% oppose NO."
                                        )
                                        if not _nb_bypass("L5022 ML-FALLBACK ALIGNMENT VETO for  on"): return
                                    if side.upper() == "YES" and (_conf_score <= -1.5 or (_t5m <= -0.10 and _roc_1h <= -0.15)):
                                        logger.info(
                                            f"[SaaS Multitenant] 🛡️ ML-FALLBACK ALIGNMENT VETO for {user.get('username')} on {self.asset} YES: "
                                            f"conf={_conf_score:+.1f}, OKX 5m Taker={_t5m*100:+.1f}%, 1H ROC={_roc_1h:+.2f}% oppose YES."
                                        )
                                        if not _nb_bypass("L5028 ML-FALLBACK ALIGNMENT VETO for  on"): return
                            except Exception as _mlfb_err:
                                logger.debug(f"[SaaS Multitenant] ML-fallback alignment guard skipped: {_mlfb_err}")

                        # ── TARGETED GEMINI 3.8 FLASH FINAL VETO GATE (OPTION A) ──
                        # Runs only on confirmed candidates right before order dispatch (singleflight cached per asset/interval/side)
                        if not (is_one_shot or is_test_market) and self.asset in ("BTC", "ETH"):
                            # Pre-check LIVE balance using user's authenticated Kalshi session so unfunded accounts (< $0.50) don't burn Gemini quota
                            try:
                                if str(user.get('crypto_trading_mode') or user.get('trading_mode', 'PAPER')).upper() == "LIVE":
                                    _pre_kt = get_user_kalshi_trader(user)
                                    if _pre_kt:
                                        _pre_bal = governor.get_effective_available_balance(user, kt=_pre_kt, max_cache_age=15.0)
                                        if _pre_bal is not None and float(_pre_bal) < 0.50:
                                            logger.warning(
                                                f"[SaaS Multitenant] User {user.get('username')} skipped LIVE (pre-Gemini-veto): "
                                                f"balance (${float(_pre_bal):.2f}) < $0.50 minimum"
                                            )
                                            return
                            except Exception as _swallowed_e:
                                _log_swallowed("pre_trade_live_balance_check", _swallowed_e, "warning")
                            # ── SHADOW-ONLY ENFORCEMENT (Dec 15) ──────────────────────────────────────────────
                            # Whatever flipped or replaced the side above (other models, reversal/flip rules,
                            # "execute opposite"), the order goes on Shadow AI's own call or not at all.
                            if _shadow_only(self.asset, user):
                                if _shadow_side not in ("YES", "NO"):
                                    try:
                                        from backend.btc.shadow_ai_engine import evaluate_shadow_ai as _so_eval, resolve_shadow_ai_eit as _so_eit
                                        _so_e = _so_eval(self.asset, user_id=user.get("id", 7))
                                        _so_dir = str((_so_e or {}).get("direction") or "PASS").upper()
                                        if _so_dir not in ("YES", "NO") and is_eit_family:
                                            _so_r = _so_eit(
                                                asset=self.asset, spot=c_close_top, strike=strike, sec_elapsed=sec_elapsed,
                                                df_ind=df_ind_base, yes_ask=float(yes_ask or 0.0), no_ask=float(no_ask or 0.0),
                                                yes_bid=float(yes_bid or 0.0), no_bid=float(no_bid or 0.0), shadow_decision=_so_e,
                                            )
                                            _so_dir = str((_so_r or {}).get("direction") or "PASS").upper()
                                        _shadow_side = _so_dir if _so_dir in ("YES", "NO") else None
                                    except Exception as _so_err:
                                        logger.warning(f"[ShadowOnly] Shadow AI evaluation failed on {current_interval_id}: {_so_err}")
                                        _shadow_side = None
                                if _shadow_side not in ("YES", "NO"):
                                    logger.info(f"[ShadowOnly] Shadow AI has no call on {current_interval_id} for {user.get('username')}; no trade.")
                                    return
                                # trend-near-strike guard: don't take the counter-trend side just because spot is a hair across a fresh strike
                                try:
                                    from backend.btc.shadow_ai_engine import near_strike_trend_guard as _tg, mean_reversion_read as _mrr
                                    _tg_atr = float(df_ind_base["atr"].iloc[-1]) if (df_ind_base is not None and "atr" in getattr(df_ind_base, "columns", [])) else float(c_atr or 0.0)
                                    _tg_h = (_mrr(df_ind_base) or {}).get("ret_1h_pct")
                                    _ts, _tnote = _tg(_shadow_side, float(c_close_top or 0.0), float(strike or 0.0), _tg_h, _tg_atr)
                                    if _ts != _shadow_side:
                                        logger.info(f"[TrendGuard] {self.asset} {current_interval_id}: {_tnote} (was {_shadow_side})")
                                        _shadow_side = _ts
                                except Exception as _tg_err:
                                    logger.debug(f"[TrendGuard] note: {_tg_err}")
                                # fade-override-final: last word on Shadow AI's side - never chase a big 15m/1h move.
                                try:
                                    from backend.btc.shadow_ai_engine import fade_override as _fade
                                    _fs, _fnote = _fade(_shadow_side, df_ind_base)
                                    if _fs != _shadow_side:
                                        logger.info(f"[Fade] {self.asset} {current_interval_id}: {_fnote} (was {_shadow_side})")
                                        _shadow_side = _fs
                                except Exception as _fade_err:
                                    logger.debug(f"[Fade] final override note: {_fade_err}")
                                # eit-ev-enforce: the EIT price guard must hold even when another path (NoBlocks bypass,
                                # momentum-core re-read) produced the side. Not bypassable by no-blocks mode.
                                if is_eit_family:
                                    try:
                                        from backend.btc.shadow_ai_engine import eit_ev_allows as _ev_ok
                                        _ev_atr = float(df_ind_base["atr"].iloc[-1]) if (df_ind_base is not None and "atr" in getattr(df_ind_base, "columns", [])) else float(c_atr or 0.0)
                                        _ev_ask = active_m.get(f"{_shadow_side.lower()}_ask")
                                        _ev_pass, _ev_why = _ev_ok(_shadow_side, float(c_close_top or 0.0), float(strike or 0.0), _ev_atr, float(sec_elapsed or 0.0), _ev_ask)
                                        if not _ev_pass:
                                            logger.info(f"[EIT EV guard] blocked {self.asset} {_shadow_side} on {current_interval_id} for {user.get('username')}: {_ev_why}")
                                            return
                                    except Exception as _ev_err:
                                        logger.debug(f"[EIT EV guard] enforcement note: {_ev_err}")
                                if str(side or "").upper() != _shadow_side:
                                    logger.info(
                                        f"[ShadowOnly] side was changed to {str(side).upper()} after Shadow AI called {_shadow_side} "
                                        f"on {current_interval_id}; using Shadow AI's {_shadow_side}."
                                    )
                                    side = _shadow_side.lower()
                                    direction = _shadow_side
                                    try:
                                        _so_ask = active_m.get(f"{side}_ask")
                                        market_price = float(_so_ask) if _so_ask is not None else 0.0
                                    except (TypeError, ValueError):
                                        market_price = 0.0
                                    if market_price > 1.0:
                                        market_price = round(market_price / 100.0, 4)
                                    if forecast:
                                        forecast = dict(forecast)
                                        forecast["direction"] = direction
                                    if not (EMPIRICAL_FLOOR - 1e-9 <= market_price <= effective_ceiling + 1e-9):
                                        logger.info(
                                            f"[ShadowOnly] Shadow AI's {_shadow_side} costs ${market_price:.2f}, outside the price limit; no trade."
                                        )
                                        return
                            # ── FINAL EXECUTION GUARDS (OTM + M02+ Entry Floor + Unanimous + Signed Confluence before Gemini/Kalshi) ──
                            _fin_spot = float(c_close_top or c_close or strike or 0.0)
                            _fin_strike = float(strike or 0.0)
                            _fin_ask = float(market_price or 0.0)
                            _min_entry_sec = 180.0 if str(self.asset or "").upper() == "ETH" else 120.0
                            if float(sec_elapsed or 0.0) < _min_entry_sec:
                                logger.info(
                                    f"[SaaS Multitenant] 🛡️ FINAL M02+/M03+ ENTRY GUARD: Blocked {user.get('username')} on {self.asset} {side.upper()} @ ${_fin_ask:.2f} "
                                    f"({int(sec_elapsed or 0)}s elapsed < {int(_min_entry_sec)}s; waiting for candle confirmation)."
                                )
                                return  # Dec 15/16: 2m (BTC) / 3m (ETH) opening wait kept in no-blocks mode
                            _fin_unanimous = is_unanimous
                            if _fin_unanimous is None and isinstance(forecast, dict):
                                _fin_unanimous = forecast.get("is_unanimous")
                            if _fin_unanimous is False:
                                logger.info(
                                    f"[SaaS Multitenant] 🛡️ FINAL UNANIMOUS GUARD: Blocked {user.get('username')} on {self.asset} {side.upper()} @ ${_fin_ask:.2f} "
                                    f"(is_unanimous=False; blocking active model disagreement)."
                                )
                                if not _nb_bypass("L5067 FINAL UNANIMOUS GUARD: Blocked  on"): return
                            _asset_u = str(self.asset or "BTC").upper()
                            if _fin_ask < EMPIRICAL_FLOOR - 1e-9:
                                logger.info(
                                    f"[SaaS Multitenant] 🛡️ FINAL CORRIDOR FLOOR GUARD: Blocked {user.get('username')} on {self.asset} {side.upper()} @ ${_fin_ask:.2f} "
                                    f"(< ${EMPIRICAL_FLOOR:.2f} floor; refusing entry at {int(sec_elapsed or 0)}s)."
                                )
                                return
                            if _asset_u == "BTC" and _fin_ask < 0.60 - 1e-9:
                                logger.info(
                                    f"[SaaS Multitenant] 🛡️ FINAL BTC FLOOR GUARD: Blocked {user.get('username')} on BTC {side.upper()} @ ${_fin_ask:.2f} "
                                    f"(< $0.60 calibrated BTC floor; {int(sec_elapsed or 0)}s)."
                                )
                                return
                            if _asset_u == "ETH" and (0.45 - 1e-9 <= _fin_ask < 0.50 - 1e-9):
                                _eth_r15 = float(((forecast or {}).get("roc_15m")) or 0.0)
                                try:
                                    if abs(_eth_r15) < 0.001 and df_ind_base is not None and len(df_ind_base) >= 2:
                                        _o15 = float(df_ind_base["open"].iloc[-2])
                                        _c15 = float(df_ind_base["close"].iloc[-2])
                                        if _o15 > 0:
                                            _eth_r15 = ((_c15 - _o15) / _o15) * 100.0
                                except Exception as _swallowed_e:
                                    _log_swallowed("eth_r15_fallback", _swallowed_e, "debug")
                                if abs(_eth_r15) < 0.35:
                                    logger.info(
                                        f"[SaaS Multitenant] 🛡️ FINAL ETH 45c-49c GUARD: Blocked {user.get('username')} on ETH {side.upper()} @ ${_fin_ask:.2f} "
                                        f"(non-exhaustion 15m={_eth_r15:+.2f}% < 0.35%; {int(sec_elapsed or 0)}s)."
                                    )
                                    return
                            # Require signed directional confluence >= 2.5 aligned with side (uses real _dc_score computed at L3282)
                            _fin_conf_score = _dc_score if ("_dc_score" in locals() and isinstance(_dir_conf_res, dict) and _dir_conf_res) else (
                                (forecast or {}).get("directional_confluence_score") if isinstance(forecast, dict) else None
                            )
                            if _fin_conf_score is not None:
                                _fc_val = float(_fin_conf_score)
                                _fc_weak = (_fc_val < 2.5) if side.upper() == "YES" else (_fc_val > -2.5)
                                if _fc_weak:
                                    logger.info(
                                        f"[SaaS Multitenant] 🛡️ FINAL CONFLUENCE GUARD: Blocked {user.get('username')} on {self.asset} {side.upper()} @ ${_fin_ask:.2f} "
                                        f"(score={_fc_val:+.1f}; requires {'>=+2.5' if side.upper() == 'YES' else '<=-2.5'})."
                                    )
                                    if not _nb_bypass("L5086 FINAL CONFLUENCE GUARD: Blocked  on"): return

                        if consume_one_shot:

                            try:

                                with get_db_connection() as c_db:

                                    c_db.execute("UPDATE users SET one_shot_ai = 0 WHERE id = ?", (user['id'],))

                                    c_db.commit()

                            except Exception as oe:

                                logger.debug(f"[SaaS Multitenant] Reset one_shot_ai error: {oe}")

                        # P0-8 fix: refresh market_price from 0ms Kalshi WS cache right before order dispatch
                        # so quotes captured before OKX/PA/Gemini gates (0.5–6s earlier) are never stale.
                        try:
                            from backend.btc.kalshi_ws import get_market_cache as _ws_get_mc
                            _ws_fresh = _ws_get_mc(current_interval_id)
                            if isinstance(_ws_fresh, dict) and _ws_fresh:
                                def _ws_p(d, dk, ck):
                                    vd = d.get(dk)
                                    if vd is not None and str(vd).strip() != "":
                                        return float(vd)
                                    vc = d.get(ck)
                                    if vc is not None and str(vc).strip() != "":
                                        if isinstance(vc, int) and not isinstance(vc, bool):
                                            return round(vc / 100.0, 4)
                                        if isinstance(vc, str) and "." not in vc.strip():
                                            return round(int(vc.strip()) / 100.0, 4)
                                        fv = float(vc)
                                        return round(fv / 100.0, 4) if fv > 1.0 else fv
                                    return 0.0
                                _f_ya = _ws_p(_ws_fresh, "yes_ask_dollars", "yes_ask")
                                _f_yb = _ws_p(_ws_fresh, "yes_bid_dollars", "yes_bid")
                                _f_na = _ws_p(_ws_fresh, "no_ask_dollars", "no_ask")
                                if _f_na <= 0.0 and _f_yb > 0.0:
                                    _f_na = round(1.0 - _f_yb, 4)
                                _fresh_side_ask = _f_ya if side == "yes" else _f_na
                                if 0.01 <= _fresh_side_ask <= 0.99:
                                    market_price = _fresh_side_ask
                                    if not is_one_shot:
                                        if market_price < EMPIRICAL_FLOOR - 1e-9 or market_price > effective_ceiling + 1e-9:
                                            logger.info(
                                                f"[SaaS Multitenant] 🛑 Fresh WS ask ${market_price:.2f} drifted outside "
                                                f"[${EMPIRICAL_FLOOR:.2f}, ${effective_ceiling:.2f}] corridor after gates for "
                                                f"{user.get('username')} on {current_interval_id}; aborting stale order."
                                            )
                                            return
                        except Exception as _ws_ref_err:
                            logger.debug(f"[SaaS Multitenant] Pre-order WS quote refresh fallback: {_ws_ref_err}")

                        trade_id = str(uuid.uuid4())

                        filled_price = market_price

                        contracts = 0

                        requested_contracts = 0

                        if user_mode == 'LIVE':

                            if active_m.get("is_synthetic") or str(active_m.get("ticker", "")).endswith("_SYNTH"):

                                logger.info(f"[SaaS Multitenant] User {user.get('username')} skipped LIVE: {self.asset} is a synthetic market (PAPER only).")

                                return

                            kt = get_user_kalshi_trader(user)

                            if not kt:

                                logger.warning(f"[SaaS Multitenant] User {user.get('username')} skipped LIVE: could not create Kalshi session")

                                return

                            # High-performance non-blocking balance via Portfolio Governor

                            avail_bal = governor.get_effective_available_balance(user, kt=kt, max_cache_age=8.0)

                            target_ex = active_m.get('exchange_index') if active_m else 2

                            # Strictly isolate Crypto Universe LIVE sizing to Exchange 2 funds only
                            try:
                                _wb = kt.get_exchange_breakdown()
                                _ex2_items = [b for b in (_wb.get("exchanges") or []) if int(b.get("exchange_index", -1)) == 2]
                                if _ex2_items:
                                    avail_bal = float(_ex2_items[0].get("balance", 0.0) or 0.0)
                                else:
                                    avail_bal = 0.0
                            except Exception as _wb_err:
                                logger.warning(f"[SaaS Multitenant] Exchange 2 balance lookup failed for {user.get('username')}: {_wb_err}")
                                avail_bal = 0.0

                            if avail_bal < 0.50:

                                logger.warning(f"[SaaS Multitenant] User {user.get('username')} skipped LIVE: balance (${avail_bal:.2f} on ex {target_ex}) < $0.50 minimum")

                                return

                            # User configured trade size with selective risk-budgeted scaling ($25-$50 Option A)

                            risk_amount = min(_resolve_effective_trade_size(user, "LIVE"), avail_bal * 0.95)

                            if _risk_budget["size_multiplier"] < 1.0:

                                risk_amount = round(max(0.50, risk_amount * _risk_budget["size_multiplier"]), 2)

                                logger.info(
                                    f"[SaaS Multitenant] Selective Risk Budget (LIVE, {_risk_budget['risk_tier']}): "
                                    f"scaled {self.asset} {side.upper()} risk to ${risk_amount:.2f} ({_risk_budget['size_multiplier']:.2f}x; {', '.join(_risk_budget['reasons'])}) for {user.get('username')}"
                                )

                            order_limit_price = round(max(EMPIRICAL_FLOOR, min(effective_ceiling, float(market_price))), 2)

                            is_maker = False

                            is_unanimous = forecast.get("is_unanimous") if forecast else None

                            agreement_ratio = forecast.get("agreement_ratio") if forecast else None

                            if consensus_obj := (forecast.get("consensus") if forecast else None):

                                if is_unanimous is None:

                                    is_unanimous = consensus_obj.get("is_unanimous")

                                if agreement_ratio is None:

                                    agreement_ratio = consensus_obj.get("agreement_ratio")

                            # Pillar 6: True Binary Options Kelly Sizing (User Opt-in or EV-Proportional Symmetric Sizing)

                            use_kelly = bool(user.get("use_kelly_criterion", 0))

                            if use_kelly and not (is_auto_force or is_one_shot or _is_swarm_override):

                                from backend.btc.fees import calculate_binary_kelly_position

                                p_win = float(conf) / 100.0 if conf else 0.50

                                b_price = float(order_limit_price)

                                kelly_res = calculate_binary_kelly_position(

                                    win_prob=p_win,

                                    ask_price=b_price,

                                    available_capital=avail_bal,

                                    max_position_cap=risk_amount,

                                    is_unanimous=is_unanimous,

                                    agreement_ratio=agreement_ratio,

                                    slippage_buffer=0.04

                                )

                                if kelly_res.get("contracts", 0) <= 0:

                                    logger.info(f"[SaaS Broadcast] EV/Kelly Block: {user.get('username')} skipped trade @ ${b_price:.2f} (Reason: {kelly_res.get('reason')})")

                                    return

                                risk_amount = max(0.50, float(kelly_res.get("allocated_dollars", risk_amount)))

                            elif use_kelly and forecast and forecast.get("dynamic_sizing_factor") is not None:

                                try:

                                    sz_factor = float(forecast["dynamic_sizing_factor"])

                                    risk_amount = max(0.50, min(avail_bal * 0.95, risk_amount * sz_factor))

                                except (ValueError, TypeError):

                                    pass

                            elif not use_kelly and _side_ev_c is not None and not (is_auto_force or is_one_shot or is_pure_ai or gemini_authoritative):

                                try:

                                    # Symmetric EV-proportional budget damper: weak-EV trades size down, preventing oversized losses

                                    _ev_scale = max(0.50, min(1.0, float(_side_ev_c) / 5.0))

                                    if _ev_scale < 1.0:

                                        risk_amount = round(max(0.50, risk_amount * _ev_scale), 2)

                                except (ValueError, TypeError):

                                    pass

                            # Anti-Chase IOC Guard: never chase more than +5¢ above first attempted ask in the same interval
                            if not is_one_shot:
                                _chase_store = getattr(self, "_ioc_first_ask_cache", None)
                                if _chase_store is None:
                                    _chase_store = {}
                                    setattr(self, "_ioc_first_ask_cache", _chase_store)
                                _chase_k = (user['id'], current_interval_id, side)
                                _first_ask = _chase_store.get(_chase_k)
                                if _first_ask is None:
                                    if len(_chase_store) > 500:
                                        _chase_store.clear()
                                    _chase_store[_chase_k] = float(order_limit_price)
                                elif float(order_limit_price) > float(_first_ask) + 0.05 + 1e-9:
                                    logger.warning(
                                        f"[SaaS Multitenant] 🛑 IOC CHASE GUARD BLOCK for {user.get('username')} on {current_interval_id} {side.upper()}: "
                                        f"ask ${order_limit_price:.2f} ran > +5¢ above initial signal ask ${_first_ask:.2f}. Refusing to top-tick."
                                    )
                                    return

                            # Edge-aware LIVE IOC slippage buffer: 2c base (up to 3c with spare edge), capped at effective_ceiling
                            # (prevents missed IOC fills on fast moves that otherwise force worse chase fills 10s later)
                            _emp_edge_c = float((forecast or {}).get("empirical_edge_cents", 0.0) or 0.0)
                            _spare_edge_slip = max(0.02, min(0.03, round(max(0.0, _emp_edge_c - 2.0) / 100.0, 2)))
                            live_slip_buf = min(_spare_edge_slip, max(0.0, round(effective_ceiling - order_limit_price, 4)))

                            max_cost_per_contract = min(order_limit_price + live_slip_buf, effective_ceiling)

                            contracts = int(risk_amount / max(0.01, max_cost_per_contract))

                            dyn_contracts = forecast.get("dynamic_contracts") if forecast else None

                            if dyn_contracts is not None and not use_kelly:

                                try:

                                    dc = int(dyn_contracts)

                                    if dc >= 1:

                                        contracts = max(1, int(dc * _risk_budget["size_multiplier"])) if _risk_budget["size_multiplier"] < 1.0 else dc

                                except (ValueError, TypeError):

                                    pass

                            # Upgrade 3: Dynamic Conviction-Calibrated Kelly Sizing (gated by Net-EV so low-EV trades never inflate)
                            try:
                                from backend.btc.kelly_scaler import calculate_dynamic_kelly_size
                                _is_deadzone = bool(abs(float(delta_strike or 0.0)) < (0.25 * float(c_atr or 50.0)))
                                _kelly_info = calculate_dynamic_kelly_size(
                                    base_contracts=max(1, contracts),
                                    confidence=float(conf or 50.0),
                                    is_snipe_opportunity=bool(sniper_discount_authorized),
                                    is_unanimous_debate=bool(is_unanimous),
                                    is_deadzone=_is_deadzone,
                                    is_macro_risk=False,
                                )
                                _k_mult = float(_kelly_info.get("multiplier", 1.0))
                                if _side_ev_c is not None and float(_side_ev_c) < 5.0 and _k_mult > 1.0:
                                    contracts = max(1, min(contracts, int(_kelly_info.get("scaled_contracts", contracts))))
                                else:
                                    contracts = int(_kelly_info.get("scaled_contracts", contracts))
                                logger.info(f"[Dynamic Kelly Sizer] {user.get('username')} LIVE sizing: {_kelly_info.get('sizing_rationale')}")
                            except Exception as _k_err:
                                logger.debug(f"[Dynamic Kelly Sizer] Fallback to base contracts: {_k_err}")

                            # Absolute hard clamp: contracts must NEVER exceed risk_amount / max_cost_per_contract
                            max_allowed_contracts = int(risk_amount / max(0.01, max_cost_per_contract))

                            if contracts > max_allowed_contracts:
                                contracts = max_allowed_contracts

                            while contracts > 0 and (contracts * max_cost_per_contract + kalshi_order_fee(max_cost_per_contract, contracts)) > risk_amount:

                                contracts -= 1

                            # 1-Contract Minimum Floor: When correlation/tier multipliers scale a valid trade_size_dollars below 1 contract,
                            # still permit 1 contract if both the user's configured trade_size_dollars and live balance cover 1 contract + fee.
                            _user_configured_cap = _resolve_effective_trade_size(user, "LIVE")
                            _one_contract_cost = round(max_cost_per_contract + kalshi_order_fee(max_cost_per_contract, 1), 4)
                            if contracts < 1 and _user_configured_cap >= _one_contract_cost and avail_bal >= _one_contract_cost:
                                contracts = 1
                                risk_amount = round(max(risk_amount, _one_contract_cost), 2)
                                logger.info(
                                    f"[SaaS Multitenant] 🎯 1-Contract Floor applied for {user.get('username')} LIVE on {self.asset}: "
                                    f"scaled risk bumped to ${_one_contract_cost:.2f} (within cap=${_user_configured_cap:.2f}, bal=${avail_bal:.2f})"
                                )

                            if contracts < 1:

                                logger.warning(f"[SaaS Multitenant] User {user.get('username')} skipped LIVE: balance (${avail_bal:.2f}) or trade size (${risk_amount:.2f}) insufficient for 1 contract at max cost ${max_cost_per_contract:.2f}")

                                return

                            # M-DUP: one automated LIVE entry per user per market, enforced in users.db

                            # (survives restarts and holds across processes - see order_intents.py).

                            # The RL scalper intentionally trades the same market repeatedly, so it's exempt.

                            intent_key = None

                            intent_ticker = current_interval_id

                            if u_source != "RL_SCALPER":

                                intent_key = order_intents.account_key_for_user(user['id'])

                                prior_entries = [t for t in user_hist_cache.get(user['id'], (None, []))[1] if t.get("ticker") == current_interval_id and not str(t.get("id", "")).endswith("-p1")]

                                entry_num = len(prior_entries) + 1

                                intent_ticker = f"{current_interval_id}#entry_{entry_num}" if entry_num > 1 else current_interval_id

                                if not order_intents.claim(intent_key, intent_ticker, side):

                                    logger.warning(f"[SaaS Multitenant] User {user.get('username')} skipped LIVE: an entry was already attempted on {intent_ticker} (order_intents)")

                                    with _user_last_traded_lock:

                                        _user_last_traded_cache[(user['id'], self.asset)] = current_interval_id

                                    return

                            # Cross-Universe Capital Reservation

                            res_id = f"fin_res_{user['id']}_{current_interval_id}_{uuid.uuid4().hex[:6]}"

                            governor.reserve_capital(user['id'], risk_amount, "CRYPTO", current_interval_id, res_id)

                            logger.info(f"[SaaS Multitenant] Placing LIVE TAKER order for {user.get('username')}: ticker={current_interval_id}, side={side}, contracts={contracts}, price={order_limit_price}, risk_amount={risk_amount:.2f}, avail_bal={avail_bal:.2f}")

                            # Tell the Kalshi position sync this position is the bot's (see inflight_orders)

                            inflight_orders.mark_pending(user['id'], current_interval_id, side, {

                                "reason": f"AI_COPY ({eff_style})", "trading_style": eff_style,

                                "signal_source": u_source, "model_choice": _amc(user, self.asset, "RL_DQN"),

                                "strike": strike,

                            })

                            # Cross-Asset Inter-Market Correlation & Decoupling Check (disabled)

                            try:

                                res = kt.place_order(

                                        ticker=current_interval_id,

                                        side=side,

                                        count=contracts,

                                        limit_price_dollars=order_limit_price,

                                        dry_run=False,

                                        slippage_buffer_dollars=live_slip_buf,

                                        post_only=False,

                                        max_fill_price_dollars=effective_ceiling,

                                        min_price_floor_dollars=EMPIRICAL_FLOOR,

                                        market_snapshot=active_m,

                                        available_balance=avail_bal,

                                        skip_pre_positions=True,

                                )

                            except Exception as _pl_err:

                                # P0-5 fix: mark order_intent & inflight_orders 'ambiguous' on exception so
                                # the intent never stays stranded in 'sending' and duplicate LIVE orders are blocked.
                                try:
                                    if intent_key:
                                        order_intents.mark(intent_key, intent_ticker, "ambiguous")
                                    inflight_orders.mark_ambiguous(user['id'], current_interval_id, side)
                                    with _user_last_traded_lock:
                                        _user_last_traded_cache[(user['id'], self.asset)] = current_interval_id
                                except Exception as _amb_err:
                                    logger.error(f"[SaaS Multitenant] Error marking ambiguous intent after exception: {_amb_err}")

                                governor.release_capital(res_id, actual_deducted_cost=risk_amount, user_id=user['id'])

                                raise _pl_err

                            if intent_key:

                                order_intents.settle_outcome(intent_key, intent_ticker, res)

                            if not res.get('success'):

                                err_msg = str(res.get('error', ''))

                                is_429 = '429' in err_msg or 'rate limit' in err_msg.lower()

                                is_rejected = 'rejected' in err_msg.lower() or 'not open' in err_msg.lower() or 'paused' in err_msg.lower()

                                if res.get('ambiguous'):

                                    inflight_orders.mark_ambiguous(user['id'], current_interval_id, side)

                                    # It may have filled: treat this interval as traded for this user.

                                    with _user_last_traded_lock:

                                        _user_last_traded_cache[(user['id'], self.asset)] = current_interval_id

                                    governor.release_capital(res_id, actual_deducted_cost=risk_amount, user_id=user['id'])

                                elif is_429 or is_rejected:

                                    inflight_orders.clear(user['id'], current_interval_id, side)

                                    # Prevent runaway loop on 429 or non-retryable rejection

                                    with _user_last_traded_lock:

                                        _user_last_traded_cache[(user['id'], self.asset)] = current_interval_id

                                    logger.warning(

                                        f"[SaaS Multitenant] User {user.get('username')} LIVE order failed (429/rejected): {res.get('error')}. "

                                        f"Recording interval as attempted to halt retry loop for {current_interval_id}."

                                    )

                                    governor.release_capital(res_id, actual_deducted_cost=0.0, user_id=user['id'])

                                else:

                                    inflight_orders.clear(user['id'], current_interval_id, side)

                                    governor.release_capital(res_id, actual_deducted_cost=0.0, user_id=user['id'])

                                logger.error(f"[SaaS Multitenant] User {user.get('username')} LIVE order rejected by Kalshi: {res.get('error')} | Payload was: contracts={contracts}, price={order_limit_price}, side={side}")

                                return

                            filled_price = res.get('filled_price', order_limit_price)

                            trade_id = res.get('client_order_id', trade_id)

                            # H1: an IOC order can partially fill - record what Kalshi actually

                            # filled, not what we asked for, so P&L and risk use the real size.

                            requested_contracts = contracts

                            contracts = _filled_count(res, contracts)

                            actual_deducted = round(filled_price * contracts + kalshi_order_fee(filled_price, contracts), 2)

                            governor.release_capital(res_id, actual_deducted_cost=actual_deducted, user_id=user['id'])

                            if contracts != requested_contracts:

                                logger.info(f"[SaaS Multitenant] User {user.get('username')} LIVE partial fill: {contracts}/{requested_contracts} {side.upper()} on {current_interval_id}")

                        else:

                            paper_bal = float(user.get("paper_balance", 500.0) or 500.0)

                            risk_amount = min(_resolve_effective_trade_size(user, "PAPER"), paper_bal * 0.95)

                            if _risk_budget["size_multiplier"] < 1.0:

                                risk_amount = round(max(0.50, risk_amount * _risk_budget["size_multiplier"]), 2)

                                logger.info(
                                    f"[SaaS Multitenant] Selective Risk Budget (PAPER, {_risk_budget['risk_tier']}): "
                                    f"scaled {self.asset} {side.upper()} risk to ${risk_amount:.2f} ({_risk_budget['size_multiplier']:.2f}x; {', '.join(_risk_budget['reasons'])}) for {user.get('username')}"
                                )

                            # P2-3 fix: mirror LIVE IOC taker limit price (fresh WS market_price clamped to corridor)
                            order_limit_price = round(max(EMPIRICAL_FLOOR, min(effective_ceiling, float(market_price))), 2)
                            is_maker = False

                            if float(order_limit_price) < EMPIRICAL_FLOOR:

                                logger.warning(

                                    f"[SaaS Multitenant] 🛑 SUB-{int(EMPIRICAL_FLOOR*100)}¢ ORDER LIMIT BLOCK for {current_interval_id} (user={user.get('username')}): "

                                    f"limit price ${float(order_limit_price):.2f} is below ${EMPIRICAL_FLOOR:.2f} floor. Trade blocked."

                                )

                                return

                            if float(order_limit_price) > effective_ceiling:

                                logger.warning(

                                    f"[SaaS Multitenant] 🛑 ABOVE-{int(effective_ceiling * 100)}¢ ORDER LIMIT BLOCK for {current_interval_id} (user={user.get('username')}): "

                                    f"limit price ${float(order_limit_price):.2f} exceeds ${effective_ceiling:.2f} ceiling. Trade blocked."

                                )

                                return

                            order_limit_price = round(max(EMPIRICAL_FLOOR, min(effective_ceiling, float(order_limit_price))), 2)

                            is_unanimous = forecast.get("is_unanimous") if forecast else None

                            agreement_ratio = forecast.get("agreement_ratio") if forecast else None

                            if consensus_obj := (forecast.get("consensus") if forecast else None):

                                if is_unanimous is None:

                                    is_unanimous = consensus_obj.get("is_unanimous")

                                if agreement_ratio is None:

                                    agreement_ratio = consensus_obj.get("agreement_ratio")

                            # Pillar 6: True Binary Options Kelly Sizing (User Opt-in or EV-Proportional Symmetric Sizing)

                            use_kelly = bool(user.get("use_kelly_criterion", 0))

                            if use_kelly and not (is_auto_force or is_one_shot or _is_swarm_override):

                                from backend.btc.fees import calculate_binary_kelly_position

                                p_win = float(conf) / 100.0 if conf else 0.50

                                b_price = float(order_limit_price)

                                kelly_res = calculate_binary_kelly_position(

                                    win_prob=p_win,

                                    ask_price=b_price,

                                    available_capital=float(user.get('paper_balance', 500.0)),

                                    max_position_cap=risk_amount,

                                    is_unanimous=is_unanimous,

                                    agreement_ratio=agreement_ratio,

                                    slippage_buffer=0.04

                                )

                                if kelly_res.get("contracts", 0) <= 0:

                                    logger.info(

                                        f"[SaaS Broadcast] EV/Kelly Block (PAPER): {user.get('username')} skipped {side.upper()} @ ${b_price:.2f} "

                                        f"on {current_interval_id} (Reason: {kelly_res.get('reason')})"

                                    )

                                    return

                                risk_amount = max(1.0, float(kelly_res.get("allocated_dollars", risk_amount)))

                            elif use_kelly and forecast and forecast.get("dynamic_sizing_factor") is not None:

                                try:

                                    sz_factor = float(forecast["dynamic_sizing_factor"])

                                    risk_amount = max(1.0, risk_amount * sz_factor)

                                except (ValueError, TypeError):

                                    pass

                            elif not use_kelly and _side_ev_c is not None and not (is_auto_force or is_one_shot or is_pure_ai or gemini_authoritative):

                                try:

                                    _ev_scale = max(0.50, min(1.0, float(_side_ev_c) / 5.0))

                                    if _ev_scale < 1.0:

                                        risk_amount = round(max(1.0, risk_amount * _ev_scale), 2)

                                except (ValueError, TypeError):

                                    pass

                            # Mirror LIVE IOC taker execution: always cross book with capped slippage buffer + latency tax
                            paper_slip_buf = min(0.04, max(0.0, round(effective_ceiling - order_limit_price, 4)))

                            max_cost_per_contract = min(order_limit_price + paper_slip_buf + PAPER_LATENCY_TAX_DOLLARS, effective_ceiling)

                            contracts = int(risk_amount / max(0.01, max_cost_per_contract))

                            max_allowed_contracts = int(risk_amount / max(0.01, max_cost_per_contract))

                            dyn_contracts = forecast.get("dynamic_contracts") if forecast else None

                            if dyn_contracts is not None and not use_kelly:

                                try:

                                    dc = int(dyn_contracts)

                                    if dc >= 1:

                                        contracts = min(dc, max_allowed_contracts)

                                        if _risk_budget["size_multiplier"] < 1.0:

                                            contracts = max(1, int(contracts * _risk_budget["size_multiplier"]))

                                    else:

                                        contracts = 0

                                except (ValueError, TypeError):

                                    pass

                            if contracts > max_allowed_contracts:

                                contracts = max_allowed_contracts

                            while contracts > 0 and (contracts * max_cost_per_contract + kalshi_order_fee(max_cost_per_contract, contracts)) > risk_amount:

                                contracts -= 1

                            # 1-Contract Minimum Floor (PAPER): permit 1 contract if paper_trade_size_dollars and paper_balance cover 1 contract + fee.
                            # P0-1 fix: use paper_bal (avail_bal is only defined in the LIVE branch)
                            _user_configured_cap = _resolve_effective_trade_size(user, "PAPER")
                            _one_contract_cost = round(max_cost_per_contract + kalshi_order_fee(max_cost_per_contract, 1), 4)
                            if contracts < 1 and _user_configured_cap >= _one_contract_cost and paper_bal >= _one_contract_cost:
                                contracts = 1
                                risk_amount = round(max(risk_amount, _one_contract_cost), 2)
                                logger.info(
                                    f"[SaaS Multitenant] 🎯 1-Contract Floor applied for {user.get('username')} PAPER on {self.asset}: "
                                    f"scaled risk bumped to ${_one_contract_cost:.2f} (within cap=${_user_configured_cap:.2f}, bal=${paper_bal:.2f})"
                                )

                            if contracts < 1:

                                return

                            # Cross-Asset Inter-Market Correlation & Decoupling Check (PAPER) (disabled)
                            try:
                                cross_res = {"allowed": True, "contract_multiplier": 1.0}
                                if not cross_res.get("allowed", True):
                                    logger.info(f"[SaaS Multitenant] Trade blocked by Cross-Asset Arbiter for {user.get('username')}: {cross_res.get('reason')}")
                                    try:
                                        governor.release_capital(res_id, actual_deducted_cost=0.0, user_id=user['id'])
                                        order_intents.release(intent_key, intent_ticker)
                                        inflight_orders.clear(user['id'], current_interval_id, side)
                                    except Exception as _e_rel:
                                        logger.debug(f"[SaaS Multitenant] Error releasing cross-asset block resources: {_e_rel}")
                                    return
                                mult = float(cross_res.get("contract_multiplier", 1.0))
                                if mult < 1.0:
                                    contracts = max(1, int(contracts * mult))
                                    logger.info(f"[SaaS Multitenant] 🛡️ Cross-Asset Arbiter scaled PAPER {self.asset} {side.upper()} to {contracts} contracts ({cross_res.get('reason')})")
                            except Exception as _e_cross:
                                logger.debug(f"[SaaS Multitenant] Cross-asset evaluation pass-through (PAPER): {_e_cross}")

                            res = kalshi_trader.place_order(

                                ticker=current_interval_id, side=side, count=contracts,

                                limit_price_dollars=order_limit_price, dry_run=True,

                                slippage_buffer_dollars=paper_slip_buf,

                                available_balance=user.get('paper_balance', 500.0),

                                post_only=False,

                                max_fill_price_dollars=effective_ceiling,

                                min_price_floor_dollars=EMPIRICAL_FLOOR,

                            )

                            if not res.get('success'):

                                logger.info(f"[SaaS Multitenant] User {user.get('username')} PAPER order not simulated: {res.get('error')}")

                                return

                            filled_price = res.get('filled_price', order_limit_price)

                            contracts = int(res.get('count', contracts))

                            trade_id = res.get('client_order_id', trade_id)

                            # FIX: kalshi_trader returns `total_cost` without exchange fees. We must explicitly add it.

                            raw_cost = float(res.get('total_cost', contracts * filled_price))

                            cost = raw_cost + kalshi_order_fee(filled_price, contracts)

                            if not deduct_user_paper_balance(user['id'], cost):

                                return

                        logger.info(f'[SaaS Multitenant] Traded {contracts} {side.upper()} for User {user["username"]} ({user_mode}) via {eff_style}')

                        from backend.btc.market_results import get_calibrated_now_et

                        now_dt = get_calibrated_now_et()

                        now_est = now_dt.isoformat()  # ISO 8601 for correct UI timezone display

                        now_est_str = now_dt.strftime('%Y-%m-%d %I:%M:%S %p ET')  # Human-readable for JSON file

                        import json

                        market_snapshot = {}

                        if forecast and isinstance(forecast, dict):

                            market_snapshot = {

                                "price": float(df_ind_base.iloc[-1]["close"]) if df_ind_base is not None and len(df_ind_base) > 0 else float(strike),

                                "target": strike,

                                "confidence": conf,

                                "conviction_grade": forecast.get("conviction_grade"),

                                "primary_edge": forecast.get("primary_edge"),

                                "raw_features": forecast.get("raw_features") if isinstance(forecast.get("raw_features"), dict) else {}

                            }

                        prior_entries = [t for t in user_hist_cache.get(user['id'], (None, []))[1] if t.get("ticker") == current_interval_id]

                        entry_num = len(prior_entries) + 1

                        is_second = (entry_num == 2)

                        is_third = (entry_num >= 3)

                        if is_second:

                            reason_str = f"SECOND_ENTRY_SCALP ({eff_style})"

                        elif is_third:

                            reason_str = f"THIRD_ENTRY_SCALP ({eff_style})"

                        _u_model_choice = str(_amc(user, self.asset, "") or "").strip()
                        _resolved_ai_model = str(
                            _u_model_choice
                            or (forecast.get("model") if isinstance(forecast, dict) else None)
                            or "GEMINI_REASONING"
                        ).strip()
                        _res_low = _resolved_ai_model.lower()
                        _is_shadow_ai = ("shadow-ai" in _res_low) or (_res_low == "shadow_ai") or (str(forecast.get("playbook", "")) == "SHADOW_AI" and "gemini" not in _res_low)
                        _is_swarm_model = ("swarm" in _res_low) and not _is_shadow_ai
                        _is_qwen_model = (("qwen" in _res_low) or ("shadow" in _res_low)) and not _is_shadow_ai and not _is_swarm_model
                        if _is_shadow_ai:
                            _ai_reasoning_tag = "SHADOW_AI"
                        elif "decision" in _res_low or str(forecast.get("playbook", "")) == "GEMINI_DECISION":
                            _ai_reasoning_tag = "GEMINI_DECISION"
                        elif _is_swarm_model:
                            _ai_reasoning_tag = "SWARM_DESK"
                        elif _is_qwen_model:
                            _ai_reasoning_tag = "SHADOW_REASONING"
                        else:
                            _ai_reasoning_tag = "GEMINI_REASONING"

                        if is_second:

                            reason_str = f"SECOND_ENTRY_SCALP ({eff_style})"

                        elif is_third:

                            reason_str = f"THIRD_ENTRY_SCALP ({eff_style})"

                        elif is_eit_pullback_sniper:

                            reason_str = f"EIT_PULLBACK_SNIPER ({eff_style})"

                        elif _is_shadow_ai:

                            reason_str = f"SHADOW_AI (EIT)" if is_eit_family else f"SHADOW_AI ({eff_style})"

                        elif (is_gemini_every_interval or gemini_authoritative):

                            reason_str = f"{_ai_reasoning_tag} ({eff_style})"

                        else:

                            reason_str = f"AI_COPY ({eff_style})"

                        executed_cost = round(actual_deducted, 2) if (user_mode == 'LIVE' and 'actual_deducted' in locals() and actual_deducted is not None) else (

                            round(cost, 2) if ('cost' in locals() and cost is not None) else round(filled_price * contracts + kalshi_order_fee(filled_price, contracts), 2)

                        )

                        g_model = _resolved_ai_model if (is_gemini_every_interval or gemini_authoritative) else _amc(user, self.asset, "RL_DQN")

                        g_reason = (forecast.get("reason") if forecast else "") or (forecast.get("ml_reasoning") if forecast else "") or ""

                        ml_reasoning_payload = {

                            "reason": g_reason or f"Model {g_model} conviction {conf:.1f}% on {side.upper()} (style={eff_style})",

                            "model": g_model,

                            "confidence": float(conf or 50.0),

                            "is_unanimous": is_unanimous,

                            "directional_confluence_score": _dc_score,

                            "confluence_factors": _dir_conf_res.get("factors", []) if isinstance(_dir_conf_res, dict) else [],

                        }

                        ml_reasoning_str = json.dumps(ml_reasoning_payload)

                        trade_record = {

                            "id": trade_id,

                            "asset": str(self.asset).upper(),

                            "timestamp": now_est,

                            "ticker": current_interval_id,

                            "direction": side.upper(),

                            "side": side.upper(),

                            "prediction_direction": side.upper(),

                            "probability_percent": conf,

                            "entry_price": filled_price,

                            "count": contracts,

                            "requested_count": requested_contracts or contracts,

                            "cost": executed_cost,

                            "strike_price": strike,

                            "ml_reasoning": ml_reasoning_str,

                            "directional_confluence_score": _dc_score,

                            "confluence_factors": _dir_conf_res.get("factors", []) if isinstance(_dir_conf_res, dict) else [],

                            "status": "OPEN",

                            "mode": user_mode,

                            "pnl": 0.0,

                            "reason": reason_str,

                            "is_manual": False,

                            "is_second_entry": is_second,

                            "is_third_entry": is_third,

                            "is_profit_reentry": (is_second or is_third),

                            "reentry_index": entry_num,

                            "trading_style": "SHADOW_AI" if _is_shadow_ai else ("EIT_PULLBACK_SNIPER" if is_eit_pullback_sniper else (_ai_reasoning_tag if (is_gemini_every_interval or gemini_authoritative) else eff_style)),

                            "signal_source": "SHADOW_AI" if _is_shadow_ai else ("EIT_PULLBACK_SNIPER" if is_eit_pullback_sniper else (_ai_reasoning_tag if (is_gemini_every_interval or gemini_authoritative) else u_source)),

                            "model_choice": "Shadow_AI" if _is_shadow_ai else (g_model if (is_eit_family or gemini_authoritative) else _amc(user, self.asset, "RL_DQN")),

                            "catalysts": split_overridden_vetoes(forecast.get("catalysts", []) if forecast else [])[0],

                            "overridden_vetoes": split_overridden_vetoes(forecast.get("catalysts", []) if forecast else [])[1],

                            "edge_model": _edge_model_verdict(current_interval_id, side, filled_price, user),

                            "strike": strike,

                            "target_limit_price": order_limit_price,

                            "dynamic_contracts": dyn_contracts,

                            "is_pin_risk": bool(phase_info.get("is_pin_risk") or abs(delta_strike) <= (0.10 * c_atr)),

                            "is_unanimous": is_unanimous,

                            "market_snapshot": json.dumps(market_snapshot)

                        }

                        # ── PRIMARY: Insert into SQLite TradeStore so Recent Executions UI shows live trades ──

                        try:

                            from backend.database.trade_store import TradeStore

                            TradeStore.insert_trade(user['id'], trade_record)
                            try:
                                from backend.push_service import send_push_to_user
                                _ep = float(trade_record.get("entry_price") or 0.0)
                                _conf_pct = round(float(trade_record.get("probability_percent") or trade_record.get("confidence") or 0))
                                send_push_to_user(
                                    user['id'],
                                    f"{self.asset} {side.upper()} Filled",
                                    f"Entry @ ${_ep:.2f} • Conf {_conf_pct}% • {user_mode}",
                                )
                            except Exception as _swallowed_e:
                                _log_swallowed("fill_push_notification_2", _swallowed_e, "warning")

                        except Exception as _ts_err:

                            logger.error(f"[SaaS Multitenant] TradeStore insert failed for {user.get('username')}: {_ts_err}")

                        finally:

                            if user_mode == 'LIVE':

                                inflight_orders.clear(user['id'], current_interval_id, side)

                        # ── SECONDARY: Also write to legacy JSON history file ──

                        _hist_path = os.path.join(DATA_DIR, 'users', str(user['id']), 'trades_history.json')

                        with get_user_lock(user['id']):

                            hist = []

                            if os.path.exists(_hist_path):

                                try:

                                    with open(_hist_path, 'r') as f:

                                        hist = json.load(f)

                                except Exception as _swallowed_e:

                                    _log_swallowed("trade_history_read", _swallowed_e, "debug")

                            json_record = dict(trade_record)

                            json_record["timestamp"] = now_est_str  # human-readable for JSON file

                            hist.append(json_record)

                            os.makedirs(os.path.dirname(_hist_path), exist_ok=True)

                            _atomic_json_write(_hist_path, hist, indent=4)

                        with _user_last_traded_lock:

                            _user_last_traded_cache[(user['id'], self.asset)] = current_interval_id

                    except Exception as e:

                        import traceback

                        logger.error(f"[SaaS Multitenant] Error executing for user {user.get('username')}: {e}\n{traceback.format_exc()}")

                # S9: reuse persistent module-level ThreadPoolExecutor(16) across cycles
                list(_SAAS_EXEC_POOL.map(_execute_single_user_trade, users_to_trade))

            finally:

                if lock_held:

                    try:

                        self._saas_eval_lock.release()

                    except Exception:

                        pass

