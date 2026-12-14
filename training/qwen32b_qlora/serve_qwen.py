"""Lightweight HTTP inference server for the fine-tuned Qwen2.5-VL-7B QLoRA adapter.

Exposes Ollama-compatible POST /api/chat on port 11435 so it runs alongside
Ollama (ShadowAi Surveys) on the same 24GB L4 GPU without touching Ollama.
"""

from __future__ import annotations

import argparse
import json
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import torch
from peft import PeftModel
from transformers import AutoProcessor, BitsAndBytesConfig, Qwen2_5_VLForConditionalGeneration

_LOCK = threading.Lock()
_MODEL = None
_TOKENIZER = None


class Handler(BaseHTTPRequestHandler):
    def log_message(self, format, *args):
        return

    def do_GET(self):
        if self.path == "/health":
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.end_headers()
            self.wfile.write(b'{"status":"ok","model":"kalshi-qwen25vl:7b"}')
            return
        self.send_response(404)
        self.end_headers()

    def do_POST(self):
        if self.path != "/api/chat":
            self.send_response(404)
            self.end_headers()
            return
        length = int(self.headers.get("Content-Length", "0"))
        body = json.loads(self.rfile.read(length).decode("utf-8"))
        messages = body.get("messages") or []
        max_tokens = int((body.get("options") or {}).get("num_predict") or 120)

        prompt = _TOKENIZER.apply_chat_template(messages, tokenize=False, add_generation_prompt=True)
        with _LOCK:
            inputs = _TOKENIZER([prompt], return_tensors="pt").to(_MODEL.device)
            with torch.no_grad():
                out = _MODEL.generate(
                    **inputs,
                    max_new_tokens=max_tokens,
                    do_sample=False,
                    pad_token_id=_TOKENIZER.pad_token_id,
                )
            gen_text = _TOKENIZER.decode(out[0][inputs["input_ids"].shape[1] :], skip_special_tokens=True)

        resp = json.dumps({"message": {"role": "assistant", "content": gen_text.strip()}}).encode("utf-8")
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.end_headers()
        self.wfile.write(resp)


def main() -> None:
    global _MODEL, _TOKENIZER
    parser = argparse.ArgumentParser()
    parser.add_argument("--base-model", default="Qwen/Qwen2.5-VL-7B-Instruct")
    parser.add_argument("--adapter-dir", type=Path, default=Path("outputs/qwen25_vl_7b_kalshi_qlora/final_adapter"))
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=11435)
    args = parser.parse_args()

    bnb_config = BitsAndBytesConfig(
        load_in_4bit=True,
        bnb_4bit_quant_type="nf4",
        bnb_4bit_use_double_quant=True,
        bnb_4bit_compute_dtype=torch.bfloat16,
    )
    processor = AutoProcessor.from_pretrained(args.base_model, trust_remote_code=True)
    _TOKENIZER = processor.tokenizer
    if _TOKENIZER.pad_token is None:
        _TOKENIZER.pad_token = _TOKENIZER.eos_token

    base = Qwen2_5_VLForConditionalGeneration.from_pretrained(
        args.base_model,
        quantization_config=bnb_config,
        device_map="auto",
        torch_dtype=torch.bfloat16,
        trust_remote_code=True,
    )
    _MODEL = PeftModel.from_pretrained(base, str(args.adapter_dir))
    _MODEL.eval()

    print(f"Serving kalshi-qwen25vl:7b on http://{args.host}:{args.port}/api/chat", flush=True)
    ThreadingHTTPServer((args.host, args.port), Handler).serve_forever()


if __name__ == "__main__":
    main()
