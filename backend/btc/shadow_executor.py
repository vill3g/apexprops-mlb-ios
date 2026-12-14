import json
import logging
import os
import threading
import time
import uuid
from typing import Any, Dict

from backend.btc.ml_engine import (FEATURE_KEYS, NEUTRAL_FEATURE_DEFAULTS,
                                   normalize_features)
from backend.btc.rl_agent import get_rl_agent

logger = logging.getLogger(__name__)

# Cache shadow trades file
DATA_DIR = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "data")
SHADOW_TRADES_FILE = os.path.join(DATA_DIR, "rl_shadow_trades.json")

from backend.btc.io_utils import atomic_json_write
from backend.database.models import CrossProcessLock

# Shared by the web server and the worker process (both run the auto-executor hooks)
_shadow_file_lock = CrossProcessLock("rl_shadow_trades")
SHADOW_LIFETIME_FILE = os.path.join(DATA_DIR, "shadow_ai_lifetime_stats.json")
_lifetime_stats_cache: Dict[str, Any] = {"mtime": None, "data": None}
_lifetime_mem_lock = threading.Lock()


def _clone_lifetime_stats(stats: dict) -> dict:
    """Return a shallow-safe copy of lifetime stats without mutating cached seen_ids."""
    cloned = dict(stats)
    if "seen_ids" in cloned and isinstance(cloned["seen_ids"], list):
        cloned["seen_ids"] = list(cloned["seen_ids"])
    return cloned


def _update_lifetime_cache(stats: dict) -> None:
    """Refresh in-memory cache with the current SHADOW_LIFETIME_FILE mtime."""
    try:
        mtime = os.path.getmtime(SHADOW_LIFETIME_FILE)
    except OSError:
        mtime = None
    with _lifetime_mem_lock:
        _lifetime_stats_cache["mtime"] = mtime
        _lifetime_stats_cache["data"] = _clone_lifetime_stats(stats)


def _seed_lifetime_stats_unlocked() -> dict:
    """Build initial lifetime Shadow AI stats from all rl_shadow_trades files on disk."""
    root = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
    candidates = [
        os.path.join(root, "backend", "data", "rl_shadow_trades.backup.json"),
        os.path.join(root, "backups", "pre_ui_revamp_20260929_034550", "backend", "data", "rl_shadow_trades.json"),
        os.path.join(root, "backups", "full_app_backup_20260929_042300", "backend", "data", "rl_shadow_trades.json"),
        os.path.join(root, "backups", "full_app_backup_20260929_085225", "backend", "data", "rl_shadow_trades.json"),
        os.path.join(root, "backups", "full_app_backup_20260930_132322", "backend", "data", "rl_shadow_trades.json"),
        SHADOW_TRADES_FILE,
    ]
    seen = {}
    for p in candidates:
        if not os.path.exists(p):
            continue
        try:
            with open(p, "r", encoding="utf-8") as f:
                data = json.load(f)
            if isinstance(data, list):
                for t in data:
                    tid = t.get("id") or f"{t.get('ticker')}_{t.get('entry_time')}"
                    if tid not in seen or (seen[tid].get("status") != "SETTLED" and t.get("status") == "SETTLED"):
                        seen[tid] = t
        except Exception:
            pass
    settled = [t for t in seen.values() if str(t.get("status", "")).upper() == "SETTLED"]
    wins = sum(1 for t in settled if float(t.get("pnl") or 0) > 0)
    losses = sum(1 for t in settled if float(t.get("pnl") or 0) < 0)
    total_pnl = round(sum(float(t.get("pnl") or 0) for t in settled), 2)
    seen_ids = [t.get("id") for t in settled if t.get("id")][-2000:]
    stats = {
        "wins": wins,
        "losses": losses,
        "settled_count": len(settled),
        "total_pnl": total_pnl,
        "seen_ids": seen_ids,
    }
    try:
        atomic_json_write(SHADOW_LIFETIME_FILE, stats, indent=2)
    except Exception:
        pass
    _update_lifetime_cache(stats)
    return stats


def get_shadow_lifetime_stats() -> dict:
    """Return cumulative all-time Shadow AI stats since implementation, cached by file mtime."""
    try:
        mtime = os.path.getmtime(SHADOW_LIFETIME_FILE)
        with _lifetime_mem_lock:
            if _lifetime_stats_cache["mtime"] == mtime and _lifetime_stats_cache["data"] is not None:
                return _clone_lifetime_stats(_lifetime_stats_cache["data"])
    except OSError:
        pass

    with _shadow_file_lock:
        if os.path.exists(SHADOW_LIFETIME_FILE):
            try:
                with open(SHADOW_LIFETIME_FILE, "r", encoding="utf-8") as f:
                    data = json.load(f)
                if isinstance(data, dict) and "wins" in data:
                    _update_lifetime_cache(data)
                    return _clone_lifetime_stats(data)
            except Exception:
                pass
        return _clone_lifetime_stats(_seed_lifetime_stats_unlocked())


def _record_lifetime_settlements_unlocked(newly_settled: list):
    """Increment cumulative lifetime stats for newly settled Shadow AI trades."""
    if not newly_settled:
        return
    if os.path.exists(SHADOW_LIFETIME_FILE):
        try:
            with open(SHADOW_LIFETIME_FILE, "r", encoding="utf-8") as f:
                stats = json.load(f)
        except Exception:
            stats = _seed_lifetime_stats_unlocked()
    else:
        stats = _seed_lifetime_stats_unlocked()

    seen_set = set(stats.get("seen_ids") or [])
    changed = False
    for t in newly_settled:
        tid = t.get("id")
        if tid and tid in seen_set:
            continue
        pnl = float(t.get("pnl") or 0.0)
        stats["settled_count"] = int(stats.get("settled_count", 0)) + 1
        if pnl > 0:
            stats["wins"] = int(stats.get("wins", 0)) + 1
        elif pnl < 0:
            stats["losses"] = int(stats.get("losses", 0)) + 1
        stats["total_pnl"] = round(float(stats.get("total_pnl", 0.0)) + pnl, 2)
        if tid:
            seen_set.add(tid)
            stats.setdefault("seen_ids", []).append(tid)
        changed = True
    if changed:
        if len(stats.get("seen_ids", [])) > 2000:
            stats["seen_ids"] = stats["seen_ids"][-2000:]
        atomic_json_write(SHADOW_LIFETIME_FILE, stats, indent=2)
        _update_lifetime_cache(stats)

RL_DEFAULT_TRADE_SIZE_DOLLARS = 100.0

# Version 2 = state built from forecast["ml_features"] (build_live_ml_features), i.e. the
# exact vector the live RL signal sees. Version 1 records used the analyzer's ledger dict,
# which differs (current-candle shape, 3-day "24h" window, missing keys) and is no longer
# used for training.
SHADOW_FEATURE_VERSION = 2

def get_rl_trade_size() -> float:
    try:
        val = os.environ.get("RL_TRADE_SIZE_DOLLARS")
        if val is not None:
            return float(val)
    except (ValueError, TypeError):
        pass
    return RL_DEFAULT_TRADE_SIZE_DOLLARS

def _build_state_vector(raw_features: dict) -> list:
    norm_features = normalize_features(raw_features) if raw_features else {}
    vec = []
    for k in FEATURE_KEYS:
        default_val = NEUTRAL_FEATURE_DEFAULTS.get(k, 0.0)
        val = norm_features.get(k, default_val)
        try:
            val = float(val)
            import math
            if not math.isfinite(val):
                val = default_val
        except (ValueError, TypeError):
            val = default_val
        vec.append(val)
    return vec

def execute_shadow_trade(forecast: Dict[str, Any], kalshi_market: dict = None):
    """
    Called by auto_executor right after evaluate_next_15m_contract.
    Observes the market state and decides if RL agent wants to take a shadow trade.
    """
    try:
        raw_features = forecast.get("ml_features")
        if not raw_features:
            logger.debug("[ShadowExecutor] No live ml_features on forecast; skipping shadow trade.")
            return

        state = _build_state_vector(raw_features)
        if len(state) != len(FEATURE_KEYS):
            logger.error(f"[ShadowExecutor] State dim mismatch: got {len(state)}, expected {len(FEATURE_KEYS)}")
            return

        rl_agent = get_rl_agent()
        action = rl_agent.select_action(state)
        # What the live, price-aware policy would have done on this exact state
        try:
            live_eval = rl_agent.evaluate_contract(state, kalshi_market)
        except Exception as ee:
            logger.debug(f"[ShadowExecutor] evaluate_contract failed: {ee}")
            live_eval = {}

        # 0: PASS, 1: BUY YES (ABOVE), 2: BUY NO (BELOW)
        # Gate shadow entry on the live price/fee/edge-aware policy (live_policy_action != 0)
        live_policy_action = int(live_eval.get("action") or 0) if live_eval else 0
        if action == 0 or live_policy_action == 0:
            return # PASS, do nothing
        action = live_policy_action

        direction = "ABOVE" if action == 1 else "BELOW"
        strike = kalshi_market.get("strike_price", 0.0) if kalshi_market else 0.0
        ticker = kalshi_market.get("ticker", "UNKNOWN") if kalshi_market else "UNKNOWN"
        close_time = kalshi_market.get("close_time", "") if kalshi_market else ""

        # Use Kalshi prices if available
        raw_entry = kalshi_market.get("yes_ask", 0.50) if action == 1 else kalshi_market.get("no_ask", 0.50)
        try:
            entry_price = float(raw_entry)
            if entry_price <= 0.0 or entry_price >= 1.0:
                entry_price = 0.50
        except (ValueError, TypeError):
            entry_price = 0.50

        # Upgraded PPO continuous outputs
        dyn_contracts = live_eval.get("dynamic_contracts") if live_eval else None
        dyn_sizing_factor = live_eval.get("dynamic_sizing_factor") if live_eval else None
        target_limit_price = live_eval.get("target_limit_price") if live_eval else None
        v_state = live_eval.get("v_state") if live_eval else None

        trade_size = get_rl_trade_size()
        if dyn_sizing_factor is not None:
            try:
                trade_size = round(trade_size * max(0.1, min(2.5, float(dyn_sizing_factor))), 2)
            except (ValueError, TypeError):
                pass

        if dyn_contracts is not None:
            try:
                contracts = max(1, int(dyn_contracts))
            except (ValueError, TypeError):
                contracts = max(1, int(trade_size / entry_price))
        else:
            contracts = max(1, int(trade_size / entry_price))

        cost = round(contracts * entry_price, 2)

        shadow_trade = {
            "id": f"shadow_{uuid.uuid4().hex[:12]}",
            "ticker": ticker,
            "strike": strike,
            "direction": direction,
            "trade_size": trade_size,
            "contracts": contracts,
            "dynamic_contracts": dyn_contracts if dyn_contracts is not None else contracts,
            "dynamic_sizing_factor": round(float(dyn_sizing_factor), 4) if dyn_sizing_factor is not None else 1.0,
            "target_limit_price": round(float(target_limit_price), 4) if target_limit_price is not None else entry_price,
            "v_state": round(float(v_state), 4) if v_state is not None else None,
            "cost": cost,
            "entry_price": entry_price,
            "entry_time": time.time(),
            "close_time": close_time,
            "status": "OPEN",
            "pnl": 0.0,
            "rl_epsilon": round(getattr(rl_agent, 'epsilon', 0.0), 3),
            "state_vector": state, # Save for RL memory replay later
            "action": action,
            "feature_version": SHADOW_FEATURE_VERSION,
            # Market prices at decision time (the network input still carries a neutral
            # kalshi_yes_prob; these let a future retrain learn from real prices)
            "yes_bid": kalshi_market.get("yes_bid") if kalshi_market else None,
            "yes_ask": kalshi_market.get("yes_ask") if kalshi_market else None,
            "no_bid": kalshi_market.get("no_bid") if kalshi_market else None,
            "no_ask": kalshi_market.get("no_ask") if kalshi_market else None,
            "calibrated_p_yes": live_eval.get("p_yes") if live_eval else None,
            "model_p_yes": live_eval.get("p_model") if live_eval else None,
            "edge_yes": live_eval.get("edge_yes") if live_eval else None,
            "edge_no": live_eval.get("edge_no") if live_eval else None,
            "live_policy_action": live_eval.get("action") if live_eval else None,
        }

        # Write to rl_shadow_trades.json
        with _shadow_file_lock:
            trades = []
            if os.path.exists(SHADOW_TRADES_FILE):
                with open(SHADOW_TRADES_FILE, 'r') as f:
                    try:
                        trades = json.load(f)
                    except json.JSONDecodeError:
                        trades = []

            # Check for duplicates
            is_dup = False
            for t in trades:
                if t.get("ticker") == ticker and t.get("status") == "OPEN":
                    is_dup = True
                    break
            
            if not is_dup:
                trades.append(shadow_trade)

                # Keep last 500
                if len(trades) > 500:
                    trades = trades[-500:]

                atomic_json_write(SHADOW_TRADES_FILE, trades, indent=2)

        if not is_dup:
            logger.info(f"[ShadowExecutor] RL Agent placed shadow trade: {direction} on {ticker} @ {entry_price}")

    except Exception as e:
        logger.error(f"[ShadowExecutor] Error in shadow loop: {e}")

def update_shadow_settlements(kalshi_trader, official_results=None):
    """
    Called by auto_executor.check_settlements().
    Checks Kalshi for resolution of OPEN shadow trades and calculates reward.
    """
    try:
        with _shadow_file_lock:
            if not os.path.exists(SHADOW_TRADES_FILE):
                return
            with open(SHADOW_TRADES_FILE, 'r') as f:
                trades = json.load(f)

        updated = False
        rl_agent = get_rl_agent()
        
        if official_results is None:
            official_results = {}
            
        api_calls_this_cycle = 0

        for t in trades:
            if t.get("status") == "OPEN":
                ticker = str(t.get("ticker", "")).strip()
                
                # Synthetic or invalid ticker handling
                if not ticker or ticker.endswith("_SYNTH"):
                    t["status"] = "CANCELLED"
                    updated = True
                    continue

                # Fast fail: Don't check Kalshi if the contract hasn't even expired yet.
                close_time_str = t.get("close_time", "")
                close_epoch = None
                if close_time_str:
                    try:
                        from datetime import datetime
                        close_epoch = datetime.fromisoformat(close_time_str.replace("Z", "+00:00")).timestamp()
                        if time.time() < close_epoch + 15:  # Give it 15s grace period
                            continue
                    except (TypeError, ValueError):
                        pass
                else:
                    # If there's no close time and it's older than 1 hour, cancel it
                    if time.time() - float(t.get("entry_time", 0)) > 3600:
                        t["status"] = "CANCELLED"
                        updated = True
                        continue

                # Rate Limit Fix: Prevent Kalshi HTTP 429 while draining backlog
                if ticker not in official_results:
                    if api_calls_this_cycle >= 8:
                        continue  # Batch 8 fetches per cycle to safely and quickly drain backlog
                    official_results[ticker] = kalshi_trader.get_market_result(ticker)
                    api_calls_this_cycle += 1

                res = official_results[ticker]
                
                # If market not found or failed, and contract closed > 2 hours ago, mark expired
                if (not res or not res.get("success")) and close_epoch and (time.time() > close_epoch + 7200):
                    t["status"] = "EXPIRED"
                    updated = True
                    continue

                # If market is closed/settled
                if res and str(res.get("status", "")).upper() in ["SETTLED", "CLOSED", "FINALIZED"]:
                    official_result = str(res.get("result", "")).upper() # 'YES' or 'NO'
                    
                    if not official_result:
                        continue

                    # Calculate PNL
                    is_yes_win = (official_result == "YES")
                    trade_dir = t.get("direction")
                    is_win = (is_yes_win and trade_dir == "ABOVE") or (not is_yes_win and trade_dir == "BELOW")
                    
                    entry = float(t.get("entry_price", 0.5))
                    trade_sz = float(t.get("trade_size", get_rl_trade_size()))
                    contracts = int(t.get("contracts", max(1, int(trade_sz / entry))))
                    cost = round(contracts * entry, 2)

                    unit_pnl = (1.0 - entry) if is_win else -entry
                    dollar_pnl = round(unit_pnl * contracts, 2)

                    t["status"] = "SETTLED"
                    t["official_result"] = official_result
                    t["trade_size"] = trade_sz
                    t["contracts"] = contracts
                    t["cost"] = cost
                    t["unit_pnl"] = round(unit_pnl, 4)
                    t["pnl"] = dollar_pnl
                    updated = True

                    # Train RL Agent (Push to memory and step)
                    state = t.get("state_vector")
                    action = t.get("action")
                    if int(t.get("feature_version", 1) or 1) < SHADOW_FEATURE_VERSION:
                        state = None  # legacy feature layout: settle for stats, don't train on it
                    if state is not None and action is not None:
                        # Asymmetric Reward Shaping: Punish false positives to enforce conservative trading
                        if unit_pnl < 0:
                            reward = (unit_pnl * 2.0) * 1.5  # Asymmetric penalty for losses
                        else:
                            reward = unit_pnl * 2.0
                        
                        # CHOP PENALTY:
                        # Dynamically find vol_regime_percentile in FEATURE_KEYS.
                        # If volatility is in the bottom 25th percentile (< 0.25), penalize trading in chop.
                        try:
                            vol_idx = FEATURE_KEYS.index("vol_regime_percentile")
                            if len(state) > vol_idx and state[vol_idx] < 0.25:
                                reward -= 0.5  # Fixed penalty for trading in chop
                        except (ValueError, IndexError):
                            pass
                        
                        # Clip reward to prevent extreme outliers from destabilizing training
                        reward = max(-3.0, min(3.0, reward))
                                
                        next_state = state # Terminal state approximation
                        rl_agent.memory.push(state, action, reward, next_state, done=True)
                        import threading
                        threading.Thread(target=rl_agent.train_step, daemon=True).start()

        if updated:
            with _shadow_file_lock:
                # Re-read latest file state to merge with any new trades added since our read
                fresh_trades = []
                if os.path.exists(SHADOW_TRADES_FILE):
                    try:
                        with open(SHADOW_TRADES_FILE, 'r') as f:
                            fresh_trades = json.load(f)
                    except json.JSONDecodeError:
                        fresh_trades = []
                
                # Build a map of our settled trade updates by id
                settled_map = {t["id"]: t for t in trades if t.get("status") in ("SETTLED", "EXPIRED", "CANCELLED")}
                
                # Apply our updates onto the fresh file state
                for i, ft in enumerate(fresh_trades):
                    if ft["id"] in settled_map:
                        fresh_trades[i] = settled_map[ft["id"]]
                
                atomic_json_write(SHADOW_TRADES_FILE, fresh_trades, indent=2)
                newly_settled = [t for t in settled_map.values() if t.get("status") == "SETTLED"]
                _record_lifetime_settlements_unlocked(newly_settled)
            rl_agent.save()
            logger.info("[ShadowExecutor] Updated RL shadow settlements and trained DQN.")

    except Exception as e:
        logger.error(f"[ShadowExecutor] Error in shadow settlement loop: {e}")
