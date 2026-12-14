"""
EIT Settled-Trade Replay & Calibration Report.

Uses every SETTLED crypto 15M trade in users.db (exit_reason == SETTLEMENT, so the
outcome is the true binary result, not a manual/stop exit) to answer:
  1. Win rate + P&L per Singularity tier / signal / asset / entry-price band
  2. Is stated confidence calibrated?  (reliability table)
  3. EV after fees per bucket (is the edge real at the price paid?)
Then fits an isotonic calibrator (confidence -> true win prob) and saves it to
backend/data/model_cache/eit_calibrator.json for the live engine to use.

Usage: python scripts/eit_replay_calibration.py [--user 7] [--all-users]
"""
import argparse
import json
import math
import os
import re
import sqlite3
from collections import defaultdict

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DB = os.path.join(ROOT, "backend", "data", "users.db")
OUT_JSON = os.path.join(ROOT, "backend", "data", "model_cache", "eit_calibrator.json")
OUT_MD = os.path.join(ROOT, "reports", "eit_replay_calibration.md")

FEE_RATE = 0.07  # Kalshi taker fee ~ 0.07 * p * (1-p) per contract


def kalshi_fee(p):
    return math.ceil(FEE_RATE * p * (1 - p) * 100) / 100.0


def parse_tier(cats_raw, src):
    try:
        cats = json.loads(cats_raw) if cats_raw else []
    except Exception:
        cats = []
    blob = " ".join(str(c) for c in cats) if isinstance(cats, list) else str(cats)
    m = re.search(r"singularity-tier(\d)", blob) or re.search(r"\[Singularity Tier (\d)", blob)
    if m:
        return f"T{m.group(1)}"
    if "7-Factor Confluence Flip" in blob:
        return "7F_FLIP"
    return (src or "UNKNOWN").upper()


def parse_conf(ml_raw, raw_json):
    for raw in (ml_raw, raw_json):
        try:
            d = json.loads(raw) if raw else {}
            for k in ("confidence", "probability_percent"):
                if d.get(k) is not None:
                    v = float(d[k])
                    return v / 100.0 if v > 1 else v
        except Exception:
            pass
    return None


def price_band(p):
    if p < 0.45:
        return "<45c"
    if p < 0.52:
        return "45-51c"
    if p < 0.60:
        return "52-59c"
    return "60c+"


def isotonic(xs, ys):
    """Pool-adjacent-violators. Returns list of (x_upper, y) blocks."""
    grouped = defaultdict(list)
    for x, y in zip(xs, ys):
        grouped[round(x, 4)].append(y)
    blocks = [[x, sum(v) / len(v), len(v)] for x, v in sorted(grouped.items())]  # x_max, mean_y, weight
    i = 0
    while i < len(blocks) - 1:
        if blocks[i][1] > blocks[i + 1][1]:
            a, b = blocks[i], blocks[i + 1]
            w = a[2] + b[2]
            blocks[i] = [b[0], (a[1] * a[2] + b[1] * b[2]) / w, w]
            del blocks[i + 1]
            i = max(i - 1, 0)
        else:
            i += 1
    return [(round(b[0], 4), round(b[1], 4), b[2]) for b in blocks]


def summarize(rows):
    n = len(rows)
    w = sum(r["win"] for r in rows)
    pnl = sum(r["pnl"] for r in rows)
    avg_p = sum(r["price"] for r in rows) / n if n else 0
    ev_per = sum(r["win"] - r["price"] - kalshi_fee(r["price"]) for r in rows) / n if n else 0
    return n, w, (w / n * 100 if n else 0), pnl, avg_p, ev_per


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--user", type=int, default=7)
    ap.add_argument("--all-users", action="store_true")
    args = ap.parse_args()

    conn = sqlite3.connect(DB)
    q = """SELECT user_id, ticker, side, entry_price, pnl, exit_reason, signal_source,
                  catalysts, ml_reasoning, raw_json, timestamp
           FROM trades
           WHERE status IN ('CLOSED','SETTLED') AND exit_reason = 'SETTLEMENT'
             AND (ticker LIKE 'KXBTC15M%' OR ticker LIKE 'KXETH15M%' OR ticker LIKE 'KXSOL15M%')"""
    params = ()
    if not args.all_users:
        q += " AND user_id = ?"
        params = (args.user,)
    raw = conn.execute(q, params).fetchall()

    rows = []
    for (uid, tk, side, ep, pnl, er, src, cats, ml, rj, ts) in raw:
        try:
            price = float(ep or 0)
        except Exception:
            continue
        if not (0.01 <= price <= 0.99) or pnl is None:
            continue
        rows.append({
            "asset": tk[2:5],
            "side": str(side).upper(),
            "price": price,
            "pnl": float(pnl),
            "win": 1 if float(pnl) > 0 else 0,
            "tier": parse_tier(cats, src),
            "conf": parse_conf(ml, rj),
            "band": price_band(price),
        })

    lines = [f"# EIT Settled-Trade Replay & Calibration",
             f"Scope: {'all users' if args.all_users else f'user {args.user}'} · settled 15M crypto trades: **{len(rows)}**", ""]
    if not rows:
        print("No settled rows found.")
        return

    def table(title, key):
        groups = defaultdict(list)
        for r in rows:
            groups[r[key]].append(r)
        lines.append(f"## {title}")
        lines.append("| Bucket | N | W | Win% | Avg price | EV/contract after fees | Net P&L |")
        lines.append("|---|---|---|---|---|---|---|")
        for k, g in sorted(groups.items(), key=lambda kv: -len(kv[1])):
            n, w, wr, pnl, avg_p, ev = summarize(g)
            flag = " ✅" if ev > 0.02 and n >= 15 else (" ❌" if ev < -0.02 and n >= 15 else "")
            lines.append(f"| {k}{flag} | {n} | {w} | {wr:.1f}% | {avg_p*100:.0f}¢ | {ev*100:+.1f}¢ | ${pnl:,.2f} |")
        lines.append("")

    n, w, wr, pnl, avg_p, ev = summarize(rows)
    lines.append(f"**Overall:** {w}/{n} = {wr:.1f}% · avg price {avg_p*100:.0f}¢ · breakeven ≈ {(avg_p + kalshi_fee(avg_p))*100:.1f}% · EV {ev*100:+.1f}¢/contract · net ${pnl:,.2f}\n")
    table("By Singularity tier / signal", "tier")
    table("By asset", "asset")
    table("By side", "side")
    table("By entry-price band", "band")

    # Calibration
    cal = [r for r in rows if r["conf"] is not None]
    lines.append(f"## Confidence calibration ({len(cal)} trades with stated confidence)")
    lines.append("| Stated conf | N | Actual win% | Gap |")
    lines.append("|---|---|---|---|")
    bins = [(0, .6), (.6, .65), (.65, .7), (.7, .75), (.75, .8), (.8, .9), (.9, 1.01)]
    for lo, hi in bins:
        g = [r for r in cal if lo <= r["conf"] < hi]
        if g:
            act = sum(r["win"] for r in g) / len(g)
            mid = sum(r["conf"] for r in g) / len(g)
            lines.append(f"| {lo*100:.0f}–{min(hi,1)*100:.0f}% | {len(g)} | {act*100:.1f}% | {(act-mid)*100:+.1f} pts |")
    lines.append("")

    calibrator = None
    if len(cal) >= 30:
        blocks = isotonic([r["conf"] for r in cal], [r["win"] for r in cal])
        brier_raw = sum((r["conf"] - r["win"]) ** 2 for r in cal) / len(cal)

        def apply(c):
            for xu, y, _ in blocks:
                if c <= xu:
                    return y
            return blocks[-1][1]
        brier_cal = sum((apply(r["conf"]) - r["win"]) ** 2 for r in cal) / len(cal)
        calibrator = {"method": "isotonic", "blocks": blocks, "n": len(cal),
                      "brier_raw": round(brier_raw, 4), "brier_calibrated": round(brier_cal, 4)}
        lines.append(f"Isotonic calibrator fitted · Brier raw {brier_raw:.4f} → calibrated {brier_cal:.4f} (in-sample)")
    else:
        lines.append("Not enough trades with confidence to fit a calibrator (need ≥30).")

    # Tier health for auto-demotion
    tier_health = {}
    by_tier = defaultdict(list)
    for r in rows:
        by_tier[r["tier"]].append(r)
    for t, g in by_tier.items():
        recent = g[-20:]
        n_, w_, wr_, _, ap_, ev_ = summarize(recent)
        tier_health[t] = {"recent_n": n_, "recent_win_pct": round(wr_, 1), "recent_ev_c": round(ev_ * 100, 2),
                          "mute": bool(n_ >= 10 and ev_ < -0.03)}
    lines.append("\n## Tier health (last 20 settled each) — mute = negative EV")
    for t, h in tier_health.items():
        lines.append(f"- **{t}**: {h['recent_win_pct']}% over {h['recent_n']}, EV {h['recent_ev_c']:+.1f}¢ {'🔇 MUTE' if h['mute'] else ''}")

    os.makedirs(os.path.dirname(OUT_JSON), exist_ok=True)
    os.makedirs(os.path.dirname(OUT_MD), exist_ok=True)
    json.dump({"calibrator": calibrator, "tier_health": tier_health, "n_settled": len(rows)},
              open(OUT_JSON, "w"), indent=2)
    open(OUT_MD, "w", encoding="utf-8").write("\n".join(lines))
    print("\n".join(lines))
    print(f"\nSaved: {OUT_JSON}\nSaved: {OUT_MD}")


if __name__ == "__main__":
    main()
