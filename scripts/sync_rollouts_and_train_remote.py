"""
Syncs paired rollouts and RL training scripts from local Kalshi Trader host to L4 VM.
Optionally triggers the nightly RL optimization run.
"""

from __future__ import annotations
import os
import sys
import subprocess
import logging
from pathlib import Path

logging.basicConfig(level=logging.INFO, format="%(asctime)s [%(levelname)s] %(message)s")
logger = logging.getLogger("RL_Sync")

REPO_ROOT = Path(__file__).resolve().parents[1]
SSH_KEY = Path("C:/Users/Vill3/.ssh/google_compute_engine")
VM_HOST = "Vill3@34.73.0.219"
SSH_BIN = "C:/WINDOWS/System32/OpenSSH/ssh.exe"
SCP_BIN = "C:/WINDOWS/System32/OpenSSH/scp.exe"


def run_cmd(cmd_list):
    logger.info("Executing: %s", " ".join(cmd_list))
    res = subprocess.run(cmd_list, capture_output=True, text=True)
    if res.returncode != 0:
        logger.error("Command failed (code %d): %s\n%s", res.returncode, res.stdout, res.stderr)
        return False, res.stderr
    return True, res.stdout


def sync_to_vm(trigger_train: bool = False):
    logger.info("Connecting to L4 VM (%s)...", VM_HOST)
    
    # 1. Create remote directory structure
    ok, out = run_cmd([
        SSH_BIN, "-i", str(SSH_KEY), "-o", "StrictHostKeyChecking=no", "-o", "ConnectTimeout=10",
        VM_HOST, "mkdir -p /home/Vill3/qwen_rl/data /home/Vill3/qwen_rl/output"
    ])
    if not ok:
        logger.error("Failed to connect or create remote directory.")
        return False

    # 2. Files to upload
    files_to_sync = [
        (REPO_ROOT / "training" / "qwen_rl" / "reward_evaluator.py", "/home/Vill3/qwen_rl/reward_evaluator.py"),
        (REPO_ROOT / "training" / "qwen_rl" / "train_grpo_unsloth.py", "/home/Vill3/qwen_rl/train_grpo_unsloth.py"),
        (REPO_ROOT / "training" / "qwen_rl" / "merge_adapter.py", "/home/Vill3/qwen_rl/merge_adapter.py"),
        (REPO_ROOT / "training" / "qwen_rl" / "nightly_sync_and_train.sh", "/home/Vill3/qwen_rl/nightly_sync_and_train.sh"),
    ]
    
    rollouts_path = REPO_ROOT / "backend" / "data" / "paired_rollouts.jsonl"
    if rollouts_path.exists():
        files_to_sync.append((rollouts_path, "/home/Vill3/qwen_rl/data/paired_rollouts.jsonl"))

    for local_file, remote_path in files_to_sync:
        if local_file.exists():
            logger.info("Uploading %s -> %s...", local_file.name, remote_path)
            ok, out = run_cmd([
                SCP_BIN, "-i", str(SSH_KEY), "-o", "StrictHostKeyChecking=no",
                str(local_file), f"{VM_HOST}:{remote_path}"
            ])
            if not ok:
                logger.warning("Failed to upload %s", local_file.name)

    # 3. Make script executable
    run_cmd([
        SSH_BIN, "-i", str(SSH_KEY), "-o", "StrictHostKeyChecking=no",
        VM_HOST, "chmod +x /home/Vill3/qwen_rl/nightly_sync_and_train.sh"
    ])

    logger.info("Sync completed successfully.")

    if trigger_train:
        logger.info("Triggering remote nightly training pipeline...")
        ok, out = run_cmd([
            SSH_BIN, "-i", str(SSH_KEY), "-o", "StrictHostKeyChecking=no",
            VM_HOST, "bash /home/Vill3/qwen_rl/nightly_sync_and_train.sh"
        ])
        if ok:
            logger.info("Remote RL training output:\n%s", out)
        else:
            logger.error("Remote training error.")
            return False

    return True


if __name__ == "__main__":
    trigger = "--trigger-train" in sys.argv
    sync_to_vm(trigger_train=trigger)
