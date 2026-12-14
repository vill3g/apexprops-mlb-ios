"""Build time-split QLoRA v2 datasets from labeled live snapshots (`qwen_live_snapshots_labeled.jsonl`)
using the unified Prompt Schema v2 (`build_qwen_v2_prompt_from_features`).

Usage:
    python training/qwen32b_qlora/build_dataset_v2.py \
        --input backend/data/qwen_live_snapshots_labeled.jsonl \
        --out-dir training/qwen32b_qlora/data_v2
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any, Dict, List, Tuple

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from backend.btc.qwen_cloud_gate import (  # noqa: E402
    SYSTEM_PROMPT,
    _kalshi_taker_fee,
    build_qwen_v2_prompt_from_features,
)


def label_v2_example(feat: Dict[str, Any], result: str) -> Tuple[str, str, int, str]:
    yes_ask = float(feat.get("yes_ask", 0.50) or 0.50)
    no_ask = float(feat.get("no_ask", 0.50) or 0.50)
    spread = float(feat.get("spread", 0.0) or 0.0)
    range_4m = float(feat.get("range_4m", 0.0) or 0.0)
    d180 = float(feat.get("delta_180s", 0.0) or 0.0)
    vp = feat.get("vol_pct")

    if spread >= 0.05:
        return ("PASS", "PASS", 35, f"Wide {spread*100:.0f}c spread erodes 15m binary EV.")
    if vp is not None and float(vp) < 0.15 and range_4m < 0.03:
        return ("PASS", "PASS", 40, "Compressed low-volatility chop with flat 4m range.")

    side_ask = yes_ask if result == "yes" else no_ask
    if side_ask > 0.65:
        return ("PASS", "PASS", 45, f"Ask {side_ask*100:.0f}c exceeds 65c risk/reward corridor.")
    fee = _kalshi_taker_fee(side_ask)
    net_roi = (1.0 - side_ask - fee) / max(0.01, side_ask + fee)
    if net_roi < 0.25:
        return ("PASS", "PASS", 48, "Insufficient post-fee ROI on binary contract.")

    direction = "YES" if result == "yes" else "NO"
    conf = min(92, max(66, int(68 + abs(d180) * 100 - spread * 100)))
    return (
        "EXECUTE",
        direction,
        conf,
        f"Positive-EV {direction} setup at {side_ask*100:.0f}c ({feat.get('session_tag', 'SESSION')}).",
    )


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--input", type=Path, default=Path("backend/data/qwen_live_snapshots_labeled.jsonl"))
    parser.add_argument("--out-dir", type=Path, default=Path("training/qwen32b_qlora/data_v2"))
    args = parser.parse_args()

    if not args.input.exists():
        print(f"Input not found: {args.input}")
        return

    rows: List[Dict[str, Any]] = []
    with args.input.open("r", encoding="utf-8") as fh:
        for line in fh:
            line = line.strip()
            if not line:
                continue
            try:
                rec = json.loads(line)
            except json.JSONDecodeError:
                continue
            res = str(rec.get("result") or "").strip().lower()
            feat = rec.get("features") or {}
            if res not in ("yes", "no") or not feat:
                continue
            decision, direction, conf, reason = label_v2_example(feat, res)
            prompt = build_qwen_v2_prompt_from_features(feat)
            rows.append({
                "ts": float(rec.get("ts") or 0.0),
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

    rows.sort(key=lambda r: r["ts"])
    n = len(rows)
    n_train = int(n * 0.80)
    n_val = int(n * 0.10)
    splits = {
        "train.jsonl": rows[:n_train],
        "val.jsonl": rows[n_train:n_train + n_val],
        "test.jsonl": rows[n_train + n_val:],
    }
    args.out_dir.mkdir(parents=True, exist_ok=True)
    for fname, items in splits.items():
        p = args.out_dir / fname
        with p.open("w", encoding="utf-8") as fh:
            for item in items:
                fh.write(json.dumps({"messages": item["messages"]}) + "\n")
        print(f"Wrote {len(items)} rows -> {p}")


if __name__ == "__main__":
    main()
