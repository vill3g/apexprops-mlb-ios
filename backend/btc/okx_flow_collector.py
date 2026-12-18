"""Logs OKX perpetual-swap flow data every 5 minutes so that history builds up for ML training.

OKX is reachable from the US and keeps only about two days of this data, so it has to be recorded as it happens.
Columns: ts_ms, asset, long_short_ratio (accounts net long/short), taker_sell, taker_buy (contracts' USD volume),
open_interest, open_interest_volume. Field order follows OKX's rubik endpoints.
"""
import csv
import logging
import os
import threading
import time
from typing import Dict, List, Optional

import requests

logger = logging.getLogger(__name__)

ASSETS = ("BTC", "ETH")
INTERVAL_SEC = 300
BASE = "https://www.okx.com/api/v5/rubik/stat"
DATA_DIR = os.path.join(os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))), "backend", "data")
LOG_PATH = os.path.join(DATA_DIR, "okx_flow_log.csv")
FIELDS = ["ts_ms", "asset", "long_short_ratio", "taker_sell", "taker_buy", "open_interest", "open_interest_volume"]

_lock = threading.Lock()
_thread: Optional[threading.Thread] = None


def _recent(url: str) -> Dict[int, List[str]]:
    """The most recent bars from an endpoint, keyed by their timestamp in ms."""
    try:
        r = requests.get(url, timeout=6)
        if r.status_code != 200:
            return {}
        return {int(row[0]): row for row in (r.json().get("data") or [])[:5]}
    except (requests.RequestException, ValueError) as e:
        logger.debug(f"[OKXFlow] {url[:60]}...: {e}")
        return {}


def _fetch_asset(asset: str) -> Optional[Dict[str, object]]:
    ls = _recent(f"{BASE}/contracts/long-short-account-ratio?ccy={asset}&period=5m")
    taker = _recent(f"{BASE}/taker-volume?ccy={asset}&instType=CONTRACTS&period=5m")
    oi = _recent(f"{BASE}/contracts/open-interest-volume?ccy={asset}&period=5m")
    # The endpoints update at different moments, so take the newest 5-minute bar that all three have.
    common = sorted(set(ls) & set(taker) & set(oi), reverse=True)
    if not common:
        return None
    ts_ms = common[0]
    ls_row, taker_row, oi_row = ls[ts_ms], taker[ts_ms], oi[ts_ms]
    return {
        "ts_ms": ts_ms, "asset": asset,
        "long_short_ratio": float(ls_row[1]),
        "taker_sell": float(taker_row[1]), "taker_buy": float(taker_row[2]),
        "open_interest": float(oi_row[1]), "open_interest_volume": float(oi_row[2]),
    }


def _seen_timestamps() -> set:
    """Tail-read recent timestamps from okx_flow_log.csv (S8: avoids O(N) full-file scan on growing logs)."""
    if not os.path.exists(LOG_PATH):
        return set()
    try:
        size = os.path.getsize(LOG_PATH)
        # For small files (< 256 KB), read normally; for large files, tail-read last 256 KB
        if size <= 262144:
            with open(LOG_PATH, newline="", encoding="utf-8") as f:
                return {(r["ts_ms"], r["asset"]) for r in csv.DictReader(f)}
        with open(LOG_PATH, "rb") as fb:
            fb.seek(max(0, size - 262144))
            chunk = fb.read().decode("utf-8", errors="ignore")
        lines = chunk.splitlines()
        # Drop partial first line if we seeked into the middle of a row
        if lines and not lines[0].startswith("ts_ms,"):
            lines = lines[1:]
        seen = set()
        for row in csv.reader(lines):
            if len(row) >= 2 and row[0] != "ts_ms":
                seen.add((row[0], row[1]))
        return seen
    except Exception:
        with open(LOG_PATH, newline="", encoding="utf-8") as f:
            return {(r["ts_ms"], r["asset"]) for r in csv.DictReader(f)}


def collect_once() -> int:
    """Fetch the latest bar for each asset and append any new ones. Returns the number of rows written."""
    rows = [r for r in (_fetch_asset(a) for a in ASSETS) if r]
    if not rows:
        return 0
    with _lock:
        os.makedirs(DATA_DIR, exist_ok=True)
        seen = _seen_timestamps()
        new = []
        for r in rows:
            key = (str(r["ts_ms"]), r["asset"])
            if key not in seen:
                seen.add(key)  # also dedupes within this batch
                new.append(r)
        if not new:
            return 0
        write_header = not os.path.exists(LOG_PATH)
        with open(LOG_PATH, "a", newline="", encoding="utf-8") as f:
            w = csv.DictWriter(f, fieldnames=FIELDS)
            if write_header:
                w.writeheader()
            for r in new:
                w.writerow(r)
    return len(new)


def _loop() -> None:
    while True:
        try:
            n = collect_once()
            if n:
                logger.info(f"[OKXFlow] logged {n} new 5m bar(s)")
        except Exception as e:  # never let the collector die
            logger.debug(f"[OKXFlow] collect failed: {e}")
        time.sleep(INTERVAL_SEC)


_live_thread: Optional[threading.Thread] = None


def _live_refresh_loop() -> None:
    """Keep BTC live OKX perp cache warm every 5s (BTC-only) so trade execution never blocks on cold HTTP."""
    while True:
        for a in ASSETS:
            try:
                get_live_okx_perp_signal(a)
            except Exception:
                pass
        time.sleep(5.0)


def start_collector() -> None:
    """Start the background logger and live 5s BTC cache warmer once per process."""
    global _thread, _live_thread
    if _thread is None or not _thread.is_alive():
        _thread = threading.Thread(target=_loop, daemon=True, name="OKXFlowCollector")
        _thread.start()
        logger.info("[OKXFlow] Collector started (BTC-only every 5 minutes).")
    if _live_thread is None or not _live_thread.is_alive():
        _live_thread = threading.Thread(target=_live_refresh_loop, daemon=True, name="OKXLiveCacheWarmer")
        _live_thread.start()
        logger.info("[OKXFlow] Live 5s perp cache warmer started (BTC-only).")


# ── Live Perp-to-Spot Lead-Lag & Taker CVD Confirmation Gate ──
from concurrent.futures import ThreadPoolExecutor

_LIVE_CACHE: Dict[str, Dict[str, object]] = {}
_LIVE_CACHE_LOCK = threading.Lock()
_LIVE_TTL_SEC = 8.0
_HTTP_SESSION = requests.Session()
_OKX_FETCH_POOL = ThreadPoolExecutor(max_workers=4, thread_name_prefix="OKXLiveFetch")


def get_live_okx_perp_signal(asset: str, spot_price: float = 0.0) -> Dict[str, object]:
    """
    Fetches live OKX Perpetual Swap last price, contemporaneous OKX USDT spot index
    (P0-10 fix: same-quote/same-timestamp perp-to-spot basis), recent 100-trade taker CVD
    imbalance, and 5m contracts taker buy/sell imbalance in parallel (S8: 15s TTL cache).
    """
    asset_u = str(asset or "BTC").upper()
    inst_id = f"{asset_u}-USDT-SWAP"
    index_id = f"{asset_u}-USDT"
    now = time.time()

    with _LIVE_CACHE_LOCK:
        cached = _LIVE_CACHE.get(asset_u)
        if cached and (now - float(cached.get("fetched_at", 0.0))) < _LIVE_TTL_SEC:
            out = dict(cached)
            # Only recompute basis from external spot_price if OKX contemporaneous index was unavailable
            if float(out.get("index_price", 0.0)) <= 0.0 and spot_price and spot_price > 0 and float(out.get("perp_price", 0.0)) > 0:
                out["basis_bps"] = round((float(out["perp_price"]) - float(spot_price)) / float(spot_price) * 10000.0, 2)
            return out

    def _get_ticker():
        try:
            r = _HTTP_SESSION.get(
                f"https://www.okx.com/api/v5/market/ticker?instId={inst_id}",
                timeout=3.0,
            )
            if r.status_code == 200:
                d = (r.json().get("data") or [{}])[0]
                return float(d.get("last") or 0.0)
        except Exception as e:
            logger.debug(f"[OKXFlow] live ticker error ({asset_u}): {e}")
        return 0.0

    def _get_index():
        try:
            r = _HTTP_SESSION.get(
                f"https://www.okx.com/api/v5/market/index-tickers?instId={index_id}",
                timeout=3.0,
            )
            if r.status_code == 200:
                d = (r.json().get("data") or [{}])[0]
                return float(d.get("idxPx") or 0.0)
        except Exception as e:
            logger.debug(f"[OKXFlow] live index-ticker error ({asset_u}): {e}")
        return 0.0

    def _get_trades():
        try:
            r = _HTTP_SESSION.get(
                f"https://www.okx.com/api/v5/market/trades?instId={inst_id}&limit=100",
                timeout=3.0,
            )
            if r.status_code == 200:
                return r.json().get("data") or []
        except Exception as e:
            logger.debug(f"[OKXFlow] live trades error ({asset_u}): {e}")
        return []

    def _get_taker_5m():
        try:
            r = _HTTP_SESSION.get(
                f"{BASE}/taker-volume?ccy={asset_u}&instType=CONTRACTS&period=5m",
                timeout=3.0,
            )
            if r.status_code == 200:
                rows = r.json().get("data") or []
                if rows:
                    return float(rows[0][1] or 0.0), float(rows[0][2] or 0.0)
        except Exception as e:
            logger.debug(f"[OKXFlow] live 5m taker error ({asset_u}): {e}")
        return 0.0, 0.0

    def _get_oi_deltas():
        try:
            r = _HTTP_SESSION.get(
                f"{BASE}/contracts/open-interest-volume?ccy={asset_u}&period=5m",
                timeout=3.0,
            )
            if r.status_code == 200:
                rows = r.json().get("data") or []
                # rows are newest-first: [ts_ms, oi_usd, vol_usd]
                if len(rows) >= 2:
                    oi_now = float(rows[0][1] or 0.0)
                    oi_5m = float(rows[1][1] or 0.0)
                    oi_15m = float(rows[min(3, len(rows) - 1)][1] or 0.0)
                    d5 = ((oi_now - oi_5m) / oi_5m * 100.0) if oi_5m > 0 else 0.0
                    d15 = ((oi_now - oi_15m) / oi_15m * 100.0) if oi_15m > 0 else 0.0
                    return round(oi_now, 2), round(d5, 4), round(d15, 4)
        except Exception as e:
            logger.debug(f"[OKXFlow] live OI delta error ({asset_u}): {e}")
        return 0.0, 0.0, 0.0

    def _get_liquidations():
        try:
            r = _HTTP_SESSION.get(
                f"https://www.okx.com/api/v5/public/liquidation-orders?instType=SWAP&uly={asset_u}-USDT&state=filled",
                timeout=3.0,
            )
            if r.status_code == 200:
                blocks = r.json().get("data") or []
                cutoff_ms = (time.time() - 300.0) * 1000.0
                long_usd = 0.0
                short_usd = 0.0
                # OKX ETH/BTC swap ctVal is 0.1 ETH or 0.01 BTC (fallback estimate if notional)
                ct_mult = 0.01 if asset_u == "BTC" else 0.1
                for blk in blocks[:10]:
                    for det in (blk.get("details") or []):
                        ts_ms = float(det.get("ts") or det.get("time") or 0.0)
                        if ts_ms < cutoff_ms:
                            continue
                        px = float(det.get("bkPx") or 0.0)
                        sz = float(det.get("sz") or 0.0)
                        usd = px * sz * ct_mult
                        ps = str(det.get("posSide") or "").lower()
                        if ps == "long":
                            long_usd += usd
                        elif ps == "short":
                            short_usd += usd
                return round(long_usd, 2), round(short_usd, 2)
        except Exception as e:
            logger.debug(f"[OKXFlow] live liquidations error ({asset_u}): {e}")
        return 0.0, 0.0

    fut_tick = _OKX_FETCH_POOL.submit(_get_ticker)
    fut_idx = _OKX_FETCH_POOL.submit(_get_index)
    fut_tr = _OKX_FETCH_POOL.submit(_get_trades)
    fut_5m = _OKX_FETCH_POOL.submit(_get_taker_5m)
    fut_oi = _OKX_FETCH_POOL.submit(_get_oi_deltas)
    fut_liq = _OKX_FETCH_POOL.submit(_get_liquidations)

    perp_price = fut_tick.result()
    index_price = fut_idx.result()
    trades_data = fut_tr.result()
    taker_5m_sell, taker_5m_buy = fut_5m.result()
    oi_usd, oi_delta_5m_pct, oi_delta_15m_pct = fut_oi.result()
    liq_long_5m_usd, liq_short_5m_usd = fut_liq.result()

    recent_buy_vol = 0.0
    recent_sell_vol = 0.0
    for tr in trades_data:
        sz = float(tr.get("sz") or 0.0)
        px = float(tr.get("px") or perp_price or 0.0)
        notional = sz * px
        if str(tr.get("side", "")).lower() == "buy":
            recent_buy_vol += notional
        elif str(tr.get("side", "")).lower() == "sell":
            recent_sell_vol += notional

    tot_recent = recent_buy_vol + recent_sell_vol
    recent_cvd_imb = ((recent_buy_vol - recent_sell_vol) / tot_recent) if tot_recent > 0 else 0.0

    tot_5m = taker_5m_buy + taker_5m_sell
    taker_5m_imb = ((taker_5m_buy - taker_5m_sell) / tot_5m) if tot_5m > 0 else 0.0

    basis_bps = 0.0
    basis_ref = index_price if index_price > 0 else (float(spot_price) if (spot_price and spot_price > 0) else 0.0)
    if basis_ref > 0 and perp_price > 0:
        basis_bps = round((perp_price - basis_ref) / basis_ref * 10000.0, 2)

    tot_liq = liq_long_5m_usd + liq_short_5m_usd
    liq_dominant = "BALANCED"
    if liq_short_5m_usd >= max(50000.0, liq_long_5m_usd * 2.0):
        liq_dominant = "SHORT_SQUEEZE"
    elif liq_long_5m_usd >= max(50000.0, liq_short_5m_usd * 2.0):
        liq_dominant = "LONG_FLUSH"

    valid = (perp_price > 0) and (tot_recent > 0 or tot_5m > 0)
    res = {
        "valid": valid,
        "asset": asset_u,
        "fetched_at": time.time(),
        "perp_price": perp_price,
        "index_price": index_price,
        "basis_bps": basis_bps,
        "recent_cvd_imb": round(recent_cvd_imb, 4),
        "taker_5m_imb": round(taker_5m_imb, 4),
        "taker_5m_buy_usd": round(taker_5m_buy, 2),
        "taker_5m_sell_usd": round(taker_5m_sell, 2),
        "oi_usd": oi_usd,
        "oi_delta_5m_pct": oi_delta_5m_pct,
        "oi_delta_15m_pct": oi_delta_15m_pct,
        "liq_long_5m_usd": liq_long_5m_usd,
        "liq_short_5m_usd": liq_short_5m_usd,
        "liq_tot_5m_usd": round(tot_liq, 2),
        "liq_dominant": liq_dominant,
    }
    if valid:
        with _LIVE_CACHE_LOCK:
            _LIVE_CACHE[asset_u] = res
    return res


def evaluate_okx_perp_confirmation(side: str, asset: str, spot_price: float = 0.0) -> Dict[str, object]:
    """
    Evaluates whether live OKX Perpetual Futures orderflow & perp-spot basis
    confirm (or contradict) entering `side` ('YES' or 'NO').
    Fails open if OKX API is temporarily unreachable.
    """
    side_u = str(side or "").upper().strip()
    if side_u not in ("YES", "NO"):
        return {"allowed": True, "code": "SKIP_INVALID_SIDE", "reason": "", "telemetry": {}}

    sig = get_live_okx_perp_signal(asset, spot_price=spot_price)
    if not sig.get("valid"):
        return {"allowed": True, "code": "OKX_UNAVAILABLE_FALLBACK", "reason": "OKX perp feed unavailable (fail-open)", "telemetry": sig}

    cvd_imb = float(sig["recent_cvd_imb"])
    t5m_imb = float(sig["taker_5m_imb"])
    basis_bps = float(sig["basis_bps"])
    summary = f"OKX Perp CVD={cvd_imb*100:+.1f}%, 5m Taker={t5m_imb*100:+.1f}%, Basis={basis_bps:+.1f}bps"

    if side_u == "YES":
        # 1. Sustained 5m institutional perp selling wall (empirical audit: YES with 5m Taker < 0 = 47.1% WR / -$211.96 vs > 0 = 74.5% WR / +$475.06)
        if t5m_imb <= -0.05:
            return {
                "allowed": False,
                "code": "OPPOSING_5M_TAKER_WALL",
                "reason": f"OKX Perp Veto on YES: Net 5m institutional perp selling ({summary}) — distribution trap.",
                "telemetry": sig,
            }
        # 2. Combined short-term CVD + 5m taker selling
        if cvd_imb <= -0.18 and t5m_imb <= -0.08:
            return {
                "allowed": False,
                "code": "OPPOSING_PERP_CVD_TRAP",
                "reason": f"OKX Perp Veto on YES: Strong perp selling ({summary}) — fakeout/distribution trap.",
                "telemetry": sig,
            }
        # 3. Deep perp-to-spot discount without strong 5m taker buying
        if basis_bps <= -8.0 and (cvd_imb <= -0.10 or t5m_imb <= 0.02):
            return {
                "allowed": False,
                "code": "PERP_BASIS_DISCOUNT_BEARISH",
                "reason": f"OKX Perp Veto on YES: Deep perp discount without 5m perp buying ({summary}).",
                "telemetry": sig,
            }
        # 4. Extreme short-term perp CVD distribution combined with negative basis (even if 5m taker is flat)
        if cvd_imb <= -0.60 and basis_bps <= -4.0:
            return {
                "allowed": False,
                "code": "EXTREME_PERP_CVD_DISTRIBUTION",
                "reason": f"OKX Perp Veto on YES: Extreme perp selling + negative basis ({summary}) — distribution trap.",
                "telemetry": sig,
            }
    elif side_u == "NO":
        # 1. Sustained 5m institutional perp buying wall (symmetric)
        if t5m_imb >= 0.22 or (t5m_imb >= 0.15 and basis_bps >= 3.0):
            return {
                "allowed": False,
                "code": "OPPOSING_5M_TAKER_WALL",
                "reason": f"OKX Perp Veto on NO: Heavy 5m institutional perp buying ({summary}) — short squeeze trap.",
                "telemetry": sig,
            }
        # 2. Combined short-term CVD + 5m taker buying
        if cvd_imb >= 0.18 and t5m_imb >= 0.08:
            return {
                "allowed": False,
                "code": "OPPOSING_PERP_CVD_TRAP",
                "reason": f"OKX Perp Veto on NO: Strong perp buying ({summary}) — squeeze/breakout trap.",
                "telemetry": sig,
            }
        # 3. Steep perp-to-spot premium without strong 5m taker selling
        if basis_bps >= 8.0 and (cvd_imb >= 0.10 or t5m_imb >= -0.02):
            return {
                "allowed": False,
                "code": "PERP_BASIS_PREMIUM_BULLISH",
                "reason": f"OKX Perp Veto on NO: Strong perp premium without 5m perp selling ({summary}).",
                "telemetry": sig,
            }
        # 4. Extreme short-term perp CVD accumulation combined with positive basis (even if 5m taker is flat)
        if cvd_imb >= 0.60 and basis_bps >= 4.0:
            return {
                "allowed": False,
                "code": "EXTREME_PERP_CVD_ACCUMULATION",
                "reason": f"OKX Perp Veto on NO: Extreme perp buying + positive basis ({summary}) — squeeze trap.",
                "telemetry": sig,
            }

    return {
        "allowed": True,
        "code": "OKX_PERP_CONFIRMED",
        "reason": f"OKX Perp Flow aligned for {side_u} ({summary})",
        "telemetry": sig,
    }


def compute_kalshi_book_imbalance(
    yes_bid: float,
    yes_ask: float,
    no_bid: float,
    no_ask: float,
    side: str,
) -> Dict[str, float]:
    """
    Measure Kalshi touch spread tightness and directional book skew (-1.0 to +1.0).
    Positive skew means the chosen side's bid is tight/supported while the opposing spread is wide.
    """
    side_u = str(side or "").upper()
    yes_spread = max(0.0, float(yes_ask or 0.0) - float(yes_bid or 0.0))
    no_spread = max(0.0, float(no_ask or 0.0) - float(no_bid or 0.0))
    if side_u == "YES":
        raw_skew = no_spread - yes_spread
    elif side_u == "NO":
        raw_skew = yes_spread - no_spread
    else:
        raw_skew = 0.0
    book_skew = round(max(-1.0, min(1.0, raw_skew * 10.0)), 3)
    return {
        "book_skew": book_skew,
        "yes_spread": round(yes_spread, 4),
        "no_spread": round(no_spread, 4),
    }
