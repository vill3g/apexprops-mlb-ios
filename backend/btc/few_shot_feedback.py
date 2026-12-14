"""
backend/btc/few_shot_feedback.py
In-Context Few-Shot Execution Feedback for Gemini 15M Gate.

Fetches the most recent closed trades for the current asset and summarizes:
  - Entry direction vs actual outcome (WIN vs LOSS).
  - Entry price vs settlement price.
  - Root cause / failure diagnosis if loss, or catalyst driver if win.
  - Actionable avoidance rule derived from loss analysis (Upgrade 4).

Injected into the prompt so Gemini has live session self-correction memory.
"""

import json
import logging
from typing import Any, Dict, List, Optional
from backend.database.models import get_db_connection

logger = logging.getLogger(__name__)


def get_recent_execution_feedback(asset: str = "BTC", limit: int = 5) -> List[Dict[str, Any]]:
    """
    Returns the last N closed trades for the asset with clear post-mortem lessons
    and explicit actionable avoidance rules.
    """
    feedback = []
    a_up = str(asset or "BTC").upper().strip()
    ticker_prefix = f"KX{a_up}15M%"

    try:
        with get_db_connection() as conn:
            c = conn.cursor()
            c.execute("""
                SELECT ticker, side, entry_price, exit_price, pnl, exit_reason, catalysts, raw_json, timestamp
                FROM trades
                WHERE (ticker LIKE ? OR ticker LIKE ?) AND status = 'CLOSED' AND pnl IS NOT NULL
                ORDER BY rowid DESC
                LIMIT ?
            """, (ticker_prefix, f"%{a_up}%", limit * 2))
            rows = c.fetchall()

            for r in rows:
                if len(feedback) >= limit:
                    break
                tk, side, entry, exit_p, pnl, exit_reason, catalysts, raw_json, ts = r
                if raw_json:
                    try:
                        rj_obj = json.loads(raw_json) if isinstance(raw_json, str) else raw_json
                        t_asset = (rj_obj.get("loss_analysis", {}) or {}).get("asset") or rj_obj.get("asset")
                        if t_asset and str(t_asset).upper().strip() != a_up:
                            continue
                    except Exception:
                        pass
                if a_up not in str(tk).upper():
                    continue

                pnl_f = float(pnl or 0.0)
                entry_f = float(entry or 0.0)
                exit_f = float(exit_p or 0.0) if exit_p is not None else (1.0 if pnl_f > 0 else 0.0)
                is_win = pnl_f > 0

                lesson = ""
                category = "STANDARD_EXECUTION"
                avoidance_rule = ""
                metrics_context = {}

                if raw_json:
                    try:
                        d = json.loads(raw_json) if isinstance(raw_json, str) else raw_json
                        if "loss_analysis" in d:
                            la = d["loss_analysis"]
                            category = str(la.get("category", "LOSS"))
                            lesson = str(la.get("summary", ""))
                            if "rsi_at_entry" in la:
                                metrics_context["rsi"] = la["rsi_at_entry"]
                            if "cvd_at_entry" in la:
                                metrics_context["cvd"] = la["cvd_at_entry"]
                            if "min_bb_b" in la:
                                metrics_context["bb_b"] = la["min_bb_b"]
                    except Exception:
                        pass

                if not lesson:
                    if is_win:
                        lesson = f"Clean trend expansion and follow-through in direction ({side}); settled in-the-money."
                    else:
                        er = str(exit_reason or "")
                        if "STOP_LOSS" in er:
                            lesson = f"Contract dropped {er}; market momentum reversed against entry."
                        elif exit_f == 0.0:
                            lesson = f"Settled at $0.00; spot crossed back over strike line into expiration."
                        else:
                            lesson = f"Trade exited at {exit_f*100:.0f}c with ${pnl_f:+.2f} PnL."

                # Formulate actionable directive for Gemini
                if not is_win:
                    if "FALSE_BREAKOUT_OVERSOLD" in category or "OVERSOLD" in lesson.upper():
                        avoidance_rule = "DO NOT enter NO when RSI < 35 or BB %b < 0.15; market is prone to sharp mean-reversion short squeezes."
                    elif "ORDERBOOK_CVD_DIVERGENCE" in category or "CVD" in lesson.upper():
                        avoidance_rule = f"DO NOT enter {side} against dominant spot orderbook taker CVD volume delta; align with institutional aggressor flow."
                    elif "PIN_RISK" in category or "DEADZONE" in category:
                        avoidance_rule = "DO NOT enter when spot is within deadzone distance of strike; variance is excessive."
                    else:
                        avoidance_rule = f"Avoid repeating {side} if current indicators mirror this failed regime."
                else:
                    avoidance_rule = f"Replicate {side} setup if momentum and institutional order flow confirm."

                item = {
                    "contract": tk,
                    "call": side,
                    "outcome": "WIN" if is_win else "LOSS",
                    "entry_cents": round(entry_f * 100, 1),
                    "exit_cents": round(exit_f * 100, 1),
                    "pnl": round(pnl_f, 2),
                    "category": category,
                    "post_mortem_lesson": lesson,
                    "actionable_rule": avoidance_rule,
                }
                if metrics_context:
                    item["metrics_at_entry"] = metrics_context
                feedback.append(item)
    except Exception as e:
        logger.debug(f"[FewShotFeedback] Error querying recent trade memory: {e}")

    return feedback
