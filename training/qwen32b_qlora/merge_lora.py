"""Merge trained QLoRA adapter into Qwen2.5-VL-7B-Instruct for Ollama/vLLM serving."""

import torch
from peft import PeftModel
from transformers import AutoProcessor, Qwen2_5_VLForConditionalGeneration

BASE_ID = "Qwen/Qwen2.5-VL-7B-Instruct"
ADAPTER_DIR = "/home/Vill3/qwen7b_kalshi/qwen32b_qlora/outputs/qwen25_vl_7b_kalshi_qlora/final_adapter"
OUT_DIR = "/home/Vill3/qwen7b_kalshi/merged_qwen25vl_7b"


def main() -> None:
    print("Loading base model in bf16 on CPU...")
    base = Qwen2_5_VLForConditionalGeneration.from_pretrained(
        BASE_ID, torch_dtype=torch.bfloat16, device_map="cpu", trust_remote_code=True
    )
    model = PeftModel.from_pretrained(base, ADAPTER_DIR)
    merged = model.merge_and_unload()
    merged.save_pretrained(OUT_DIR, safe_serialization=True)
    AutoProcessor.from_pretrained(BASE_ID, trust_remote_code=True).save_pretrained(OUT_DIR)
    print("Merged model saved to", OUT_DIR)


if __name__ == "__main__":
    main()
