#!/usr/bin/env bash
set -e

echo "============================================================"
echo "Nightly Student-Teacher RL Optimization Started: $(date -u)"
echo "Target Model: Qwen-Trader-14B (Student) <- Gemini Swarm (Teacher)"
echo "============================================================"

PROJECT_DIR="/home/Vill3/qwen_rl"
DATA_DIR="${PROJECT_DIR}/data"
OUTPUT_DIR="${PROJECT_DIR}/output"
PYTHON_BIN="/home/Vill3/qwen_env/bin/python"

mkdir -p "${DATA_DIR}" "${OUTPUT_DIR}"

# 1. Stop Ollama to release 24GB L4 VRAM for Unsloth training
echo "[Step 1/5] Pausing Ollama service to free GPU memory..."
sudo systemctl stop ollama || true
sleep 3

# Verify GPU VRAM is completely free
nvidia-smi

# 2. Run Policy Gradient / Advantage Weighted Optimization
echo "[Step 2/5] Running Unsloth Policy Optimization..."
cd "${PROJECT_DIR}"
${PYTHON_BIN} train_grpo_unsloth.py

# 3. Export & Merge LoRA Adapter to GGUF + Modelfile
echo "[Step 3/5] Exporting optimized adapter to GGUF..."
if [ -f "merge_adapter.py" ]; then
    ${PYTHON_BIN} merge_adapter.py --lora-dir "${OUTPUT_DIR}/qwen14b_rl_lora" --gguf-dir "${OUTPUT_DIR}/qwen14b_gguf" --model-name "qwen-trader-14b"
fi

# 4. Restart Ollama Service & Register Updated Model
echo "[Step 4/5] Restarting Ollama service..."
sudo systemctl start ollama
sleep 5
if [ -f "${OUTPUT_DIR}/Modelfile" ]; then
    echo "Registering updated qwen-trader-14b in Ollama..."
    ollama create qwen-trader-14b -f "${OUTPUT_DIR}/Modelfile"
    ollama create ShadowTradeAi-14B -f "${OUTPUT_DIR}/Modelfile"
fi

# 5. Pre-warm both qwen3-vl-surveys and qwen-trader-14b in VRAM (keep_alive: -1)
echo "[Step 5/5] Pre-warming qwen3-vl-surveys and qwen-trader-14b in GPU VRAM (keep_alive: -1)..."
curl -s http://127.0.0.1:11434/api/generate -d '{
    "model": "qwen3-vl-surveys:latest",
    "prompt": "Ready",
    "keep_alive": -1
}' > /dev/null || true
curl -s http://127.0.0.1:11434/api/generate -d '{
    "model": "qwen-trader-14b",
    "prompt": "Hello",
    "keep_alive": -1
}' > /dev/null || true
ollama ps || true

echo "============================================================"
echo "SUCCESS: Nightly RL Training Cycle Completed at $(date -u)!"
echo "Both qwen3-vl-surveys and qwen-trader-14b are co-resident in L4 VRAM."
echo "============================================================"
