"""Curate a balanced 5,000-8,000 sample training dataset (YES / NO / PASS)
combining labeled live Prompt Schema v2 snapshots and high-signal historical 90d data.
"""

from __future__ import annotations

import argparse
import json
import random
import sys
from pathlib import Path
from typing import Any, Dict, List

import requests

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from backend.btc.qwen_cloud_gate import (  # noqa: E402
    SYSTEM_PROMPT,
    build_qwen_v2_prompt_from_features,
)
from training.qwen32b_qlora.build_dataset_v2 import label_v2_example  # noqa: E402


def fetch_missing_outcomes(tickers: List[str], existing: Dict[str, str]) -> Dict[str, str]:
    outcomes = dict(existing)
    missing = [t for t in tickers if t not in outcomes and "TEST" not in t.upper()]
    if not missing:
        return outcomes
    print(f"Fetching settled outcomes for {len(missing)} live snapshot tickers...")
    sess = requests.Session()
    for t in missing:
        try:
            r = sess.get(f"https://api.elections.kalshi.com/trade-api/v2/markets/{t}", timeout=4)
            if r.status_code == 200:
                m = r.json().get("market") or {}
                res = str(m.get("result") or "").strip().upper()
                if res in ("YES", "NO"):
                    outcomes[t] = res
        except Exception:
            continue
    return outcomes


def bucket_name(assistant_json_str: str) -> str:
    try:
        obj = json.loads(assistant_json_str)
    except Exception:
        return "OTHER"
    dec = str(obj.get("decision") or "").upper()
    direction = str(obj.get("direction") or "").upper()
    if dec == "EXECUTE" and direction == "YES":
        return "YES"
    if dec == "EXECUTE" and direction == "NO":
        return "NO"
    if dec == "PASS":
        return "PASS"
    return "OTHER"


def balance_rows(
    rows: List[Dict[str, Any]],
    target_yes: int,
    target_no: int,
    target_pass: int,
    rng: random.Random,
) -> List[Dict[str, Any]]:
    buckets: Dict[str, List[Dict[str, Any]]] = {"YES": [], "NO": [], "PASS": []}
    for r in rows:
        b = bucket_name(r["messages"][2]["content"])
        if b in buckets:
            buckets[b].append(r)
    for b in buckets:
        rng.shuffle(buckets[b])
    selected = (
        buckets["YES"][:target_yes]
        + buckets["NO"][:target_no]
        + buckets["PASS"][:target_pass]
    )
    rng.shuffle(selected)
    return selected


def load_historical_split(path: Path) -> List[Dict[str, Any]]:
    out: List[Dict[str, Any]] = []
    if not path.exists():
        return out
    with path.open("r", encoding="utf-8") as fh:
        for line in fh:
            line = line.strip()
            if not line:
                continue
            try:
                rec = json.loads(line)
                msgs = rec["messages"]
                if len(msgs) != 3:
                    continue
                out.append({
                    "messages": [
                        {"role": "system", "content": SYSTEM_PROMPT},
                        {"role": "user", "content": msgs[1]["content"]},
                        {"role": "assistant", "content": msgs[2]["content"]},
                    ]
                })
            except Exception:
                continue
    return out


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--snapshots", type=Path, default=ROOT / "backend/data/qwen_live_snapshots.jsonl")
    parser.add_argument("--results", type=Path, default=ROOT / "backend/data/market_results.json")
    parser.add_argument("--hist-dir", type=Path, default=ROOT / "training/qwen32b_qlora/data_multi_90d")
    parser.add_argument("--out-dir", type=Path, default=ROOT / "training/qwen32b_qlora/data_curated_v2")
    parser.add_argument("--seed", type=int, default=42)
    args = parser.parse_args()

    rng = random.Random(args.seed)
    results: Dict[str, str] = {}
    if args.results.exists():
        results = json.loads(args.results.read_text(encoding="utf-8"))

    live_rows: List[Dict[str, Any]] = []
    if args.snapshots.exists():
        raw_snaps = [json.loads(l) for l in args.snapshots.read_text(encoding="utf-8").splitlines() if l.strip()]
        tickers = sorted({str((s.get("features") or {}).get("ticker") or "") for s in raw_snaps if s.get("features")})
        results = fetch_missing_outcomes(tickers, results)
        for s in raw_snaps:
            feat = s.get("features") or {}
            ticker = str(feat.get("ticker") or "")
            res = str(results.get(ticker) or "").strip().lower()
            if res not in ("yes", "no"):
                continue
            decision, direction, conf, reason = label_v2_example(feat, res)
            prompt = build_qwen_v2_prompt_from_features(feat)
            live_rows.append({
                "ts": float(s.get("ts") or 0.0),
                "messages": [
                    {"role": "system", "content": SYSTEM_PROMPT},
                    {"role": "user", "content": prompt},
                    {"role": "assistant", "content": json.dumps({
                        "decision": decision,
                        "direction": direction,
                        "confidence": conf,
                        "reason": reason,
                    })},
                ],
            })

    live_rows.sort(key=lambda r: r["ts"])
    n_live = len(live_rows)
    n_live_train = int(n_live * 0.80)
    n_live_val = int(n_live * 0.10)
    live_train = [{"messages": r["messages"]} for r in live_rows[:n_live_train]]
    live_val = [{"messages": r["messages"]} for r in live_rows[n_live_train:n_live_train + n_live_val]]
    live_test = [{"messages": r["messages"]} for r in live_rows[n_live_train + n_live_val:]]

    # Upweight live v2 rows 2x in train so the model emphasizes exact live v2 schema
    live_train_upweighted = live_train * 2

    hist_train = balance_rows(load_historical_split(args.hist_dir / "train.jsonl"), 1800, 1800, 1600, rng)
    hist_val = balance_rows(load_historical_split(args.hist_dir / "val.jsonl"), 200, 200, 200, rng)
    hist_test = balance_rows(load_historical_split(args.hist_dir / "test.jsonl"), 200, 200, 200, rng)

    train_all = live_train_upweighted + hist_train
    val_all = live_val + hist_val
    test_all = live_test + hist_test
    rng.shuffle(train_all)

    args.out_dir.mkdir(parents=True, exist_ok=True)
    for name, items in [("train.jsonl", train_all), ("val.jsonl", val_all), ("test.jsonl", test_all)]:
        counts = {"YES": 0, "NO": 0, "PASS": 0}
        p = args.out_dir / name
        with p.open("w", encoding="utf-8") as fh:
            for item in items:
                b = bucket_name(item["messages"][2]["content"])
                if b in counts:
                    counts[b] += 1
                fh.write(json.dumps({"messages": item["messages"]}) + "\n")
        print(f"{name}: {len(items)} rows -> {counts} ({p})")
    print(f"Live v2 rows included: train={len(live_train)} (x2={len(live_train_upweighted)}), val={len(live_val)}, test={len(live_test)}")


if __name__ == "__main__":
    main()
