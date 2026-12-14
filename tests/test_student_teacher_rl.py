"""
Automated Unit Test Suite for Student-Teacher Reinforcement Learning Pipeline.
Tests Paired Rollout Logger, Settlement Reconciliation, Swarm Drift Monitor, and Reward Evaluator.
"""

import os
import sys
import unittest
import json
import tempfile
from pathlib import Path

# Add project root to sys.path
REPO_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO_ROOT))

from backend.btc.paired_rollout_logger import (
    record_paired_evaluation,
    attach_settlement_outcome,
    get_paired_alignment_summary
)
from backend.btc.swarm_drift_monitor import get_swarm_drift_metrics
from training.qwen_rl.reward_evaluator import (
    compute_grpo_reward,
    score_cot_alignment,
    score_pnl_outcome,
    check_spoof_trap_penalty
)


class TestStudentTeacherRL(unittest.TestCase):

    def test_01_record_and_settle_paired_rollout(self):
        interval_id = "KXBTC15M-TEST-UNIT-01"
        rec = record_paired_evaluation(
            interval_id=interval_id,
            asset="BTC",
            spot_price=90200.0,
            strike_price=90150.0,
            sec_elapsed=120.0,
            market_features={"obi": 0.15, "cvd": 50.0, "rsi": 62.0},
            gemini_teacher={
                "direction": "YES",
                "confidence": 80.0,
                "reason": "Macro bull trend with 1m EMA9 > EMA21 staircase. Spot +0.05% cushion above strike.",
                "model": "gemini-3.8-flash"
            },
            qwen_student={
                "direction": "YES",
                "confidence": 76.0,
                "reason": "Spot above strike with positive CVD flow and rising EMA9.",
                "model": "qwen-trader-14b"
            }
        )
        self.assertEqual(rec["interval_id"], interval_id)
        self.assertEqual(rec["gemini_teacher"]["direction"], "YES")
        self.assertEqual(rec["qwen_student"]["direction"], "YES")
        self.assertIsNone(rec["settlement"])

        # Attach settlement
        updated = attach_settlement_outcome(
            interval_id=interval_id,
            settled_price=90210.0,
            outcome="YES",
            strike_price=90150.0,
            realized_pnl_cents=45.0,
            fee_drag_cents=2.0
        )
        self.assertGreaterEqual(updated, 1)

    def test_02_reward_evaluator_scoring(self):
        student = {
            "direction": "YES",
            "confidence": 82,
            "reasoning": "Macro bull trend. Spot +0.06% cushion above strike. L2 book ask wall absorbed by CVD buy flow. Target ask $0.62 in positive EV corridor."
        }
        teacher = {
            "reasoning": "Macro bull trend dominant. Spot cleared strike with positive CVD."
        }
        settlement = {
            "outcome": "YES",
            "is_chop_deadzone": False
        }
        
        rewards = compute_grpo_reward(student, teacher, settlement, spot=90200, strike=90150)
        self.assertGreater(rewards["pnl_reward"], 0.7)
        self.assertEqual(rewards["cot_alignment_reward"], 1.0)
        self.assertEqual(rewards["spoof_penalty"], 0.0)
        self.assertGreater(rewards["total_reward"], 0.8)

    def test_03_spoof_trap_penalty(self):
        # Spot is above strike ($90,200 vs $90,000), but student bet NO on an ask wall
        pen = check_spoof_trap_penalty(
            student_direction="NO",
            student_cot="Selling into the large ask wall on L2 book.",
            spot=90200.0,
            strike=90000.0
        )
        self.assertEqual(pen, -1.0)

    def test_04_drift_monitor_metrics(self):
        metrics = get_swarm_drift_metrics(window_size=50)
        self.assertIn("status", metrics)
        self.assertIn("consensus_agreement_pct", metrics)
        self.assertIn("teacher_fidelity_pct", metrics)


if __name__ == "__main__":
    unittest.main()
