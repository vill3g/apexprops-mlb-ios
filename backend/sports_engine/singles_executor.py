"""
Daily Singles Executor: Background autonomous execution cycle and manual execution bridge
for the Top 10 Daily Single-Leg Trader.
"""

import logging
import sqlite3
import time
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo
from typing import Dict, Any, List, Optional

from backend.sports_engine.singles_manager import DailySinglesManager, DB_PATH
from backend.database.models import get_user_by_id, DB_PATH as USERS_DB_PATH

logger = logging.getLogger(__name__)


class DailySinglesExecutor:
    """Handles autonomous order placement, manual 1-click triggers, and settlement for Daily Singles."""

    @classmethod
    def execute_single_pick(cls, user_id: int, rank_num: int) -> Dict[str, Any]:
        """Manually or autonomously executes a specific ranked single leg (1..10)."""
        now_et = datetime.now(ZoneInfo("America/New_York"))
        today = now_et.strftime("%Y-%m-%d")

        picks = DailySinglesManager.get_or_create_daily_singles(user_id, today)
        target_pick = next((p for p in picks if int(p.get("rank_num") or 0) == rank_num), None)

        if not target_pick:
            return {"status": "error", "message": f"Pick #{rank_num} not found for today."}

        if target_pick.get("status") not in ("PENDING", None):
            return {
                "status": "skipped",
                "message": f"Pick #{rank_num} is already {target_pick.get('status')}.",
                "order_id": target_pick.get("order_id")
            }

        ticker = target_pick["ticker"]
        wager = float(target_pick["wager"] or 10.0)
        team = target_pick["pick_name"]
        side = target_pick.get("side", "YES")

        # Execute through standard execution bridge with duplicate-order guard
        from backend.database import order_intents
        intent_key = order_intents.account_key_for_user(user_id)
        intent_ticker = f"SINGLE:{today}:{rank_num}:{ticker}"
        if not order_intents.claim(intent_key, intent_ticker, side=side):
            return {"status": "error", "message": f"Pick #{rank_num} ({ticker}) already claimed (duplicate guard)."}
        try:
            from backend.routes.engine_sports import api_sports_combo_execute
            
            res = api_sports_combo_execute(
                event_tickers=ticker,
                trade_size=wager,
                teams=team,
                sides=side,
                user_id=user_id
            )

            if isinstance(res, dict) and (res.get("status") in ("success", "ok") or res.get("combo_executed")):
                order_intents.settle_outcome(intent_key, intent_ticker, {"success": True})
                order_id = res.get("combo_id") or f"single_{int(time.time())}"
                try:
                    from backend.sports_engine.decision_log import log_bet
                    log_bet(user_id, "DAILY_SINGLES", [dict(target_pick)], wager, result=res)
                except Exception:
                    pass
                DailySinglesManager.update_pick_status(
                    user_id=user_id,
                    date_str=today,
                    rank_num=rank_num,
                    status="PLACED",
                    order_id=order_id
                )
                logger.info(f"[SinglesExecutor] Successfully placed Pick #{rank_num} ({team} @ ${wager:.2f}) for user {user_id}: {order_id}")
                return {"status": "success", "order_id": order_id, "message": f"Placed Pick #{rank_num} ({team})"}
            else:
                order_intents.release(intent_key, intent_ticker)
                err_msg = res.get("error") if isinstance(res, dict) else str(res)
                logger.warning(f"[SinglesExecutor] Failed to place Pick #{rank_num}: {err_msg}")
                return {"status": "error", "message": err_msg or "Execution failed"}
        except Exception as e:
            order_intents.release(intent_key, intent_ticker)
            logger.error(f"[SinglesExecutor] Exception executing Pick #{rank_num}: {e}")
            return {"status": "error", "message": str(e)}

    @classmethod
    def execute_all_pending(cls, user_id: int) -> Dict[str, Any]:
        """Executes all remaining PENDING single picks for today in bulk."""
        now_et = datetime.now(ZoneInfo("America/New_York"))
        today = now_et.strftime("%Y-%m-%d")

        picks = DailySinglesManager.get_or_create_daily_singles(user_id, today)
        executed = []
        errors = []

        for p in picks:
            if p.get("status") == "PENDING":
                rank = int(p["rank_num"])
                res = cls.execute_single_pick(user_id, rank)
                if res.get("status") == "success":
                    executed.append(rank)
                else:
                    errors.append({f"pick_{rank}": res.get("message")})

        return {
            "status": "success" if executed else "partial",
            "total_executed": len(executed),
            "executed_ranks": executed,
            "errors": errors
        }

    @classmethod
    def run_singles_cycle(cls) -> None:
        """
        Background autonomous check running every worker loop (~4 seconds).
        Strict safety:
        1. Checks enabled users (is_enabled == 1 in sports_singles_config).
        2. Strictly aborts if is_enabled == 0.
        3. Enforces daily 10-trade quota.
        4. Triggers execution for upcoming picks (starting within 45 mins).
        5. Checks settlement for concluded games.
        """
        try:
            with DailySinglesManager.get_db() as conn:
                c = conn.cursor()
                c.execute("SELECT user_id, is_enabled, max_daily_trades FROM sports_singles_config WHERE is_enabled = 1")
                active_users = c.fetchall()

            if not active_users:
                return

            now_et = datetime.now(ZoneInfo("America/New_York"))
            today = now_et.strftime("%Y-%m-%d")
            yesterday = (now_et - timedelta(days=1)).strftime("%Y-%m-%d")

            for user_row in active_users:
                uid = int(user_row["user_id"])
                max_daily = int(user_row["max_daily_trades"] or 10)

                picks = DailySinglesManager.get_or_create_daily_singles(uid, today)
                if not picks:
                    continue

                # Count placed/settled trades today (do NOT skip settlement checking when daily cap is reached)
                placed_count = sum(1 for p in picks if p.get("status") in ("PLACED", "IN_PLAY", "SETTLED_WIN", "SETTLED_LOSS"))
                try:
                    from backend.sports_engine.ladder_manager import LadderManager
                    is_tab_visible = LadderManager.is_ladder_visible("SHADOW_INCOME", user_id=uid)
                except Exception:
                    is_tab_visible = True

                for p in picks:
                    status = p.get("status")
                    rank = int(p["rank_num"])

                    # 1. Check pending picks for pre-game execution (strictly blocked if tab is hidden)
                    if is_tab_visible and status == "PENDING" and placed_count < max_daily:
                        start_time_str = p.get("start_time")
                        should_trade = False
                        if start_time_str:
                            try:
                                start_dt = datetime.fromisoformat(str(start_time_str).replace("Z", "+00:00"))
                                if start_dt.tzinfo is None:
                                    start_dt = start_dt.replace(tzinfo=ZoneInfo("America/New_York"))
                                else:
                                    start_dt = start_dt.astimezone(ZoneInfo("America/New_York"))
                                diff_mins = (start_dt - now_et).total_seconds() / 60.0
                                # Execute between 45 mins before game up to 5 mins after scheduled start
                                if -5.0 <= diff_mins <= 45.0:
                                    should_trade = True
                            except Exception as dt_err:
                                logger.debug(f"[SinglesExecutor] Failed parsing start_time '{start_time_str}' for #{rank}: {dt_err}")
                        
                        if should_trade:
                            res = cls.execute_single_pick(uid, rank)
                            if isinstance(res, dict) and (res.get("status") in ("success", "ok") or res.get("combo_executed")):
                                placed_count += 1

                    # 2. Check placed picks for game completion & settlement
                    elif status in ("PLACED", "IN_PLAY"):
                        order_id = p.get("order_id")
                        ticker = p.get("ticker")
                        if not ticker or not order_id:
                            continue
                        
                        # Inspect settlement from trades table in users.db
                        try:
                            conn_u = sqlite3.connect(USERS_DB_PATH, timeout=10.0)
                            conn_u.execute("PRAGMA busy_timeout=10000;")
                            c_u = conn_u.cursor()
                            c_u.execute("""
                                SELECT status, pnl FROM trades
                                WHERE user_id = ? AND (id = ? OR raw_json LIKE ?)
                                ORDER BY timestamp DESC LIMIT 1
                            """, (uid, order_id, f"%{order_id}%"))
                            t_row = c_u.fetchone()
                            conn_u.close()

                            if t_row:
                                t_status = str(t_row[0] or "").upper()
                                t_pnl = float(t_row[1] or 0.0)
                                if t_status in ("SETTLED", "CLOSED"):
                                    new_st = "SETTLED_WIN" if t_pnl > 0 else "SETTLED_LOSS"
                                    DailySinglesManager.update_pick_status(uid, today, rank, new_st)
                                    logger.info(f"[SinglesExecutor] Concluded Pick #{rank} ({ticker}): {new_st} (PnL: ${t_pnl:.2f})")
                        except Exception as se:
                            logger.debug(f"[SinglesExecutor] Settlement check error for #{rank}: {se}")

                # Also reconcile yesterday's open/placed picks that concluded post-midnight
                try:
                    with DailySinglesManager.get_db() as conn:
                        c_y = conn.cursor()
                        y_rows = c_y.execute("""
                            SELECT rank_num, ticker, order_id FROM sports_daily_singles
                            WHERE user_id = ? AND date_str = ? AND status IN ('PLACED', 'IN_PLAY')
                        """, (uid, yesterday)).fetchall()
                        for yr in y_rows:
                            y_rank, y_ticker, y_order_id = yr[0], yr[1], yr[2]
                            if not y_order_id:
                                continue
                            conn_u = sqlite3.connect(USERS_DB_PATH, timeout=10.0)
                            cu = conn_u.cursor()
                            cu.execute("""
                                SELECT status, pnl FROM trades
                                WHERE user_id = ? AND (id = ? OR raw_json LIKE ?)
                                ORDER BY timestamp DESC LIMIT 1
                            """, (uid, y_order_id, f"%{y_order_id}%"))
                            t_row = cu.fetchone()
                            conn_u.close()
                            if t_row and str(t_row[0] or "").upper() in ("SETTLED", "CLOSED"):
                                y_pnl = float(t_row[1] or 0.0)
                                new_st = "SETTLED_WIN" if y_pnl > 0 else "SETTLED_LOSS"
                                DailySinglesManager.update_pick_status(uid, yesterday, y_rank, new_st)
                                logger.info(f"[SinglesExecutor] Concluded Yesterday's Pick #{y_rank} ({y_ticker}): {new_st} (PnL: ${y_pnl:.2f})")
                except Exception as ye:
                    logger.debug(f"[SinglesExecutor] Yesterday settlement check error: {ye}")

        except Exception as e:
            logger.debug(f"[DailySinglesExecutor] Error in singles cycle: {e}")
