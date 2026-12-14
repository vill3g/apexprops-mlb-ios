"""Download settled Kalshi 15m market history + first 4m candlesticks (resumable JSONL).

Usage:
    python training/qwen32b_qlora/fetch_kalshi_history.py --series KXETH15M --out backend/data/kalshi_eth15m_history.jsonl
"""

from __future__ import annotations

import argparse
import datetime
import json
import os
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from concurrent.futures import ThreadPoolExecutor, as_completed

KALSHI = "https://api.elections.kalshi.com/trade-api/v2"


def _get(url: str, tries: int = 8):
    for i in range(tries):
        try:
            req = urllib.request.Request(
                url,
                headers={"Accept": "application/json", "User-Agent": "kalshi-ai-trader"},
            )
            with urllib.request.urlopen(req, timeout=30) as r:
                return json.load(r)
        except urllib.error.HTTPError as e:
            if e.code == 404:
                return None
            if e.code == 429 or e.code >= 500:
                time.sleep(min(30, 1.5 * (i + 1)))
                continue
            raise
        except Exception:
            time.sleep(2 * (i + 1))
    raise RuntimeError(f"GET failed: {url}")


def _iso(s: str) -> int:
    return int(datetime.datetime.fromisoformat(s.replace("Z", "+00:00")).timestamp())


def _list_markets(series: str, path: str, extra: dict) -> list:
    out, cursor = [], None
    while True:
        params = dict(series_ticker=series, limit=1000, **extra)
        if cursor:
            params["cursor"] = cursor
        d = _get(f"{KALSHI}{path}?{urllib.parse.urlencode(params)}") or {}
        ms = d.get("markets", [])
        out += ms
        cursor = d.get("cursor")
        if not cursor or not ms:
            return out


def download_series(series: str, out_path: str, workers: int = 8, days: int = 0) -> None:
    os.makedirs(os.path.dirname(os.path.abspath(out_path)), exist_ok=True)
    done = set()
    if os.path.exists(out_path):
        with open(out_path, encoding="utf-8") as f:
            for line in f:
                try:
                    done.add(json.loads(line)["ticker"])
                except (ValueError, KeyError):
                    pass

    cutoff_ts = (time.time() - days * 86400) if days > 0 else 0
    hist_markets = [
        m for m in _list_markets(series, "/historical/markets", {})
        if m["ticker"] not in done and m.get("result") in ("yes", "no")
        and _iso(m["open_time"]) >= cutoff_ts
    ]
    recent_markets = [
        m for m in _list_markets(series, "/markets", {"status": "settled"})
        if m["ticker"] not in done and m.get("result") in ("yes", "no")
        and _iso(m["open_time"]) >= cutoff_ts
    ]
    print(f"[{series}] {len(done)} cached, {len(recent_markets)} recent + {len(hist_markets)} historical to download", flush=True)
    if not recent_markets and not hist_markets:
        return

    def num(x):
        try:
            return float(x)
        except (TypeError, ValueError):
            return None

    def pick(d, k):
        return None if d is None else num(d.get(k, d.get(k + "_dollars")))

    def to_cs(candles, o):
        return [
            {
                "off": c["end_period_ts"] - o,
                "ask": pick(c.get("yes_ask"), "close"),
                "bid": pick(c.get("yes_bid"), "close"),
            }
            for c in candles
            if o <= c.get("end_period_ts", 0) <= o + 240
        ]

    lock = threading.Lock()
    with open(out_path, "a", encoding="utf-8") as out:
        # 1. Batch-fetch recent /markets candlesticks (up to 15 tickers & <=4h span per call)
        if recent_markets:
            recent_markets.sort(key=lambda m: _iso(m["open_time"]))
            batches, cur = [], []
            for m in recent_markets:
                o = _iso(m["open_time"])
                if cur and (len(cur) >= 15 or o - _iso(cur[0]["open_time"]) > 14400):
                    batches.append(cur)
                    cur = []
                cur.append(m)
            if cur:
                batches.append(cur)
            t_b = time.time()
            for bi, batch in enumerate(batches, 1):
                opens = {m["ticker"]: _iso(m["open_time"]) for m in batch}
                q = urllib.parse.urlencode({
                    "market_tickers": ",".join(opens.keys()),
                    "start_ts": min(opens.values()),
                    "end_ts": max(opens.values()) + 240,
                    "period_interval": 1,
                })
                try:
                    d = _get(f"{KALSHI}/markets/candlesticks?{q}") or {}
                    by_tk = {mk.get("market_ticker"): mk.get("candlesticks", []) for mk in d.get("markets", [])}
                except urllib.error.HTTPError:
                    by_tk = {}
                    for m in batch:
                        tk = m["ticker"]
                        o = opens[tk]
                        sq = urllib.parse.urlencode({"start_ts": o, "end_ts": o + 240, "period_interval": 1})
                        sd = _get(f"{KALSHI}/series/{series}/markets/{tk}/candlesticks?{sq}") or {}
                        by_tk[tk] = sd.get("candlesticks", [])
                with lock:
                    for m in batch:
                        tk = m["ticker"]
                        rec = {
                            "ticker": tk,
                            "open_ts": opens[tk],
                            "strike": m.get("floor_strike"),
                            "result": m.get("result"),
                            "c": to_cs(by_tk.get(tk, []), opens[tk]),
                        }
                        out.write(json.dumps(rec) + "\n")
                    out.flush()
                if bi % 20 == 0 or bi == len(batches):
                    print(f"[{series}] batch {bi}/{len(batches)} ({time.time() - t_b:.0f}s)", flush=True)

        # 2. Per-ticker fetch for /historical/markets
        if hist_markets:
            def work(m):
                o = _iso(m["open_time"])
                q = urllib.parse.urlencode({"start_ts": o, "end_ts": o + 240, "period_interval": 1})
                d = _get(f"{KALSHI}/historical/markets/{m['ticker']}/candlesticks?{q}") or {}
                rec = {
                    "ticker": m["ticker"],
                    "open_ts": o,
                    "strike": m.get("floor_strike"),
                    "result": m.get("result"),
                    "c": to_cs(d.get("candlesticks", []), o),
                }
                with lock:
                    out.write(json.dumps(rec) + "\n")
                    out.flush()

            t0 = time.time()
            with ThreadPoolExecutor(workers) as ex:
                for n, fu in enumerate(as_completed([ex.submit(work, m) for m in hist_markets]), 1):
                    if fu.exception():
                        print(f"[{series}] error:", fu.exception(), flush=True)
                    if n % 2000 == 0 or n == len(hist_markets):
                        print(f"[{series}] {n}/{len(hist_markets)} ({time.time() - t0:.0f}s)", flush=True)


if __name__ == "__main__":
    p = argparse.ArgumentParser()
    p.add_argument("--series", required=True)
    p.add_argument("--out", required=True)
    p.add_argument("--workers", type=int, default=8)
    p.add_argument("--days", type=int, default=0)
    args = p.parse_args()
    download_series(args.series, args.out, workers=args.workers, days=args.days)
