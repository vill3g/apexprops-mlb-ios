"""
Crypto 15-minute price recorder (audit Dec 14 2026).

Once a second, for BTC, saves the live Kalshi 15-minute contract's bid/ask together
with the live spot price, for the WHOLE interval. The existing history only covers each
market's first 4 minutes, which is not enough to test a fair-value model or a scalp rule.
Recording only: it never trades and never blocks anything.

Files: backend/data/recordings/YYYY-MM-DD/<ASSET>_<HH>.jsonl.gz (ET hours), one JSON row per
second per asset:
    {"t": epoch, "tk": ticker, "k": strike, "close": close epoch,
     "yb": yes_bid, "ya": yes_ask, "nb": no_bid, "na": no_ask, "s": spot, "sa": spot_age_s}
Rows are buffered and appended as one gzip block per minute (~5 MB per asset per day).
Days older than RETENTION_DAYS are deleted. Set PRICE_RECORDER=0 in .env to turn it off.
"""
import gzip
import json
import logging
import os
import shutil
import threading
import time
from datetime import datetime, timedelta
from typing import Any, Dict, List, Optional
from zoneinfo import ZoneInfo

logger = logging.getLogger(__name__)

ASSETS = ("BTC",)
SAMPLE_SECONDS = 1.0
FLUSH_SECONDS = 60.0
RETENTION_DAYS = 60
_ET = ZoneInfo("America/New_York")
_STARTED = False


def _root() -> str:
    from backend.database.models import DATA_DIR
    return os.path.join(os.path.abspath(DATA_DIR), "recordings")


def _num(v) -> Optional[float]:
    try:
        x = float(v)
        if x != x:
            return None
        return round(x / 100.0, 4) if x > 1.0 else round(x, 4)
    except (TypeError, ValueError):
        return None


def _close_epoch(m: Dict[str, Any]) -> Optional[float]:
    for k in ("close_time", "expiration_time", "expected_expiration_time"):
        v = m.get(k)
        if not v:
            continue
        try:
            return datetime.fromisoformat(str(v).replace("Z", "+00:00")).timestamp()
        except ValueError:
            try:
                return float(v)
            except (TypeError, ValueError):
                continue
    return None


_REST = None
_REST_PRODUCTS = {"BTC": "BTC-USD"}


def _rest_spot(asset: str) -> Optional[float]:
    """Spot from Coinbase's public ticker, used only when the app's spot streamer has no tick
    for this asset (it streams BTC only). Recording-only: never feeds trading."""
    global _REST
    prod = _REST_PRODUCTS.get(asset)
    if not prod:
        return None
    try:
        import requests
        if _REST is None:
            _REST = requests.Session()
        r = _REST.get(f"https://api.exchange.coinbase.com/products/{prod}/ticker",
                      headers={"User-Agent": "KalshiAITrader-PriceRecorder/1.0"}, timeout=0.8)
        if r.status_code == 200:
            px = float(r.json().get("price") or 0.0)
            return px if px > 0 else None
    except Exception:
        return None
    return None


def _sample(asset: str) -> Optional[Dict[str, Any]]:
    from backend.btc.kalshi_trader import kalshi_trader
    from backend.btc.spot_streamer import get_live_spot_tick
    m = kalshi_trader.get_active_15m_market(series_ticker=f"KX{asset}15M", allow_synthetic=False,
                                            min_seconds_left=0)
    tick = get_live_spot_tick(asset) or {}
    if not m and not tick:
        return None
    now = time.time()
    row = {"t": round(now, 2)}
    if m and m.get("is_synthetic"):
        m = None
    if m:
        row.update(tk=m.get("ticker"), k=m.get("strike_price") or m.get("floor_strike"), close=_close_epoch(m),
                   yb=_num(m.get("yes_bid")), ya=_num(m.get("yes_ask")),
                   nb=_num(m.get("no_bid")), na=_num(m.get("no_ask")))
    if tick.get("price"):
        row["s"] = round(float(tick["price"]), 2)
        row["sa"] = round(now - float(tick.get("timestamp") or now), 2)
    else:
        px = _rest_spot(asset)
        if px:
            row["s"] = round(px, 2)
            row["sa"] = round(time.time() - now, 2)
            row["src"] = "cb_rest"
    return row


def _flush(buffers: Dict[str, List[str]]) -> None:
    now_et = datetime.now(_ET)
    day_dir = os.path.join(_root(), now_et.strftime("%Y-%m-%d"))
    os.makedirs(day_dir, exist_ok=True)
    for asset, lines in buffers.items():
        if not lines:
            continue
        path = os.path.join(day_dir, f"{asset}_{now_et.strftime('%H')}.jsonl.gz")
        with gzip.open(path, "at", encoding="utf-8") as f:
            f.write("\n".join(lines) + "\n")
        lines.clear()


def _prune() -> None:
    cutoff = (datetime.now(_ET) - timedelta(days=RETENTION_DAYS)).strftime("%Y-%m-%d")
    root = _root()
    try:
        for name in os.listdir(root):
            if len(name) == 10 and name < cutoff and os.path.isdir(os.path.join(root, name)):
                shutil.rmtree(os.path.join(root, name), ignore_errors=True)
    except OSError:
        pass


def _loop() -> None:
    buffers: Dict[str, List[str]] = {a: [] for a in ASSETS}
    last_flush = time.time()
    last_err_log = 0.0
    last_prune = 0.0
    while True:
        started = time.time()
        for a in ASSETS:
            try:
                row = _sample(a)
                if row:
                    buffers[a].append(json.dumps(row, separators=(",", ":")))
            except Exception as e:
                if started - last_err_log > 300:
                    last_err_log = started
                    logger.warning(f"[PriceRecorder] sample failed for {a}: {e}")
        if started - last_flush >= FLUSH_SECONDS:
            try:
                _flush(buffers)
            except Exception as e:
                logger.warning(f"[PriceRecorder] flush failed: {e}")
                for v in buffers.values():
                    if len(v) > 3600:  # never grow without bound if the disk is unavailable
                        del v[:-3600]
            last_flush = started
        if started - last_prune > 6 * 3600:
            _prune()
            last_prune = started
        time.sleep(max(0.05, SAMPLE_SECONDS - (time.time() - started)))


def start_price_recorder() -> None:
    global _STARTED
    if _STARTED or os.environ.get("PRICE_RECORDER", "1").strip() == "0":
        return
    _STARTED = True
    threading.Thread(target=_loop, daemon=True, name="PriceRecorder").start()
    logger.info("[PriceRecorder] Recording BTC 15m quotes + spot every second to data/recordings/")


def load_day(day: str, asset: str = "BTC") -> List[Dict[str, Any]]:
    """Read back one day's rows for analysis (day = 'YYYY-MM-DD')."""
    out: List[Dict[str, Any]] = []
    d = os.path.join(_root(), day)
    if not os.path.isdir(d):
        return out
    for name in sorted(os.listdir(d)):
        if name.startswith(f"{asset}_") and name.endswith(".jsonl.gz"):
            with gzip.open(os.path.join(d, name), "rt", encoding="utf-8") as f:
                for line in f:
                    line = line.strip()
                    if line:
                        try:
                            out.append(json.loads(line))
                        except ValueError:
                            continue
    return out
