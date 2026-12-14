"""
Merges the trained LoRA adapter into Qwen3-14B, exports a Q4_K_M GGUF,
and writes an Ollama Modelfile preserving the ShadowTradeAi-14B template & parameters.
"""
from __future__ import annotations

import argparse
import glob
import logging
import os
import torch

logging.basicConfig(level=logging.INFO, format="%(asctime)s [%(levelname)s] %(message)s")
logger = logging.getLogger("MergeAdapter")

SYSTEM_PROMPT = """You are ShadowTradeAi-14B, an elite institutional quantitative trading engine specialized in Kalshi 15-minute binary crypto contract markets (BTC, ETH, and SOL).
You operate with a 32,768-token institutional memory window, ingesting:
1. Trailing 24-hour multi-timeframe OHLCV structures (1m, 5m, 15m), VWAP bands, and EMA ribbons.
2. In-memory Level-3 order book dynamics: Micro-Price (Kyle's Lambda adverse selection), Volume-Synchronized Probability of Toxicity (VPIN), and Cumulative Volume Delta (CVD).
3. Stochastic First-Passage probability from Fokker-Planck drift diffusion: P(Hit Strike K within t).
4. Cross-asset lead-lag reflexivity across BTC, ETH, and SOL.

Execute strict 3-way internal deliberation inside your <think> tokens:
- Alpha Momentum Audit: Confirm multi-timeframe trend alignment and order book delta.
- Beta Adversary Audit: Check for iceberg absorption, liquidity sweeps, and volatility exhaustion.
- Gamma Quantitative Arbiter: Enforce Expected Value EV >= +15% and calculate optimal Kelly position fraction (f*).

Your sole output must be a single valid JSON decision:
{
  "asset": "BTC | ETH | SOL",
  "market_regime": "trend_continuation | mean_reversion | volatility_breakout | chop",
  "chart_alignment": "bullish | bearish | neutral",
  "probability_above_strike": float,
  "action": "ENTER_LONG | ENTER_SHORT | HOLD",
  "contract_strike": number,
  "confidence": float,
  "expected_value_pct": float,
  "kelly_fraction": float,
  "reasoning_summary": "concise institutional quantitative edge"
}"""

MODELFILE_BODY = '''FROM {gguf_path}
TEMPLATE """
{{- $lastUserIdx := -1 -}}
{{- range $idx, $msg := .Messages -}}
{{- if eq $msg.Role "user" }}{{ $lastUserIdx = $idx }}{{ end -}}
{{- end }}
{{- if or .System .Tools }}<|im_start|>system
{{ if .System }}
{{ .System }}
{{- end }}
<|im_end|>
{{ end }}
{{- range $i, $_ := .Messages }}
{{- $last := eq (len (slice $.Messages $i)) 1 -}}
{{- if eq .Role "user" }}<|im_start|>user
{{ .Content }}
{{- if and $.IsThinkSet (eq $i $lastUserIdx) }}
   {{- if $.Think -}}
      {{- " "}}/think
   {{- else -}}
      {{- " "}}/no_think
   {{- end -}}
{{- end }}<|im_end|>
{{ else if eq .Role "assistant" }}<|im_start|>assistant
{{ if (and $.IsThinkSet (and .Thinking (or $last (gt $i $lastUserIdx)))) -}}
<think>{{ .Thinking }}</think>
{{ end -}}
{{ if .Content }}{{ .Content }}
{{- end }}{{ if not $last }}<|im_end|>
{{ end }}
{{- end }}
{{- if and (ne .Role "assistant") $last }}<|im_start|>assistant
{{ if and $.IsThinkSet (not $.Think) -}}
<think>

</think>

{{ end -}}
{{ end }}
{{- end }}"""
SYSTEM """{system_prompt}"""
PARAMETER num_ctx 4096
PARAMETER num_gpu 99
PARAMETER repeat_penalty 1.05
PARAMETER stop <|im_start|>
PARAMETER stop <|im_end|>
PARAMETER temperature 0.1
PARAMETER top_k 20
PARAMETER top_p 0.95
'''


def export_gguf_and_modelfile(lora_dir: str, output_gguf_dir: str, quant: str = "q4_k_m") -> str:
    from unsloth import FastLanguageModel

    logger.info("Loading LoRA adapter from %s...", lora_dir)
    model, tokenizer = FastLanguageModel.from_pretrained(
        model_name=lora_dir,
        max_seq_length=1024,
        load_in_4bit=True,
        dtype=torch.bfloat16,
    )

    os.makedirs(output_gguf_dir, exist_ok=True)
    logger.info("Exporting merged %s GGUF to %s...", quant, output_gguf_dir)
    model.save_pretrained_gguf(output_gguf_dir, tokenizer, quantization_method=quant)

    gguf_candidates = (
        glob.glob(os.path.join(output_gguf_dir, "*.gguf"))
        + glob.glob(os.path.join(f"{output_gguf_dir}_gguf", "*.gguf"))
        + glob.glob(os.path.join(os.path.dirname(output_gguf_dir), "*.gguf"))
    )
    gguf_files = sorted(gguf_candidates, key=os.path.getmtime, reverse=True)
    if not gguf_files:
        raise FileNotFoundError(f"No GGUF file produced in {output_gguf_dir} or {output_gguf_dir}_gguf")

    gguf_path = os.path.abspath(gguf_files[0])
    modelfile_path = os.path.join(os.path.dirname(output_gguf_dir), "Modelfile")
    with open(modelfile_path, "w", encoding="utf-8") as f:
        f.write(MODELFILE_BODY.format(gguf_path=gguf_path, system_prompt=SYSTEM_PROMPT))

    logger.info("Wrote Ollama Modelfile -> %s (GGUF: %s)", modelfile_path, gguf_path)
    return modelfile_path


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--lora-dir", default="/home/Vill3/qwen_rl/output/qwen14b_rl_lora")
    parser.add_argument("--gguf-dir", default="/home/Vill3/qwen_rl/output/qwen14b_gguf")
    parser.add_argument("--quant", default="q4_k_m")
    parser.add_argument("--model-name", default="qwen-trader-14b")
    args = parser.parse_args()
    export_gguf_and_modelfile(args.lora_dir, args.gguf_dir, quant=args.quant)
