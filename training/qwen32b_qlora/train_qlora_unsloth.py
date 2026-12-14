"""Unsloth QLoRA fine-tuning script for Qwen2.5-32B-Instruct on 1x NVIDIA L4 (24GB).

Uses 4-bit NF4 + Unsloth gradient checkpointing + sequence packing (packing=True)
and exports a merged Q4_K_M GGUF for Ollama serving.
"""

from __future__ import annotations

import argparse
from pathlib import Path

from unsloth import FastLanguageModel
import torch
from datasets import load_dataset
from trl import SFTConfig, SFTTrainer


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--model-id", default="Qwen/Qwen2.5-32B-Instruct")
    parser.add_argument("--train-file", type=Path, default=Path("data_curated_v2/train.jsonl"))
    parser.add_argument("--val-file", type=Path, default=Path("data_curated_v2/val.jsonl"))
    parser.add_argument("--output-dir", type=Path, default=Path("outputs/qwen25_32b_kalshi_qlora"))
    parser.add_argument("--gguf-dir", type=Path, default=Path("outputs/qwen25_32b_kalshi_gguf"))
    parser.add_argument("--epochs", type=float, default=1.0)
    parser.add_argument("--lr", type=float, default=1e-4)
    parser.add_argument("--batch-size", type=int, default=1)
    parser.add_argument("--grad-accum", type=int, default=8)
    parser.add_argument("--max-seq-len", type=int, default=768)
    parser.add_argument("--lora-r", type=int, default=16)
    parser.add_argument("--lora-alpha", type=int, default=32)
    parser.add_argument("--save-steps", type=int, default=100)
    parser.add_argument("--eval-steps", type=int, default=100)
    parser.add_argument("--skip-gguf", action="store_true")
    parser.add_argument("--resume", action="store_true")
    args = parser.parse_args()

    model, tokenizer = FastLanguageModel.from_pretrained(
        model_name=args.model_id,
        max_seq_length=args.max_seq_len,
        dtype=torch.bfloat16,
        load_in_4bit=True,
    )

    model = FastLanguageModel.get_peft_model(
        model,
        r=args.lora_r,
        lora_alpha=args.lora_alpha,
        lora_dropout=0.0,
        bias="none",
        target_modules=[
            "q_proj",
            "k_proj",
            "v_proj",
            "o_proj",
            "gate_proj",
            "up_proj",
            "down_proj",
        ],
        use_gradient_checkpointing="unsloth",
        random_state=42,
    )

    dataset = load_dataset(
        "json",
        data_files={"train": str(args.train_file), "validation": str(args.val_file)},
    )

    def format_chat(example):
        return {
            "text": tokenizer.apply_chat_template(
                example["messages"],
                tokenize=False,
                add_generation_prompt=False,
            )
        }

    dataset = dataset.map(format_chat, remove_columns=["messages"])

    sft_config = SFTConfig(
        output_dir=str(args.output_dir),
        dataset_text_field="text",
        max_length=args.max_seq_len,
        packing=True,
        per_device_train_batch_size=args.batch_size,
        per_device_eval_batch_size=args.batch_size,
        gradient_accumulation_steps=args.grad_accum,
        learning_rate=args.lr,
        num_train_epochs=args.epochs,
        lr_scheduler_type="cosine",
        warmup_ratio=0.05,
        optim="paged_adamw_8bit",
        bf16=True,
        logging_steps=10,
        eval_strategy="steps",
        eval_steps=args.eval_steps,
        save_strategy="steps",
        save_steps=args.save_steps,
        save_total_limit=2,
        report_to="none",
    )

    trainer = SFTTrainer(
        model=model,
        processing_class=tokenizer,
        train_dataset=dataset["train"],
        eval_dataset=dataset["validation"],
        args=sft_config,
    )

    resume_ckpt = None
    if args.resume and args.output_dir.exists():
        ckpts = sorted(args.output_dir.glob("checkpoint-*"), key=lambda p: int(p.name.split("-")[-1]) if p.name.split("-")[-1].isdigit() else -1)
        if ckpts:
            resume_ckpt = str(ckpts[-1])
            print(f"Resuming from checkpoint: {resume_ckpt}")

    trainer.train(resume_from_checkpoint=resume_ckpt)

    final_adapter = args.output_dir / "final_adapter"
    model.save_pretrained(str(final_adapter))
    tokenizer.save_pretrained(str(final_adapter))
    print(f"Saved final LoRA adapter to {final_adapter}")

    if not args.skip_gguf:
        args.gguf_dir.mkdir(parents=True, exist_ok=True)
        print(f"Exporting merged Q4_K_M GGUF to {args.gguf_dir}...")
        model.save_pretrained_gguf(
            str(args.gguf_dir),
            tokenizer,
            quantization_method="q4_k_m",
        )
        print(f"GGUF export complete in {args.gguf_dir}")


if __name__ == "__main__":
    main()
