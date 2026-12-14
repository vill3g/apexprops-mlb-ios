"""Evaluate the trained QLoRA adapter on the held-out chronological test.jsonl split
and compute real win rate, PASS rate, and post-fee simulated PnL.
"""

from __future__ import annotations

import argparse
import json
import math
import re
from pathlib import Path
from typing import Any, Dict, List

import torch
from peft import PeftModel
from tqdm import tqdm
from transformers import AutoProcessor, BitsAndBytesConfig, Qwen2_5_VLForConditionalGeneration


def kalshi_taker_fee(price: float) -> float:
    p = max(0.01, min(0.99, float(price)))
    return math.ceil(0.07 * p * (1.0 - p) * 100.0) / 100.0


def extract_json(text: str) -> Dict[str, Any]:
    text = text.strip()
    try:
        return json.loads(text)
    except json.JSONDecodeError:
        m = re.search(r"\{.*\}", text, re.DOTALL)
        if m:
            try:
                return json.loads(m.group(0))
            except json.JSONDecodeError:
                pass
    return {}


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--base-model", default="Qwen/Qwen2.5-VL-7B-Instruct")
    parser.add_argument("--adapter-dir", type=Path, default=Path("outputs/qwen25_vl_7b_kalshi_qlora/final_adapter"))
    parser.add_argument("--test-file", type=Path, default=Path("data/test.jsonl"))
    parser.add_argument("--outcomes-file", type=Path, default=Path("data/test_outcomes.json"))
    parser.add_argument("--batch-size", type=int, default=16)
    parser.add_argument("--max-samples", type=int, default=0)
    args = parser.parse_args()

    outcomes: Dict[str, Dict[str, Any]] = json.loads(args.outcomes_file.read_text(encoding="utf-8"))
    rows = [json.loads(l) for l in args.test_file.read_text(encoding="utf-8").splitlines() if l.strip()]
    if args.max_samples > 0:
        rows = rows[: args.max_samples]

    bnb_config = BitsAndBytesConfig(
        load_in_4bit=True,
        bnb_4bit_quant_type="nf4",
        bnb_4bit_use_double_quant=True,
        bnb_4bit_compute_dtype=torch.bfloat16,
    )
    processor = AutoProcessor.from_pretrained(args.base_model, trust_remote_code=True)
    tokenizer = processor.tokenizer
    tokenizer.padding_side = "left"
    if tokenizer.pad_token is None:
        tokenizer.pad_token = tokenizer.eos_token

    base = Qwen2_5_VLForConditionalGeneration.from_pretrained(
        args.base_model,
        quantization_config=bnb_config,
        device_map="auto",
        torch_dtype=torch.bfloat16,
        trust_remote_code=True,
    )
    model = PeftModel.from_pretrained(base, str(args.adapter_dir))
    model.eval()

    prompts: List[str] = []
    tickers: List[str] = []
    for r in rows:
        msgs = r["messages"][:2]  # system + user only (no ground truth!)
        prompts.append(tokenizer.apply_chat_template(msgs, tokenize=False, add_generation_prompt=True))
        m = re.search(r"Market:\s*(\S+)", msgs[1]["content"])
        tickers.append(m.group(1) if m else "")

    preds: List[Dict[str, Any]] = []
    for i in tqdm(range(0, len(prompts), args.batch_size), desc="Evaluating"):
        batch_prompts = prompts[i : i + args.batch_size]
        inputs = tokenizer(batch_prompts, return_tensors="pt", padding=True).to(model.device)
        with torch.no_grad():
            out = model.generate(
                **inputs,
                max_new_tokens=96,
                do_sample=False,
                pad_token_id=tokenizer.pad_token_id,
            )
        in_len = inputs["input_ids"].shape[1]
        for seq in out:
            gen_text = tokenizer.decode(seq[in_len:], skip_special_tokens=True)
            preds.append(extract_json(gen_text))

    stats = {
        "total_test": len(rows),
        "valid_json": 0,
        "pass_count": 0,
        "exec_count": 0,
        "yes_exec": 0,
        "no_exec": 0,
        "wins": 0,
        "losses": 0,
        "net_pnl_per_1_contract": 0.0,
        "total_risked_per_1_contract": 0.0,
        "conf70_exec": 0,
        "conf70_wins": 0,
        "conf70_pnl": 0.0,
    }

    for ticker, pred in zip(tickers, preds):
        if not pred or "direction" not in pred:
            continue
        stats["valid_json"] += 1
        direction = str(pred.get("direction", "PASS")).upper()
        decision = str(pred.get("decision", "PASS")).upper()
        conf = float(pred.get("confidence", 0) or 0)

        if decision != "EXECUTE" or direction not in ("YES", "NO"):
            stats["pass_count"] += 1
            continue

        oc = outcomes.get(ticker)
        if not oc:
            continue

        stats["exec_count"] += 1
        if direction == "YES":
            stats["yes_exec"] += 1
            entry_p = float(oc["yes_ask"])
        else:
            stats["no_exec"] += 1
            entry_p = float(oc["no_ask"])

        fee = kalshi_taker_fee(entry_p)
        cost = entry_p + fee
        won = (direction.lower() == oc["result"])
        pnl = (1.0 - cost) if won else (-cost)

        if won:
            stats["wins"] += 1
        else:
            stats["losses"] += 1
        stats["net_pnl_per_1_contract"] += pnl
        stats["total_risked_per_1_contract"] += cost

        if conf >= 70:
            stats["conf70_exec"] += 1
            if won:
                stats["conf70_wins"] += 1
            stats["conf70_pnl"] += pnl

    exec_n = max(1, stats["exec_count"])
    c70_n = max(1, stats["conf70_exec"])
    summary = {
        **stats,
        "json_valid_pct": round(100.0 * stats["valid_json"] / max(1, stats["total_test"]), 2),
        "pass_rate_pct": round(100.0 * stats["pass_count"] / max(1, stats["total_test"]), 2),
        "win_rate_pct": round(100.0 * stats["wins"] / exec_n, 2),
        "roi_pct": round(100.0 * stats["net_pnl_per_1_contract"] / max(1e-9, stats["total_risked_per_1_contract"]), 2),
        "net_pnl_per_1_contract": round(stats["net_pnl_per_1_contract"], 4),
        "conf70_win_rate_pct": round(100.0 * stats["conf70_wins"] / c70_n, 2),
        "conf70_pnl": round(stats["conf70_pnl"], 4),
    }
    print(json.dumps(summary, indent=2))


if __name__ == "__main__":
    main()
