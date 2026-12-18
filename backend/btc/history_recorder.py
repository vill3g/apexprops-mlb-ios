"""
Kalshi 15-minute contract history recorder (Dec 16).

Keeps backend/data/kalshi_btc15m_history.jsonl and kalshi_eth15m_history.jsonl current so settlement
audits and pattern research always have fresh data. BTC recording had stopped on Oct 2 because the file
was only filled by a one-off training script.

Every RUN_EVERY_S it asks Kalshi's public API for settled KXBTC15M / KXETH15M markets that are not in the
file yet (catching up any gap first) and appends one line per market:
  ticker, open_ts, close_ts, strike, exp_value, result,
  c: per-minute YES quotes for the whole window [{off, ask, bid, ask_lo, bid_hi, vol}]
Public endpoints only - no API key is used.
"""
import json
import logging
import os
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime

logger = logging.getLogger(__name__)

KALSHI = "https://api.elections.kalshi.com/trade-api/v2"
DATA_DIR = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "data")
SERIES = {"KXBTC15M": "kalshi_btc15m_history.jsonl", "KXETH15M": "kalshi_eth15m_history.jsonl"}
RUN_EVERY_S = int(os.getenv("HISTORY_RECORDER_EVERY_S", "600"))
REQ_GAP_S = 0.25  # stay well under public rate limits
_started = False


def _get(url, tries=6):
    for i in range(tries):
        try:
            req = urllib.request.Request(url, headers={"Accept": "application/json", "User-Agent": "kalshi-ai-trader-recorder"})
            with urllib.request.urlopen(req, timeout=20) as r:
                return json.load(r)
        except urllib.error.HTTPError as e:
            if e.code == 404:
                return None
            if e.code == 429 or e.code >= 500:
                time.sleep(min(30, 2 * (i + 1)))
                continue
            return None
        except Exception:
            time.sleep(2 * (i + 1))
    return None


def _iso(s):
    try:
        return int(datetime.fromisoformat(str(s).replace("Z", "+00:00")).timestamp())
    except Exception:
        return None


def _num(x):
    try:
        return float(x)
    except (TypeError, ValueError):
        return None


def _pick(d, k):
    if not isinstance(d, dict):
        return None
    v = d.get(k + "_dollars", d.get(k))
    v = _num(v)
    if v is not None and v > 1.0:
        v = round(v / 100.0, 4)
    return v


def _known(path):
    seen, last_close = set(), 0
    if os.path.exists(path):
        with open(path, encoding="utf-8") as f:
            for line in f:
                try:
                    r = json.loads(line)
                except ValueError:
                    continue
                seen.add(r.get("ticker"))
                last_close = max(last_close, int(r.get("close_ts") or (int(r.get("open_ts") or 0) + 900)))
    return seen, last_close


def _list_settled(series, min_close_ts):
    out = []
    for path in ("/historical/markets", "/markets"):
        cursor = None
        for _ in range(200):
            params = {"series_ticker": series, "limit": 1000}
            if path == "/markets":
                params["status"] = "settled"
            if min_close_ts:
                params["min_close_ts"] = int(min_close_ts)
            if cursor:
                params["cursor"] = cursor
            d = _get(f"{KALSHI}{path}?{urllib.parse.urlencode(params)}") or {}
            ms = d.get("markets") or []
            out += ms
            cursor = d.get("cursor")
            time.sleep(REQ_GAP_S)
            if not cursor or not ms:
                break
    return out


def _record_market(series, m):
    o, c = _iso(m.get("open_time")), _iso(m.get("close_time"))
    if not o:
        return None
    q = urllib.parse.urlencode({"start_ts": o, "end_ts": (c or o + 900), "period_interval": 1})
    d = None
    for path in (f"/series/{series}/markets/{m['ticker']}/candlesticks", f"/historical/markets/{m['ticker']}/candlesticks"):
        d = _get(f"{KALSHI}{path}?{q}")
        time.sleep(REQ_GAP_S)
        if d and d.get("candlesticks"):
            break
    cs = []
    for k in (d or {}).get("candlesticks", []) or []:
        ya, yb = k.get("yes_ask") or {}, k.get("yes_bid") or {}
        cs.append({"off": int(k.get("end_period_ts", o)) - o,
                   "ask": _pick(ya, "close"), "bid": _pick(yb, "close"),
                   "ask_lo": _pick(ya, "low"), "bid_hi": _pick(yb, "high"),
                   "vol": _num(k.get("volume_fp", k.get("volume")))})
    return {"ticker": m["ticker"], "open_ts": o, "close_ts": c, "strike": _num(m.get("floor_strike")),
            "exp_value": m.get("expiration_value"), "result": m.get("result"), "c": cs}


def run_once():
    added = {}
    for series, fname in SERIES.items():
        path = os.path.join(DATA_DIR, fname)
        seen, last_close = _known(path)
        markets = _list_settled(series, last_close - 3600 if last_close else None)
        todo = sorted({m["ticker"]: m for m in markets if m.get("ticker") not in seen and m.get("result") in ("yes", "no")}.values(),
                      key=lambda m: m.get("open_time") or "")
        n = 0
        with open(path, "a", encoding="utf-8") as out:
            for m in todo:
                rec = _record_market(series, m)
                if rec:
                    out.write(json.dumps(rec) + "\n")
                    out.flush()
                    n += 1
        added[series] = n
    logger.info(f"[HistoryRecorder] appended {added}")
    return added


def _loop():
    time.sleep(30)
    while True:
        try:
            run_once()
        except Exception as e:
            logger.warning(f"[HistoryRecorder] pass failed: {e}")
        time.sleep(RUN_EVERY_S)


def start_recorder():
    global _started
    if _started or os.getenv("HISTORY_RECORDER", "1").strip().lower() in ("0", "false", "no", "off"):
        return
    _started = True
    threading.Thread(target=_loop, daemon=True, name="KalshiHistoryRecorder").start()
    logger.info("[HistoryRecorder] started (BTC + ETH 15m settlement history)")
