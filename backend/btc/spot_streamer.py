"""
backend/btc/spot_streamer.py
High-Frequency Sub-Second Crypto Spot Ticker Streamer.

Constituent source: Kraken & Coinbase indices (the exact primary constituents of CF Benchmarks BRTI).
Provides sub-second live spot prices for BTC.
"""

import asyncio
import json
import logging
import statistics
import threading
import time
from typing import Any, Dict, Optional
import requests

logger = logging.getLogger(__name__)

# Global sub-second live spot cache (Synthetic BRTI Constituent Median across Kraken, Coinbase, Bitstamp)
_LIVE_SPOT_TICKS: Dict[str, Dict[str, Any]] = {}
_EXCHANGE_TICKS: Dict[str, Dict[str, tuple]] = {"BTC": {}, "ETH": {}}
_TICK_LOCK = threading.Lock()
_STREAMER_THREAD: Optional[threading.Thread] = None
_RUNNING = False
_REST_SESSION = requests.Session()


def get_live_spot_tick(asset: str) -> Optional[Dict[str, Any]]:
    """Returns the latest spot tick for asset (e.g. BTC)."""
    a_up = str(asset or "BTC").upper().strip()
    with _TICK_LOCK:
        tick = _LIVE_SPOT_TICKS.get(a_up)
        if tick and (time.time() - tick.get("timestamp", 0)) < 10.0:
            return dict(tick)
    return None


def get_live_spot_price(asset: str, fallback_price: float = 0.0) -> float:
    """Returns the exact current spot price float, or fallback."""
    t = get_live_spot_tick(asset)
    if t and t.get("price", 0) > 0:
        return float(t["price"])
    return float(fallback_price)


def record_incoming_spot_tick(asset: str, price: float, source: str = "manual", volume: float = 0.0) -> None:
    """
    Ingests an incoming constituent exchange tick, computes the real-time Synthetic BRTI Median
    across all fresh constituent exchanges (Kraken, Coinbase, Bitstamp), and forwards it to
    the sub-second cache, CF settler, alphas, and LatencyArbitrageSniper.
    """
    a = str(asset or "BTC").upper().strip()
    p = float(price)
    if p <= 0:
        return
    now = time.time()
    with _TICK_LOCK:
        ex_map = _EXCHANGE_TICKS.setdefault(a, {})
        ex_map[source] = (p, now)
        # Keep only fresh constituent quotes (<= 15s old)
        fresh_prices = [px for (px, ts) in ex_map.values() if (now - ts) <= 15.0 and px > 0]
        median_p = round(float(statistics.median(fresh_prices)), 2) if fresh_prices else p
        _LIVE_SPOT_TICKS[a] = {
            "asset": a,
            "price": median_p,
            "timestamp": now,
            "source": "brti_constituent_median" if len(fresh_prices) >= 2 else source,
            "constituents": len(fresh_prices),
        }
    try:
        from backend.btc.cf_synthetic_settler import record_spot_sample
        record_spot_sample(a, median_p)
    except Exception:
        pass
    try:
        from backend.btc.institutional_15m_alphas import record_live_tick
        record_live_tick(a, median_p)
    except Exception:
        pass
    try:
        from backend.engine.latency_arbitrage import LatencyArbitrageSniper
        LatencyArbitrageSniper.record_spot_tick(a, median_p, volume)
    except Exception as _sniper_err:
        logger.debug(f"[SpotStreamer] Latency sniper record error: {_sniper_err}")


async def _kraken_ws_stream_worker():
    """Streams live spot trades/ticks via Kraken public WebSocket v2 (CF Benchmarks primary constituent)."""
    import websockets

    ws_url = "wss://ws.kraken.com/v2"

    sub_msg = {
        "method": "subscribe",
        "params": {
            "channel": "ticker",
            "symbol": ["BTC/USD", "ETH/USD"]
        }
    }

    while _RUNNING:
        try:
            logger.info("[SpotStreamer] Connecting to Kraken v2 ticker stream (CF Benchmarks constituent)...")
            async with websockets.connect(ws_url, ping_interval=20, ping_timeout=10) as ws:
                await ws.send(json.dumps(sub_msg))
                logger.info("[SpotStreamer] Subscribed to Kraken real-time BTC/ETH ticker stream.")

                while _RUNNING:
                    msg = await ws.recv()
                    data = json.loads(msg)
                    if data.get("channel") == "ticker" and "data" in data:
                        for item in data["data"]:
                            sym = item.get("symbol", "")
                            last_p = float(item.get("last", 0.0) or item.get("bid", 0.0) or 0.0)
                            if last_p > 0:
                                a = "BTC" if "BTC" in sym else ("ETH" if "ETH" in sym else None)
                                if a:
                                    vol = float(item.get("volume", 0.0) or 0.0)
                                    record_incoming_spot_tick(a, last_p, source="kraken", volume=vol)
        except Exception as e:
            logger.debug(f"[SpotStreamer] Kraken WS reconnecting: {e}")
            await asyncio.sleep(2.0)


async def _coinbase_ws_stream_worker():
    """Streams live spot ticks via Coinbase Exchange public WebSocket (CF Benchmarks primary constituent)."""
    import websockets
    ws_url = "wss://ws-feed.exchange.coinbase.com"
    sub_msg = {"type": "subscribe", "product_ids": ["BTC-USD", "ETH-USD"], "channels": ["ticker"]}
    while _RUNNING:
        try:
            async with websockets.connect(ws_url, ping_interval=20, ping_timeout=10) as ws:
                await ws.send(json.dumps(sub_msg))
                logger.info("[SpotStreamer] Subscribed to Coinbase real-time BTC/ETH ticker stream.")
                while _RUNNING:
                    msg = await ws.recv()
                    data = json.loads(msg)
                    if data.get("type") == "ticker":
                        pid = data.get("product_id", "")
                        last_p = float(data.get("price", 0.0) or 0.0)
                        if last_p > 0:
                            a = "BTC" if "BTC" in pid else ("ETH" if "ETH" in pid else None)
                            if a:
                                record_incoming_spot_tick(a, last_p, source="coinbase")
                                # Coinbase Exchange ticker `side` is the MAKER order side:
                                # maker="sell" => taker BOUGHT (up-tick); maker="buy" => taker SOLD (down-tick).
                                _cb_maker_side = str(data.get("side", "")).lower()
                                _cb_size = float(data.get("last_size", 0.0) or 0.0)
                                if _cb_maker_side in ("buy", "sell") and _cb_size > 0:
                                    _cb_taker_side = "buy" if _cb_maker_side == "sell" else "sell"
                                    try:
                                        from backend.btc.institutional_15m_alphas import record_live_trade
                                        record_live_trade(a, last_p, _cb_taker_side, _cb_size, source="coinbase")
                                    except Exception:
                                        pass
        except Exception as e:
            logger.debug(f"[SpotStreamer] Coinbase WS reconnecting: {e}")
            await asyncio.sleep(3.0)


async def _bitstamp_ws_stream_worker():
    """Streams live spot ticks via Bitstamp public WebSocket (CF Benchmarks primary constituent)."""
    import websockets
    ws_url = "wss://ws.bitstamp.net"
    while _RUNNING:
        try:
            async with websockets.connect(ws_url, ping_interval=20, ping_timeout=10) as ws:
                for ch in ("live_trades_btcusd", "live_trades_ethusd"):
                    await ws.send(json.dumps({"event": "bts:subscribe", "data": {"channel": ch}}))
                logger.info("[SpotStreamer] Subscribed to Bitstamp real-time BTC/ETH trade stream.")
                while _RUNNING:
                    msg = await ws.recv()
                    data = json.loads(msg)
                    if data.get("event") == "trade":
                        ch = data.get("channel", "")
                        last_p = float((data.get("data") or {}).get("price", 0.0) or 0.0)
                        if last_p > 0:
                            a = "BTC" if "btcusd" in ch else ("ETH" if "ethusd" in ch else None)
                            if a:
                                record_incoming_spot_tick(a, last_p, source="bitstamp")
                                _bs_d = data.get("data") or {}
                                _bs_type = _bs_d.get("type")
                                _bs_amt = float(_bs_d.get("amount", 0.0) or 0.0)
                                if _bs_type in (0, 1) and _bs_amt > 0:
                                    try:
                                        from backend.btc.institutional_15m_alphas import record_live_trade
                                        record_live_trade(a, last_p, "buy" if _bs_type == 0 else "sell", _bs_amt, source="bitstamp")
                                    except Exception:
                                        pass
        except Exception as e:
            logger.debug(f"[SpotStreamer] Bitstamp WS reconnecting: {e}")
            await asyncio.sleep(3.0)


def _poll_rest_fallback():
    """Fallback REST polling ONLY when Kraken WS ticks for BTC are stale (> 1.5s) (S8 & P2-1)."""
    headers = {"User-Agent": "ApexProps-Trader/1.0"}
    while _RUNNING:
        try:
            now_r = time.time()
            with _TICK_LOCK:
                btc_t = _LIVE_SPOT_TICKS.get("BTC")
                eth_t = _LIVE_SPOT_TICKS.get("ETH")
                btc_fresh = bool(btc_t and (now_r - btc_t.get("timestamp", 0.0)) < 1.5)
                eth_fresh = bool(eth_t and (now_r - eth_t.get("timestamp", 0.0)) < 1.5)
            if btc_fresh and eth_fresh:
                time.sleep(1.0)
                continue

            r = _REST_SESSION.get("https://api.kraken.com/0/public/Ticker?pair=XBTUSD,ETHUSD", headers=headers, timeout=2.0)
            if r.status_code == 200:
                res = r.json().get("result", {})
                for k, v in res.items():
                    price = float(v.get("c", [0.0])[0])
                    if price > 0:
                        a = "BTC" if ("XBT" in k or "BTC" in k) else ("ETH" if "ETH" in k else None)
                        if a:
                            with _TICK_LOCK:
                                # Only set if WS tick is older than 1.5s
                                curr = _LIVE_SPOT_TICKS.get(a)
                                if not curr or (time.time() - curr.get("timestamp", 0)) > 1.5:
                                    _LIVE_SPOT_TICKS[a] = {
                                        "asset": a,
                                        "price": price,
                                        "timestamp": time.time(),
                                        "source": "kraken_rest_fallback",
                                    }
                            try:
                                from backend.btc.cf_synthetic_settler import record_spot_sample
                                _sample_px = price
                                if a in ("BTC",):
                                    try:
                                        from backend.btc.prophet_engine import get_synthetic_brti_snapshot
                                        _brti_snap = get_synthetic_brti_snapshot(a, cache_ttl_s=2.5, timeout_s=1.2)
                                        if float(_brti_snap.get("synthetic_brti") or 0.0) > 0.0:
                                            _sample_px = float(_brti_snap["synthetic_brti"])
                                    except Exception:
                                        pass
                                record_spot_sample(a, _sample_px)
                            except Exception:
                                pass
                            try:
                                from backend.engine.latency_arbitrage import LatencyArbitrageSniper
                                LatencyArbitrageSniper.record_spot_tick(a, price, 0.0)
                            except Exception as _sniper_err:
                                logger.debug(f"[SpotStreamer] Latency sniper fallback forwarding error: {_sniper_err}")
        except Exception:
            pass
        time.sleep(1.0)


async def _run_all_constituent_streams():
    await asyncio.gather(
        _kraken_ws_stream_worker(),
        _coinbase_ws_stream_worker(),
        _bitstamp_ws_stream_worker(),
        return_exceptions=True,
    )


def _thread_runner():
    loop = asyncio.new_event_loop()
    asyncio.set_event_loop(loop)
    try:
        loop.run_until_complete(_run_all_constituent_streams())
    finally:
        loop.close()


def start_spot_streamer():
    """Starts the background spot streamer thread and REST fallback."""
    global _STREAMER_THREAD, _RUNNING
    if _RUNNING or (_STREAMER_THREAD and _STREAMER_THREAD.is_alive()):
        return
    _RUNNING = True
    _STREAMER_THREAD = threading.Thread(target=_thread_runner, daemon=True, name="KrakenSpotStreamerThread")
    _STREAMER_THREAD.start()

    rest_t = threading.Thread(target=_poll_rest_fallback, daemon=True, name="KrakenSpotRestThread")
    rest_t.start()
    logger.info("[SpotStreamer] Sub-second Kraken spot streamer launched.")


def stop_spot_streamer():
    """Cleanly stops the background spot streamer threads and resets state."""
    global _STREAMER_THREAD, _RUNNING
    _RUNNING = False
    _STREAMER_THREAD = None
    logger.info("[SpotStreamer] Sub-second Kraken spot streamer stopped.")
