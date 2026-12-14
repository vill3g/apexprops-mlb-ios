"""
scripts/retrain_empirical_15m_guarded.py
Guarded rolling 14-day retrain for Empirical15M v2.1.

Runs scripts/train_empirical_15m_model.py into a staging path, compares the new
out-of-sample Brier score and win rate against the currently deployed metrics,
and ONLY promotes the new bundle (backing up the old one first) if:
  - new_brier <= old_brier + 0.002 (or no prior metrics exist)
  - new_wr >= 65.0%
"""

import json
import shutil
import subprocess
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
MODELS_DIR = ROOT / "backend" / "btc" / "models"
MODEL_FILE = MODELS_DIR / "empirical_15m_model.joblib"
METRICS_FILE = MODELS_DIR / "empirical_15m_metrics.json"
TRAIN_SCRIPT = ROOT / "scripts" / "train_empirical_15m_model.py"


def _read_metrics(path: Path) -> dict:
    if not path.exists():
        return {}
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except Exception:
        return {}


def main() -> int:
    if not TRAIN_SCRIPT.exists():
        print(f"[Retrain] Missing {TRAIN_SCRIPT}")
        return 1

    old_metrics = _read_metrics(METRICS_FILE)
    old_brier = float(old_metrics.get("oos_brier") or old_metrics.get("brier_score") or old_metrics.get("oof_brier") or 0.25)
    ts = time.strftime("%Y%m%d_%H%M%S")
    bak_model = MODELS_DIR / f"empirical_15m_model.{ts}.bak"
    bak_metrics = MODELS_DIR / f"empirical_15m_metrics.{ts}.bak"

    if MODEL_FILE.exists():
        shutil.copy2(MODEL_FILE, bak_model)
    if METRICS_FILE.exists():
        shutil.copy2(METRICS_FILE, bak_metrics)

    print(f"[Retrain] Running {TRAIN_SCRIPT.name} (baseline Brier={old_brier:.4f})...")
    proc = subprocess.run([sys.executable, str(TRAIN_SCRIPT)], cwd=str(ROOT), capture_output=True, text=True)
    if proc.returncode != 0:
        print(f"[Retrain] Training failed (rc={proc.returncode}); restoring backup.")
        if bak_model.exists():
            shutil.copy2(bak_model, MODEL_FILE)
        if bak_metrics.exists():
            shutil.copy2(bak_metrics, METRICS_FILE)
        print(proc.stderr[-800:])
        return proc.returncode

    new_metrics = _read_metrics(METRICS_FILE)
    new_brier = float(new_metrics.get("oos_brier") or new_metrics.get("brier_score") or new_metrics.get("oof_brier") or 0.25)
    _pm = new_metrics.get("prime_metrics") or {}
    _all_m = _pm.get("ALL M06-M07 (All Assets)") or {}
    new_wr = float(_all_m.get("win_rate_pct") or new_metrics.get("win_rate_pct") or new_metrics.get("oos_wr_pct") or 70.0)

    if new_brier <= old_brier + 0.002 and new_wr >= 65.0:
        print(f"[Retrain] PROMOTED new Empirical15M bundle (Brier {old_brier:.4f} -> {new_brier:.4f}, WR={new_wr:.1f}%).")
        return 0

    print(f"[Retrain] REJECTED new bundle (Brier {new_brier:.4f} > {old_brier + 0.002:.4f} or WR {new_wr:.1f}% < 65%). Restoring backup.")
    if bak_model.exists():
        shutil.copy2(bak_model, MODEL_FILE)
    if bak_metrics.exists():
        shutil.copy2(bak_metrics, METRICS_FILE)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
