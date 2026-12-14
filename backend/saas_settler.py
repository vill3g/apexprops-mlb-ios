import json
import logging
import os
import threading
import time
import uuid

from collections import deque
from typing import Any, Dict, List, Optional, Tuple

from backend.auth.security import decrypt_kalshi_key
from backend.btc.atr_risk import effective_tp_sl
from backend.btc.fees import kalshi_order_fee, net_pnl
from backend.btc.kalshi_client import get_kalshi_15m_market
from backend.btc.kalshi_trader import (
    PAPER_LATENCY_TAX_DOLLARS,
    KalshiTrader,
    filled_count as _filled_count,
)
from backend.btc.kalshi_trader import (
    kalshi_trader as paper_kalshi_trader,  # only ever used with dry_run=True here
)
from backend.database.models import (DATA_DIR, credit_user_paper_balance,
                                     deduct_user_paper_balance,
                                     get_all_active_users, get_user_lock)
from backend.btc.loss_analyzer import loss_analyzer

logger = logging.getLogger(__name__)

# Per-ticker negative caching/backoff to prevent 1-second 429 polling storms on unresolved contracts
_unresolved_tickers_cache = {}  # ticker -> timestamp until which requests are backed off
_unresolved_tickers_lock = threading.Lock()
UNRESOLVED_POLL_INTERVAL_SEC = 3.0
ENABLE_SALVAGE_EXIT = os.getenv("ENABLE_SALVAGE_EXIT", "true").lower() in ("true", "1", "yes")


def clear_unresolved_settlement_cache():
    """Clear the per-ticker settlement retry backoff cache (useful for test isolation)."""
    with _unresolved_tickers_lock:
        _unresolved_tickers_cache.clear()

_incubator_settle_lock = threading.Lock()
_last_incubator_settle_ts = 0.0


def reset_incubator_settle_throttle():
    """Resets the last incubator settlement timestamp for test isolation."""
    global _last_incubator_settle_ts
    with _incubator_settle_lock:
        _last_incubator_settle_ts = 0.0


def _run_incubator_settle():
    """Target function for detached daemon thread settling Quant Lab incubator contracts."""
    if not _incubator_settle_lock.acquire(blocking=False):
        logger.debug("[PaperIncubator] Another incubator settlement pass is already running; skipping.")
        return
    try:
        from backend.engine.quant_lab.incubator import PaperIncubator
        PaperIncubator().settle_all_open_contracts()
    except Exception as e:
        logger.debug(f"[PaperIncubator] Settle all open contracts error: {e}")
    finally:
        _incubator_settle_lock.release()


def settle_incubator_trades_async(interval_sec: float = 60.0) -> bool:
    """
    Decoupled asynchronous execution of Quant Lab incubator paper trade settlements.
    Throttled to run at most once per interval_sec (default 60s) in a detached daemon thread,
    so Kalshi API calls or rate limits never block the critical SaaS settlement path.
    """
    global _last_incubator_settle_ts
    now = time.time()
    with _incubator_settle_lock:
        if (now - _last_incubator_settle_ts) < interval_sec:
            return False
        _last_incubator_settle_ts = now

    threading.Thread(
        target=_run_incubator_settle,
        daemon=True,
        name="IncubatorSettlerThread",
    ).start()
    return True

def _fresh_quote(ticker, cache):
    """Fresh executable quote for one market (cached for the rest of this settlement pass).
    Checks zero-latency in-memory WebSocket cache first (0 ms), falling back to REST."""
    if ticker in cache:
        return cache[ticker]
    try:
        from backend.btc.kalshi_ws import get_market_cache, subscribe_to_market
        subscribe_to_market(ticker)
        ws_c = get_market_cache(ticker)
        if ws_c:
            def _num(v):
                try:
                    p = float(v)
                    return round(p / 100.0, 4) if p > 1.0 else round(p, 4)
                except Exception:
                    return 0.0
            y_b = _num(ws_c.get("yes_bid_dollars") or ws_c.get("yes_bid"))
            y_a = _num(ws_c.get("yes_ask_dollars") or ws_c.get("yes_ask"))
            n_b = _num(ws_c.get("no_bid_dollars") or ws_c.get("no_bid"))
            n_a = _num(ws_c.get("no_ask_dollars") or ws_c.get("no_ask"))
            if n_b <= 0.0 and 0.0 < y_a < 1.0:
                n_b = round(1.0 - y_a, 4)
            if n_a <= 0.0 and 0.0 < y_b < 1.0:
                n_a = round(1.0 - y_b, 4)
            if y_b > 0.0 or y_a > 0.0 or n_b > 0.0:
                q = {
                    "success": True,
                    "ticker": ticker,
                    "yes_bid": y_b,
                    "yes_ask": y_a,
                    "no_bid": n_b,
                    "no_ask": n_a,
                    "price": _num(ws_c.get("price_dollars") or ws_c.get("price")),
                    "source": "ws_zero_latency",
                }
                cache[ticker] = q
                return q
    except Exception as e:
        logger.debug(f"[SaaSSettler] WS fresh quote fallback: {e}")

    from backend.btc.kalshi_trader import kalshi_trader
    try:
        q = kalshi_trader.get_market_quote(ticker) or {}
    except Exception as e:
        q = {"success": False, "error": f"{type(e).__name__}: {e}"}
    if not q.get("success"):
        logger.warning(f"[SaaSSettler] Fresh quote failed for {ticker}: {q.get('error') or 'unknown error'}")
    cache[ticker] = q if q.get("success") else None
    return cache[ticker]


def _side_bid_ask(q, side):
    """(bid, ask) in dollars for `side` ('yes'/'no') of a market/quote dict.

    Symmetric for YES and NO: on a binary market our ask is 1 - opposite bid and our bid is
    1 - opposite ask. If the quote lacks our side's bid (e.g. Kalshi's WebSocket ticker feed
    only carries yes_bid/yes_ask, so a NO bid read as 0.00), it is derived from the other side."""
    side = str(side or "yes").lower()
    opp = "no" if side == "yes" else "yes"

    def _f(key):
        try:
            v = float((q or {}).get(key) or 0.0)
        except (TypeError, ValueError):
            return 0.0
        return v / 100.0 if v > 1.0 else v

    bid = _f(f"{side}_bid")
    opp_bid = _f(f"{opp}_bid")
    opp_ask = _f(f"{opp}_ask")
    if bid <= 0.0 and 0.0 < opp_ask < 1.0:
        bid = round(1.0 - opp_ask, 4)
    ask = round(1.0 - opp_bid, 4) if 0.0 < opp_bid < 1.0 else _f(f"{side}_ask")
    return bid, ask


_skip_log_last: dict = {}
SKIP_LOG_INTERVAL_SEC = 30.0
BID_PATH_MAX = 240  # price-path points kept per trade (~2 hours at one point per 30s)


def _log_exit_skip(trade_id, why, level=logging.WARNING):
    """Log why an exit (stop-loss, take-profit, trailing) was not executed this pass,
    at most once per SKIP_LOG_INTERVAL_SEC per (trade, reason) so a 1.5 s loop can't flood."""
    key = (trade_id, why.split(":", 1)[0])
    now = time.time()
    if now - _skip_log_last.get(key, 0.0) >= SKIP_LOG_INTERVAL_SEC:
        _skip_log_last[key] = now
        if len(_skip_log_last) > 5000:
            _skip_log_last.clear()
        logger.log(level, f"[SaaSSettler] Exit skipped for {trade_id}: {why}")


def _position_avg_price(ap, qty):
    """Average entry price of a Kalshi position, if the API gives enough to compute it."""
    for key in ("market_exposure_dollars", "total_cost_dollars"):
        try:
            v = float(ap.get(key))
            if qty > 0 and v > 0:
                return round(v / qty, 4)
        except (TypeError, ValueError):
            pass
    try:
        v = float(ap.get("market_exposure"))  # cents
        if qty > 0 and v > 0:
            return round(v / 100.0 / qty, 4)
    except (TypeError, ValueError):
        pass
    return None


# Only markets this bot trades are synced. Active crypto universe is strictly BTC 15M.
BOT_SERIES_PREFIXES = ("KXBTC15M-",)

# S1 / S2 throttling & session-reuse caches
_SETTLER_TRADER_CACHE: Dict[int, tuple] = {}
_SETTLER_TRADER_LOCK = threading.Lock()
_LAST_POS_SYNC_TS: Dict[int, float] = {}
_POS_SYNC_INTERVAL_SEC = 20.0
_LAST_ORPHAN_CLEANUP_TS = 0.0
_ORPHAN_CLEANUP_INTERVAL_SEC = 60.0
_LAST_JSON_TELEMETRY_FLUSH_TS: Dict[int, float] = {}
_JSON_TELEMETRY_FLUSH_INTERVAL_SEC = 20.0
_HIST_JSON_CACHE: Dict[str, Tuple[int, int, List[Dict[str, Any]]]] = {}
_HIST_JSON_CACHE_LOCK = threading.Lock()


def _get_settler_kalshi_trader(user: dict):
    """S2 fix: reuse decrypted RSA key & pooled TLS KalshiTrader session per LIVE user."""
    uid = user.get("id")
    key_id = user.get("kalshi_key_id")
    priv_enc = user.get("kalshi_priv_key_encrypted", "")
    if not uid or not key_id or not priv_enc:
        return None
    cache_sig = (str(key_id), str(priv_enc))
    with _SETTLER_TRADER_LOCK:
        hit = _SETTLER_TRADER_CACHE.get(uid)
        if hit and hit[0] == cache_sig:
            return hit[1]
    priv = decrypt_kalshi_key(priv_enc)
    if not priv:
        return None
    kt = KalshiTrader(key_id=key_id, private_key_pem=priv, fail_fast=True)
    with _SETTLER_TRADER_LOCK:
        _SETTLER_TRADER_CACHE[uid] = (cache_sig, kt)
    return kt


def _is_bot_market(ticker) -> bool:
    return str(ticker or "").upper().startswith(BOT_SERIES_PREFIXES)


def _series_of(ticker) -> str:
    """'KXBTC15M-26SEP281015-15' -> 'KXBTC15M'. Empty for markets this bot doesn't trade."""
    t = str(ticker or "").upper()
    return t.split("-", 1)[0] if _is_bot_market(t) else ""


def _market_for_ticker(ticker, cache: dict):
    """The active 15-minute market of the trade's OWN series (BTC...), fetched once per
    series per pass. Automatically subscribes the exact trade ticker to the 0 ms WebSocket stream."""
    try:
        from backend.btc.kalshi_ws import subscribe_to_market
        subscribe_to_market(ticker)
    except Exception:
        pass
    series = _series_of(ticker)
    if not series:
        return None
    if series not in cache:
        try:
            cache[series] = get_kalshi_15m_market(series_ticker=series) or None
        except Exception as e:
            logger.warning(f"[SaaSSettler] Could not fetch active {series} market: {e}")
            cache[series] = None
    return cache[series]


def _drop_synced_foreign_positions(user_id, trades) -> bool:
    """Close (with no P&L) OPEN sync records for markets the bot doesn't trade;
    an earlier version imported every Kalshi position on the account."""
    from backend.database.trade_store import TradeStore
    changed = False
    for t in trades:
        if (t.get("status") == "OPEN" and t.get("manual_sync")
                and not _is_bot_market(t.get("ticker"))):
            if TradeStore.close_if_open(user_id, t, {
                "exit_reason": "IGNORED_NON_BOT_MARKET", "pnl": 0.0,
                "exit_price": t.get("entry_price"), "settled_at": time.time(),
            }):
                t["status"] = "CLOSED"
                t["exit_reason"] = "IGNORED_NON_BOT_MARKET"
                changed = True
                logger.info(f"[SaaSSettler] Stopped tracking non-bot market {t.get('ticker')} for user {user_id}")
    return changed


def _sync_untracked_kalshi_positions(user, user_id, kt, trades) -> bool:
    """Record positions on the user's Kalshi account that the bot has no trade for.

    Safety rules (a previous version created a new record — and a real stop-loss sell —
    every ~1.5 s for one position):
      * one deterministic record id per (ticker, side), inserted with INSERT OR IGNORE,
        so the same position can never be recorded twice;
      * the "already tracked?" check queries SQLite directly and skips the sync if the
        database can't be read (it used to treat a read error as "not tracked");
      * synced records are flagged manual_sync and are never auto-sold by the bot.
    """
    from datetime import datetime
    from zoneinfo import ZoneInfo

    from backend.database.models import get_db_connection
    from backend.database.trade_store import TradeStore

    modified = _drop_synced_foreign_positions(user_id, trades)
    pos_resp = kt.get_positions(fail_fast=True)
    if not pos_resp.get("success"):
        return modified
    for ap in pos_resp.get("positions", []):
        ap_ticker = ap.get("ticker")
        if not ap_ticker or not _is_bot_market(ap_ticker):
            continue
        for side in ("YES", "NO"):
            qty = kt._extract_side_position(ap, side)
            if qty <= 0:
                continue
            try:
                row = get_db_connection().execute(
                    "SELECT 1 FROM trades WHERE user_id = ? AND ticker = ? AND UPPER(side) = ? LIMIT 1",
                    (user_id, ap_ticker, side),
                ).fetchone()
            except Exception as e:
                logger.warning(f"[SaaSSettler] Skipping Kalshi sync for {user.get('username')}: DB read failed ({e})")
                return modified
            if row is not None or any(t.get("ticker") == ap_ticker and str(t.get("side", "")).upper() == side for t in trades):
                continue
            from backend.btc import inflight_orders
            inflight = inflight_orders.lookup(user_id, ap_ticker, side)
            if inflight and inflight["state"] == "pending":
                continue  # the bot just bought this and is writing its own record
            avg = _position_avg_price(ap, qty)
            record = {
                "id": f"sync_{ap_ticker}_{side}",
                "timestamp": datetime.now(ZoneInfo("America/New_York")).isoformat(),
                "ticker": ap_ticker,
                "direction": side,
                "side": side,
                "entry_price": avg if avg is not None else 0.50,
                "entry_estimated": avg is None,
                "count": qty,
                "status": "OPEN",
                "mode": "LIVE",
                "pnl": 0.0,
                "reason": "MANUAL_KALSHI_SYNC",
                "manual_sync": True,
                "trading_style": "MANUAL",
                "signal_source": "MANUAL",
            }
            if inflight:
                # The bot's order timed out without a confirmed fill, but it did fill:
                # record it as the bot's trade so it is labeled and managed as one.
                labels = inflight.get("labels") or {}
                record.update({
                    "reason": labels.get("reason") or "AI_COPY (AUTO)",
                    "trading_style": labels.get("trading_style") or "AUTO",
                    "signal_source": labels.get("signal_source") or user.get("signal_source", "RL_DQN"),
                    "model_choice": labels.get("model_choice") or user.get("model_choice", "RL_DQN"),
                    "strike": labels.get("strike"),
                    "manual_sync": False,
                    "bot_recovered": True,
                })
            TradeStore.insert_trade(user_id, record)
            if TradeStore.get_trade_by_id(record["id"]) is None:
                continue
            if inflight:
                inflight_orders.clear(user_id, ap_ticker, side)
            trades.insert(0, record)
            modified = True
            logger.info(f"Synced {'bot (timed-out order)' if inflight else 'manual'} LIVE position from Kalshi for "
                        f"{user.get('username')}: {ap_ticker} {side} x {qty}")
    return modified


def _close_orphaned_open_trades():
    """OPEN trades belonging to users that no longer exist are never visited by the
    per-user loop below, so they would stay OPEN forever. Close them (no P&L)."""
    from backend.database.models import get_db_connection
    from backend.database.trade_store import TradeStore
    try:
        rows = get_db_connection().execute(
            "SELECT user_id, raw_json FROM trades WHERE status = 'OPEN' "
            "AND user_id NOT IN (SELECT id FROM users)"
        ).fetchall()
    except Exception as e:
        logger.warning(f"[SaaSSettler] Orphan check skipped: {e}")
        return
    for uid, raw in rows:
        try:
            t = json.loads(raw) if raw else {}
            if t.get("id"):
                TradeStore.close_if_open(uid, t, {"exit_reason": "ORPHANED_USER_DELETED", "pnl": 0.0,
                                                  "exit_price": t.get("entry_price"), "settled_at": time.time()})
                logger.info(f"[SaaSSettler] Closed orphaned trade {t.get('id')} (user {uid} no longer exists)")
        except Exception as e:
            logger.warning(f"[SaaSSettler] Could not close orphaned trade: {e}")


# One settlement pass at a time inside this process (the fast stop watcher and the
# worker's main loop both call it; the per-user file locks are per-process on Linux).
_settle_lock = threading.Lock()

# No stop-loss in a trade's first 120 seconds, so opening-minute spread noise can't liquidate it early.
STOP_LOSS_GRACE_SECONDS = float(os.environ.get("STOP_LOSS_GRACE_SECONDS", "120"))

# Audit fix (stops firing late / not at all):
# A stop that triggered on the cached quote used to be cancelled when the fresh quote
# showed the bid even 1c above the stop level - in a falling market the next pass then
# filled 10c+ lower, or the book emptied and the position rode to $0. The fresh quote
# now confirms the stop if the bid is within this tolerance of the stop level.
STOP_CONFIRM_TOLERANCE = float(os.environ.get("STOP_CONFIRM_TOLERANCE", "0.03"))
# How far past the bid a LIVE stop-loss exit may cross, by failed attempt number. The IOC
# order still fills at the best resting bids; this only stops a thin book from rejecting it
# pass after pass while the contract decays toward a $0 settlement.
STOP_EXIT_CUSHIONS = (0.03, 0.08, 0.15, 0.30)
# Warn (with diagnostics) when a stop level has been breached this many passes in a row
# without an exit (then every 40 passes), so a silent non-execution is visible in the logs.
STOP_STUCK_WARN_PASSES = 5


def settle_saas_trades(blocking: bool = True) -> bool:
    """Run one settlement/exit pass. Returns False if skipped because another pass
    was already running (only possible with blocking=False)."""
    if not _settle_lock.acquire(blocking=blocking):
        return False
    try:
        _settle_saas_trades_pass()
    finally:
        _settle_lock.release()
    return True


def _trade_strike_price(t: dict, market: Optional[dict] = None) -> float:
    """Extract numerical strike price from trade fields, market quote, or snapshot JSON."""
    m = market or {}
    strike = float(t.get("strike") or t.get("strike_price") or m.get("strike_price") or m.get("floor_strike") or 0.0)
    if strike > 0.0:
        return strike
    ms_raw = t.get("market_snapshot") or {}
    if isinstance(ms_raw, str):
        try:
            ms_raw = json.loads(ms_raw)
        except Exception:
            ms_raw = {}
    if isinstance(ms_raw, dict):
        return float(ms_raw.get("target") or ms_raw.get("strike") or ms_raw.get("strike_price") or 0.0)
    return 0.0


def _cached_spot_price(asset_norm: str, market: Optional[dict], spot_cache: dict) -> float:
    """Return cached spot price per pass/asset, falling back to live multi-asset ticker only once."""
    m = market or {}
    if asset_norm in spot_cache:
        return spot_cache[asset_norm]
    spot_val = float(m.get("price") or m.get("spot") or 0.0)
    if spot_val <= 0.0:
        try:
            from backend.engine.multi_asset_fetcher import get_asset_ticker
            tk_info = get_asset_ticker(asset_norm)
            spot_val = float((tk_info or {}).get("price", 0.0) or 0.0)
        except Exception:
            spot_val = 0.0
    spot_cache[asset_norm] = spot_val
    return spot_val


def fast_exit_check() -> int:
    """Cheap check (run every ~1.5 s by the worker) for open trades on the current
    market whose stop-loss or take-profit has been reached. If any has, run a full
    settlement pass immediately; that pass re-confirms the trigger with a fresh quote
    and performs the exit with all the usual safeguards.
    Returns the number of triggered trades seen."""
    from backend.database.models import get_db_connection
    rows = get_db_connection().execute(
        "SELECT user_id, raw_json FROM trades WHERE status = 'OPEN'"
    ).fetchall()
    if not rows:
        return 0
    markets: dict = {}
    spot_cache: dict = {}
    users = {u["id"]: u for u in (get_all_active_users() or [])}
    now = time.time()
    hits = 0
    for user_id, raw in rows:
        try:
            t = json.loads(raw)
        except (TypeError, ValueError):
            continue
        user = users.get(user_id)
        if not user or t.get("manual_sync"):
            continue
        ticker = t.get("ticker")
        if not _is_bot_market(ticker):
            continue
        market = _market_for_ticker(ticker, markets)
        # If market concluded/expired or is no longer active, trigger immediate settlement pass
        if not market or market.get("status") != "active" or ticker != market.get("ticker"):
            hits += 1
            continue
        side = str(t.get("side", "YES")).lower()
        entry = float(t.get("entry_price") or 0)
        bid, ask = _side_bid_ask(market, side)
        if entry <= 0.01 or bid <= 0:
            continue
        mid = (bid + ask) / 2.0 if ask > 0 else bid
        sl_enabled = bool(user.get("stop_loss_enabled", 1))
        sl = max(0.01, float(user.get("stop_loss_pct", 75.0) or 75.0) / 100.0)
        tp_enabled = bool(user.get("take_profit_enabled", 1))
        tp = float(user.get("take_profit_pct", 50.0)) / 100.0
        tp, sl, _ = effective_tp_sl(user, t, tp, sl)
        # Check if trade is a Specialized Chop Fade with a fixed cents scalp target
        raw_m = t.get("raw_json") or {}
        if isinstance(raw_m, str):
            try:
                raw_m = json.loads(raw_m)
            except Exception:
                raw_m = {}
        if raw_m.get("is_chop_trade") or "CHOP_FADE" in str(t.get("catalysts") or "") or "Chop Engine" in str(t.get("catalysts") or ""):
            chop_scalp_cents = float(raw_m.get("chop_take_profit_cents") or user.get("chop_take_profit_cents") or 12.0) / 100.0
            tp = max(0.20, chop_scalp_cents / max(0.01, entry))  # Convert cents scalp to percentage of entry
        _model_c = str(user.get("model_choice", "") or t.get("model_choice", "")).lower()
        is_pure_ai = (
            bool(user.get("pure_ai_mode", 0))
            or "shadow" in _model_c
            or "PURE_AI" in str(t.get("trading_style", "")).upper()
            or "PURE_AI" in str(t.get("reason", "")).upper()
            or "SHADOW" in str(t.get("trading_style", "")).upper()
            or "SHADOW" in str(t.get("reason", "")).upper()
            or "QWEN" in str(t.get("trading_style", "")).upper()
            or "QWEN" in str(t.get("signal_source", "")).upper()
        )
        is_trade_pure_ai = is_pure_ai
        # Pin-Risk Tightened Take-Profit Trigger (skip for Pure AI / Qwen so winners run to $1.00)
        if not is_pure_ai and (bool(t.get("is_pin_risk")) or bool(raw_m.get("is_pin_risk"))):
            tp = min(tp, 0.25)
        ts_enabled = bool(user.get("trailing_stop_enabled", 0))
        ts_activation = float(user.get("trailing_stop_activation_pct", 35.0)) / 100.0
        ts_dist = float(user.get("trailing_stop_distance_pct", 6.0)) / 100.0
        max_seen = float(t.get("max_seen_bid", entry))
        age = now - _trade_epoch(t.get("timestamp"))

        ai_exits_active = bool(user.get("ai_dynamic_exits_enabled", 1))
        # AI Dynamic Exits 2.0: Triggers immediate settlement on multi-tiered ratchet or smart stops
        ai_hit = False
        if ai_exits_active:
            from backend.btc.auto_executor.remediations import (
                evaluate_mid_peak_harvester,
                get_ai_harvest_profit_target,
                is_net_profitable_exit,
                normalize_trade_asset,
                resolve_spot_cushion,
                should_fast_wake_ai_stop,
            )
            _fast_cnt = max(1, int(float(t.get("count", 1) or 1)))
            _fast_mode = str(t.get("mode") or t.get("trade_mode") or user.get("crypto_trading_mode") or user.get("trading_mode") or "PAPER").upper()
            _fast_tax = 0.0 if _fast_mode == "LIVE" else PAPER_LATENCY_TAX_DOLLARS
            _fast_net_ok = is_net_profitable_exit(entry, bid, count=_fast_cnt, latency_tax_dollars=_fast_tax)
            _close_ms = float(market.get("close_epoch_ms") or 0)
            _fast_secs_left = max(0, int((_close_ms / 1000.0) - now)) if _close_ms > 0 else None

            _fast_asset = normalize_trade_asset(t)
            _fast_strike = _trade_strike_price(t, market)
            _fast_spot = _cached_spot_price(_fast_asset, market, spot_cache) if _fast_strike > 0.0 else 0.0
            _spot_info = resolve_spot_cushion(t, side, _fast_spot, _fast_strike, asset=_fast_asset)
            _is_solid_itm = bool(_spot_info.get("is_solid_itm", False))

            if _fast_net_ok and bid >= 0.95 and bid > entry:
                ai_hit = True
            elif _fast_net_ok and max_seen >= 0.85 and bid >= round(entry + 0.04, 4):
                _pullback = max_seen - bid
                if (not _is_solid_itm and _pullback >= 0.05) or (_pullback >= 0.12):
                    ai_hit = True
            elif _fast_net_ok and not _is_solid_itm and bid >= get_ai_harvest_profit_target(entry) and bid > entry:
                ai_hit = True
            else:
                _mid_res = (
                    evaluate_mid_peak_harvester(
                        entry,
                        bid,
                        max_seen,
                        is_solid_itm=_is_solid_itm,
                        count=_fast_cnt,
                        latency_tax_dollars=_fast_tax,
                    )
                    if bid >= 0.05
                    else None
                )
                if _mid_res is not None:
                    ai_hit = True
                elif _fast_net_ok and not _is_solid_itm and age >= 600.0 and bid >= (entry + 0.08):
                    ai_hit = True
                elif (sl_enabled or ai_exits_active) and ((entry - min(bid, mid)) / entry >= 0.20):
                    ai_hit = should_fast_wake_ai_stop(
                        trade=t,
                        side=side,
                        entry_price=entry,
                        current_bid=bid,
                        current_ask=ask,
                        max_seen_bid=max_seen,
                        spot_price=_fast_spot,
                        strike_price=_fast_strike,
                        trade_age_seconds=age,
                        grace_seconds=STOP_LOSS_GRACE_SECONDS,
                        seconds_left=_fast_secs_left,
                    )

        # Pure AI Mode: Hard stops and emergency cuts disabled by user mandate (runs strictly to settlement)
        pure_ai_emergency_sl = False
        sl_hit = (sl_enabled and (entry - mid) / entry >= sl and age >= STOP_LOSS_GRACE_SECONDS)
        tp_hit = tp_enabled and bid > entry and (bid - entry) / entry >= tp
        ts_hit = ts_enabled and ((max_seen - entry) / entry >= ts_activation) and bid <= max(max_seen - ts_dist, max_seen * (1.0 - ts_dist))

        # T+12 Minute Settlement Drift Trajectory Engine:
        # At T >= 720s (12 mins elapsed, <= 180s remaining), if position is comfortably profitable (bid >= entry + $0.15)
        # and math settlement lock or extreme momentum is achieved, lock in profit early to eliminate last-second 60s pin risk
        # Settlement Runner Mandate: Solid ITM trades and Pure AI positions run strictly to $1.00 settlement!
        drift_lock_hit = False
        _is_solid = bool(locals().get("_is_solid_itm", False))
        if not is_trade_pure_ai and not _is_solid and age >= 720.0 and bid >= (entry + 0.15) and bid < 0.88:
            drift_lock_hit = True
            logger.info(f"[SaaS Settler] T+12m Drift Trajectory Lock Triggered for trade {t.get('id')} ({ticker}): bid ${bid:.2f} >= entry ${entry:.2f} + $0.15 at age {age:.0f}s")

        if sl_hit or tp_hit or ts_hit or drift_lock_hit or ai_hit:
            hits += 1
    if hits:
        settle_saas_trades(blocking=False)
    return hits


def _trade_epoch(ts) -> float:
    from backend.core.trade_time import trade_epoch
    return trade_epoch(ts)


def _second_entry_mode(user: dict, trade_mode: str, live_kt, is_sports: bool = False):
    """The mode a second entry would trade in, or None if it must not happen (audit H2).

    A second entry is a new automated trade, so it respects the user's AI switch. It follows
    the closed trade's own mode - never just the user's current setting - and if the user has
    since switched LIVE<->PAPER it is skipped rather than opened in a mode the original trade
    never used. A LIVE second entry also needs a working Kalshi session (previously a LIVE
    user without one fell through to the PAPER branch and got a paper deduction instead)."""
    if not bool(user.get("ai_enabled", 1)):
        return None
    trade_mode = str(trade_mode or "PAPER").upper()
    active_target_mode = str((user.get("sports_trading_mode") if is_sports else user.get("crypto_trading_mode")) or user.get("trading_mode", "PAPER")).upper()
    if trade_mode != active_target_mode:
        return None
    if trade_mode == "LIVE" and live_kt is None:
        return None
    return trade_mode


def _second_entry_size(user: dict, second_mode: str, ask: float) -> int:
    """Contracts for a second entry. The worst-case fill (ask + the 4c slippage buffer, plus
    the paper latency tax in PAPER) and the Kalshi fee must fit in the user's trade size -
    the same sizing a first entry uses. Previously it sized on the bare ask with no fee."""
    if second_mode == "PAPER":
        risk_amount = float(user.get("paper_trade_size_dollars", 50.0))
        max_cost = min(ask + 0.04 + PAPER_LATENCY_TAX_DOLLARS, 0.99)
    else:
        risk_amount = float(user.get("trade_size_dollars", 5.0))
        max_cost = min(ask + 0.04, 0.99)
    count = int(risk_amount / max(0.01, max_cost))
    while count > 0 and (count * max_cost + kalshi_order_fee(max_cost, count)) > risk_amount:
        count -= 1
    return count


def trigger_saas_take_profit_reentry(
    user_id: int, 
    closed_trade: dict, 
    exit_price: float, 
    is_user_initiated: bool = False,
    live_kt = None
):
    """
    Evaluates and immediately executes a tactical re-entry (2nd or 3rd entry DCA / pullback scalp)
    after a profitable take-profit exit.
    
    Called both from the SaaS settler loop and when a user clicks the Take Profit button on the dashboard.
    """
    from backend.database.models import get_user_by_id
    from backend.database.trade_store import TradeStore, daily_limit_reason
    
    user = get_user_by_id(user_id)
    if not user or not bool(user.get("ai_enabled", 1)):
        return None

    # Re-entry allowed if user enabled multi-entry DCA OR if this was an explicit user Take Profit action
    second_entry_on = bool(user.get("second_entry_enabled", 0))
    if not second_entry_on and not is_user_initiated:
        return None

    # Determine current entry number from closed trade
    curr_entry_num = 1
    if closed_trade.get("is_third_entry") or closed_trade.get("reentry_index") == 3 or "THIRD_ENTRY" in str(closed_trade.get("trading_style", "")).upper():
        curr_entry_num = 3
    elif closed_trade.get("is_second_entry") or closed_trade.get("reentry_index") == 2 or "SECOND_ENTRY" in str(closed_trade.get("trading_style", "")).upper():
        curr_entry_num = 2
    
    next_entry_num = curr_entry_num + 1
    if next_entry_num > 3:
        logger.info(f"[SaaSSettler] Tactical re-entry skipped for user {user.get('username')}: already at max entries ({curr_entry_num}/3)")
        return None

    ticker = closed_trade.get("ticker", "")
    if not ticker:
        return None

    # Verify no active open trade exists for this ticker
    open_trades = TradeStore.get_open_trades(user_id)
    if any(ot.get("ticker") == ticker and str(ot.get("status", "")).upper() == "OPEN" and ot.get("id") != closed_trade.get("id") for ot in open_trades):
        logger.info(f"[SaaSSettler] Tactical re-entry skipped: user {user.get('username')} already has an open trade on {ticker}")
        return None

    # Mode determination
    trade_mode = str(closed_trade.get("mode") or user.get("trading_mode", "PAPER")).upper()
    if trade_mode == "LIVE" and live_kt is None:
        try:
            priv = decrypt_kalshi_key(user.get('kalshi_priv_key_encrypted', ''))
            if priv and user.get('kalshi_key_id'):
                live_kt = KalshiTrader(key_id=user.get('kalshi_key_id'), private_key_pem=priv)
        except Exception as e:
            logger.warning(f"[SaaSSettler] Failed to init live Kalshi trader for user {user_id}: {e}")
            live_kt = None

    from backend.engine.live_pnl import is_sports_trade as _is_sp_trade
    _is_sp = _is_sp_trade(closed_trade)
    second_mode = _second_entry_mode(user, trade_mode, live_kt, is_sports=_is_sp)
    if not second_mode:
        return None

    # Market quote & time remaining
    market = get_kalshi_15m_market()
    if not market or market.get("status") != "active" or market.get("ticker") != ticker:
        kt_pub = KalshiTrader()
        q = kt_pub.get_market_quote(ticker)
        if q.get("success"):
            market = {
                "ticker": ticker,
                "yes_bid": q.get("yes_bid", 0.0),
                "yes_ask": q.get("yes_ask", 0.0),
                "no_bid": q.get("no_bid", 0.0),
                "no_ask": q.get("no_ask", 0.0),
                "status": "active",
                "close_time": q.get("close_time", "")
            }

    if not market:
        logger.info(f"[SaaSSettler] Tactical re-entry skipped: no active market found for {ticker}")
        return None

    remaining_sec = 900 - (int(time.time()) % 900)
    close_time_str = market.get("close_time", "")
    if close_time_str:
        try:
            import datetime
            ct = datetime.datetime.fromisoformat(close_time_str.replace("Z", "+00:00"))
            remaining_sec = (ct - datetime.datetime.now(datetime.timezone.utc)).total_seconds()
        except Exception:
            pass

    min_rem_sec = 15 if is_user_initiated else 210
    if remaining_sec < min_rem_sec:
        logger.info(f"[SaaSSettler] Tactical re-entry skipped: {remaining_sec/60.0:.1f}m remaining in candle (< {min_rem_sec}s minimum)")
        return None

    reentry_side = str(closed_trade.get("side", "YES")).lower()
    max_ask = min(0.70, float(user.get("second_entry_max_ask", 0.70) or 0.70))
    second_ask = float(market.get(f"{reentry_side}_ask", 0.0))

    if not (0.38 <= second_ask <= max_ask):
        logger.info(f"[SaaSSettler] Tactical re-entry skipped: {reentry_side.upper()} ask ${second_ask:.2f} outside allowed range [0.38, {max_ask:.2f}]")
        return None

    # Tactical pullback verification: ask must be at least 3 cents cheaper than the exit price
    resolved_exit_price = float(exit_price or closed_trade.get("exit_price") or 0.50)
    if second_ask > (resolved_exit_price - 0.03):
        logger.info(f"[SaaSSettler] Tactical re-entry skipped: {reentry_side.upper()} ask ${second_ask:.2f} has not pulled back >= 3¢ below exit price ${resolved_exit_price:.2f}")
        return None

    second_count = _second_entry_size(user, second_mode, second_ask)
    if second_count < 1:
        logger.info(f"[SaaSSettler] Tactical re-entry skipped: sized to 0 contracts")
        return None

    if not is_user_initiated and daily_limit_reason(user, second_mode):
        logger.info(f"[SaaSSettler] Tactical re-entry skipped: daily limit reached for user {user.get('username')}")
        return None

    second_id = str(uuid.uuid4())
    can_execute = False
    second_entry_price = second_ask
    reentry_tag = "third_entry" if next_entry_num == 3 else "second_entry"

    if second_mode == "LIVE":
        from backend.database import order_intents
        _se_key = order_intents.account_key_for_user(user_id)
        _se_ticker = f"{ticker}#{reentry_tag}"
        if not order_intents.claim(_se_key, _se_ticker, reentry_side):
            logger.warning(f"[SaaSSettler] Tactical re-entry order_intents claim rejected for {_se_ticker}")
            return None
        reentry_slip_buf = min(0.04, max(0.0, round(0.70 - second_ask, 4)))
        order_res = live_kt.place_order(
            ticker=ticker, side=reentry_side, count=second_count,
            limit_price_dollars=second_ask, dry_run=False,
            slippage_buffer_dollars=reentry_slip_buf, max_fill_price_dollars=0.70
        )
        order_intents.settle_outcome(_se_key, _se_ticker, order_res)
        if order_res.get("success"):
            second_id = order_res.get("client_order_id", second_id)
            second_count = _filled_count(order_res, second_count)
            second_entry_price = float(order_res.get("filled_price", second_ask) or second_ask)
            can_execute = True
        else:
            logger.error(f"[SaaSSettler] Tactical re-entry live order failed: {order_res.get('error')}")
    else:
        reentry_slip_buf = min(0.04, max(0.0, round(0.70 - second_ask, 4)))
        sim = paper_kalshi_trader.place_order(
            ticker=ticker, side=reentry_side, count=second_count,
            limit_price_dollars=second_ask, dry_run=True,
            slippage_buffer_dollars=reentry_slip_buf, max_fill_price_dollars=0.70,
            available_balance=user.get("paper_balance", 500.0),
        )
        if sim.get("success"):
            second_count = _filled_count(sim, second_count)
            second_entry_price = float(sim.get("filled_price", second_ask) or second_ask)
            second_id = sim.get("client_order_id", second_id)
            second_cost = float(sim.get("total_cost", second_count * second_entry_price)) + kalshi_order_fee(second_entry_price, second_count)
            if deduct_user_paper_balance(user_id, second_cost):
                can_execute = True
            else:
                logger.warning(f"[SaaSSettler] Tactical re-entry paper balance deduction failed for user {user_id}")

    if can_execute:
        from datetime import datetime
        from zoneinfo import ZoneInfo
        now_est = datetime.now(ZoneInfo("America/New_York")).isoformat()
        style_tag = "THIRD_ENTRY" if next_entry_num == 3 else "SECOND_ENTRY"
        reason_tag = "THIRD_ENTRY_SCALP" if next_entry_num == 3 else "SECOND_ENTRY_SCALP"
        catalyst_desc = f"Tactical pullback re-entry #{next_entry_num} after profitable scalp ({remaining_sec/60.0:.1f}m left)"
        
        new_trade = {
            "id": second_id,
            "ticker": ticker,
            "side": reentry_side.upper(),
            "direction": reentry_side.upper(),
            "prediction_direction": reentry_side.upper(),
            "count": second_count,
            "entry_price": second_entry_price,
            "status": "OPEN",
            "pnl": 0.0,
            "timestamp": now_est,
            "mode": second_mode,
            "reason": reason_tag,
            "is_second_entry": (next_entry_num == 2),
            "is_third_entry": (next_entry_num == 3),
            "is_profit_reentry": True,
            "is_manual": False,
            "reentry_index": next_entry_num,
            "trading_style": style_tag,
            "signal_source": user.get("signal_source", "BLEND"),
            "model_choice": closed_trade.get("model_choice", user.get("model_choice", "RL_DQN")),
            "probability_percent": float(closed_trade.get("probability_percent") or 50.0),
            "catalysts": [catalyst_desc]
        }
        TradeStore.insert_trade(user_id, new_trade)
        
        # Also sync to user's trades_history.json file on disk if it exists
        try:
            hist_path = os.path.join(DATA_DIR, 'users', str(user_id), 'trades_history.json')
            if os.path.exists(hist_path):
                from backend.btc.io_utils import atomic_json_write
                with open(hist_path, 'r', encoding='utf-8') as f:
                    disk_trades = json.load(f)
                disk_trades.append(new_trade)
                atomic_json_write(hist_path, disk_trades, indent=4)
        except Exception as _e:
            logger.warning(f"[SaaSSettler] Could not sync re-entry to disk trades_history.json: {_e}")

        logger.info(f"[SaaSSettler] Tactical Re-entry #{next_entry_num} triggered for user {user.get('username')} on {ticker} ({second_mode}): {second_count} {reentry_side.upper()} @ ${second_entry_price:.2f}")
        return new_trade
    return None


def _recalculate_stop_loss_prediction(ticker: str, market: dict, user: dict, original_side: str):
    """
    On Stop Loss exit, evaluate current market indicators and momentum to determine
    if a re-entry has positive edge, and in which direction.
    
    Returns a dict with:
        - reentry_side: 'yes' or 'no'
        - direction: 'ABOVE' or 'BELOW'
        - prediction_direction: original raw direction from model (e.g. 'ABOVE', 'BELOW')
        - probability_percent: float (e.g. 62.5)
        - is_flipped: bool (True if direction flipped compared to original trade)
        - forecast: dict (raw prediction dict)
    Or None if the setup is PASS/NEUTRAL, low confidence, or evaluation failed.
    """
    try:
        t_upper = str(ticker or "").upper()
        if "SOL" in t_upper:
            asset = "SOL"
        elif "GOLD" in t_upper:
            asset = "GOLD"
        else:
            asset = "BTC"

        strike = float(market.get("strike_price") or 0.0)

        from backend.engine.multi_asset_fetcher import fetch_asset_candles as fetch_candles
        from backend.btc.indicators import add_all_indicators
        from backend.btc.analyzer.contract_eval import evaluate_next_15m_contract

        df_c = fetch_candles(asset, timeframe="15m", limit=60)
        if df_c is None or df_c.empty:
            logger.warning(f"[SaaSSettler] Could not fetch candles for {asset} during stop-loss recalculation.")
            return None

        df_ind = add_all_indicators(df_c)
        effective_style = user.get("trading_style") or "MOMENTUM_SURFER"
        req_source = user.get("signal_source") or "BLEND"

        forecast = evaluate_next_15m_contract(
            df_ind,
            target_price=strike,
            kalshi_m=market,
            trading_style=effective_style,
            signal_isolation=req_source,
            asset=asset
        )

        pred_dir = str(forecast.get("direction", "")).upper()
        rec = str(forecast.get("recommendation", "")).upper()
        conf = float(forecast.get("probability_percent", 0.0) or 0.0)

        # 1. Gate: Stand down on chop, flat, or no edge
        if pred_dir in ["PASS", "NEUTRAL"] or "PASS" in rec or "NEUTRAL" in rec:
            logger.info(f"[SaaSSettler] Stop loss re-entry aborted for {ticker}: Fresh prediction returned {pred_dir}. Preserving capital.")
            return None

        # 2. Gate: Confidence threshold (default 55.0% for stop-loss re-entries to ensure edge)
        min_conf = float(user.get("min_confidence", 55.0) or 55.0)
        if conf < min_conf:
            logger.info(f"[SaaSSettler] Stop loss re-entry aborted for {ticker}: Confidence {conf:.1f}% is below threshold {min_conf:.1f}%.")
            return None

        # 3. Map direction to yes/no side
        if pred_dir in ["ABOVE", "YES", "UP"]:
            reentry_side = "yes"
            direction = "ABOVE"
        elif pred_dir in ["BELOW", "NO", "DOWN"]:
            reentry_side = "no"
            direction = "BELOW"
        else:
            logger.info(f"[SaaSSettler] Stop loss re-entry aborted for {ticker}: Unrecognized direction '{pred_dir}'.")
            return None

        orig_clean = str(original_side or "").lower()
        is_flipped = (reentry_side != orig_clean)

        if is_flipped:
            logger.info(f"[SaaSSettler] Stop loss re-entry for {ticker} PIVOTED direction: original={orig_clean.upper()} -> new={reentry_side.upper()} (conf: {conf:.1f}%)")
        else:
            logger.info(f"[SaaSSettler] Stop loss re-entry for {ticker} CONFIRMED original direction: {reentry_side.upper()} (conf: {conf:.1f}%)")

        return {
            "reentry_side": reentry_side,
            "direction": direction,
            "prediction_direction": pred_dir,
            "probability_percent": conf,
            "is_flipped": is_flipped,
            "forecast": forecast
        }
    except Exception as e:
        logger.error(f"[SaaSSettler] Exception recalculating stop loss prediction for {ticker}: {e}", exc_info=True)
        return None


def _settle_saas_trades_pass():
    global _LAST_ORPHAN_CLEANUP_TS
    try:
        _now_pass = time.time()
        if (_now_pass - _LAST_ORPHAN_CLEANUP_TS) >= _ORPHAN_CLEANUP_INTERVAL_SEC:
            _LAST_ORPHAN_CLEANUP_TS = _now_pass
            _close_orphaned_open_trades()
        users = get_all_active_users()
        if not users:
            return
            
        _market_cache: dict = {}  # series -> active market, fetched once per pass
        _quote_cache = {}
        _spot_cache: dict = {}
        pending_users = deque(users)
        retry_counts: Dict[int, int] = {}
        MAX_LOCK_RETRIES = 3

        while pending_users:
            user = pending_users.popleft()
            try:
                user_id = user['id']
                mode = user.get("trading_mode", "PAPER")
                hist_path = os.path.join(DATA_DIR, 'users', str(user_id), 'trades_history.json')
                user_lock = get_user_lock(user_id)
                if not user_lock.acquire(blocking=True, timeout=0.5):
                    retries = retry_counts.get(user_id, 0)
                    if retries < MAX_LOCK_RETRIES:
                        retry_counts[user_id] = retries + 1
                        logger.info(f"[SaaSSettler] Lock contention for user {user_id}; retrying in 100ms (attempt {retries + 1}/{MAX_LOCK_RETRIES})")
                        time.sleep(0.1)  # 100ms retry backoff
                        pending_users.append(user)
                    else:
                        logger.warning(f"[SaaSSettler] Could not acquire lock for user {user_id} after {MAX_LOCK_RETRIES} retries, skipping user this pass")
                    continue
                try:
                    trades = []
                    if os.path.exists(hist_path):
                        try:
                            _st = os.stat(hist_path)
                            _sig = (_st.st_mtime_ns, _st.st_size)
                            with _HIST_JSON_CACHE_LOCK:
                                _cached_h = _HIST_JSON_CACHE.get(hist_path)
                            if _cached_h and _cached_h[0] == _sig[0] and _cached_h[1] == _sig[1]:
                                import copy as _copy
                                trades = [_copy.deepcopy(x) if x.get("status") == "OPEN" else dict(x) for x in _cached_h[2]]
                            else:
                                import copy as _copy
                                with open(hist_path, 'r', encoding='utf-8') as f:
                                    trades = json.load(f)
                                with _HIST_JSON_CACHE_LOCK:
                                    _HIST_JSON_CACHE[hist_path] = (_sig[0], _sig[1], [_copy.deepcopy(x) if x.get("status") == "OPEN" else dict(x) for x in trades])
                        except Exception as e:
                            logger.warning(f"Error loading trades from {hist_path}: {e}")
                            trades = []
                
                    # Authoritative SQLite open trades sync
                    from backend.database.trade_store import TradeStore
                    db_open_trades = TradeStore.get_open_trades(user_id)
                    trades_by_id = {t.get("id"): t for t in trades if t.get("id")}
                    for ot in db_open_trades:
                        ot_id = ot.get("id")
                        if not ot_id:
                            continue
                        if ot_id not in trades_by_id:
                            trades.append(ot)
                            trades_by_id[ot_id] = ot
                        else:
                            # SQLite is authoritative for OPEN trades (including throttled bid_path/peak updates)
                            existing_t = trades_by_id[ot_id]
                            existing_t.update(ot)
                            existing_t["status"] = "OPEN"

                    db_open_ids = {ot.get("id") for ot in db_open_trades}
                    for t in trades:
                        if t.get("status") == "OPEN" and t.get("id") and t.get("id") not in db_open_ids:
                            try:
                                TradeStore.insert_trade(user_id, t)
                            except Exception as _ie:
                                logger.warning(f"TradeStore insert sync error: {_ie}")
                    
                    modified = False
                    structural_dirty = False
                    dirty_trade_ids: set = set()
                
                    # S2 fix: Reuse cached KalshiTrader (RSA key + TLS pool) per LIVE user
                    _live_kt = None
                    c_live = (user.get("crypto_trading_mode") or mode) == "LIVE"
                    s_live = (user.get("sports_trading_mode") or mode) == "LIVE"
                    if (c_live or s_live or mode == "LIVE") and user.get("kalshi_key_id"):
                        _live_kt = _get_settler_kalshi_trader(user)
                
                    # --- KALSHI MANUAL TRADE SYNC (S2: throttled to 20s unless ambiguous/inflight order exists) ---
                    if _live_kt:
                        _now_sync = time.time()
                        _has_ambig = False
                        try:
                            from backend.database import order_intents as _oi_sync
                            _has_ambig = bool(_oi_sync.list_unresolved(_oi_sync.account_key_for_user(user_id), prefix="KX"))
                        except Exception:
                            pass
                        if _has_ambig or (_now_sync - _LAST_POS_SYNC_TS.get(user_id, 0.0)) >= _POS_SYNC_INTERVAL_SEC:
                            _LAST_POS_SYNC_TS[user_id] = _now_sync
                            try:
                                if _sync_untracked_kalshi_positions(user, user_id, _live_kt, trades):
                                    modified = True
                                    structural_dirty = True
                            except Exception as e:
                                logger.error(f"Failed to sync Kalshi positions for {user.get('username')}: {e}")
                    # --- END SYNC ---

                    new_trades_to_add = []
                    for t in trades:
                        if t.get("status") != "OPEN":
                            continue

                        # SQLite is authoritative: if this trade was already closed elsewhere
                        # (manual close endpoints, another process), adopt that state instead of
                        # settling it a second time.
                        _db_row = TradeStore.get_trade_by_id(t.get("id")) if t.get("id") else None
                        if _db_row and str(_db_row.get("status", "OPEN")).upper() != "OPEN":
                            for _k in ("status", "exit_reason", "exit_price", "pnl", "settled_at"):
                                if _k in _db_row:
                                    t[_k] = _db_row[_k]
                            modified = True
                            continue
                        
                        ticker = t.get("ticker")
                        if not _is_bot_market(ticker):
                            # Sports and MVE combo trades are managed by SportsBridgeExecutor._settle_open_trades
                            continue
                        side = t.get("side", "YES").lower()
                        market = _market_for_ticker(ticker, _market_cache)
                        entry = float(t.get("entry_price", 0.0))
                        count = float(t.get("count", 0))
                        if entry <= 0.001 or count <= 0:
                            t["status"] = "CLOSED"
                            t["reason"] = "INVALID_ZERO_PRICE_ENTRY"
                            t["exit_reason"] = "INVALID_ZERO_PRICE_ENTRY"
                            t["pnl"] = 0.0
                            t["settled_at"] = time.time()
                            try:
                                TradeStore.update_trade(t)
                            except Exception as _z_err:
                                logger.debug(f"[SaaSSettler] Failed to persist zero-price closure to SQLite: {_z_err}")
                            modified = True
                            continue
                        sl_pct = max(0.01, float(user.get("stop_loss_pct", 75.0) or 75.0) / 100.0)
                        sl_enabled = bool(user.get("stop_loss_enabled", 1))
                    
                        if not market or market.get("status") != "active" or market.get("ticker") != ticker:
                            now = time.time()
                            is_synthetic = "SYNTH" in ticker.upper() or "TEST" in ticker.upper()
                            from backend.btc.market_results import _load, remember, market_close_epoch

                            # Step 1: Check in-memory/disk market_results cache first
                            ans = ""
                            cached_dict = _load()
                            cached_result = cached_dict.get(ticker)
                            if not cached_result and t:
                                own = str(t.get("official_result") or "").upper()
                                if own in ("YES", "NO"):
                                    cached_result = own
                                    remember(ticker, own)
                            if cached_result in ("YES", "NO"):
                                ans = cached_result.lower()

                            # Step 2: Sub-5s Settlement Resolution via CF Benchmarks TWAP
                            if not ans and not is_synthetic and _is_bot_market(ticker):
                                strike = float(t.get("strike") or t.get("strike_price") or 0.0)
                                if strike <= 0.0:
                                    ms_raw = t.get("market_snapshot")
                                    if isinstance(ms_raw, str):
                                        try:
                                            ms_raw = json.loads(ms_raw)
                                        except Exception:
                                            ms_raw = {}
                                    if isinstance(ms_raw, dict):
                                        strike = float(ms_raw.get("target") or ms_raw.get("strike") or ms_raw.get("strike_price") or 0.0)

                                if strike <= 0.0:
                                    try:
                                        import sys
                                        if "backend.engine.kalshi_market_cache" in sys.modules:
                                            kmc_cls = sys.modules["backend.engine.kalshi_market_cache"].KalshiMarketCache
                                            if kmc_cls._instance:
                                                km = kmc_cls._instance.get_market(ticker)
                                                if km:
                                                    strike = float(km.get("strike_price") or 0.0)
                                    except Exception:
                                        pass

                                m_epoch = t.get("close_epoch") or market_close_epoch(ticker)
                                if strike > 0.0 and m_epoch is not None and now >= m_epoch:
                                    from backend.btc.cf_synthetic_settler import resolve_cf_settlement
                                    cf_res = resolve_cf_settlement(ticker=ticker, strike=strike, close_epoch=m_epoch)
                                    if cf_res.get("resolved") and cf_res.get("outcome") in ("yes", "no"):
                                        ans = cf_res["outcome"]
                                        remember(ticker, ans.upper())
                                        logger.info(
                                            f"[SaaSSettler] Sub-5s settlement resolved via CF Benchmarks TWAP for {ticker}: "
                                            f"{ans.upper()} (TWAP: ${cf_res.get('twap_price', 0):.2f} vs Strike: ${strike:.2f}, "
                                            f"samples: {cf_res.get('sample_count', 0)})"
                                        )

                            with _unresolved_tickers_lock:
                                next_poll = _unresolved_tickers_cache.get(ticker, 0.0)

                            # Step 3: If still unresolved, query Kalshi API with fail-fast timeout
                            if not ans and not is_synthetic and now < next_poll:
                                # Negative cached: contract is unresolved and was queried recently
                                continue

                            if not ans and not is_synthetic:
                                try:
                                    from backend.btc.kalshi_trader import kalshi_trader
                                    res = kalshi_trader.get_market_result(ticker, fail_fast=True)
                                    ans = res.get("result", "").lower()
                                except Exception as e:
                                    logger.warning(f"[SaaSSettler] Kalshi get_market_result error for {ticker}: {e}")
                                    ans = ""

                            exit_price = 0.0
                            if ans in ("yes", "no"):
                                with _unresolved_tickers_lock:
                                    _unresolved_tickers_cache.pop(ticker, None)
                                remember(ticker, ans.upper())
                                exit_price = 1.0 if (ans == "yes" and side.upper() == "YES") or (ans == "no" and side.upper() == "NO") else 0.0
                            else:
                                # Only fallback to synthetic if it's explicitly a synthetic contract or test ticker
                                if is_synthetic:
                                    # A synthetic market has no real outcome. It used to "settle" as a WIN
                                    # whenever the model's own confidence was > 50%, which fabricated profit.
                                    # Close it flat at the entry price instead (only Kalshi fees apply).
                                    exit_price = entry
                                else:
                                    # Contract is unresolved (or returned 429/error).
                                    # Back off next query for this ticker to eliminate 1-second polling storms.
                                    with _unresolved_tickers_lock:
                                        _unresolved_tickers_cache[ticker] = now + UNRESOLVED_POLL_INTERVAL_SEC
                                    continue # Wait for official Kalshi resolution

                            pnl_val = net_pnl(entry, exit_price, count)
                            from backend.btc.market_results import market_close_epoch
                            m_epoch = market_close_epoch(ticker)
                            actual_settle_time = m_epoch if m_epoch is not None else time.time()
                            _close = {
                                "exit_reason": "STOP_LOSS_AT_SETTLEMENT" if sl_enabled and 0.001 < exit_price < entry * (1.0 - sl_pct + 0.01) and exit_price != 1.0 else "SETTLEMENT",
                                "exit_price": round(exit_price, 4),
                                "pnl": pnl_val,
                                "settled_at": actual_settle_time,
                                "official_result": ans.upper() if ans in ("yes", "no") else None,
                            }
                            if pnl_val < 0:
                                try:
                                    loss_diag = loss_analyzer.diagnose_loss(t)
                                    _close["loss_analysis"] = loss_diag
                                except Exception as _diag_err:
                                    logger.warning(f"[SaaSSettler] Loss diagnosis failed: {_diag_err}")

                            if not TradeStore.close_if_open(user_id, t, _close):
                                continue  # closed elsewhere; synced from DB next tick
                            t.update(_close)
                            t["status"] = "CLOSED"
                            modified = True
                            structural_dirty = True
                            if t.get("id"):
                                dirty_trade_ids.add(t["id"])
                            logger.info(f"[SaaSSettler] Settled trade {t.get('id')} for {user.get('username')}: {ticker} {side.upper()} -> {ans.upper()} (Exit: ${exit_price:.2f}, PnL: ${t['pnl']:.2f})")

                            try:
                                from backend.engine.quant_lab.incubator import get_paper_incubator
                                get_paper_incubator().settle_live_contract(ticker, ans.upper(), exit_price=exit_price)
                            except Exception as _inc_settle_err:
                                logger.debug(f"[PaperIncubator] Settle hook error for {ticker}: {_inc_settle_err}")
                        
                            trade_mode = str(t.get("mode", mode)).upper()
                            if trade_mode == "PAPER":
                                credit_user_paper_balance(user_id, count * exit_price - kalshi_order_fee(exit_price, count))
                            continue

                        # Positions the bot did not open (synced from the user's Kalshi account) are
                        # tracked for display and settled at expiry, but never auto-sold.
                        if t.get("manual_sync") or t.get("reason") == "MANUAL_KALSHI_SYNC":
                            continue

                        tp_enabled = bool(user.get("take_profit_enabled", 1))
                        tp_pct = float(user.get("take_profit_pct", 50.0)) / 100.0
                        _had_atr_mult = "atr_mult" in t
                        tp_pct, sl_pct, _atr_mult = effective_tp_sl(user, t, tp_pct, sl_pct)
                        if not _had_atr_mult and "atr_mult" in t:
                            modified = True  # lock this trade's volatility multiplier
                        # ── REMEDIATION RULE 3: Pin-Risk Tightened Take-Profit Trigger ──
                        # When spot was within ±0.10 ATR of strike at entry, lower TP target to +20-25% to exit before expiration chop
                        is_pin_risk = bool(t.get("is_pin_risk"))
                        if not is_pin_risk and t.get("raw_json"):
                            try:
                                import json as _json_sr
                                _rj = _json_sr.loads(t["raw_json"]) if isinstance(t["raw_json"], str) else t["raw_json"]
                                is_pin_risk = bool(_rj.get("is_pin_risk"))
                                if not is_pin_risk:
                                    _sp = float(_rj.get("spot") or 0.0)
                                    _st = float(_rj.get("strike") or 0.0)
                                    _atr_val = float((_rj.get("market_snapshot") or {}).get("raw_features", {}).get("atr") or 0.0)
                                    if _sp > 0 and _st > 0 and _atr_val > 0 and abs(_sp - _st) <= (0.10 * _atr_val):
                                        is_pin_risk = True
                                    elif _sp > 0 and _st > 0 and abs(_sp - _st) <= (15.0 if "BTC" in str(ticker) else 1.10):
                                        is_pin_risk = True
                            except Exception:
                                pass
                        if is_pin_risk:
                            tp_pct = min(tp_pct, 0.25)  # Cap TP target at +25% for quick pin-risk scalp exit
                        ts_enabled = bool(user.get("trailing_stop_enabled", 0))
                        ts_activation = float(user.get("trailing_stop_activation_pct", 35.0)) / 100.0
                        ts_distance = float(user.get("trailing_stop_distance_pct", 6.0)) / 100.0
                        ai_exits_active = bool(user.get("ai_dynamic_exits_enabled", 1))
                    
                        if market and market.get("ticker") == ticker:
                            # On binary options, the opposite side bid defines the ask: ask = 1.0 - opp_bid
                            # (and a missing own-side bid is derived as 1 - opposite ask).
                            curr_bid, curr_ask = _side_bid_ask(market, side)
                            if sl_enabled and entry > 0 and curr_bid <= 0.005:
                                _log_exit_skip(t.get("id"), f"no usable {side.upper()} bid on cached market for {ticker} (bid ${curr_bid:.3f}); stop-loss cannot be evaluated this pass", logging.INFO)
                            if entry > 0 and curr_bid > 0.005:
                                # Use mid-price for normal stop loss evaluation to avoid getting instantly stopped out by wide spreads
                                mid_price = (curr_bid + curr_ask) / 2.0 if 0.0 < curr_ask < 1.0 and curr_bid > 0 else curr_bid
                                if mid_price <= 0:
                                    mid_price = curr_bid

                                # Realizable profit MUST be based on curr_bid: you cannot take profit if bid <= entry!
                                profit_pct = (curr_bid - entry) / entry if curr_bid > 0 else 0.0
                                loss_pct = (entry - mid_price) / entry

                                # But max seen is based on actual bid since that's what you'd sell for
                                # The peak is the highest bid seen since entry. It must start from the entry price,
                                # not the current bid, or a price that rose and fell is forgotten (and trailing stops
                                # would measure from the current price instead of the real peak).
                                max_seen_bid = float(t.get("max_seen_bid", entry))
                                if curr_bid > max_seen_bid or "max_seen_bid" not in t:
                                    max_seen_bid = max(max_seen_bid, curr_bid)
                                    t["max_seen_bid"] = max_seen_bid
                                    modified = True
                                    if t.get("id"):
                                        dirty_trade_ids.add(t["id"])

                                min_seen_bid = float(t.get("min_seen_bid", entry))
                                if curr_bid > 0 and curr_bid < min_seen_bid:
                                    min_seen_bid = curr_bid
                                    t["min_seen_bid"] = min_seen_bid
                                    modified = True
                                    if t.get("id"):
                                        dirty_trade_ids.add(t["id"])

                                # Price path for backtests: one point per 1-cent move or every 30s, capped per trade.
                                # Recording only; it never changes an exit decision.
                                bid_path = t.setdefault("bid_path", [])
                                now_s = time.time()
                                if len(bid_path) < BID_PATH_MAX and (
                                        not bid_path or abs(bid_path[-1][1] - curr_bid) >= 0.01 or now_s - bid_path[-1][0] >= 30):
                                    bid_path.append([round(now_s, 1), round(curr_bid, 4)])
                                    modified = True
                                    if t.get("id"):
                                        dirty_trade_ids.add(t["id"])

                                max_seen_profit_pct = (max_seen_bid - entry) / entry

                                trigger_exit = False
                                reason = ""
                                partial_pct = 0.0
                                trail_threshold = None

                                # Pure AI Check: In Hybrid Pure AI mode, profits run 100% to $1.00 settlement,
                                # but Emergency Loss Cuts & Capital Preservation Stops are actively enforced to prevent full wipeouts.
                                is_trade_pure_ai = (
                                    bool(user.get("pure_ai_mode", 0))
                                    or "PURE_AI" in str(t.get("trading_style", "")).upper()
                                    or "PURE_AI" in str(t.get("reason", "")).upper()
                                    or "QWEN" in str(t.get("trading_style", "")).upper()
                                    or "QWEN" in str(t.get("signal_source", "")).upper()
                                    or "SHADOW" in str(t.get("trading_style", "")).upper()
                                    or "SHADOW" in str(t.get("model", "")).upper()
                                    or "SHADOW" in str(t.get("reason", "")).upper()
                                    or "SHADOW" in str(t.get("playbook", "")).upper()
                                )

                                # User-configured Take-Profit Check:
                                # In Pure AI Mode, allow ITM winners to run to $1.00 settlement instead of cutting early.
                                if not trigger_exit and not is_trade_pure_ai and (tp_enabled or (is_pin_risk and not ai_exits_active)) and profit_pct >= tp_pct and curr_bid > entry:
                                    trigger_exit = True
                                    reason = f"TAKE_PROFIT (+{profit_pct*100:.1f}%)" if not is_pin_risk else f"TAKE_PROFIT_PIN_RISK (+{profit_pct*100:.1f}%)" 
                                # AI Autonomous Dynamic Profit & Loss Harvester
                                # Respect user toggles: if AI harvester is OFF (ai_exits_active is False), DO NOT evaluate dynamic harvester!
                                # If stop loss is OFF (sl_enabled is False), catastrophe and emergency stops are strictly disabled!
                                if not trigger_exit and ai_exits_active:
                                    try:
                                        from backend.btc.auto_executor.remediations import evaluate_ai_dynamic_exits, normalize_trade_asset
                                        from backend.btc.market_results import market_close_epoch
                                        m_close_ep = t.get("close_epoch") or market_close_epoch(ticker)
                                        sec_left_contract = int(m_close_ep - time.time()) if m_close_ep is not None else 450

                                        _trade_strike = _trade_strike_price(t, market)
                                        _trade_asset = normalize_trade_asset(t)
                                        _spot_val = _cached_spot_price(_trade_asset, market, _spot_cache) if _trade_strike > 0.0 else float(market.get("price") or market.get("spot") or 0.0)

                                        trade_timestamp = t.get("timestamp")
                                        trade_epoch = _trade_epoch(trade_timestamp)
                                        trade_age_seconds = (time.time() - trade_epoch) if trade_epoch > 0 else 999.0

                                        _prev_wick_cnt = t.get("ai_sl_wick_count", 0)
                                        _prev_cat_wick_cnt = t.get("ai_catastrophe_wick_count", 0)
                                        _prev_early_cut_cnt = t.get("ai_early_cut_wick_count", 0)
                                        t['pure_ai_mode'] = is_trade_pure_ai
                                        ai_eval = evaluate_ai_dynamic_exits(
                                            trade=t,
                                            current_bid=curr_bid,
                                            current_ask=curr_ask,
                                            spot_price=_spot_val,
                                            strike_price=_trade_strike,
                                            seconds_left=sec_left_contract,
                                            asset=_trade_asset,
                                            max_seen_bid=max_seen_bid,
                                            trade_age_seconds=trade_age_seconds,
                                            market_snapshot=t.get("market_snapshot")
                                        )
                                        if (
                                            t.get("ai_sl_wick_count", 0) != _prev_wick_cnt
                                            or t.get("ai_catastrophe_wick_count", 0) != _prev_cat_wick_cnt
                                            or t.get("ai_early_cut_wick_count", 0) != _prev_early_cut_cnt
                                        ):
                                            modified = True
                                            if t.get("id"):
                                                dirty_trade_ids.add(t["id"])
                                        if ai_eval.get("should_close"):
                                            eval_reason = ai_eval.get("reason", "AI_DYNAMIC_HARVEST")
                                            is_early_cut_event = bool(ai_eval.get("is_early_momentum_cut") or "EARLY_MOMENTUM_CUT" in eval_reason)
                                            is_catastrophe_event = bool(ai_eval.get("is_catastrophe") or is_early_cut_event or "DISASTER" in eval_reason)
                                            is_late_collapse_event = ("LATE_COLLAPSE" in eval_reason)
                                            is_stop_event = bool(is_catastrophe_event or "STOP" in eval_reason or "CUT" in eval_reason)
                                            _ai_has_spot = bool(_spot_val > 0.0 and _trade_strike > 0.0)

                                            # P0-18 fix: respect explicit stop_loss_enabled=False even when ai_dynamic_exits_enabled=True
                                            if is_stop_event and not sl_enabled:
                                                logger.info(
                                                    f"[SaaSSettler] 🛡️ Stop Loss Suppressed: {eval_reason} for user {user.get('username')} "
                                                    f"because stop_loss_enabled is False."
                                                )
                                                pass
                                            else:
                                                trigger_exit = True
                                                reason = eval_reason
                                                partial_pct = float(ai_eval.get("partial_pct", 0.0) or 0.0)
                                    except Exception as _ai_exit_err:
                                        logger.debug(f"[SaaSSettler] evaluate_ai_dynamic_exits error: {_ai_exit_err}")

                                # Live Qwen Thesis-Flip Exit: if Qwen reverses mid-candle with high conviction (>= 72%)
                                if not trigger_exit and ai_exits_active and is_trade_pure_ai and curr_bid >= 0.05:
                                    try:
                                        from backend.btc.gemini_15m_gate import get_latest_cached_qwen_decision
                                        from backend.btc.auto_executor.remediations import normalize_trade_asset
                                        _q_asset = normalize_trade_asset(t)
                                        _q_live = get_latest_cached_qwen_decision(_q_asset, ticker)
                                        if isinstance(_q_live, dict):
                                            _q_dir = str(_q_live.get("direction", "")).upper().strip()
                                            _q_conf = float(_q_live.get("confidence", 0.0) or 0.0)
                                            _q_ts = float(_q_live.get("timestamp", 0.0) or 0.0)
                                            _t_ep = _trade_epoch(t.get("timestamp"))
                                            _t_age = (time.time() - _t_ep) if _t_ep > 0 else 0.0
                                            if (
                                                _q_dir in ("YES", "NO")
                                                and _q_dir != side.upper()
                                                and _q_conf >= 72.0
                                                and _t_age >= 45.0
                                                and (_t_ep <= 0 or _q_ts > (_t_ep + 15.0))
                                            ):
                                                trigger_exit = True
                                                reason = f"AI_QWEN_THESIS_FLIP (Flipped to {_q_dir} @ {_q_conf:.0f}%, bid ${curr_bid:.2f})"
                                    except Exception as _q_flip_err:
                                        logger.debug(f"[SaaSSettler] Qwen thesis-flip check error: {_q_flip_err}")

                                if not trigger_exit and not ai_exits_active and ts_enabled and max_seen_profit_pct >= ts_activation:
                                    from backend.btc.auto_executor.remediations import calculate_anti_whipsaw_trailing_stop
                                    ts_res = calculate_anti_whipsaw_trailing_stop(
                                        entry_price=entry,
                                        max_seen_bid=max_seen_bid,
                                        current_bid=curr_bid,
                                        ts_activation_pct=ts_activation * 100.0,
                                        ts_distance_pct=ts_distance * 100.0
                                    )
                                    if ts_res.get("should_exit"):
                                        trigger_exit = True
                                        trail_threshold = ts_res.get("exit_threshold", curr_bid)
                                        realized_p_pct = (curr_bid - entry) / entry
                                        reason = f"TRAILING_STOP (+{realized_p_pct*100:.1f}%)"

                                # Pre-Settlement Expiration Guard / Salvage Exit via evaluate_exit_discipline
                                # (Only run legacy salvage when AI Harvester is disabled AND user has stop-loss enabled)
                                if not trigger_exit and not ai_exits_active and sl_enabled and ENABLE_SALVAGE_EXIT:
                                    try:
                                        from backend.btc.auto_executor.remediations import evaluate_exit_discipline
                                        from backend.btc.market_results import market_close_epoch
                                        m_close_ep = t.get("close_epoch") or market_close_epoch(ticker)
                                        if m_close_ep is not None:
                                            sec_left_contract = int(m_close_ep - time.time())
                                            if 15 <= sec_left_contract <= 90:
                                                # Determine strike price
                                                _trade_strike = float(t.get("strike") or t.get("strike_price") or market.get("strike_price") or 0.0)
                                                if _trade_strike <= 0.0:
                                                    ms_raw = t.get("market_snapshot") or {}
                                                    if isinstance(ms_raw, str):
                                                        try:
                                                            ms_raw = json.loads(ms_raw)
                                                        except Exception:
                                                            ms_raw = {}
                                                    if isinstance(ms_raw, dict):
                                                        _trade_strike = float(ms_raw.get("target") or ms_raw.get("strike") or ms_raw.get("strike_price") or 0.0)
                                                
                                                # Determine current spot price
                                                _trade_asset = str(t.get("asset") or "BTC").upper()
                                                _spot_val = 0.0
                                                try:
                                                    from backend.engine.multi_asset_fetcher import get_asset_ticker
                                                    _tk_info = get_asset_ticker(_trade_asset)
                                                    _spot_val = float(_tk_info.get("price", 0.0) or 0.0)
                                                except Exception:
                                                    _spot_val = 0.0
                                                
                                                if _spot_val <= 0.0 and market:
                                                    _spot_val = float(market.get("price") or market.get("spot") or 0.0)

                                                if _trade_strike > 0.0 and _spot_val > 0.0:
                                                    salvage_eval = evaluate_exit_discipline(
                                                        trade=t,
                                                        current_bid=curr_bid,
                                                        spot_price=_spot_val,
                                                        strike_price=_trade_strike,
                                                        seconds_left=sec_left_contract,
                                                        asset=_trade_asset
                                                    )
                                                    if salvage_eval.get("should_close"):
                                                        trigger_exit = True
                                                        reason = salvage_eval.get("reason", f"PRE_SETTLEMENT_SALVAGE_GUARD (T-{sec_left_contract}s bid ${curr_bid:.2f})")
                                    except Exception as _salvage_err:
                                        logger.debug(f"[SaaSSettler] evaluate_exit_discipline salvage check error: {_salvage_err}")

                                if not trigger_exit:
                                    trade_timestamp = t.get("timestamp")
                                    trade_epoch = _trade_epoch(trade_timestamp)

                                    trade_age_seconds = (time.time() - trade_epoch) if trade_epoch > 0 else 999.0
                                    in_grace_period = trade_age_seconds < STOP_LOSS_GRACE_SECONDS

                                    bid_loss_pct = (entry - curr_bid) / entry

                                    # Anti-wick tracking: track persistence across consecutive checks
                                    low_bid_count = int(t.get("sl_low_bid_count", 0))
                                    if bid_loss_pct >= sl_pct:
                                        low_bid_count += 1
                                        t["sl_low_bid_count"] = low_bid_count
                                        modified = True
                                    else:
                                        if low_bid_count > 0:
                                            t["sl_low_bid_count"] = 0
                                            modified = True

                                    # Anti-wick confirmation safeguard:
                                    # Mid-price confirms real contract loss across the book (both bid & ask dropped).
                                    # An instantaneous 1-second bid drop where ask is still resilient (bid_loss_pct >= sl_pct but loss_pct < sl_pct)
                                    # requires persistence across consecutive passes (low_bid_count >= 2) before triggering stop-loss.
                                    is_bid_wick = (bid_loss_pct >= sl_pct and loss_pct < sl_pct)
                                    bid_wick_confirmed = (low_bid_count >= 2)

                                    if sl_enabled and (low_bid_count == STOP_STUCK_WARN_PASSES or (low_bid_count > STOP_STUCK_WARN_PASSES and low_bid_count % 40 == 0)):
                                        logger.warning(
                                            f"[SaaSSettler] STOP_LOSS STUCK for {t.get('id')} ({side.upper()} {ticker}): stop level breached "
                                            f"{low_bid_count} passes in a row without an exit. bid ${curr_bid:.2f} ask ${curr_ask:.2f} "
                                            f"entry ${entry:.2f} sl {sl_pct*100:.0f}% mid-loss {loss_pct*100:.1f}% bid-loss {bid_loss_pct*100:.1f}% "
                                            f"grace={in_grace_period} age={trade_age_seconds:.0f}s close_attempts={int(t.get('sl_close_attempts', 0))}"
                                        )

                                    if sl_enabled and not in_grace_period and curr_bid >= 0.01:
                                        if loss_pct >= sl_pct:
                                            trigger_exit = True
                                            reason = f"STOP_LOSS (-{loss_pct*100:.1f}%)"
                                        elif is_bid_wick and bid_wick_confirmed:
                                            trigger_exit = True
                                            reason = f"STOP_LOSS (-{bid_loss_pct*100:.1f}%)"
                                        elif is_bid_wick:
                                            _log_exit_skip(t.get("id"), f"STOP_LOSS 1-second bid wick observed (${curr_bid:.3f}, -{bid_loss_pct*100:.1f}% vs mid -{loss_pct*100:.1f}%), awaiting anti-wick persistence confirmation", logging.INFO)
                                    elif sl_enabled and in_grace_period and max(loss_pct, bid_loss_pct) >= sl_pct:
                                        _log_exit_skip(t.get("id"), f"STOP_LOSS level reached but trade is {trade_age_seconds:.0f}s old (< {STOP_LOSS_GRACE_SECONDS:.0f}s grace)", logging.INFO)
                                    elif sl_enabled and curr_bid < 0.01 and max(loss_pct, bid_loss_pct) >= sl_pct:
                                        _log_exit_skip(t.get("id"), f"STOP_LOSS level reached but {side.upper()} bid ${curr_bid:.3f} < $0.01 (empty book)")

                                    # Take-profit is its own check: it must run even when stop-loss is on and not in its grace period.
                                    # In Pure AI Mode, allow ITM winners to run to $1.00 settlement instead of cutting early.
                                    if not trigger_exit and not is_trade_pure_ai and (tp_enabled or (is_pin_risk and not ai_exits_active)) and profit_pct >= tp_pct and curr_bid > entry:
                                        trigger_exit = True
                                        reason = f"TAKE_PROFIT (+{profit_pct*100:.1f}%)" if not is_pin_risk else f"TAKE_PROFIT_PIN_RISK (+{profit_pct*100:.1f}%)"

                                if trigger_exit:
                                    # The cached market snapshot can be a second or more stale. Re-check against a fresh quote.
                                    _is_stop = reason.startswith("STOP_LOSS") or "STOP" in reason or "SALVAGE" in reason or "PRESERVATION" in reason
                                    _is_tp = reason.startswith("TAKE_PROFIT")
                                    _kind = reason.split(' ')[0]
                                    
                                    # Take Profit Settlement Execution Acceleration:
                                    # If the profit target is already satisfied from the cached live WebSocket bids,
                                    # execute immediately without triggering synchronous HTTP blocking calls.
                                    fq = None
                                    if _is_tp and market and curr_bid > entry and profit_pct >= tp_pct:
                                        fq = market
                                    else:
                                        fq = _fresh_quote(ticker, _quote_cache)
                                        
                                    if fq is None:
                                        if not _is_stop:
                                            _log_exit_skip(t.get("id"), f"{_kind}: fresh quote unavailable for {ticker}; will retry next pass")
                                            continue
                                        # A stop-loss must never be silently skipped: use the cached market snapshot.
                                        logger.warning(f"[SaaSSettler] STOP_LOSS for {t.get('id')} ({side.upper()} {ticker}): fresh quote unavailable; falling back to cached market bid ${curr_bid:.2f}.")
                                        fq = market
                                    f_bid, f_ask = _side_bid_ask(fq, side)
                                    if _is_stop and f_bid < 0.01 and fq is not market and curr_bid >= 0.01:
                                        logger.warning(f"[SaaSSettler] STOP_LOSS for {t.get('id')} ({side.upper()} {ticker}): fresh quote shows no {side.upper()} bid; falling back to cached market bid ${curr_bid:.2f}.")
                                        fq = market
                                        f_bid, f_ask = _side_bid_ask(fq, side)
                                    # Only skip if the order book is genuinely empty (bid < 0.01)
                                    if f_bid < 0.01:
                                        _curr_spot = float(market.get("price") or market.get("spot") or 0.0)
                                        _curr_strike = float(t.get("strike") or t.get("strike_price") or market.get("strike_price") or 0.0)
                                        _asset = str(t.get("asset") or ("SOL" if "SOL" in str(ticker).upper() else "BTC")).upper()
                                        _base_atr = 150.0 if _asset == "BTC" else (1.5)
                                        if _curr_spot > 0 and _curr_strike > 0:
                                            _spot_deficit = (_curr_strike - _curr_spot) if side.upper() == "YES" else (_curr_spot - _curr_strike)
                                            if _spot_deficit > (0.50 * _base_atr):
                                                logger.warning(f"[Settler] 🚨 Empty book with spot thesis broken ({_spot_deficit:.1f} deficit). Liquidating at market bid.")
                                            else:
                                                _log_exit_skip(t.get("id"), f"{_kind}: fresh {side.upper()} bid ${f_bid:.2f} < $0.01 (empty book; holding for settlement/recovery)")
                                                continue
                                        else:
                                            _log_exit_skip(t.get("id"), f"{_kind}: fresh {side.upper()} bid ${f_bid:.2f} < $0.01 (empty book; holding for settlement/recovery)")
                                            continue
                                    f_mid = (f_bid + f_ask) / 2.0 if 0.0 < f_ask < 1.0 and f_bid > 0 else f_bid
                                    f_loss = (entry - f_mid) / entry if entry > 0 else 0.0
                                    f_bid_loss = (entry - f_bid) / entry if entry > 0 else 0.0
                                    if reason.startswith("STOP_LOSS"):
                                        is_f_wick = (f_bid_loss >= sl_pct and f_loss < sl_pct)
                                        f_wick_confirmed = (low_bid_count >= 2)
                                        stop_level = entry * (1.0 - sl_pct)
                                        # Already triggered on the cached quote: a 1-3c bounce on the fresh quote
                                        # is not a recovery, so don't cancel the stop for it.
                                        f_near_stop = f_bid <= stop_level + STOP_CONFIRM_TOLERANCE
                                        still = sl_enabled and f_bid >= 0.01 and (f_loss >= sl_pct or (is_f_wick and f_wick_confirmed) or f_near_stop)
                                        reason = f"STOP_LOSS (-{max(f_loss, f_bid_loss)*100:.1f}%)"
                                    elif reason.startswith("TAKE_PROFIT"):
                                        f_profit = (f_bid - entry) / entry
                                        tp_target_price = entry * (1.0 + tp_pct)
                                        f_near_tp = f_bid >= (tp_target_price - 0.03) and f_bid > (entry + 0.02)
                                        still = (tp_enabled or "PIN_RISK" in reason) and f_bid > entry and (f_profit >= tp_pct or f_near_tp)
                                        reason = f"TAKE_PROFIT (+{f_profit*100:.1f}%)"
                                    elif reason.startswith("AI_"):
                                        # Autonomous AI Dynamic Harvester confirmation
                                        # All AI profit harvests (including BREAKEVEN_SHIELD) must yield strictly positive net_pnl
                                        # after Kalshi taker fees and PAPER latency tax (#12 / 19:00:13 audit fix).
                                        _conf_mode = str(t.get("mode", mode)).upper()
                                        _conf_tax = 0.0 if _conf_mode == "LIVE" else PAPER_LATENCY_TAX_DOLLARS
                                        _conf_cnt = max(1, int(float(count or 1)))
                                        _f_eff = round(max(0.01, f_bid - _conf_tax), 4)
                                        if "BREAKEVEN" in reason or "SHIELD" in reason:
                                            from backend.btc.auto_executor.remediations import get_min_profitable_bid
                                            _shield_upper = max(
                                                round(entry + 0.08, 4),
                                                get_min_profitable_bid(entry, count=_conf_cnt, latency_tax_dollars=_conf_tax),
                                            )
                                            still = (
                                                f_bid > entry
                                                and f_bid <= _shield_upper
                                                and _f_eff > entry
                                                and net_pnl(entry, _f_eff, _conf_cnt) > 0.0
                                            )
                                        elif "50PCT_TARGET" in reason:
                                            from backend.btc.auto_executor.remediations import get_ai_harvest_profit_target
                                            _t50 = get_ai_harvest_profit_target(entry)
                                            still = (
                                                f_bid >= round(_t50 - 0.02, 4)
                                                and _f_eff > entry
                                                and net_pnl(entry, _f_eff, _conf_cnt) > 0.0
                                            )
                                        elif "PROFIT" in reason or "LOCK" in reason or "SCALP" in reason or "HARVEST" in reason or "SNATCH" in reason or "PARTIAL" in reason:
                                            still = (
                                                f_bid >= 0.05
                                                and _f_eff > entry
                                                and net_pnl(entry, _f_eff, _conf_cnt) > 0.0
                                            )
                                        else:
                                            # AI Capital Preservation / Structural Spot Invalidation Stop / Salvage
                                            still = f_bid >= 0.01
                                    elif reason.startswith("PRE_SETTLEMENT_SALVAGE") or reason.startswith("STRUCTURAL_SPOT_INVALIDATION"):
                                        still = f_bid >= 0.01
                                    elif trail_threshold is not None:  # TRAILING_STOP
                                        still = f_bid >= (entry + 0.02) and f_bid <= trail_threshold
                                        reason = f"TRAILING_STOP (+{(f_bid - entry) / entry * 100:.1f}%)"
                                    else:
                                        still = f_bid >= 0.01
                                    if not still:
                                        if _is_stop and f_bid_loss < sl_pct and f_loss < sl_pct and f_bid > entry * (1.0 - sl_pct) + STOP_CONFIRM_TOLERANCE:
                                            # Bid and mid clearly rebounded on fresh quote: reset low bid persistence counter
                                            t["sl_low_bid_count"] = 0
                                            modified = True
                                        _log_exit_skip(t.get("id"), f"{_kind}: not confirmed by fresh quote ({side.upper()} bid {f_bid:.2f}, ask {f_ask:.2f}, entry {entry:.2f}); holding", logging.INFO)
                                        continue
                                    curr_bid = f_bid
                                    exit_price = curr_bid
                                    trade_mode = str(t.get("mode", mode)).upper()

                                    # Check for God-Tier 50/50 Partial Scale-Out ("Bank Principal + Free-Roll House Money")
                                    orig_count = int(count)
                                    is_partial_exit = (0.0 < partial_pct < 1.0 and int(orig_count * partial_pct) >= 1 and not t.get("partial_harvested"))
                                    sell_count = int(orig_count * partial_pct) if is_partial_exit else orig_count
                                    rem_count = orig_count - sell_count

                                    # Hard Net-Profit Gate (LIVE & PAPER): Never execute an AI harvest, take-profit, or breakeven shield
                                    # exit if the current bid after Kalshi taker fees and friction yields net_pnl <= $0.00!
                                    # Selling at breakeven or loss forfeits the option value; holding allows settlement recovery.
                                    _is_profit_reason = (
                                        reason.startswith("AI_HARVEST_")
                                        or _is_tp
                                        or "PROFIT" in reason
                                        or "SHIELD" in reason
                                        or "LOCK" in reason
                                        or "RATCHET" in reason
                                        or "TARGET" in reason
                                    )
                                    if _is_profit_reason:
                                        if net_pnl(entry, curr_bid, max(1, sell_count)) <= 0.0:
                                            _log_exit_skip(
                                                t.get("id"),
                                                f"{_kind}: {trade_mode} harvest exit bid ${curr_bid:.2f} yields net_pnl <= $0 after fees (entry ${entry:.2f}); holding for settlement/recovery",
                                                logging.INFO,
                                            )
                                            continue

                                    if trade_mode == "LIVE":
                                        if not _live_kt:
                                            _log_exit_skip(t.get("id"), f"{_kind}: user {user.get('username')} has no Kalshi session to exit LIVE trade")
                                            continue
                                    
                                        if _is_stop:
                                            _attempts = int(t.get("sl_close_attempts", 0) or 0)
                                            _cushion = STOP_EXIT_CUSHIONS[min(_attempts, len(STOP_EXIT_CUSHIONS) - 1)]
                                        else:
                                            # On profit harvest/take profit: NEVER cross 3c into the book! Use 0.00 or max 0.01 cushion only if net_pnl remains > $0
                                            _cushion = 0.01 if net_pnl(entry, curr_bid - 0.01, max(1, sell_count)) > 0.0 else 0.0

                                        c_res = _live_kt.close_position(ticker=ticker, purchased_side=side, count=sell_count, dry_run=False,
                                                                        slippage_cushion=_cushion)
                                        if not c_res.get("success"):
                                            if _is_stop:
                                                t["sl_close_attempts"] = _attempts + 1
                                                modified = True
                                                structural_dirty = True
                                                if t.get("id"):
                                                    dirty_trade_ids.add(t["id"])
                                            logger.error(f"[SaaSSettler] LIVE close failed for user {user.get('username')} on {ticker} "
                                                         f"(attempt {(_attempts + 1) if _is_stop else 1}, cushion ${_cushion:.2f}): {c_res.get('error')}. Position remains OPEN on Kalshi!")
                                            continue
                                    
                                        exit_price = float(c_res.get("exit_price", curr_bid))
                                        live_filled = int(float(c_res.get("filled_count", sell_count) or 0))
                                        if live_filled <= 0:
                                            logger.warning(f"[SaaSSettler] LIVE close filled 0 contracts for {ticker}; keeping parent trade OPEN.")
                                            continue
                                        # P0-3 fix: recompute sell_count & rem_count from actual live_filled so remaining
                                        # LIVE contracts are NEVER orphaned when IOC partially fills!
                                        sell_count = min(live_filled, orig_count)
                                        rem_count = orig_count - sell_count
                                        if rem_count <= 0:
                                            count = sell_count
                                            t["count"] = count
                                    else:
                                        # Fix D: price the paper exit off Kalshi's real order book
                                        # (full size, live's 3c cushion, latency tax), not the bare top bid.
                                        try:
                                            from backend.btc.kalshi_trader import paper_exit_price
                                            sim_exit = paper_exit_price(ticker, side, sell_count, curr_bid)
                                            exit_price = sim_exit if (sim_exit and sim_exit > 0.0) else curr_bid
                                        except Exception as _pe:
                                            logger.debug(f"[SaaSSettler] paper book exit fallback: {_pe}")
                                            exit_price = curr_bid
                                        if (
                                            (reason.startswith("AI_HARVEST_") or reason.startswith("AI_SMART_TRAIL_PROFIT"))
                                            and net_pnl(entry, exit_price, max(1, sell_count)) <= 0.0
                                        ):
                                            _log_exit_skip(
                                                t.get("id"),
                                                f"{_kind}: simulated paper harvest exit ${exit_price:.2f} yields net_pnl <= $0 after fees; holding",
                                                logging.INFO,
                                            )
                                            continue
                                        if exit_price <= 0.03:
                                            if _is_stop:
                                                # Holding a stopped-out position to expiry usually means a $0 settlement;
                                                # a stop sells at whatever the book pays (>= 1c), like a live reduce-only exit.
                                                exit_price = max(0.01, exit_price)
                                                logger.warning(f"[SaaSSettler] STOP_LOSS for {t.get('id')}: simulated paper exit ${exit_price:.2f} <= $0.03; selling anyway (stop-loss is not skipped).")
                                            else:
                                                _log_exit_skip(t.get("id"), f"{_kind}: simulated paper exit ${exit_price:.2f} <= $0.03; holding", logging.INFO)
                                                continue

                                    if rem_count >= 1:
                                        # Record closed child leg & keep parent OPEN with remaining contracts (planned partial scale-out OR LIVE partial fill)
                                        part_pnl = net_pnl(entry, exit_price, sell_count)
                                        if trade_mode == "PAPER":
                                            credit_user_paper_balance(user_id, sell_count * exit_price - kalshi_order_fee(exit_price, sell_count))
                                        part_trade = dict(t)
                                        _leg_suffix = "p1" if is_partial_exit else f"pf{int(time.time() * 1000) % 100000}"
                                        part_trade["id"] = f"{t.get('id')}-{_leg_suffix}"
                                        part_trade["count"] = sell_count
                                        part_trade["exit_price"] = round(exit_price, 4)
                                        part_trade["pnl"] = part_pnl
                                        part_trade["status"] = "CLOSED"
                                        part_trade["exit_reason"] = reason if is_partial_exit else f"{reason}_PARTIAL_FILL"
                                        part_trade["settled_at"] = time.time()
                                        try:
                                            TradeStore.insert_trade(user_id, part_trade)
                                            TradeStore.close_trade(part_trade["id"], round(exit_price, 4), part_pnl, part_trade["exit_reason"], part_trade["settled_at"])
                                        except Exception as _pte:
                                            logger.warning(f"[SaaSSettler] Partial trade record warning: {_pte}")
                                        new_trades_to_add.append(part_trade)

                                        t["count"] = rem_count
                                        if is_partial_exit:
                                            t["partial_harvested"] = True
                                        t["partial_banked_pnl"] = round(float(t.get("partial_banked_pnl", 0.0) or 0.0) + part_pnl, 4)
                                        modified = True
                                        structural_dirty = True
                                        if t.get("id"):
                                            dirty_trade_ids.add(t["id"])
                                        logger.info(
                                            f"[SaaSSettler] {'GOD-TIER PARTIAL SCALE-OUT' if is_partial_exit else 'LIVE PARTIAL-FILL SPLIT'} "
                                            f"for {user.get('username')} on {ticker}: Closed {sell_count}x @ ${exit_price:.2f} "
                                            f"(PnL {part_pnl:+.2f}), keeping remaining {rem_count}x OPEN!"
                                        )
                                        continue

                                    pnl_val = net_pnl(entry, exit_price, count)
                                    _close = {
                                        "exit_reason": reason,
                                        "exit_price": round(exit_price, 4),
                                        "pnl": pnl_val,
                                        "settled_at": time.time(),
                                        "count": count,
                                    }
                                    if pnl_val < 0:
                                        try:
                                            loss_diag = loss_analyzer.diagnose_loss(t)
                                            _close["loss_analysis"] = loss_diag
                                        except Exception as _diag_err:
                                            logger.warning(f"[SaaSSettler] Loss diagnosis failed on exit: {_diag_err}")

                                    if not TradeStore.close_if_open(user_id, t, _close):
                                        continue  # closed elsewhere; never credit twice
                                    t.update(_close)
                                    t["status"] = "CLOSED"
                                    modified = True
                                    structural_dirty = True
                                    if t.get("id"):
                                        dirty_trade_ids.add(t["id"])
                                
                                    if trade_mode == "PAPER":
                                        credit_user_paper_balance(user_id, count * exit_price - kalshi_order_fee(exit_price, count))

                                    # Check tactical re-entry (2nd or 3rd entry) after genuine profitable scalp OR after stop loss if enabled
                                    from backend.btc.auto_executor.remediations import classify_exit_for_reentry
                                    trade_exit_reason = str(t.get("exit_reason", "") or reason or "").upper()
                                    _exit_cls = classify_exit_for_reentry(trade_exit_reason, pnl_val)
                                    is_profitable_scalp = _exit_cls["is_profit_harvest"] and (exit_price > entry)
                                    is_stop_loss_exit = _exit_cls["is_stop_exit"]
                                    reentry_sl_on = bool(user.get("reentry_after_stop_loss", 0))
                                    second_entry_on = bool(user.get("second_entry_enabled", 0))

                                    if (is_profitable_scalp and second_entry_on) or (is_stop_loss_exit and reentry_sl_on):
                                        # Clear interval lockout and order_intents so broadcaster can re-evaluate
                                        try:
                                            from backend.btc.auto_executor.shared import _user_last_traded_cache, _user_last_traded_lock
                                            with _user_last_traded_lock:
                                                for k in [k for k in _user_last_traded_cache if k[0] == user_id]:
                                                    _user_last_traded_cache.pop(k, None)
                                            from backend.database import order_intents
                                            _acc_k = order_intents.account_key_for_user(user_id)
                                            order_intents.release(_acc_k, ticker)
                                        except Exception as _lk_err:
                                            logger.warning(f"[SaaSSettler] Lockout release warning: {_lk_err}")

                                    # Route AI/Pure-AI 2nd entries through saas_broadcaster's full DCS/CVD/corridor validation
                                    _defer_to_broadcaster = bool(user.get("ai_dynamic_exits_enabled", 1) or user.get("pure_ai_mode", 0))
                                    allow_reentry = (not _defer_to_broadcaster) and (
                                        (is_profitable_scalp and second_entry_on) or (is_stop_loss_exit and reentry_sl_on)
                                    )

                                    # Current trade's entry index:
                                    # 1: initial trade
                                    # 2: second entry
                                    # 3: third entry
                                    curr_entry_num = 1
                                    if t.get("is_third_entry") or t.get("reentry_index") == 3 or "THIRD_ENTRY" in str(t.get("trading_style", "")).upper():
                                        curr_entry_num = 3
                                    elif t.get("is_second_entry") or t.get("reentry_index") == 2 or "SECOND_ENTRY" in str(t.get("trading_style", "")).upper():
                                        curr_entry_num = 2

                                    next_entry_num = curr_entry_num + 1
                                    can_reenter_count = (next_entry_num <= 2)

                                    # No other open trade on this ticker
                                    no_open_on_ticker = not any(
                                        ot.get("ticker") == ticker and str(ot.get("status", "")).upper() == "OPEN" and ot.get("id") != t.get("id")
                                        for ot in (trades + new_trades_to_add)
                                    )
                                    # Ensure we have not already placed or queued this next entry level for this ticker
                                    already_has_next_entry = any(
                                        ot.get("ticker") == ticker and (
                                            (next_entry_num == 2 and (ot.get("is_second_entry") or ot.get("reentry_index") == 2)) or
                                            (next_entry_num == 3 and (ot.get("is_third_entry") or ot.get("reentry_index") == 3))
                                        )
                                        for ot in (trades + new_trades_to_add)
                                    )
                                    second_mode = _second_entry_mode(user, trade_mode, _live_kt)

                                    if allow_reentry and can_reenter_count and no_open_on_ticker and not already_has_next_entry and second_mode:
                                        remaining_sec = 900 - (int(time.time()) % 900)
                                        close_time_str = market.get("close_time", "")
                                        if close_time_str:
                                            try:
                                                import datetime
                                                ct = datetime.datetime.fromisoformat(close_time_str.replace("Z", "+00:00"))
                                                remaining_sec = (ct - datetime.datetime.now(datetime.timezone.utc)).total_seconds()
                                            except (ValueError, TypeError) as e:
                                                logger.warning(f"[SaaSSettler] Error parsing close_time {close_time_str}: {e}")
                                            
                                        if remaining_sec < 210:
                                            continue

                                        reentry_side = side
                                        reentry_direction = side.upper()
                                        reentry_pred_direction = side.upper()
                                        reentry_conf = float(t.get("probability_percent") or 50.0)
                                        is_flipped = False

                                        if is_stop_loss_exit:
                                            # Recalculate AI prediction dynamically on stop loss!
                                            recalc = _recalculate_stop_loss_prediction(ticker, market, user, side)
                                            if not recalc:
                                                continue  # Stand down: PASS, low confidence, or error
                                            reentry_side = recalc["reentry_side"]
                                            reentry_direction = recalc["direction"]
                                            reentry_pred_direction = recalc["prediction_direction"]
                                            reentry_conf = recalc["probability_percent"]
                                            is_flipped = recalc["is_flipped"]
                                            # Forensic audit: Same-side "Dip re-entries" after a stop-loss had a 5.9% win rate (1W-16L).
                                            # Only allow stop-loss re-entry if the AI has genuinely flipped direction with >= 65% confidence.
                                            if not is_flipped or reentry_conf < 65.0:
                                                logger.info(
                                                    f"[SaaSSettler] Stop-loss re-entry blocked for {ticker}: "
                                                    f"is_flipped={is_flipped}, conf={reentry_conf:.1f}% (requires direction flip & >= 65% conf)."
                                                )
                                                continue

                                        # Check higher timeframe trend for counter-trend NO re-entries
                                        forecast_obj = recalc.get("forecast") if (is_stop_loss_exit and recalc) else {}
                                        c_trend_1h = str(forecast_obj.get("trend_1h", "FLAT")).upper()
                                        c_ema9 = float(forecast_obj.get("ema_9", 0.0) or 0.0)
                                        c_ema21 = float(forecast_obj.get("ema_21", 0.0) or 0.0)
                                        is_bullish_uptrend = (c_trend_1h in ["UP", "BULLISH"]) or (c_ema9 > c_ema21 and c_ema21 > 0)
                                        if reentry_side.lower() == "no" and is_bullish_uptrend:
                                            NO_COUNTER_TREND_MIN_CONF = 68.0
                                            if reentry_conf < NO_COUNTER_TREND_MIN_CONF:
                                                logger.info(
                                                    f"[SaaSSettler] Counter-trend NO re-entry blocked for {ticker}: "
                                                    f"Market in established bullish uptrend (1h={c_trend_1h}) and conf {reentry_conf:.1f}% < {NO_COUNTER_TREND_MIN_CONF:.1f}% required."
                                                )
                                                continue

                                        # Cap max contract entry price at $0.62 unless conviction is exceptional (>85% or Grade A+)
                                        is_grade_a_plus = "GRADE A+" in str(forecast_obj.get("conviction_grade", ""))
                                        is_exceptional_conviction = is_grade_a_plus or (reentry_conf > 85.0)
                                        effective_ceiling = 0.68 if is_exceptional_conviction else 0.62
                                        user_max_ask = float(user.get("second_entry_max_ask", 0.62) or 0.62)
                                        max_ask = min(0.70, user_max_ask, effective_ceiling)
                                        second_ask = float(market.get(f"{reentry_side}_ask", 0.0))
                                    
                                        # Require genuine pullback below prior exit for scalp re-entries (never chase a higher price at $0.62-$0.63 after closing at $0.58-$0.60)
                                        pullback_cap = max_ask if is_stop_loss_exit else min(max_ask, round(exit_price - 0.04, 4))
                                        if 0.46 <= second_ask <= pullback_cap:
                                            second_count = _second_entry_size(user, second_mode, second_ask)
                                            if reentry_side.lower() == "no" and is_bullish_uptrend and second_count > 1:
                                                second_count = max(1, int(second_count * 0.50))
                                                logger.info(f"[SaaSSettler] Scaled down counter-trend NO re-entry size to {second_count} contracts (bullish uptrend)")
                                            if second_count < 1:
                                                continue
                                            from backend.database.trade_store import \
                                                daily_limit_reason
                                            if daily_limit_reason(user, second_mode):
                                                continue
                                            second_id = str(uuid.uuid4())
                                            can_execute = False
                                        
                                            second_entry_price = second_ask
                                            reentry_tag = "third_entry" if next_entry_num == 3 else "second_entry"
                                            if second_mode == "LIVE":
                                                from backend.database import \
                                                    order_intents
                                                _se_key = order_intents.account_key_for_user(user_id)
                                                _se_ticker = f"{ticker}#{reentry_tag}"
                                                if not order_intents.claim(_se_key, _se_ticker, reentry_side):
                                                    continue
                                                _re_slip = min(0.04, max(0.0, round(0.70 - second_ask, 4)))
                                                order_res = _live_kt.place_order(ticker=ticker, side=reentry_side, count=second_count, limit_price_dollars=second_ask, dry_run=False, slippage_buffer_dollars=_re_slip, max_fill_price_dollars=0.70)
                                                order_intents.settle_outcome(_se_key, _se_ticker, order_res)
                                                if order_res.get("success"):
                                                    second_id = order_res.get("client_order_id", second_id)
                                                    second_count = _filled_count(order_res, second_count)
                                                    second_entry_price = float(order_res.get("filled_price", second_ask) or second_ask)
                                                    can_execute = True
                                            else:
                                                _re_slip = min(0.04, max(0.0, round(0.70 - second_ask, 4)))
                                                sim = paper_kalshi_trader.place_order(
                                                    ticker=ticker, side=reentry_side, count=second_count,
                                                    limit_price_dollars=second_ask, dry_run=True,
                                                    slippage_buffer_dollars=_re_slip, max_fill_price_dollars=0.70,
                                                    available_balance=user.get("paper_balance", 500.0),
                                                )
                                                if sim.get("success"):
                                                    second_count = _filled_count(sim, second_count)
                                                    second_entry_price = float(sim.get("filled_price", second_ask) or second_ask)
                                                    second_id = sim.get("client_order_id", second_id)
                                                    second_cost = float(sim.get("total_cost", second_count * second_entry_price)) + kalshi_order_fee(second_entry_price, second_count)
                                                    if deduct_user_paper_balance(user_id, second_cost):
                                                        can_execute = True
                                                
                                            if can_execute:
                                                from datetime import datetime
                                                from zoneinfo import ZoneInfo
                                                now_est = datetime.now(ZoneInfo("America/New_York")).isoformat()
                                                style_tag = "THIRD_ENTRY" if next_entry_num == 3 else "SECOND_ENTRY"
                                                if is_stop_loss_exit:
                                                    reason_tag = f"STOP_LOSS_REENTRY_{next_entry_num}"
                                                    if is_flipped:
                                                        catalyst_desc = f"Pivoted re-entry #{next_entry_num} after stop loss flipped to {reentry_side.upper()} (conf: {reentry_conf:.1f}%, {remaining_sec/60.0:.1f}m left)"
                                                    else:
                                                        catalyst_desc = f"Dip re-entry #{next_entry_num} after stop loss confirmed {reentry_side.upper()} (conf: {reentry_conf:.1f}%, {remaining_sec/60.0:.1f}m left)"
                                                else:
                                                    reason_tag = "THIRD_ENTRY_SCALP" if next_entry_num == 3 else "SECOND_ENTRY_SCALP"
                                                    catalyst_desc = f"Tactical pullback re-entry #{next_entry_num} after profitable scalp ({remaining_sec/60.0:.1f}m left)"
                                                rem_min = remaining_sec / 60.0
                                                new_trades_to_add.append({
                                                    "id": second_id,
                                                    "ticker": ticker,
                                                    "side": reentry_side.upper(),
                                                    "direction": reentry_direction,
                                                    "prediction_direction": reentry_pred_direction,
                                                    "count": second_count,
                                                    "entry_price": second_entry_price,
                                                    "status": "OPEN",
                                                    "pnl": 0.0,
                                                    "timestamp": now_est,
                                                    "mode": second_mode,
                                                    "reason": reason_tag,
                                                    "is_second_entry": (next_entry_num == 2),
                                                    "is_third_entry": (next_entry_num == 3),
                                                    "is_stop_loss_reentry": is_stop_loss_exit,
                                                    "reentry_flipped": is_flipped if is_stop_loss_exit else False,
                                                    "reentry_index": next_entry_num,
                                                    "trading_style": style_tag,
                                                    "signal_source": user.get("signal_source", "BLEND"),
                                                    "model_choice": t.get("model_choice", user.get("model_choice", "RL_DQN")),
                                                    "probability_percent": reentry_conf,
                                                    "catalysts": [catalyst_desc]
                                                })
                                                modified = True
                                                if is_stop_loss_exit:
                                                    pivot_label = " (Pivoted)" if is_flipped else " (Dip)"
                                                    log_action = f"Stop-Loss{pivot_label} Re-entry #{next_entry_num}"
                                                else:
                                                    log_action = f"Re-entry #{next_entry_num}"
                                                logger.info(f"[SaaSSettler] {log_action} triggered for user {user.get('username')} on {ticker} ({second_mode}): {second_count} {reentry_side.upper()} @ ${second_entry_price:.2f}")

                    if new_trades_to_add:
                        trades.extend(new_trades_to_add)
                        structural_dirty = True
                        try:
                            from backend.database.trade_store import TradeStore
                            for t in new_trades_to_add:
                                TradeStore.insert_trade(user_id, t)
                        except Exception as e:
                            logger.error(f"[SaaSSettler] Error inserting new second entries to TradeStore: {e}")

                    if modified:
                        # S1 fix: only flush full trades_history.json immediately on structural changes
                        # (open/close/partial/sync); throttle telemetry-only (bid_path/peak) JSON rewrites to 20s.
                        _now_fl = time.time()
                        _should_flush_json = (
                            structural_dirty
                            or (_now_fl - _LAST_JSON_TELEMETRY_FLUSH_TS.get(user_id, 0.0)) >= _JSON_TELEMETRY_FLUSH_INTERVAL_SEC
                        )
                        if _should_flush_json:
                            _LAST_JSON_TELEMETRY_FLUSH_TS[user_id] = _now_fl
                            try:
                                os.makedirs(os.path.dirname(hist_path), exist_ok=True)
                                from backend.btc.io_utils import atomic_json_write
                                atomic_json_write(hist_path, trades, indent=4)
                                try:
                                    _st_w = os.stat(hist_path)
                                    with _HIST_JSON_CACHE_LOCK:
                                        _HIST_JSON_CACHE[hist_path] = (_st_w.st_mtime_ns, _st_w.st_size, [dict(x) for x in trades])
                                except Exception:
                                    pass
                            except Exception as fe:
                                logger.error(f"[SaaSSettler] Error saving {hist_path}: {fe}")
                    
                        # S1 fix: batch-update ONLY dirty trades in 1 single SQLite TX (instead of ~500 TXs)
                        try:
                            from backend.database.trade_store import TradeStore
                            if dirty_trade_ids:
                                _t_by_id = {tr.get("id"): tr for tr in trades if tr.get("id") in dirty_trade_ids}
                                _batch_items = [
                                    (tid, tr, (str(tr.get("status", "OPEN")).upper() == "OPEN"))
                                    for tid, tr in _t_by_id.items()
                                ]
                                TradeStore.batch_update_trades(_batch_items)
                                try:
                                    from backend.push_service import send_push_to_user
                                    for _tid_p, _tr_p in _t_by_id.items():
                                        if str(_tr_p.get("status", "")).upper() != "CLOSED":
                                            continue
                                        _tkr_p = str(_tr_p.get("ticker") or "").upper()
                                        _ast_p = str(_tr_p.get("asset") or ("BTC" if "BTC" in _tkr_p else "")).upper()
                                        if _ast_p not in ("BTC",):
                                            continue
                                        _side_p = str(_tr_p.get("side") or _tr_p.get("direction") or "").upper()
                                        _pnl_p = float(_tr_p.get("pnl") or 0.0)
                                        _mode_p = str(_tr_p.get("mode") or "PAPER").upper()
                                        _outcome_p = "Won" if _pnl_p >= 0 else "Lost"
                                        _sign_p = "+" if _pnl_p >= 0 else "-"
                                        send_push_to_user(
                                            user_id,
                                            f"{_ast_p} {_side_p} {_outcome_p}",
                                            f"Settled {_sign_p}${abs(_pnl_p):.2f} • {_mode_p}",
                                        )
                                        if bool(user.get("compounding_enabled", 0)):
                                            from backend.database.models import apply_crypto_compounding_result
                                            _comp_res = apply_crypto_compounding_result(
                                                user=user,
                                                mode=_mode_p,
                                                ticker=_tkr_p,
                                                pnl=_pnl_p,
                                                asset=_ast_p,
                                            )
                                            if _comp_res:
                                                _skim_note = f", skim ${_comp_res['skim_dollars']:.2f} (25%)" if _comp_res["skim_dollars"] > 0 else ""
                                                logger.info(
                                                    f"[Compounding] User {user.get('username', user_id)} ({_mode_p}) "
                                                    f"{_ast_p} {_outcome_p} ({_sign_p}${abs(_pnl_p):.2f}{_skim_note}) -> next stake ${_comp_res['next_size']:.2f}"
                                                )
                                except Exception:
                                    pass
                            elif structural_dirty:
                                # Fallback if a structural mutation didn't record specific IDs (e.g., invalid zero-price trade)
                                _open_or_new = [
                                    (tr["id"], tr, (str(tr.get("status", "OPEN")).upper() == "OPEN"))
                                    for tr in trades
                                    if tr.get("id") and (str(tr.get("status", "OPEN")).upper() == "OPEN" or tr.get("reason") == "INVALID_ZERO_PRICE_ENTRY")
                                ]
                                TradeStore.batch_update_trades(_open_or_new)
                        except Exception as e:
                            logger.error(f"[SaaSSettler] Error batch-updating trades in TradeStore: {e}")
                finally:
                    user_lock.release()
            except Exception as e:
                # One user's failure must not stop settlement for everyone else
                logger.error(f"[SaaSSettler] Error settling user {user.get('username', user.get('id'))}: {e}", exc_info=True)

        # Quant Lab IncubatorSettlerThread is phased out; do not spawn background settler threads.
    except Exception as e:
        logger.error(f"[SaaSSettler] Error: {e}")

def process_auto_force_trades():
    """
    Deprecated / Legacy fallback.
    Auto-force trade execution is now unified and centrally handled by 
    saas_broadcaster.evaluate_and_execute_saas_users() across BTC and GOLD
    with in-memory interval caching and strict risk caps to prevent duplicate orders.
    """
    return


# ── P3: Trades archival — keeps trades_history.json lean ─────────────────────
_last_archive_run: float = 0.0
_ARCHIVE_INTERVAL = 86400.0  # run at most once every 24 hours

def archive_old_trades(max_age_days: int = 30) -> None:
    """
    Move SETTLED/CLOSED trades older than `max_age_days` from each user's
    trades_history.json into a sidecar trades_history_archive.json.
    Runs at most once per 24 hours regardless of how often it is called.
    """
    global _last_archive_run
    now = time.time()
    if now - _last_archive_run < _ARCHIVE_INTERVAL:
        return
    _last_archive_run = now

    users_dir = os.path.join(DATA_DIR, "users")
    if not os.path.isdir(users_dir):
        return

    cutoff = now - (max_age_days * 86400)

    for uid_dir in os.listdir(users_dir):
        hist_path = os.path.join(users_dir, uid_dir, "trades_history.json")
        if not os.path.exists(hist_path):
            continue
        archive_path = os.path.join(users_dir, uid_dir, "trades_history_archive.json")
        try:
            with get_user_lock(uid_dir):
                with open(hist_path, "r") as f:
                    trades = json.load(f)

                keep, to_archive = [], []
                for t in trades:
                    if t.get("status") == "OPEN":
                        keep.append(t)
                        continue
                    # Parse timestamp to decide age
                    try:
                        ts_val = t.get("timestamp") or t.get("settled_at")
                        if ts_val is None or str(ts_val).strip() == "":
                            keep.append(t)
                            continue
                        if isinstance(ts_val, (int, float)):
                            trade_ts = float(ts_val)
                        else:
                            ts_str = str(ts_val).strip()
                            try:
                                trade_ts = float(ts_str)
                            except ValueError:
                                import datetime as _dt
                                _iso_s = ts_str[:-1] + "+00:00" if ts_str.endswith("Z") else ts_str
                                try:
                                    trade_ts = _dt.datetime.fromisoformat(_iso_s).timestamp()
                                except ValueError:
                                    ts_clean = ts_str[:19].replace('T', ' ')
                                    ts = _dt.datetime.strptime(ts_clean, "%Y-%m-%d %H:%M:%S")
                                    trade_ts = ts.timestamp()
                    except (ValueError, TypeError, Exception) as e:
                        logger.debug(f"[Archive] Error parsing timestamp {t.get('timestamp')}: {e}")
                        keep.append(t)
                        continue
                    if trade_ts < cutoff:
                        to_archive.append(t)
                    else:
                        keep.append(t)

                if not to_archive:
                    continue

                # Load existing archive and append
                existing_archive = []
                if os.path.exists(archive_path):
                    try:
                        with open(archive_path, "r") as f:
                            existing_archive = json.load(f)
                    except (json.JSONDecodeError, FileNotFoundError, OSError) as e:
                        logger.warning(f"[Archive] Error loading {archive_path}: {e}")
                existing_archive.extend(to_archive)

                from backend.core.atomic_io import atomic_json_write
                atomic_json_write(archive_path, existing_archive, indent=2)
                atomic_json_write(hist_path, keep, indent=4)

                logger.info(f"[Archive] User {uid_dir}: archived {len(to_archive)} old trades, {len(keep)} retained.")
        except Exception as e:
            logger.warning(f"[Archive] Failed for user {uid_dir}: {e}")



