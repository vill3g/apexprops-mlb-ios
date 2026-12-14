"""Label live Qwen feature snapshots with settled Kalshi outcomes for Phase 2 QLoRA retraining.

Usage:
    python scripts/label_qwen_snapshots.py \
        --snapshots backend/data/qwen_live_snapshots.jsonl \
        --results backend/data/market_results.json \
        --out backend/data/qwen_live_snapshots_labeled.jsonl
"""

from __future__ import annotations

import argparse
import json
from pathlib import Path
from typing import Dict

import requests


def _fetch_kalshi_result(ticker: str) -> str:
    try:
        resp = requests.get(f"https://api.elections.kalshi.com/trade-api/v2/markets/{ticker}", timeout=4)
        if resp.status_code == 200:
            res = str((resp.json().get("market") or {}).get("result") or "").strip().lower()
            if res in ("yes", "no"):
                return res
    except Exception:
        pass
    return ""


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--snapshots", type=Path, default=Path("backend/data/qwen_live_snapshots.jsonl"))
    parser.add_argument("--results", type=Path, default=Path("backend/data/market_results.json"))
    parser.add_argument("--out", type=Path, default=Path("backend/data/qwen_live_snapshots_labeled.jsonl"))
    parser.add_argument("--no-rest", action="store_true")
    args = parser.parse_args()

    if not args.snapshots.exists():
        print(f"No snapshots file found at {args.snapshots}")
        return

    results_map: Dict[str, str] = {}
    if args.results.exists():
        try:
            raw = json.loads(args.results.read_text(encoding="utf-8"))
            if isinstance(raw, dict):
                results_map = {str(k): str(v).strip().lower() for k, v in raw.items() if str(v).strip().lower() in ("yes", "no")}
        except Exception:
            pass

    labeled = 0
    skipped = 0
    rest_cache: Dict[str, str] = {}
    args.out.parent.mkdir(parents=True, exist_ok=True)
    with args.snapshots.open("r", encoding="utf-8") as fin, args.out.open("w", encoding="utf-8") as fout:
        for line in fin:
            line = line.strip()
            if not line:
                continue
            try:
                rec = json.loads(line)
            except json.JSONDecodeError:
                continue
            feat = rec.get("features") or {}
            ticker = str(feat.get("ticker") or "")
            if not ticker:
                skipped += 1
                continue
            res = results_map.get(ticker, "")
            if not res and not args.no_rest:
                if ticker not in rest_cache:
                    rest_cache[ticker] = _fetch_kalshi_result(ticker)
                res = rest_cache[ticker]
            if res not in ("yes", "no"):
                skipped += 1
                continue
            rec["result"] = res
            fout.write(json.dumps(rec, separators=(",", ":")) + "\n")
            labeled += 1

    print(f"Labeled {labeled} snapshots -> {args.out} (skipped {skipped} unsettled)")


if __name__ == "__main__":
    main()
