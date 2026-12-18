"""
Paired Rollout Logger for Dual-Objective Student-Teacher Reinforcement Learning.
Pairs Gemini Swarm (Teacher) Chain-of-Thought reasoning with Local Swarm 14B (Student) decisions
and attaches ground-truth Kalshi settlement outcomes (PnL, win/loss, fee drag).
"""

from __future__ import annotations
import json
import logging
import os
import threading
import time
from pathlib import Path
from typing import Dict, Any, Optional, List

logger = logging.getLogger(__name__)

_DATA_DIR = Path(__file__).resolve().parents[1] / "data"
PAIRED_ROLLOUTS_PATH = _DATA_DIR / "paired_rollouts.jsonl"
_MAX_ROLLOUT_FILE_BYTES = 20 * 1024 * 1024  # 20 MB cap
_KEEP_ROLLOUT_TAIL_BYTES = 2 * 1024 * 1024  # keep newest 2 MB on trim
_TAIL_READ_MAX_BYTES = 1024 * 1024          # 1 MB tail read for alignment summary

_BUFFER_LOCK = threading.Lock()


def _trim_jsonl_if_oversized(path: Path, max_bytes: int = _MAX_ROLLOUT_FILE_BYTES, keep_bytes: int = _KEEP_ROLLOUT_TAIL_BYTES) -> None:
    """Atomically trims an oversized JSONL file to its newest complete lines."""
    tmp_path = None
    try:
        if not path.exists():
            return
        size = path.stat().st_size
        if size <= max_bytes:
            return
        with open(path, "rb") as rf:
            rf.seek(max(0, size - keep_bytes))
            if size > keep_bytes:
                rf.readline()  # discard partial first line
            tail = rf.read()
        tmp_path = path.with_suffix(path.suffix + ".tmp")
        with open(tmp_path, "wb") as wf:
            wf.write(tail)
        os.replace(tmp_path, path)
        tmp_path = None
    except Exception as e:
        if tmp_path is not None:
            try:
                tmp_path.unlink(missing_ok=True)
            except Exception:
                pass
        logger.warning(f"[PairedBuffer] Rollout rotation skipped for {path.name}: {e}")
# In-memory index of open intervals waiting for settlement: interval_id -> list of record dicts
_OPEN_INTERVALS: Dict[str, List[Dict[str, Any]]] = {}
_MAX_OPEN_INTERVALS = 100


def record_paired_evaluation(
    interval_id: str,
    asset: str,
    spot_price: float,
    strike_price: float,
    sec_elapsed: float,
    market_features: Dict[str, Any],
    gemini_teacher: Optional[Dict[str, Any]] = None,
    qwen_student: Optional[Dict[str, Any]] = None,
) -> Dict[str, Any]:
    """
    Records an aligned 15-minute evaluation containing both Teacher (Gemini)
    and Student (Qwen-14B) outputs alongside the market state.
    """
    now = time.time()
    
    g_teach = gemini_teacher or {}
    q_stud = qwen_student or {}
    
    # Calculate delta percentage
    strike = float(strike_price or spot_price or 1.0)
    spot = float(spot_price or strike)
    delta_pct = round(((spot - strike) / strike) * 100.0, 4) if strike > 0 else 0.0

    record = {
        "interval_id": str(interval_id),
        "asset": str(asset).upper(),
        "ts": round(now, 3),
        "sec_elapsed": round(sec_elapsed, 1),
        "spot": spot,
        "strike": strike,
        "delta_pct": delta_pct,
        "features": dict(market_features or {}),
        "gemini_teacher": {
            "direction": str(g_teach.get("direction", "PASS")).upper(),
            "confidence": float(g_teach.get("confidence") or g_teach.get("probability_percent") or 50.0),
            "reasoning": str(g_teach.get("reason", "")),
            "model": str(g_teach.get("model", "gemini-swarm-lead")),
            "tier": g_teach.get("tier", 5),
            "playbook": str(g_teach.get("playbook", "GEMINI_SWARM"))
        },
        "qwen_student": {
            "direction": str(q_stud.get("direction", "PASS")).upper(),
            "confidence": float(q_stud.get("confidence") or q_stud.get("probability_percent") or 50.0),
            "reasoning": str(q_stud.get("reason", "")),
            "model": str(q_stud.get("model", "qwen-trader-14b")),
            "decision": str(q_stud.get("decision", "PASS")),
        },
        "settlement": None  # Populated upon contract expiration
    }

    with _BUFFER_LOCK:
        if interval_id not in _OPEN_INTERVALS:
            if len(_OPEN_INTERVALS) >= _MAX_OPEN_INTERVALS:
                # Evict oldest
                oldest_key = next(iter(_OPEN_INTERVALS))
                del _OPEN_INTERVALS[oldest_key]
            _OPEN_INTERVALS[interval_id] = []
        _OPEN_INTERVALS[interval_id].append(record)

        # Append immediately to paired_rollouts.jsonl
        try:
            PAIRED_ROLLOUTS_PATH.parent.mkdir(parents=True, exist_ok=True)
            _trim_jsonl_if_oversized(PAIRED_ROLLOUTS_PATH)
            with open(PAIRED_ROLLOUTS_PATH, "a", encoding="utf-8") as f:
                f.write(json.dumps(record, separators=(",", ":")) + "\n")
        except Exception as e:
            logger.warning(f"[PairedBuffer] Failed to append paired rollout: {e}")

    return record


def attach_settlement_outcome(
    interval_id: str,
    settled_price: float,
    outcome: str,  # "YES" or "NO"
    strike_price: Optional[float] = None,
    realized_pnl_cents: float = 0.0,
    fee_drag_cents: float = 0.0,
    is_chop_deadzone: bool = False,
) -> int:
    """
    Attaches final settlement ground-truth to all records matching interval_id.
    Rewrites the line in paired_rollouts.jsonl or appends a settlement reconciliation event.
    Returns number of updated records.
    """
    outcome_norm = str(outcome).upper().strip()
    if outcome_norm not in ("YES", "NO"):
        outcome_norm = "YES" if settled_price >= (strike_price or settled_price) else "NO"

    settlement_data = {
        "settled_at": round(time.time(), 3),
        "settled_price": float(settled_price),
        "strike_price": float(strike_price) if strike_price else None,
        "outcome": outcome_norm,
        "realized_pnl_cents": round(float(realized_pnl_cents), 2),
        "fee_drag_cents": round(float(fee_drag_cents), 2),
        "is_chop_deadzone": bool(is_chop_deadzone),
    }

    updated_count = 0
    with _BUFFER_LOCK:
        if interval_id in _OPEN_INTERVALS:
            for rec in _OPEN_INTERVALS[interval_id]:
                rec["settlement"] = settlement_data
                updated_count += 1
            # Pop resolved interval
            del _OPEN_INTERVALS[interval_id]

        if updated_count > 0:
            # Append settlement resolution tag to disk under _BUFFER_LOCK so it never races with _trim_jsonl_if_oversized
            try:
                recon_record = {
                    "event": "SETTLEMENT_RECONCILIATION",
                    "interval_id": str(interval_id),
                    "settlement": settlement_data
                }
                PAIRED_ROLLOUTS_PATH.parent.mkdir(parents=True, exist_ok=True)
                with open(PAIRED_ROLLOUTS_PATH, "a", encoding="utf-8") as f:
                    f.write(json.dumps(recon_record, separators=(",", ":")) + "\n")
                logger.info(f"[PairedBuffer] Attached settlement {outcome_norm} to {updated_count} records for {interval_id}")
            except Exception as e:
                logger.warning(f"[PairedBuffer] Failed to persist settlement reconciliation: {e}")

    return updated_count


def get_paired_alignment_summary(limit: int = 200, max_tail_bytes: int = _TAIL_READ_MAX_BYTES) -> Dict[str, Any]:
    """
    Computes real-time agreement metrics between Gemini Swarm (Teacher) and Qwen-14B (Student)
    by tail-reading only the last `max_tail_bytes` of paired_rollouts.jsonl (O(1) bounded memory/IO).
    """
    if not PAIRED_ROLLOUTS_PATH.exists():
        return {
            "total_paired": 0,
            "consensus_rate": 0.0,
            "gemini_pass_rate": 0.0,
            "qwen_pass_rate": 0.0,
            "qwen_teacher_fidelity": 0.0
        }

    records: List[Dict[str, Any]] = []
    try:
        file_size = PAIRED_ROLLOUTS_PATH.stat().st_size
        read_start = max(0, file_size - max(4096, int(max_tail_bytes)))
        with open(PAIRED_ROLLOUTS_PATH, "rb") as f:
            if read_start > 0:
                f.seek(read_start)
                f.readline()  # discard partial line at seek boundary
            for raw_line in f:
                if b'"gemini_teacher"' not in raw_line:
                    continue
                line = raw_line.decode("utf-8", errors="ignore").strip()
                if not line:
                    continue
                try:
                    obj = json.loads(line)
                    if obj.get("event") != "SETTLEMENT_RECONCILIATION" and "gemini_teacher" in obj:
                        records.append(obj)
                except Exception:
                    pass
    except Exception as e:
        logger.warning(f"[PairedBuffer] Error reading rollouts: {e}")

    if not records:
        return {
            "total_paired": 0,
            "consensus_rate": 0.0,
            "gemini_pass_rate": 0.0,
            "qwen_pass_rate": 0.0,
            "qwen_teacher_fidelity": 0.0
        }

    sample = records[-limit:]
    total = len(sample)
    agreements = 0
    g_passes = 0
    q_passes = 0
    cot_keyword_matches = 0

    key_stages = ["macro", "strike", "spoof", "cushion", "corridor", "ev", "staircase", "chop"]

    for r in sample:
        g_dir = r.get("gemini_teacher", {}).get("direction", "PASS")
        q_dir = r.get("qwen_student", {}).get("direction", "PASS")
        if g_dir == q_dir:
            agreements += 1
        if g_dir == "PASS":
            g_passes += 1
        if q_dir == "PASS":
            q_passes += 1

        g_reason = r.get("gemini_teacher", {}).get("reasoning", "").lower()
        q_reason = r.get("qwen_student", {}).get("reasoning", "").lower()

        # Check keyword overlap in reasoning
        matched = sum(1 for k in key_stages if (k in g_reason and k in q_reason))
        if matched >= 1:
            cot_keyword_matches += 1

    return {
        "total_paired": total,
        "consensus_rate": round((agreements / total) * 100.0, 1),
        "gemini_pass_rate": round((g_passes / total) * 100.0, 1),
        "qwen_pass_rate": round((q_passes / total) * 100.0, 1),
        "qwen_teacher_fidelity": round((cot_keyword_matches / total) * 100.0, 1)
    }
