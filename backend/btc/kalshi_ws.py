import asyncio
import base64
import json
import logging
import threading
import time
from datetime import datetime
from typing import Dict, Any, List, Set, Optional

import websockets
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.asymmetric import padding

logger = logging.getLogger("kalshi_ws")

WS_URL = "wss://external-api-ws.kalshi.com/trade-api/ws/v2"

# Global cache to hold market data pushed by the WS
_market_cache: Dict[str, Dict[str, Any]] = {}
# Global cache for recent live trade prints: ticker -> list of trade dicts (up to 100 per ticker)
_trade_cache: Dict[str, List[Dict[str, Any]]] = {}
_cache_lock = threading.Lock()

# Tickers we want to stay subscribed to
_subscribed_tickers: Set[str] = set()
_subscription_lock = threading.Lock()

# Shared reference to push messages to the active websocket loop
_command_queue: Optional[asyncio.Queue] = None
_loop: Optional[asyncio.AbstractEventLoop] = None
_WS_THREAD: Optional[threading.Thread] = None
_WS_LOCK = threading.Lock()

def get_market_cache(ticker: str) -> Dict[str, Any]:
    with _cache_lock:
        return _market_cache.get(ticker, {})

def get_recent_trades(ticker: str, limit: int = 50) -> List[Dict[str, Any]]:
    """Returns recent trades for ticker from zero-latency in-memory cache."""
    with _cache_lock:
        trades = _trade_cache.get(ticker, [])
        return list(trades[-limit:])

def get_trade_flow_summary(ticker: str) -> Dict[str, Any]:
    """
    Computes real-time CVD, taker volume, and whale sweep metrics directly from memory (0.0 ms).
    """
    with _cache_lock:
        trades = list(_trade_cache.get(ticker, []))

    if not trades:
        return {}

    yes_contracts = 0.0
    no_contracts = 0.0
    yes_dollars = 0.0
    no_dollars = 0.0
    whale_yes_blocks = 0
    whale_no_blocks = 0
    largest_fill = {"side": "NONE", "contracts": 0.0, "price": 0.0}
    yes_weighted_sum = 0.0
    total_contracts = 0.0

    for tr in trades:
        cnt = float(tr.get("count_fp") or tr.get("count") or 0.0)
        if cnt <= 0:
            continue
        y_p = float(tr.get("yes_price_dollars") or (float(tr.get("yes_price") or 50) / 100.0))
        n_p = float(tr.get("no_price_dollars") or (1.0 - y_p))
        t_side = str(tr.get("taker_side") or tr.get("taker_outcome_side") or "").lower()

        total_contracts += cnt
        yes_weighted_sum += cnt * y_p

        if t_side == "yes":
            yes_contracts += cnt
            yes_dollars += cnt * y_p
            if cnt >= 50.0:
                whale_yes_blocks += 1
            if cnt > largest_fill["contracts"]:
                largest_fill = {"side": "YES", "contracts": round(cnt, 1), "price": round(y_p, 2)}
        elif t_side == "no":
            no_contracts += cnt
            no_dollars += cnt * n_p
            if cnt >= 50.0:
                whale_no_blocks += 1
            if cnt > largest_fill["contracts"]:
                largest_fill = {"side": "NO", "contracts": round(cnt, 1), "price": round(n_p, 2)}

    tot_dollars = yes_dollars + no_dollars
    net_flow_ratio = ((yes_dollars - no_dollars) / tot_dollars) if tot_dollars > 0 else 0.0
    vwap_yes = (yes_weighted_sum / total_contracts) if total_contracts > 0 else 0.50

    if net_flow_ratio >= 0.35 and whale_yes_blocks > whale_no_blocks:
        verdict = "STRONG_YES_WHALE_SWEEP"
    elif net_flow_ratio >= 0.18:
        verdict = "MODERATE_YES_TAKER_FLOW"
    elif net_flow_ratio <= -0.35 and whale_no_blocks > whale_yes_blocks:
        verdict = "STRONG_NO_WHALE_SWEEP"
    elif net_flow_ratio <= -0.18:
        verdict = "MODERATE_NO_TAKER_FLOW"
    else:
        verdict = "BALANCED_TWO_WAY_FLOW"

    return {
        "source": "ws_zero_latency",
        "sample_fills_count": len(trades),
        "yes_taker_contracts": round(yes_contracts, 1),
        "no_taker_contracts": round(no_contracts, 1),
        "yes_taker_dollars": round(yes_dollars, 2),
        "no_taker_dollars": round(no_dollars, 2),
        "net_taker_flow_ratio_minus1_to_plus1": round(net_flow_ratio, 3),
        "whale_blocks_50plus_yes": whale_yes_blocks,
        "whale_blocks_50plus_no": whale_no_blocks,
        "largest_single_fill": largest_fill,
        "vwap_yes_price": round(vwap_yes, 3),
        "tape_orderflow_verdict": verdict
    }

def is_contract_expired(ticker: str, now_epoch: Optional[float] = None) -> bool:
    """Returns True if the contract associated with ticker has passed its expiration."""
    if now_epoch is None:
        now_epoch = time.time()

    # 1. Parse using official market_close_epoch if available
    try:
        from backend.btc.market_results import market_close_epoch
        close_ep = market_close_epoch(ticker)
        if close_ep is not None:
            return now_epoch >= close_ep
    except Exception:
        pass

    # 2. Check metadata in _market_cache
    with _cache_lock:
        m = _market_cache.get(ticker, {})
    if m:
        status = str(m.get("status") or "").lower()
        if status in ("closed", "settled", "finalized"):
            return True
        close_time_str = m.get("close_time") or m.get("expiration_time")
        if close_time_str:
            try:
                ct = datetime.fromisoformat(str(close_time_str).replace("Z", "+00:00"))
                if now_epoch >= ct.timestamp():
                    return True
            except Exception:
                pass
        close_ep_val = m.get("close_epoch") or m.get("expiration_epoch")
        if close_ep_val:
            try:
                if now_epoch >= float(close_ep_val):
                    return True
            except Exception:
                pass

    return False


def prune_expired_subscriptions(now_epoch: Optional[float] = None) -> List[str]:
    """
    Evicts expired contracts from _subscribed_tickers, _market_cache, and _trade_cache.
    Prevents reconnect storms and state leak from 96 daily contracts per asset.
    """
    if now_epoch is None:
        now_epoch = time.time()

    with _subscription_lock:
        tickers = list(_subscribed_tickers)

    pruned = []
    for ticker in tickers:
        if is_contract_expired(ticker, now_epoch):
            pruned.append(ticker)

    if pruned:
        with _subscription_lock:
            for t in pruned:
                _subscribed_tickers.discard(t)
        with _cache_lock:
            for t in pruned:
                _market_cache.pop(t, None)
                _trade_cache.pop(t, None)
        logger.info(f"[KalshiWS] Pruned {len(pruned)} expired subscriptions: {pruned}")

    # Also evict any untracked expired tickers from market/trade caches
    with _cache_lock:
        cache_tickers = list(_market_cache.keys())
    for t in cache_tickers:
        if t not in _subscribed_tickers and is_contract_expired(t, now_epoch):
            with _cache_lock:
                _market_cache.pop(t, None)
                _trade_cache.pop(t, None)

    return pruned


_last_prune_ts = 0.0

def subscribe_to_market(ticker: str):
    """Adds a ticker to the subscription list and queues a subscribe command if WS is active."""
    global _last_prune_ts
    # S9 fast-path: O(1) membership check before any lock-heavy pruning
    if ticker in _subscribed_tickers:
        return

    now_p = time.time()
    if now_p - _last_prune_ts >= 60.0:
        _last_prune_ts = now_p
        prune_expired_subscriptions()

    with _subscription_lock:
        if ticker in _subscribed_tickers:
            return
        _subscribed_tickers.add(ticker)
    
    if _command_queue and _loop and not _loop.is_closed():
        cmd = {
            "id": int(time.time() * 1000),
            "cmd": "subscribe",
            "params": {
                "channels": ["ticker", "trade"],
                "market_tickers": [ticker]
            }
        }
        # Schedule the push asynchronously and thread-safely across threads
        try:
            try:
                current_loop = asyncio.get_running_loop()
            except RuntimeError:
                current_loop = None

            if current_loop is _loop:
                _command_queue.put_nowait(cmd)
            else:
                _loop.call_soon_threadsafe(_command_queue.put_nowait, cmd)
        except Exception as e:
            logger.debug(f"[KalshiWS] Failed to queue subscribe: {e}")

async def _ws_loop(trader_instance):
    global _command_queue, _loop
    _loop = asyncio.get_running_loop()
    _command_queue = asyncio.Queue()

    while True:
        try:
            # Recreate queue for current active event loop if needed
            if _command_queue is None:
                _command_queue = asyncio.Queue()
            # 1. Generate Auth Headers (using server-calibrated clock + RSA-PSS/Ed25519 support)
            if hasattr(trader_instance, "_sign_headers"):
                signed = trader_instance._sign_headers("GET", "/trade-api/ws/v2")
                headers = {
                    "KALSHI-ACCESS-KEY": signed["KALSHI-ACCESS-KEY"],
                    "KALSHI-ACCESS-SIGNATURE": signed["KALSHI-ACCESS-SIGNATURE"],
                    "KALSHI-ACCESS-TIMESTAMP": signed["KALSHI-ACCESS-TIMESTAMP"],
                }
            else:
                ts_ms = (
                    trader_instance._get_calibrated_time_ms()
                    if hasattr(trader_instance, "_get_calibrated_time_ms")
                    else int(time.time() * 1000)
                )
                timestamp = str(ts_ms)
                msg_string = timestamp + "GET" + "/trade-api/ws/v2"
                signature = trader_instance._private_key_obj.sign(
                    msg_string.encode("utf-8"),
                    padding.PSS(
                        mgf=padding.MGF1(hashes.SHA256()),
                        salt_length=padding.PSS.MAX_LENGTH
                    ),
                    hashes.SHA256()
                )
                signature_b64 = base64.b64encode(signature).decode("utf-8")
                headers = {
                    "KALSHI-ACCESS-KEY": trader_instance.key_id,
                    "KALSHI-ACCESS-SIGNATURE": signature_b64,
                    "KALSHI-ACCESS-TIMESTAMP": timestamp
                }

            logger.info(f"[KalshiWS] Connecting to {WS_URL}...")
            import inspect
            ws_kwargs = {"ping_interval": 20, "ping_timeout": 40, "close_timeout": 10}
            if "additional_headers" in inspect.signature(websockets.connect).parameters:
                ws_kwargs["additional_headers"] = headers
            else:
                ws_kwargs["extra_headers"] = headers

            async with websockets.connect(WS_URL, **ws_kwargs) as ws:
                logger.info("[KalshiWS] Authenticated & Connected to Kalshi v2 WebSocket!")
                
                # Resubscribe to existing active tickers on reconnect (prune expired first)
                prune_expired_subscriptions()
                with _subscription_lock:
                    tickers_to_sub = list(_subscribed_tickers)
                
                if tickers_to_sub:
                    # chunk it so we don't send too huge of a message
                    chunk_size = 50
                    for i in range(0, len(tickers_to_sub), chunk_size):
                        sub_msg = {
                            "id": int(time.time() * 1000) + i,
                            "cmd": "subscribe",
                            "params": {
                                "channels": ["ticker", "trade"],
                                "market_tickers": tickers_to_sub[i:i+chunk_size]
                            }
                        }
                        await ws.send(json.dumps(sub_msg))

                async def receive_messages():
                    async for message in ws:
                        data = json.loads(message)
                        msg_type = data.get("type")
                        
                        if msg_type == "ticker":
                            msg_data = data.get("msg", {})
                            ticker = msg_data.get("market_ticker")
                            if ticker:
                                msg_data["updated_ts"] = time.time()
                                with _cache_lock:
                                    _market_cache[ticker] = msg_data
                        elif msg_type == "trade":
                            msg_data = data.get("msg", {})
                            ticker = msg_data.get("market_ticker")
                            if ticker:
                                with _cache_lock:
                                    if ticker not in _trade_cache:
                                        _trade_cache[ticker] = []
                                    _trade_cache[ticker].append(msg_data)
                                    if len(_trade_cache[ticker]) > 100:
                                        _trade_cache[ticker] = _trade_cache[ticker][-100:]
                        elif msg_type == "heartbeat":
                            # Respond with ping? Kalshi WS might handle this automatically, or we ignore
                            pass
                        elif msg_type == "error":
                            logger.warning(f"[KalshiWS] Server Error: {data}")

                async def process_commands(_q=_command_queue):
                    while True:
                        cmd = await _q.get()
                        await ws.send(json.dumps(cmd))

                async def periodic_prune():
                    while True:
                        await asyncio.sleep(60)
                        try:
                            prune_expired_subscriptions()
                        except Exception as e:
                            logger.debug(f"[KalshiWS] Periodic prune error: {e}")

                tasks = [
                    asyncio.create_task(receive_messages()),
                    asyncio.create_task(process_commands()),
                    asyncio.create_task(periodic_prune()),
                ]
                done, pending = await asyncio.wait(tasks, return_when=asyncio.FIRST_COMPLETED)
                for t in pending:
                    t.cancel()
                await asyncio.gather(*pending, return_exceptions=True)
                for t in done:
                    exc = t.exception()
                    if exc is not None:
                        raise exc
                logger.warning("[KalshiWS] WebSocket stream closed cleanly; reconnecting in 2s...")
                await asyncio.sleep(2)

        except Exception as e:
            logger.warning(f"[KalshiWS] Connection lost or failed: {e}. Reconnecting in 5s...")
            await asyncio.sleep(5)

def start_kalshi_ws(trader_instance):
    """
    Starts the Kalshi WebSocket background thread (singleton).
    Requires a configured KalshiTrader instance to inherit credentials.
    """
    global _WS_THREAD
    if not trader_instance or not trader_instance.is_authenticated():
        logger.warning("[KalshiWS] Cannot start WebSocket: provided trader is unauthenticated.")
        return

    with _WS_LOCK:
        if _WS_THREAD and _WS_THREAD.is_alive():
            logger.debug("[KalshiWS] Background thread is already running.")
            return

        def run_in_thread():
            asyncio.run(_ws_loop(trader_instance))

        _WS_THREAD = threading.Thread(target=run_in_thread, daemon=True, name="KalshiWebSocket")
        _WS_THREAD.start()
        logger.info("[KalshiWS] Background thread started.")
