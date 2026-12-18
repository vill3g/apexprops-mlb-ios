"""
Swarm Consensus & Drift Monitor.
Computes real-time agreement metrics and CoT fidelity between Gemini Swarm (Teacher) and Local Swarm 14B (Student).
"""

from __future__ import annotations
import logging
from typing import Dict, Any
from backend.btc.paired_rollout_logger import get_paired_alignment_summary

logger = logging.getLogger(__name__)


def get_swarm_drift_metrics(window_size: int = 200) -> Dict[str, Any]:
    """
    Returns high-level alignment, consensus rate, and fidelity metrics
    between Teacher (Gemini) and Student (Qwen-14B).
    """
    try:
        summary = get_paired_alignment_summary(limit=window_size)
        
        # Qualitative health classification
        consensus = summary.get("consensus_rate", 0.0)
        fidelity = summary.get("qwen_teacher_fidelity", 0.0)
        total = summary.get("total_paired", 0)
        
        if total == 0:
            status = "COLLECTING_INITIAL_PAIRS"
            grade = "INITIALIZING"
        elif consensus >= 80.0 and fidelity >= 75.0:
            status = "GOD_TIER_CLONE"
            grade = "A+"
        elif consensus >= 70.0:
            status = "STRONG_ALIGNMENT"
            grade = "A"
        elif consensus >= 55.0:
            status = "MODERATE_DIVERGENCE"
            grade = "B"
        else:
            status = "HIGH_DRIFT_RETRAINING_RECOMMENDED"
            grade = "C"

        return {
            "status": status,
            "grade": grade,
            "total_paired_evaluations": total,
            "consensus_agreement_pct": consensus,
            "teacher_fidelity_pct": fidelity,
            "gemini_pass_rate_pct": summary.get("gemini_pass_rate", 0.0),
            "qwen_pass_rate_pct": summary.get("qwen_pass_rate", 0.0),
            "recommended_action": (
                "Continue live dual evaluation"
                if consensus >= 70.0
                else "Nightly GRPO training step queued"
            )
        }
    except Exception as e:
        logger.error(f"[SwarmDrift] Error computing drift metrics: {e}")
        return {
            "status": "ERROR",
            "grade": "N/A",
            "error": str(e)
        }
