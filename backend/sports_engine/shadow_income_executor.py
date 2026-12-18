"""
Shadow Income Executor: Background autonomous execution cycle and manual execution bridge
for the Shadow Income Agent.
"""

import logging
import sqlite3
import time
from datetime import datetime
from zoneinfo import ZoneInfo
from typing import Dict, Any, List, Optional

from backend.sports_engine.shadow_income_manager import ShadowIncomeManager
from backend.sports_engine.shadow_income_ranker import ShadowIncomeRanker
from backend.database.models import get_user_by_id, DB_PATH as USERS_DB_PATH

logger = logging.getLogger(__name__)


class ShadowIncomeExecutor:
    """Handles execution, daily target locking, and profit preservation for Shadow Income."""

    @classmethod
    def execute_harvest_pick(cls, user_id: int, rank_num: int) -> Dict[str, Any]:
        """Executes a specific ranked harvest play (1..5)."""
        summary = ShadowIncomeManager.get_daily_summary(user_id)
        if summary.get("target_locked"):
            return {
                "status": "locked",
                "message": "Daily Wage Target is already locked for today. Trading is frozen to preserve profits."
            }

        # Strict concurrency check: max open trades at a time
        max_open = int(summary.get("max_open_trades") or 2)
        open_count = ShadowIncomeManager.get_open_allocations_count(user_id)
        if open_count >= max_open:
            return {
                "status": "error",
                "message": f"Maximum open trades limit reached ({open_count}/{max_open}). Wait for active trades to settle."
            }

        # Circuit Breaker Check: Max 2 daily settled losses to prevent drawdowns
        if ShadowIncomeManager.check_daily_loss_circuit_breaker(user_id):
            return {
                "status": "circuit_breaker",
                "message": "Daily 2-Loss Circuit Breaker active. Trading paused until tomorrow to preserve bankroll."
            }

        # Strict balance check: cannot place a new trade if available bankroll is exhausted
        available = float(summary.get("available_bankroll", 0.0))
        if available < 1.0:
            return {
                "status": "error",
                "message": f"Insufficient available allotted balance (${available:.2f} available). Wait for in-play singles to settle."
            }

        picks = summary.get("picks") or []
        # Prefer unplaced candidate first to avoid re-executing settled/placed picks
        target_pick = next((p for p in picks if int(p.get("rank_num") or 0) == rank_num and not p.get("is_placed")), None)
        if not target_pick:
            target_pick = next((p for p in picks if int(p.get("rank_num") or 0) == rank_num), None)

        if not target_pick:
            return {"status": "error", "message": f"Harvest Pick #{rank_num} not found."}

        ticker = target_pick["ticker"]
        # Honor configured harvest_stake_size / risk_pct_per_trade (capped to available bankroll)
        bankroll = float(summary.get("bankroll", 5.0))
        cfg = ShadowIncomeManager.get_user_config(user_id)
        cfg_stake = float(cfg.get("harvest_stake_size") or 0.0)
        cfg_risk_pct = float(cfg.get("risk_pct_per_trade") or 0.0)
        stage_norm = str(summary.get("stage") or "HARVEST").upper()
        if cfg_stake > 0.0 and (stage_norm == "HARVEST" or cfg_stake <= bankroll):
            target_wager = round(max(1.0, min(bankroll, cfg_stake)), 2)
        elif cfg_risk_pct > 0.0:
            # Safe micro-stake guard: cap at flat $1.00 if bankroll < $50; max 5% if bankroll >= $50
            if bankroll < 50.0:
                target_wager = 1.00
            else:
                safe_pct = min(5.0, cfg_risk_pct)
                target_wager = round(max(1.0, bankroll * (safe_pct / 100.0)), 2)
        else:
            target_wager = 1.00
        wager = min(float(target_pick.get("wager") or target_wager), available)
        team = target_pick["pick_name"]
        side = target_pick.get("side", "YES")

        from backend.database import order_intents
        _today_tag = datetime.now(ZoneInfo("America/New_York")).strftime("%Y-%m-%d")
        intent_key = order_intents.account_key_for_user(user_id)
        intent_ticker = f"HARVEST:{_today_tag}:{rank_num}:{ticker}"
        if not order_intents.claim(intent_key, intent_ticker, side=side):
            return {"status": "error", "message": f"Harvest #{rank_num} ({ticker}) already claimed (duplicate guard)."}
        try:
            from backend.routes.engine_sports import api_sports_combo_execute
            res = api_sports_combo_execute(
                event_tickers=ticker,
                trade_size=wager,
                teams=team,
                sides=side,
                user_id=user_id
            )

            is_ok = isinstance(res, dict) and (res.get("status") in ("success", "ok") or res.get("combo_executed"))
            if is_ok:
                order_intents.settle_outcome(intent_key, intent_ticker, {"success": True})
                order_id = res.get("combo_id") or res.get("order_id") or f"harvest_{int(time.time())}"
                try:
                    from backend.sports_engine.decision_log import log_bet
                    log_bet(user_id, "SHADOW_INCOME", [dict(target_pick)], wager, result=res)
                except Exception:
                    pass
                # Record in shadow_income_allocations
                ShadowIncomeManager.record_allocation(user_id, target_pick, order_id, status="PLACED")
                logger.info(f"[ShadowIncome] Successfully placed Harvest #{rank_num} ({team} @ ${wager:.2f}) for user {user_id}: {order_id}")
                return {"status": "success", "order_id": order_id, "message": f"Harvested Pick #{rank_num} ({team})"}
            else:
                order_intents.release(intent_key, intent_ticker)
                err_msg = res.get("error") or res.get("message") if isinstance(res, dict) else str(res)
                return {"status": "error", "message": err_msg or "Execution failed"}
        except Exception as e:
            order_intents.release(intent_key, intent_ticker)
            logger.error(f"[ShadowIncome] Execution exception: {e}")
            return {"status": "error", "message": str(e)}

    @classmethod
    def execute_all_pending(cls, user_id: int) -> Dict[str, Any]:
        """Executes top harvest plays in sequence up to the daily wage limit and open trades cap."""
        summary = ShadowIncomeManager.get_daily_summary(user_id)
        if summary.get("target_locked"):
            return {"status": "locked", "message": "Daily target already locked."}

        max_open = int(summary.get("max_open_trades") or 2)
        open_count = ShadowIncomeManager.get_open_allocations_count(user_id)
        remaining_slots = max(0, max_open - open_count)
        if remaining_slots <= 0:
            return {
                "status": "error",
                "message": f"Maximum open trades limit reached ({open_count}/{max_open}). Wait for active trades to settle."
            }

        picks = summary.get("picks") or []
        placed = []
        errors = []

        unplaced = [p for p in picks if not p.get("is_placed")]
        for p in unplaced[:remaining_slots]:
            r = cls.execute_harvest_pick(user_id, p["rank_num"])
            if r.get("status") in ("success", "ok"):
                placed.append(p["pick_name"])
            else:
                errors.append(f"{p['pick_name']}: {r.get('message')}")

        return {
            "status": "complete",
            "placed_count": len(placed),
            "placed_picks": placed,
            "errors": errors
        }

    @classmethod
    def run_shadow_income_cycle(cls) -> None:
        """
        Background autonomous check running every worker loop (~4 seconds).
        1. Checks enabled users (is_enabled == 1 in shadow_income_config).
        2. Strictly aborts if is_enabled == 0.
        3. Enforces target locking if daily wage goal reached.
        4. Triggers execution for upcoming high-+EV harvest picks.
        5. Checks settlement for concluded games and updates current bankroll / realized PnL.
        """
        try:
            with ShadowIncomeManager.get_db() as conn:
                c = conn.cursor()
                c.execute("SELECT user_id, is_enabled, daily_wage_target, starting_bankroll, current_bankroll FROM shadow_income_config")
                active_users = [dict(r) for r in c.fetchall()]

            if not active_users:
                return

            now_et = datetime.now(ZoneInfo("America/New_York"))
            today = now_et.strftime("%Y-%m-%d")

            for u_cfg in active_users:
                uid = int(u_cfg["user_id"])
                summary = ShadowIncomeManager.get_daily_summary(uid)
                if summary.get("target_locked"):
                    continue

                if ShadowIncomeManager.check_daily_loss_circuit_breaker(uid):
                    logger.info(f"[ShadowIncome] UID {uid}: Circuit breaker active (>=2 losses today). Pausing autonomous deployment.")
                    continue

                picks = summary.get("picks") or []
                if not picks:
                    continue
                if not int(u_cfg.get("is_enabled") or 0):
                    continue

                # 1. Check pending picks for pre-game execution
                # Query all open allocations across dates so late-night/overnight trades also settle cleanly
                with ShadowIncomeManager.get_db() as conn:
                    c = conn.cursor()
                    open_alloc_rows = [
                        dict(r)
                        for r in c.execute(
                            """
                            SELECT id, rank_num, status, order_id, ticker, wager, potential_payout, date_str
                            FROM shadow_income_allocations
                            WHERE user_id = ? AND status IN ('PLACED', 'IN_PLAY', 'OPEN', 'ACTIVE')
                            """,
                            (uid,),
                        ).fetchall()
                    ]

                # Auto-deploy top eligible unplaced picks as soon as bankroll is available and open trade slots exist
                avail_bal = float(summary.get("available_bankroll", 0.0))
                max_open = int(summary.get("max_open_trades") or 2)
                open_count = ShadowIncomeManager.get_open_allocations_count(uid)
                try:
                    from backend.sports_engine.ladder_manager import LadderManager
                    is_tab_visible = LadderManager.is_ladder_visible("SHADOW_INCOME", user_id=uid)
                except Exception:
                    is_tab_visible = True

                if is_tab_visible and avail_bal >= 0.50 and open_count < max_open:
                    for p in picks:
                        if p.get("is_placed"):
                            continue
                        if open_count >= max_open:
                            break
                        rank = int(p["rank_num"])
                        start_time_str = p.get("start_time")
                        should_trade = False
                        if start_time_str:
                            try:
                                start_dt = datetime.fromisoformat(start_time_str)
                                diff_mins = (start_dt - now_et).total_seconds() / 60.0
                                # Wave Velocity Deployment Rule:
                                # Prioritize current/imminent wave (within 4 hours / 240 mins) to recycle
                                # bankroll 3-4x/day and prevent capital from being locked 12 hours early.
                                if 0.0 <= diff_mins <= 240.0:
                                    should_trade = True
                                elif 240.0 < diff_mins <= 480.0:
                                    # Allow wave 2/3 if no earlier wave picks exist
                                    has_imminent = any(
                                        (datetime.fromisoformat(o.get("start_time")) - now_et).total_seconds() <= 14400.0
                                        for o in picks if not o.get("is_placed") and o.get("start_time")
                                    )
                                    should_trade = not has_imminent
                            except Exception:
                                should_trade = True
                        else:
                            should_trade = True

                        if should_trade:
                            res = cls.execute_harvest_pick(uid, rank)
                            if res.get("status") in ("success", "ok"):
                                logger.info(f"[ShadowIncomeExecutor] Auto-harvested pick #{rank} ({p.get('pick_name')}) for user {uid}")
                                open_count = ShadowIncomeManager.get_open_allocations_count(uid)
                                summary = ShadowIncomeManager.get_daily_summary(uid)
                                avail_bal = float(summary.get("available_bankroll", 0.0))
                                if avail_bal < 0.50 or open_count >= max_open:
                                    break
                            else:
                                logger.warning(f"[ShadowIncomeExecutor] Failed to auto-harvest pick #{rank}: {res.get('message')}")
                # 2. Check placed allocations for settlement & update bankroll
                for alloc in open_alloc_rows:
                    alloc_id = alloc.get("id")
                    rank = alloc.get("rank_num")
                    order_id = alloc.get("order_id")
                    ticker = alloc.get("ticker")
                    alloc_wager = float(alloc.get("wager") or 0.0)
                    alloc_date = str(alloc.get("date_str") or today)
                    if not order_id:
                        continue
                    try:
                        conn_u = sqlite3.connect(USERS_DB_PATH, timeout=10.0)
                        conn_u.execute("PRAGMA busy_timeout=10000;")
                        c_u = conn_u.cursor()
                        c_u.execute("""
                            SELECT status, pnl, exit_reason FROM trades
                            WHERE user_id = ? AND (id = ? OR raw_json LIKE ?)
                            ORDER BY timestamp DESC LIMIT 1
                        """, (uid, order_id, f"%{order_id}%"))
                        t_row = c_u.fetchone()
                        conn_u.close()

                        if t_row:
                            t_status = str(t_row[0] or "").upper()
                            t_pnl = float(t_row[1] or 0.0)
                            t_exit_reason = str(t_row[2] or "").upper()
                            if t_status in ("SETTLED", "CLOSED"):
                                if abs(t_pnl) < 1e-6 and ("VOID" in t_exit_reason or "CANCEL" in t_exit_reason):
                                    new_st = "SETTLED_PUSH"
                                elif t_pnl > 0:
                                    new_st = "SETTLED_WIN"
                                else:
                                    new_st = "SETTLED_LOSS"
                                actual_payout = round(max(0.0, alloc_wager + t_pnl), 2)
                                with ShadowIncomeManager.get_db() as s_conn:
                                    sc = s_conn.cursor()
                                    sc.execute(
                                        "UPDATE shadow_income_allocations SET status = ?, actual_payout = ?, updated_at = ? WHERE id = ? AND status IN ('PLACED', 'IN_PLAY', 'OPEN', 'ACTIVE')",
                                        (new_st, actual_payout, now_et.isoformat(), alloc_id)
                                    )
                                    if sc.rowcount > 0:
                                        # Update target realized pnl for the allocation's date
                                        sc.execute(
                                            "UPDATE shadow_income_targets SET realized_pnl = realized_pnl + ?, current_balance = current_balance + ? WHERE user_id = ? AND date_str = ?",
                                            (t_pnl, t_pnl, uid, alloc_date)
                                        )
                                        # Update config current bankroll
                                        sc.execute(
                                            "UPDATE shadow_income_config SET current_bankroll = current_bankroll + ?, updated_at = ? WHERE user_id = ?",
                                            (t_pnl, now_et.isoformat(), uid)
                                        )
                                    s_conn.commit()
                                logger.info(f"[ShadowIncomeExecutor] Settled Harvest #{rank} ({ticker}): {new_st} (PnL: ${t_pnl:.2f}, Payout: ${actual_payout:.2f})")
                    except Exception as se:
                        logger.debug(f"[ShadowIncomeExecutor] Settlement check error for #{rank}: {se}")

                # 3. Synchronize live settlement with Kalshi directly in background worker loop
                try:
                    ShadowIncomeManager.sync_settlements_for_user(uid)
                except Exception as sync_err:
                    logger.debug(f"[ShadowIncomeExecutor] Kalshi settlement sync error for user {uid}: {sync_err}")

        except Exception as e:
            logger.debug(f"[ShadowIncomeExecutor] Error in shadow income cycle: {e}")

