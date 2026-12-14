"""
Multi-Objective Institutional Reward Evaluator for Student-Teacher Reinforcement Learning.
Combines Ground-Truth Settlement PnL with Gemini Swarm 4-Stage CoT Trajectory Alignment.
"""

from __future__ import annotations
import json
import logging
import re
from typing import Dict, Any, Tuple

logger = logging.getLogger(__name__)

# Key vocabulary expected in Gemini 4-stage deductive reasoning
STAGE_1_KEYWORDS = ("macro", "ema9", "ema21", "trend", "adx", "bear", "bull", "regime")
STAGE_2_KEYWORDS = ("strike", "spot", "cushion", "delta", "separation", "pin", "dead-zone", "deadzone", "chop")
STAGE_3_KEYWORDS = ("tape", "obi", "cvd", "spoof", "absorption", "wall", "orderbook", "flow", "imbalance")
STAGE_4_KEYWORDS = ("corridor", "ev", "ask", "fee", "asymmetric", "payout", "risk", "ceiling")


def score_cot_alignment(student_cot: str, teacher_cot: str = "") -> float:
    """
    Evaluates how closely the student's reasoning follows the 4-stage deductive thought process.
    Returns a score between 0.0 and 1.0.
    """
    if not student_cot or len(student_cot) < 15:
        return 0.0
    
    s_low = student_cot.lower()
    
    score = 0.0
    # Stage 1: Macro / Trend
    if any(k in s_low for k in STAGE_1_KEYWORDS):
        score += 0.25
        
    # Stage 2: Mathematical Strike Cushion
    if any(k in s_low for k in STAGE_2_KEYWORDS):
        score += 0.25
        
    # Stage 3: Tape vs Book Spoof Reconciliation
    if any(k in s_low for k in STAGE_3_KEYWORDS):
        score += 0.25
        
    # Stage 4: EV Corridor
    if any(k in s_low for k in STAGE_4_KEYWORDS):
        score += 0.25
        
    return min(1.0, score)


def score_pnl_outcome(
    student_direction: str,
    settlement_outcome: str,
    confidence: float = 70.0,
    is_chop_deadzone: bool = False,
    missed_strong_trend: bool = False
) -> float:
    """
    Computes financial PnL / EV settlement reward.
    - Correct directional prediction: +1.0 * confidence_scaling
    - Disciplined PASS in chop / deadzone: +0.50 (Capital preservation)
    - Wrong directional trade: -1.50 * confidence_scaling
    - Lazy PASS in clean trending expansion: -0.20
    """
    s_dir = str(student_direction or "PASS").upper().strip()
    s_out = str(settlement_outcome or "PASS").upper().strip()
    conf_scale = max(0.50, min(1.0, float(confidence or 50.0) / 100.0))

    if s_dir in ("YES", "NO") and s_dir == s_out:
        # High-conviction winner
        return round(1.0 * conf_scale, 3)

    if s_dir in ("YES", "NO") and s_dir != s_out:
        # Catastrophic loss / wrong direction
        return round(-1.5 * conf_scale, 3)

    if s_dir == "PASS":
        if is_chop_deadzone or s_out not in ("YES", "NO"):
            # Capital Guard bonus for avoiding chop trap
            return 0.50
        elif missed_strong_trend:
            # Penalize sitting on hands during an obvious breakout
            return -0.20
        else:
            return 0.20

    return 0.0


def check_spoof_trap_penalty(student_direction: str, student_cot: str, spot: float, strike: float) -> float:
    """
    Checks if student fell for an L2 spoof wall trap:
    e.g. Spot >= Strike + 0.03%, but student called SHORT/NO citing an ask wall.
    """
    if strike <= 0 or spot <= 0:
        return 0.0
    
    delta_pct = (spot - strike) / strike
    s_dir = str(student_direction).upper()
    s_cot = str(student_cot).lower()
    
    # Bullish spot across strike, but traded NO due to ask wall
    if delta_pct >= 0.0003 and s_dir == "NO":
        if any(w in s_cot for w in ("ask wall", "obi", "sell wall", "resistance wall")):
            return -1.0  # Severe spoof trap penalty
            
    # Bearish spot across strike, but traded YES due to bid wall
    if delta_pct <= -0.0003 and s_dir == "YES":
        if any(w in s_cot for w in ("bid wall", "obi", "buy wall", "support wall")):
            return -1.0  # Severe spoof trap penalty
            
    return 0.0


def compute_grpo_reward(
    student_rollout: Dict[str, Any],
    gemini_teacher: Dict[str, Any],
    settlement: Dict[str, Any],
    spot: float = 0.0,
    strike: float = 0.0
) -> Dict[str, float]:
    """
    Calculates composite multi-objective reward for a student rollout.
    Returns dict with sub-scores and total_reward.
    """
    s_dir = student_rollout.get("direction", "PASS")
    s_conf = float(student_rollout.get("confidence", 50.0))
    s_cot = str(student_rollout.get("reasoning", ""))
    
    t_cot = str(gemini_teacher.get("reasoning", ""))
    
    out_dir = settlement.get("outcome", "PASS")
    is_chop = bool(settlement.get("is_chop_deadzone", False))
    
    r_pnl = score_pnl_outcome(
        student_direction=s_dir,
        settlement_outcome=out_dir,
        confidence=s_conf,
        is_chop_deadzone=is_chop
    )
    
    r_cot = score_cot_alignment(student_cot=s_cot, teacher_cot=t_cot)
    
    r_spoof_pen = check_spoof_trap_penalty(
        student_direction=s_dir,
        student_cot=s_cot,
        spot=spot,
        strike=strike
    )
    
    # Weighted composite: 60% Real PnL + 40% Deductive CoT alignment + Penalties
    total_reward = round((0.60 * r_pnl) + (0.40 * r_cot) + r_spoof_pen, 4)
    
    return {
        "pnl_reward": round(r_pnl, 4),
        "cot_alignment_reward": round(r_cot, 4),
        "spoof_penalty": round(r_spoof_pen, 4),
        "total_reward": total_reward
    }


def test_rewards():
    """Unit test suite for reward calculations."""
    # Test 1: High conviction winning trade
    s1 = {"direction": "YES", "confidence": 85, "reasoning": "Macro bull trend with 1m EMA9 > EMA21. Spot cleared strike by +0.05% cushion. L2 book ask wall absorbed by CVD buy flow. YES ask $0.62 in positive EV corridor."}
    g1 = {"reasoning": "Clear upward staircase trend, spot above strike with positive CVD."}
    settle1 = {"outcome": "YES", "is_chop_deadzone": False}
    res1 = compute_grpo_reward(s1, g1, settle1, spot=90050, strike=90000)
    assert res1["total_reward"] > 0.8, f"Test 1 failed: {res1}"
    
    # Test 2: Spoof wall trap (Spot above strike but called NO on ask wall)
    s2 = {"direction": "NO", "confidence": 80, "reasoning": "Large ask wall on L2 book with negative OBI."}
    settle2 = {"outcome": "YES", "is_chop_deadzone": False}
    res2 = compute_grpo_reward(s2, g1, settle2, spot=90050, strike=90000)
    assert res2["spoof_penalty"] == -1.0, f"Test 2 spoof trap failed: {res2}"
    assert res2["total_reward"] < -1.0, f"Test 2 failed: {res2}"
    
    # Test 3: Disciplined PASS in chop deadzone
    s3 = {"direction": "PASS", "confidence": 50, "reasoning": "Spot inside strike dead-zone with flat EMAs and low ADX chop. Standing down to guard capital."}
    settle3 = {"outcome": "PASS", "is_chop_deadzone": True}
    res3 = compute_grpo_reward(s3, g1, settle3, spot=90001, strike=90000)
    assert res3["pnl_reward"] == 0.50, f"Test 3 chop pass failed: {res3}"
    assert res3["total_reward"] > 0.4, f"Test 3 failed: {res3}"
    
    print("ALL REWARD EVALUATOR TESTS PASSED 100%!")

if __name__ == "__main__":
    test_rewards()
