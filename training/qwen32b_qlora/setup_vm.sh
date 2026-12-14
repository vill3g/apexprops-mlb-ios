#!/usr/bin/env bash
set -euo pipefail

# Bootstrap script for qwen-7b-l4 (1x NVIDIA L4 24GB)
sudo apt-get update -y
sudo apt-get install -y python3-venv python3-pip tmux

python3 -m venv ~/qwen_env
source ~/qwen_env/bin/activate

pip install --upgrade pip
pip install torch torchvision --index-url https://download.pytorch.org/whl/cu124
pip install "transformers>=4.49.0" "peft>=0.14.0" "trl>=0.15.0" "bitsandbytes>=0.45.0" "accelerate>=1.3.0" "datasets>=3.2.0" qwen-vl-utils

nvidia-smi
echo "Environment ready."
