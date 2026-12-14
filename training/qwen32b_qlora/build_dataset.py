"""Build time-split QLoRA training/validation/test JSONL datasets for Qwen2.5-VL-32B
from Kalshi 15-minute BTC settled contract history (`kalshi_btc15m_history.jsonl`).

Usage:
    python training/qwen32b_qlora/build_dataset.py \
        --input backend/data/kalshi_btc15m_history.jsonl \
        --out-dir training/qwen32b_qlora/data
"""

from __future__ import annotations

import argparse
import json
import math
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

SYSTEM_PROMPT = (
    "You are an institutional Kalshi 15-minute crypto binary contract risk gatekeeper. "
    "Given the opening 4-minute contract orderbook trajectory, spread, implied probabilities, "
    "and recent 15m regime context, output strict JSON with keys: "
    '"decision" ("EXECUTE" or "PASS"), "direction" ("YES", "NO", or "PASS"), '
    '"confidence" (integer 0-100), and "reason" (concise 1-sentence rationale). '
    "Default to PASS on negative-EV chop, wide spreads, or overpriced contracts."
)


def kalshi_taker_fee_per_contract(price: float) -> float:
    """Standard Kalshi taker fee per $1 payout contract: ceil_cent(0.07 * p * (1 - p))."""
    p = max(0.01, min(0.99, float(price)))
    raw = 0.07 * p * (1.0 - p)
    return math.ceil(raw * 100.0) / 100.0


def _safe_float(val: Any, default: float = 0.0) -> float:
    try:
        return float(val)
    except (TypeError, ValueError):
        return default


def extract_window_features(row: Dict[str, Any]) -> Optional[Dict[str, Any]]:
    candles = row.get("c") or []
    if len(candles) < 4:
        return None

    candles = sorted(candles, key=lambda x: x.get("off", 0))
    c60, c120, c180, c240 = candles[0], candles[1], candles[2], candles[3]

    ask_240 = _safe_float(c240.get("ask"), -1.0)
    bid_240 = _safe_float(c240.get("bid"), -1.0)
    ask_60 = _safe_float(c60.get("ask"), -1.0)
    bid_60 = _safe_float(c60.get("bid"), -1.0)
    if min(ask_240, bid_240, ask_60, bid_60) <= 0.0:
        return None

    yes_ask = min(0.99, max(0.01, ask_240))
    yes_bid = min(0.99, max(0.01, bid_240))
    no_ask = round(min(0.99, max(0.01, 1.0 - yes_bid)), 4)
    spread = round(max(0.0, yes_ask - yes_bid), 4)

    mids = [
        0.5 * (_safe_float(c.get("ask")) + _safe_float(c.get("bid")))
        for c in (c60, c120, c180, c240)
    ]
    mid_60, mid_240 = mids[0], mids[3]
    delta_180s = round(mid_240 - mid_60, 4)
    delta_60s = round(mids[3] - mids[2], 4)
    range_4m = round(max(mids) - min(mids), 4)

    return {
        "ticker": row.get("ticker", ""),
        "open_ts": int(row["open_ts"]),
        "strike": round(_safe_float(row.get("strike")), 2),
        "result": str(row.get("result", "")).lower(),
        "yes_ask": round(yes_ask, 2),
        "yes_bid": round(yes_bid, 2),
        "no_ask": round(no_ask, 2),
        "spread": round(spread, 2),
        "mids": [round(m, 3) for m in mids],
        "delta_180s": delta_180s,
        "delta_60s": delta_60s,
        "range_4m": range_4m,
        "vol_sum": round(sum(_safe_float(c.get("vol"), 0.0) for c in candles), 2),
    }


def label_example(feat: Dict[str, Any]) -> Tuple[str, str, int, str]:
    """Assign (decision, direction, confidence, reason) with strict EV & chop filtering."""
    result = feat["result"]
    yes_ask = feat["yes_ask"]
    no_ask = feat["no_ask"]
    spread = feat["spread"]
    range_4m = feat["range_4m"]
    mid_240 = feat["mids"][-1]
    delta_180s = feat["delta_180s"]

    # 1. Microstructure / chop filter -> PASS
    if spread >= 0.05:
        return ("PASS", "PASS", 35, f"Wide {spread*100:.0f}c spread erodes 15m binary EV.")
    if yes_ask > 0.84 or no_ask > 0.84:
        return ("PASS", "PASS", 40, "Contract already priced >84c; poor fee-adjusted risk/reward.")
    if range_4m < 0.03 and 0.44 <= mid_240 <= 0.56:
        return ("PASS", "PASS", 42, "Flat 4m chop near 50c coin-flip with no directional edge.")

    # 2. Fee-adjusted EV check on realized settlement
    if result == "yes":
        fee = kalshi_taker_fee_per_contract(yes_ask)
        net_roi = (1.0 - yes_ask - fee) / (yes_ask + fee)
        if net_roi < 0.15 or yes_ask > 0.78:
            return ("PASS", "PASS", 48, "Insufficient post-fee ROI on YES entry.")
        conf = min(92, max(62, int(65 + abs(delta_180s) * 120 - spread * 100)))
        return (
            "EXECUTE",
            "YES",
            conf,
            f"Positive-EV YES setup at {yes_ask*100:.0f}c with {delta_180s*100:+.1f}c 3m momentum.",
        )

    if result == "no":
        fee = kalshi_taker_fee_per_contract(no_ask)
        net_roi = (1.0 - no_ask - fee) / (no_ask + fee)
        if net_roi < 0.15 or no_ask > 0.78:
            return ("PASS", "PASS", 48, "Insufficient post-fee ROI on NO entry.")
        conf = min(92, max(62, int(65 + abs(delta_180s) * 120 - spread * 100)))
        return (
            "EXECUTE",
            "NO",
            conf,
            f"Positive-EV NO setup at {no_ask*100:.0f}c with {delta_180s*100:+.1f}c 3m momentum.",
        )

    return ("PASS", "PASS", 30, "Unknown settlement outcome.")


def format_user_prompt(feat: Dict[str, Any], prev_results: List[str]) -> str:
    dt_utc = datetime.fromtimestamp(feat["open_ts"], tz=timezone.utc).strftime("%Y-%m-%d %H:%M UTC")
    yes_fee = kalshi_taker_fee_per_contract(feat["yes_ask"])
    no_fee = kalshi_taker_fee_per_contract(feat["no_ask"])
    regime_str = ",".join(r.upper() for r in prev_results[-4:]) if prev_results else "NONE"
    m60, m120, m180, m240 = feat["mids"]

    return (
        f"Market: {feat['ticker']} | Open: {dt_utc} | Strike: ${feat['strike']:,.2f}\n"
        f"4m Mid Trajectory (60s->240s): {m60:.3f} -> {m120:.3f} -> {m180:.3f} -> {m240:.3f}\n"
        f"Momentum (3m delta): {feat['delta_180s']:+.3f} | Last 1m delta: {feat['delta_60s']:+.3f} | 4m Range: {feat['range_4m']:.3f}\n"
        f"Current Book @ 240s: YES ask={feat['yes_ask']:.2f} (fee={yes_fee:.2f}), "
        f"YES bid={feat['yes_bid']:.2f}, NO ask={feat['no_ask']:.2f} (fee={no_fee:.2f}), "
        f"spread={feat['spread']:.2f}\n"
        f"Recent 4 Settled Windows: [{regime_str}]\n"
        "Respond with JSON only."
    )


def _build_single_file(input_path: Path, max_rows: int = 0) -> Tuple[Dict[str, List[Dict[str, Any]]], Dict[str, int]]:
    raw_rows: List[Dict[str, Any]] = []
    with input_path.open("r", encoding="utf-8") as f:
        for line in f:
            line = line.strip()
            if line:
                raw_rows.append(json.loads(line))

    raw_rows.sort(key=lambda r: int(r.get("open_ts", 0)))
    if max_rows > 0:
        raw_rows = raw_rows[-max_rows:]

    examples: List[Dict[str, Any]] = []
    prev_results: List[str] = []
    counts = {"YES": 0, "NO": 0, "PASS": 0}

    for row in raw_rows:
        feat = extract_window_features(row)
        if not feat:
            continue
        decision, direction, conf, reason = label_example(feat)
        counts[direction] = counts.get(direction, 0) + 1

        user_msg = format_user_prompt(feat, prev_results)
        assistant_msg = json.dumps(
            {
                "decision": decision,
                "direction": direction,
                "confidence": conf,
                "reason": reason,
            },
            separators=(",", ":"),
        )
        examples.append(
            {
                "messages": [
                    {"role": "system", "content": SYSTEM_PROMPT},
                    {"role": "user", "content": user_msg},
                    {"role": "assistant", "content": assistant_msg},
                ]
            }
        )
        prev_results.append(feat["result"])

    n = len(examples)
    n_train = int(n * 0.80)
    n_val = int(n * 0.10)
    return {
        "train": examples[:n_train],
        "val": examples[n_train : n_train + n_val],
        "test": examples[n_train + n_val :],
    }, counts


def build_datasets(input_paths: List[Path], out_dir: Path, max_rows: int = 0) -> Dict[str, Any]:
    import random
    combined = {"train": [], "val": [], "test": []}
    total_counts = {"YES": 0, "NO": 0, "PASS": 0}

    for p in input_paths:
        splits, counts = _build_single_file(p, max_rows=max_rows)
        for k in ("train", "val", "test"):
            combined[k].extend(splits[k])
        for k, v in counts.items():
            total_counts[k] = total_counts.get(k, 0) + v

    random.Random(42).shuffle(combined["train"])

    out_dir.mkdir(parents=True, exist_ok=True)
    for split_name, split_rows in combined.items():
        p = out_dir / f"{split_name}.jsonl"
        with p.open("w", encoding="utf-8") as out_f:
            for item in split_rows:
                out_f.write(json.dumps(item) + "\n")

    n = sum(len(v) for v in combined.values())
    return {
        "total_examples": n,
        "train": len(combined["train"]),
        "val": len(combined["val"]),
        "test": len(combined["test"]),
        "label_counts": total_counts,
        "out_dir": str(out_dir),
    }


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--input", type=Path, nargs="+", default=[Path("backend/data/kalshi_btc15m_history.jsonl")])
    parser.add_argument("--out-dir", type=Path, default=Path("training/qwen32b_qlora/data"))
    parser.add_argument("--max-rows", type=int, default=0, help="Optional cap on most recent rows per file (0 = all)")
    args = parser.parse_args()

    stats = build_datasets(args.input, args.out_dir, max_rows=args.max_rows)
    print(json.dumps(stats, indent=2))


if __name__ == "__main__":
    main()
