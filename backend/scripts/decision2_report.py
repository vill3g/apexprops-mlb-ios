"""
Gemini Decision 2 performance report (audit 2026-12-18).

Joins every Decision 2 call (backend/data/gemini_decision_calls.jsonl) to how the contract
actually settled (market_results.json + the 15m history recorders) and reports, per segment:
win rate, average price paid, profit per contract after Kalshi's taker fee, a bootstrap 95%
range for that profit, and Brier score of the model vs the market's own price.

This scores the DECISION, one per contract (the first YES/NO call), at the ask the model saw.
It is not the account P&L: trades outside the entry corridor are never placed, and real fills
can differ from the quoted ask.

Run from the project root:
    .venv\\Scripts\\python.exe backend\\scripts\\decision2_report.py
    .venv\\Scripts\\python.exe backend\\scripts\\decision2_report.py --since 2026-12-18
"""
import argparse
import datetime as dt
import json
import math
import os
import random

DATA = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "data")
CORRIDOR = (0.45, 0.68)
MIN_EV_CENTS = 3.0


def _fee(p: float) -> float:
    return math.ceil(0.07 * p * (1 - p) * 100) / 100


def _results() -> dict:
    res = {}
    try:
        res.update(json.load(open(os.path.join(DATA, "market_results.json"), encoding="utf-8")))
    except Exception:
        pass
    for f in ("kalshi_btc15m_history.jsonl", "kalshi_eth15m_history.jsonl"):
        try:
            for line in open(os.path.join(DATA, f), encoding="utf-8"):
                try:
                    r = json.loads(line)
                    if str(r.get("result", "")).upper() in ("YES", "NO"):
                        res.setdefault(r["ticker"], str(r["result"]).upper())
                except Exception:
                    continue
        except FileNotFoundError:
            pass
    return {k: str(v).upper() for k, v in res.items()}


def _rows(since: float) -> list:
    calls = []
    for line in open(os.path.join(DATA, "gemini_decision_calls.jsonl"), encoding="utf-8"):
        try:
            calls.append(json.loads(line))
        except Exception:
            continue
    first = {}
    for c in sorted(calls, key=lambda c: c.get("ts", 0)):
        if c.get("ts", 0) >= since and c.get("direction") in ("YES", "NO") and c.get("ticker") not in first:
            first[c["ticker"]] = c
    res = _results()
    rows = []
    for t, c in first.items():
        out = res.get(t)
        d = c["direction"]
        p = c.get("yes_ask") if d == "YES" else c.get("no_ask")
        if out not in ("YES", "NO") or not p or not 0 < p < 1:
            continue
        y = 1.0 if out == "YES" else 0.0
        ya, na = c.get("yes_ask") or 0, c.get("no_ask") or 0
        mkt = (ya + (1 - na)) / 2 if ya and na else (ya or 0.5)
        rows.append({
            "asset": c.get("asset"), "price": p, "win": out == d,
            "pnl": (1 - p if out == d else -p) - _fee(p),
            "ev": float(c.get("ev_cents") or 0), "vision": bool(c.get("vision")),
            "corr": CORRIDOR[0] <= p <= CORRIDOR[1],
            "bm": (float(c.get("p_yes", 0.5)) - y) ** 2, "bk": (mkt - y) ** 2, "ts": c["ts"],
        })
    return rows


def _ci(x, b=4000):
    rnd = random.Random(7)
    m = sorted(sum(rnd.choice(x) for _ in x) / len(x) for _ in range(b))
    return m[int(0.025 * b)] * 100, m[int(0.975 * b)] * 100


def _line(name, rows):
    n = len(rows)
    if n == 0:
        return f"{name:34s} n=  0"
    pnl = [r["pnl"] for r in rows]
    mean = sum(pnl) / n * 100
    rng = ""
    if n >= 10:
        lo, hi = _ci(pnl)
        verdict = "NEGATIVE" if hi < 0 else "POSITIVE" if lo > 0 else "not distinguishable from 0"
        rng = f"  95% {lo:+5.1f}..{hi:+5.1f}c  {verdict}"
    return (f"{name:34s} n={n:3d}  win={sum(r['win'] for r in rows)/n:5.1%}  "
            f"price={sum(r['price'] for r in rows)/n:.2f}  pnl={mean:+5.1f}c/contract{rng}  "
            f"brier model={sum(r['bm'] for r in rows)/n:.3f} market={sum(r['bk'] for r in rows)/n:.3f}")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--since", help="YYYY-MM-DD (UTC) to only score calls on/after this date")
    a = ap.parse_args()
    since = dt.datetime.strptime(a.since, "%Y-%m-%d").replace(tzinfo=dt.timezone.utc).timestamp() if a.since else 0
    rows = _rows(since)
    if not rows:
        print("No settled Decision 2 calls in range.")
        return
    f = lambda t: dt.datetime.fromtimestamp(t, dt.timezone.utc).strftime("%Y-%m-%d %H:%M")
    print(f"Settled Decision 2 calls: {len(rows)}  ({f(min(r['ts'] for r in rows))} -> {f(max(r['ts'] for r in rows))} UTC)")
    print("Brier: lower is better; a model below the market's score knows something the price doesn't.\n")
    segs = [
        ("ALL", lambda r: True),
        ("  BTC", lambda r: r["asset"] == "BTC"),
        ("  ETH", lambda r: r["asset"] == "ETH"),
        ("Tradable (in corridor)", lambda r: r["corr"]),
        ("  +EV pick, in corridor", lambda r: r["corr"] and r["ev"] >= MIN_EV_CENTS),
        ("  forced (no-PASS), in corridor", lambda r: r["corr"] and r["ev"] < MIN_EV_CENTS),
        ("Vision ON", lambda r: r["vision"]),
        ("Vision OFF", lambda r: not r["vision"]),
        ("Vision ON, in corridor", lambda r: r["vision"] and r["corr"]),
        ("Vision OFF, in corridor", lambda r: not r["vision"] and r["corr"]),
    ]
    for name, sel in segs:
        print(_line(name, [r for r in rows if sel(r)]))
    von = [r["ts"] for r in rows if r["vision"]]
    voff = [r["ts"] for r in rows if not r["vision"]]
    if von and voff and min(von) > max(voff):
        print("\nNote: every vision-ON call is later than every vision-OFF call, so the vision comparison"
              " is confounded with time. Use --since <vision start date> for a fair read later.")


if __name__ == "__main__":
    main()
