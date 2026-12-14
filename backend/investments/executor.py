"""
Investments Auto-Executor & Intraday Cycle Engine
Manages lifecycle for Robinhood Stocks, ETFs, and Options:
- Scans user's watchlist symbols
- Runs Agentic Desk evaluation
- Dispatches orders via RobinhoodClientFactory (Paper or Live)
- Tracks open positions and checks TP/SL, Dynamic Trailing Stops, and EOD Auto-Flattening (15:52 ET)
- Records trades in SQLite TradeStore with asset="INVESTMENTS" and metadata
"""

import datetime
import json
import logging
import os
import threading
import time
from typing import Dict, List, Optional, Any
from zoneinfo import ZoneInfo

from backend.database import order_intents
from backend.database.models import (
    get_all_active_users,
    get_user_by_id,
    credit_user_investments_paper_balance
)
from backend.database.trade_store import TradeStore
from backend.investments.robinhood_client import (
    RobinhoodClientFactory,
    RobinhoodMarketSession,
    get_live_stock_quote,
    get_decision_quote,
    black_scholes_price
)
from backend.investments.live_ops import (
    DEAD_STATES,
    is_live,
    parse_meta,
    reconcile_live_trades,
    settle_paper_balance,
    submit_exit,
    trade_direction,
    update_meta
)
from backend.investments.risk_engine import RiskEngine
from backend.investments.agentic_desk import AgenticInvestmentsDesk
from backend.investments.market_screener import DynamicMarketScreener

logger = logging.getLogger(__name__)
NY_TZ = ZoneInfo("America/New_York")


class InvestmentsExecutor:
    """Autonomous intraday executor for the Investments Universe."""

    def __init__(self):
        self.desk = AgenticInvestmentsDesk()
        self._lock = threading.Lock()
        self._last_cycle_time = 0.0

    def run_cycle(self) -> Dict[str, Any]:
        """
        Executes one full iteration across all active users enabled for INVESTMENTS.
        Called on schedule (e.g. every 30s) by backend/worker.py.
        """
        with self._lock:
            now = time.time()
            session = RobinhoodMarketSession.get_current_session()
            active_users = get_all_active_users()

            eligible_users = []
            for u in active_users:
                universe = str(u.get("trading_universe") or "CRYPTO").upper()
                ai_on = bool(u.get("investments_ai_enabled", u.get("ai_enabled", 1)))
                if ai_on and any(x in universe for x in ("INVESTMENTS", "BOTH", "ALL")):
                    eligible_users.append(u)

            settled_count = 0
            opened_count = 0

            # 1. Manage active open positions (TP/SL, Trailing Stop, EOD Flatten)
            for u in eligible_users:
                uid = u["id"]
                s_count = self._monitor_and_manage_positions(uid, u, session)
                settled_count += s_count

            # 2. If market is in RTH and daytrading allowed, scan and execute new opportunities
            if session["can_daytrade"] and not session["is_flatten_window"]:
                for u in eligible_users:
                    uid = u["id"]
                    o_count = self._evaluate_and_execute_user(uid, u)
                    opened_count += o_count

            self._last_cycle_time = now
            return {
                "success": True,
                "timestamp": now,
                "session": session["state"],
                "eligible_users_count": len(eligible_users),
                "settled_count": settled_count,
                "opened_count": opened_count
            }

    def run_cycle_for_user(self, user_id: int) -> Dict[str, Any]:
        """
        Immediately runs a single Investments evaluation & execution cycle for one user.
        Used when toggling DayTrade Auto-Trading / Header AUTO ON from the UI.
        """
        with self._lock:
            now = time.time()
            session = RobinhoodMarketSession.get_current_session()
            u = get_user_by_id(int(user_id))
            if not u or not bool(u.get("is_active", 1)):
                return {
                    "success": False,
                    "timestamp": now,
                    "session": session["state"],
                    "settled_count": 0,
                    "opened_count": 0,
                    "reason": "User not found or inactive",
                }

            settled_count = self._monitor_and_manage_positions(int(user_id), u, session)
            opened_count = 0
            reason = ""

            universe = str(u.get("trading_universe") or "CRYPTO").upper()
            ai_on = bool(u.get("investments_ai_enabled", u.get("ai_enabled", 1)))
            div_on = bool(u.get("investments_dividend_autotrade_enabled", 0))

            if not ai_on:
                reason = "AI Auto-Trader is disabled"
            elif not any(x in universe for x in ("INVESTMENTS", "BOTH", "ALL")):
                reason = f"INVESTMENTS universe not enabled ({universe})"
            elif not div_on:
                reason = "Dividend Auto-Investing is disabled"
            elif not session["can_daytrade"] or session["is_flatten_window"]:
                reason = f"Market session is {session['state']} — armed for RTH open"
            else:
                opened_count = self._evaluate_and_execute_user(int(user_id), u)
                mode = str(u.get("investments_trading_mode") or u.get("trading_mode", "PAPER")).upper()
                if opened_count > 0:
                    reason = f"Opened {opened_count} position(s)"
                elif mode == "LIVE" and not bool(u.get("investments_live_autotrade_enabled", 0)):
                    reason = "LIVE Auto-Trading safety opt-in is OFF"
                else:
                    reason = "Scan complete — no setups met confidence/risk limits yet"

            self._last_cycle_time = now
            return {
                "success": True,
                "timestamp": now,
                "session": session["state"],
                "settled_count": settled_count,
                "opened_count": opened_count,
                "reason": reason,
            }

    def _monitor_and_manage_positions(
        self,
        user_id: int,
        user_config: Dict[str, Any],
        session: Dict[str, Any]
    ) -> int:
        """Monitors open investment trades for TP/SL, Trailing Stop, or EOD auto-flatten.

        Safety: never acts on placeholder (fallback) quotes; LIVE exits only during regular
        hours; EOD flatten only inside the 15:52-16:00 ET window; LIVE trades with a pending
        entry or an already-working exit order are skipped (no duplicate market orders)."""
        open_trades = TradeStore.get_open_trades(user_id)
        # Filter for investments universe trades
        inv_trades = [t for t in open_trades if str(t.get("asset") or "").upper() == "INVESTMENTS"]
        if not inv_trades:
            return 0

        settled = 0
        # EOD flatten only in the pre-close window on trading days (never after-hours / overnight)
        is_eod_window = bool(session.get("is_flatten_window"))
        rth_open = bool(session.get("is_open"))

        client = RobinhoodClientFactory.get_client(user_id, mode_override=user_config.get("investments_trading_mode") or user_config.get("trading_mode", "PAPER"))

        # Reconcile pending LIVE entries / exits with the broker first (read-only)
        if any(is_live(t) for t in inv_trades):
            try:
                reconcile_live_trades(user_id, client, inv_trades)
            except Exception as e:
                logger.warning(f"[InvestmentsExecutor] reconcile error user #{user_id}: {e}")
            inv_trades = [t for t in TradeStore.get_open_trades(user_id)
                          if str(t.get("asset") or "").upper() == "INVESTMENTS"]

        for t in inv_trades:
            ticker = t.get("ticker", "")
            meta = parse_meta(t)
            live = is_live(t)

            if live:
                if meta.get("pending_fill") or (meta.get("pending_close") or {}).get("order_id") and \
                        str((meta.get("pending_close") or {}).get("state") or "").lower() not in DEAD_STATES:
                    continue
                if not rth_open:
                    continue  # market orders outside RTH would queue for next open (gap risk)

            vehicle = meta.get("vehicle", "STOCK").upper()
            # Long-term Dividend / Portfolio Builder equity/ETF holdings and synced positions are compounded over time, never auto-flattened or stopped out
            t_style = str(t.get("trading_style") or "").upper()
            if (
                meta.get("portfolio_builder")
                or meta.get("long_term_hold")
                or t_style in ("PORTFOLIO_BUILDER", "DIVIDEND_LONGTERM", "AUTO_DEPOSIT_REBALANCE", "SYNC", "ROBINHOOD_SYNC")
                or meta.get("sub_desk") == "DIVIDEND"
            ):
                continue
            # Non-daytrade styles are skipped from intraday brackets & EOD auto-flatten
            if t_style and t_style not in ("DAYTRADE", "INTRADAY_AGENTIC", "DAYTRADING"):
                continue
            symbol = meta.get("symbol") or ticker.split("_")[0]
            entry_price = float(t.get("entry_price") or 0.0)
            if entry_price <= 0:
                continue
            count = float(t.get("count") or 1.0)
            direction = trade_direction(t)

            # Current price calculation (never on placeholder quotes)
            quote = get_decision_quote(symbol, client if live else None)
            if not quote:
                logger.warning(f"[InvestmentsExecutor] No usable quote for {symbol}; skipping TP/SL for {t.get('id')}")
                continue

            if vehicle == "STOCK":
                cur_price = float(quote["bid"] if direction > 0 else quote["ask"])
            else:
                # Option
                spot = float(quote["price"])
                strike = float(meta.get("strike") or spot)
                exp = str(meta.get("expiration") or "")
                o_type = str(meta.get("option_type") or "CALL")
                try:
                    exp_date = datetime.date.fromisoformat(exp)
                    today = datetime.datetime.now(NY_TZ).date()
                    dte = max((exp_date - today).days, 0)
                except Exception:
                    dte = 1
                theo_px, _, _ = black_scholes_price(spot=spot, strike=strike, dte_days=dte, option_type=o_type)
                cur_price = theo_px

            pnl_dollars = round((cur_price - entry_price) * count * (100 if vehicle == "OPTION" else 1) * direction, 2)
            pnl_pct = round(((cur_price - entry_price) / max(entry_price, 0.001)) * 100.0 * direction, 2)

            # Best price seen for trailing stop (high for longs, low for shorts) - persisted
            if direction > 0:
                best_seen = float(meta.get("highest_seen_price") or entry_price)
                improved = cur_price > best_seen
            else:
                best_seen = float(meta.get("lowest_seen_price") or entry_price)
                improved = cur_price < best_seen
            if improved:
                best_seen = cur_price
                key = "highest_seen_price" if direction > 0 else "lowest_seen_price"
                try:
                    update_meta(t, {key: best_seen})
                except Exception as e:
                    logger.debug(f"[InvestmentsExecutor] trailing persist failed: {e}")

            exit_reason = None

            # 1. EOD Auto-Flatten Window (15:52 ET)
            if is_eod_window and bool(user_config.get("investments_eod_auto_flatten", 1)):
                exit_reason = "EOD_AUTO_FLATTEN"

            # 2. Take Profit check
            tp_pct = float(meta.get("tp_pct") or (35.0 if vehicle == "OPTION" else 2.5))
            if pnl_pct >= tp_pct:
                exit_reason = "TAKE_PROFIT"

            # 3. Stop Loss check
            sl_pct = float(meta.get("sl_pct") or (20.0 if vehicle == "OPTION" else 1.0))
            if pnl_pct <= -sl_pct:
                exit_reason = "STOP_LOSS"

            # 3b. 50% Partial Scale-Out at +1.5R (PAPER STOCK) & move runner stop to breakeven-plus
            if (
                not exit_reason
                and not live
                and vehicle == "STOCK"
                and not meta.get("scaled_out")
                and count >= 0.02
                and pnl_pct >= (sl_pct * 1.5)
            ):
                half_qty = round(count * 0.5, 4)
                rem_qty = round(count - half_qty, 4)
                if half_qty > 0 and rem_qty > 0:
                    half_pnl = round((cur_price - entry_price) * half_qty * direction, 2)
                    if direction > 0:
                        credit_user_investments_paper_balance(user_id, round(cur_price * half_qty, 2))
                    elif half_pnl > 0:
                        credit_user_investments_paper_balance(user_id, half_pnl)
                    if update_meta(
                        t,
                        {
                            "scaled_out": True,
                            "partial_realized_pnl": half_pnl,
                            "partial_exit_price": cur_price,
                            "partial_qty": half_qty,
                        },
                        top={"count": rem_qty},
                    ):
                        count = rem_qty
                        meta["scaled_out"] = True
                        meta["partial_realized_pnl"] = half_pnl
                        pnl_dollars = round((cur_price - entry_price) * count * direction, 2)
                        logger.info(f"[InvestmentsExecutor] Scaled out 50% {symbol} ({half_qty} sh) @ ${cur_price:.2f} (+1.5R PnL ${half_pnl:+.2f}); {rem_qty} sh runner armed")

            # 4. Profit-Lock, Runner Breakeven, EMA9 Runner Trailing & Trailing Stop
            best_pnl_pct = ((best_seen - entry_price) / max(entry_price, 0.001)) * 100.0 * direction
            pullback_pct = ((best_seen - cur_price) / max(best_seen, 0.001)) * 100.0 * direction
            in_profit = (best_seen - entry_price) * direction > 0

            if not exit_reason and meta.get("scaled_out") and pnl_pct <= 0.15:
                exit_reason = "RUNNER_BREAKEVEN_STOP"

            # EMA9 Runner Trailing after 50% scale-out
            if not exit_reason and meta.get("scaled_out") and vehicle == "STOCK" and pnl_pct > 0.25:
                try:
                    snap = self.desk.scanner.analyze_symbol(symbol)
                    ema9 = float(snap.get("ema9") or 0.0)
                    if ema9 > 0 and ((direction > 0 and cur_price < ema9) or (direction < 0 and cur_price > ema9)):
                        exit_reason = "EMA9_RUNNER_EXIT"
                except Exception:
                    pass

            # Breakeven / Profit-Lock Stop: once a stock reaches +1.0% (or option +15%), never let it turn into a full SL
            lock_trigger = 15.0 if vehicle == "OPTION" else 1.0
            lock_floor = 3.0 if vehicle == "OPTION" else 0.25
            if not exit_reason and best_pnl_pct >= lock_trigger and pnl_pct <= lock_floor:
                exit_reason = "PROFIT_LOCK_STOP"

            if bool(user_config.get("investments_trailing_stop_enabled", 1)) and not exit_reason:
                trail_pct = float(user_config.get("investments_trailing_stop_pct", 0.8))
                trail_activation = 10.0 if vehicle == "OPTION" else 1.2
                if in_profit and best_pnl_pct >= trail_activation and pullback_pct >= trail_pct:
                    exit_reason = "TRAILING_STOP"

            if exit_reason:
                if self._settle_investment_trade(
                    user_id=user_id,
                    trade=t,
                    cur_price=cur_price,
                    pnl_dollars=pnl_dollars,
                    exit_reason=exit_reason,
                    client=client
                ):
                    settled += 1

        return settled

    def _settle_investment_trade(
        self,
        user_id: int,
        trade: Dict[str, Any],
        cur_price: float,
        pnl_dollars: float,
        exit_reason: str,
        client: Any
    ) -> bool:
        """Closes and settles an investment position. Returns True only when closed locally.

        LIVE: sends the real opposite-side order and closes locally only on a confirmed broker
        fill (at the broker fill price); queued orders are tracked via metadata.pending_close."""
        trade_id = trade["id"]
        mode = str(trade.get("mode") or "PAPER").upper()
        count = float(trade.get("count") or 1.0)
        meta = parse_meta(trade)
        vehicle = meta.get("vehicle", "STOCK").upper()

        if mode != "PAPER":
            res = submit_exit(user_id, trade, client, exit_reason)
            if res.get("status") == "CLOSED":
                logger.info(f"[InvestmentsExecutor] LIVE closed #{user_id} {trade_id} ({exit_reason}) @ {res.get('exit_price')}: PnL ${res.get('pnl'):+.2f}")
                return bool(res.get("closed"))
            if res.get("status") == "PENDING_CLOSE":
                logger.info(f"[InvestmentsExecutor] LIVE exit pending #{user_id} {trade_id} ({exit_reason}) order={res.get('order_id')} state={res.get('broker_state')}")
            else:
                logger.error(f"[InvestmentsExecutor] LIVE exit FAILED #{user_id} {trade_id} ({exit_reason}): {res.get('error')}")
            return False

        total_pnl = round(float(pnl_dollars) + float(meta.get("partial_realized_pnl") or 0.0), 2)
        now_ny = datetime.datetime.now(NY_TZ).isoformat()
        close_update = {
            "status": "CLOSED",
            "exit_price": cur_price,
            "pnl": total_pnl,
            "pnl_dollars": total_pnl,
            "exit_reason": exit_reason,
            "settled_at": time.time(),
            "closed_at": now_ny
        }

        if TradeStore.close_if_open(user_id, trade, close_update):
            settle_paper_balance(user_id, trade, cur_price)
            logger.info(f"[InvestmentsExecutor] Closed #{user_id} {trade_id} ({exit_reason}): PnL ${pnl_dollars:+.2f}")
            return True
        return False

    def _evaluate_dividend_investments(self, user_id: int, user_config: Dict[str, Any]) -> int:
        """Evaluates Long-Term Dividend Investments: Smart Dip-Buy, Auto-DCA, and new deposit distribution."""
        try:
            # Dividend autotrade master gate (default ON)
            if not bool(user_config.get("investments_dividend_autotrade_enabled", 1)):
                return 0

            from backend.investments.portfolio_builder import get_portfolio_builder
            pb = get_portfolio_builder()
            pb_cfg = pb.get_user_portfolio_config(user_id, user_config)
            mode = str(user_config.get("investments_trading_mode") or user_config.get("trading_mode", "PAPER")).upper()
            is_live_mode = (mode == "LIVE")

            if is_live_mode and not bool(user_config.get("investments_live_autotrade_enabled", 0)):
                return 0

            order_dollars = float(
                pb_cfg.get("order_size_dollars" if is_live_mode else "paper_order_size_dollars") or (10.0 if is_live_mode else 50.0)
            )
            daily_cap = float(
                pb_cfg.get("daily_budget_dollars" if is_live_mode else "paper_daily_budget_dollars") or (25.0 if is_live_mode else 250.0)
            )

            today_ny = datetime.datetime.now(NY_TZ).strftime("%Y-%m-%d")
            recent_trades = TradeStore.get_recent_trades(user_id, limit=200)
            today_spent = 0.0
            for rt in recent_trades:
                if str(rt.get("asset") or "").upper() == "INVESTMENTS" and str(rt.get("mode") or "PAPER").upper() == mode:
                    st_style = str(rt.get("trading_style") or "").upper()
                    if st_style in ("DIVIDEND_LONGTERM", "PORTFOLIO_BUILDER", "AUTO_DEPOSIT_REBALANCE"):
                        ts_s = str(rt.get("timestamp") or rt.get("created_at") or "")
                        if ts_s.startswith(today_ny):
                            today_spent += float(rt.get("count") or 0.0) * float(rt.get("entry_price") or 0.0)

            if (today_spent + order_dollars) > daily_cap:
                return 0

            now_ts = time.time()
            last_sym_buys = pb_cfg.get("last_symbol_buy_ts") or {}
            payload = pb.build_dashboard_payload(user_id, user_config)
            pie_holdings = payload.get("pie_holdings") or []

            # Autonomous Deposit Detection & Weight Rebalance
            current_bp = float(payload.get("summary", {}).get("buying_power") or 0.0)
            last_known_bp = float(pb_cfg.get("last_known_buying_power") or current_bp)
            deposit_delta = round(current_bp - last_known_bp, 2)

            if deposit_delta >= 5.0 and pie_holdings:
                logger.info(f"[Executor] Detected ${deposit_delta:.2f} new funds in Robinhood MCP account for user #{user_id}! Auto-investing per target weight %...")
                dep_res = pb.auto_invest_new_funds(
                    user_id=user_id,
                    user_row=user_config,
                    detected_new_funds=deposit_delta,
                    reason="AUTO_INVEST_NEW_DEPOSIT",
                )
                if dep_res.get("success"):
                    pb_cfg["last_known_buying_power"] = max(0.0, current_bp - float(dep_res.get("total_invested") or 0.0))
                    pb.save_user_portfolio_config(user_id, pb_cfg)
                    return len(dep_res.get("executed") or [1])
            else:
                if abs(current_bp - last_known_bp) > 0.01:
                    pb_cfg["last_known_buying_power"] = current_bp
                    pb.save_user_portfolio_config(user_id, pb_cfg)

            # Smart Dip-Buy Check
            if pb_cfg.get("dip_buy_enabled", True) and pie_holdings:
                dip_rsi = float(pb_cfg.get("dip_rsi_threshold") or 42.0)
                dip_pullback = float(pb_cfg.get("dip_pullback_pct") or -0.75)
                dip_candidates = [
                    h for h in pie_holdings
                    if h.get("target_weight_pct", 0) > 0
                    and (now_ts - float(last_sym_buys.get(h["symbol"], 0.0))) >= 3600.0
                    and (
                        h.get("dip_score", 0) >= 65.0
                        or float(h.get("rsi", 50.0)) <= dip_rsi
                        or float(h.get("change_pct", 0.0)) <= dip_pullback
                    )
                ]
                if dip_candidates:
                    dip_candidates.sort(
                        key=lambda h: (h.get("dip_score", 0) + (h.get("target_weight_pct", 0) - h.get("actual_weight_pct", 0))),
                        reverse=True,
                    )
                    best_dip = dip_candidates[0]
                    res = pb.execute_accumulation_buy(
                        user_id=user_id,
                        user_row=user_config,
                        symbol=best_dip["symbol"],
                        notional_dollars=order_dollars,
                        reason="SMART_DIP_BUY",
                    )
                    if res.get("success"):
                        logger.info(f"[PortfolioBuilder] Smart Dip-Buy executed for user #{user_id}: {best_dip['symbol']} (${order_dollars:.2f})")
                        return len(res.get("executed") or [1])

            # Scheduled Auto-DCA Check
            dca_interval_sec = max(900.0, float(pb_cfg.get("dca_interval_minutes") or 240.0) * 60.0)
            last_dca_ts = float(pb_cfg.get("last_dca_ts") or 0.0)
            if pb_cfg.get("auto_dca_enabled", True) and (now_ts - last_dca_ts) >= dca_interval_sec and pie_holdings:
                underweight = [h for h in pie_holdings if h.get("target_weight_pct", 0) > 0]
                if underweight:
                    underweight.sort(
                        key=lambda h: (h.get("target_weight_pct", 0) - h.get("actual_weight_pct", 0)),
                        reverse=True,
                    )
                    top_uw = underweight[0]
                    res = pb.execute_accumulation_buy(
                        user_id=user_id,
                        user_row=user_config,
                        symbol=top_uw["symbol"],
                        notional_dollars=order_dollars,
                        reason="AUTO_DCA_PIE",
                    )
                    if res.get("success"):
                        logger.info(f"[PortfolioBuilder] Auto-DCA executed for user #{user_id}: {top_uw['symbol']} (${order_dollars:.2f})")
                        return len(res.get("executed") or [1])
            return 0
        except Exception as _pb_err:
            logger.error(f"[PortfolioBuilder] Dividend auto-cycle error for user #{user_id}: {_pb_err}")
            return 0

    def _evaluate_daytrading_desk(self, user_id: int, user_config: Dict[str, Any]) -> int:
        """DayTrading Desk permanently disabled (dividend-only mode)."""
        return 0

        mode = str(user_config.get("investments_trading_mode") or user_config.get("trading_mode", "PAPER")).upper()
        is_live_mode = (mode == "LIVE")

        if is_live_mode and not bool(user_config.get("investments_live_autotrade_enabled", 0)):
            return 0

        # Check max concurrent open DayTrading positions limit (isolated from dividend holdings)
        max_open = int(user_config.get("investments_daytrade_max_open_positions") or user_config.get("investments_max_open_positions", 5))
        open_trades = [
            t for t in TradeStore.get_open_trades(user_id)
            if str(t.get("asset") or "").upper() == "INVESTMENTS"
            and str(t.get("trading_style") or "").upper() in ("DAYTRADE", "INTRADAY_AGENTIC", "DAYTRADING")
        ]
        if len(open_trades) >= max_open:
            return 0

        # Check max daily DayTrading trades (high full-session cap by default)
        max_daily_trades = int(user_config.get("investments_max_daily_trades") or 50)
        today_ny = datetime.datetime.now(NY_TZ).date().isoformat()
        recent = [
            t for t in TradeStore.get_recent_trades(user_id, limit=250)
            if str(t.get("asset") or "").upper() == "INVESTMENTS"
            and str(t.get("trading_style") or "").upper() in ("DAYTRADE", "INTRADAY_AGENTIC", "DAYTRADING")
            and str(t.get("timestamp") or "")[:10] == today_ny
        ]
        if len(recent) >= max_daily_trades:
            return 0

        # Active deployed capital check (recycles automatically whenever positions close & free a slot)
        daytrade_budget = float(user_config.get("investments_daytrade_max_daily_spend") or (2500.0 if not is_live_mode else 500.0))
        open_spent = 0.0
        for t in open_trades:
            t_meta = parse_meta(t)
            t_sizing_cost = (t_meta.get("sizing") or {}).get("cost_total")
            if t_sizing_cost is not None:
                open_spent += float(t_sizing_cost)
            else:
                t_veh = str(t_meta.get("vehicle") or "STOCK").upper()
                mult = 100.0 if t_veh == "OPTION" else 1.0
                open_spent += float(t.get("count") or 0.0) * float(t.get("entry_price") or 0.0) * mult
        if is_live_mode and open_spent >= daytrade_budget:
            logger.info(f"[InvestmentsExecutor] DayTrading LIVE active budget full for user #{user_id} (${open_spent:.2f} >= ${daytrade_budget:.2f})")
            return 0

        client = RobinhoodClientFactory.get_client(user_id, mode_override=user_config.get("investments_trading_mode") or user_config.get("trading_mode", "PAPER"))
        bp_info = client.get_buying_power()
        if is_live_mode and not bp_info.get("success"):
            logger.warning(f"[InvestmentsExecutor] LIVE buying power unavailable for user #{user_id}; skipping entries.")
            return 0
        buying_power = float(bp_info.get("buying_power") or 0.0)
        if is_live_mode and buying_power < 1.0:
            return 0
        account_equity = (
            float(bp_info.get("portfolio_value") or bp_info.get("cash") or buying_power or 0.0)
            if is_live_mode
            else float(bp_info.get("portfolio_value") or user_config.get("investments_paper_balance") or buying_power or 500.0)
        )

        # Evaluate Institutional Risk Engine Gates (pre-scan gate with accurate equity)
        risk_ok, risk_reason = RiskEngine.evaluate_new_order_safety(
            user_id=user_id,
            cost=0.0,
            is_live=is_live_mode,
            equity=account_equity
        )
        if not risk_ok:
            logger.info(f"[InvestmentsExecutor] RiskEngine blocked entry for user #{user_id}: {risk_reason}")
            return 0
        if is_live_mode and not RobinhoodMarketSession.get_current_session().get("can_daytrade"):
            return 0  # LIVE entries only during regular hours (outside the flatten window)

        # Scan the entire resolved market universe first & execute only the top-ranked setups
        candidate_symbols = DynamicMarketScreener.resolve_tradeable_symbols(user_config, force_full_market=True)

        open_symbols = set()
        for t in open_trades:
            meta = parse_meta(t)
            sym = meta.get("symbol") or t.get("ticker", "").split("_")[0]
            open_symbols.add(sym.upper())

        # Guardrail 5: Per-symbol re-entry cooldown (30m after loss/SL, 15m after win)
        cooldown_symbols = set()
        now_epoch = time.time()
        for rt in recent:
            if str(rt.get("status") or "").upper() == "OPEN":
                continue
            rmeta = parse_meta(rt)
            rsym = (rmeta.get("symbol") or str(rt.get("ticker") or "").split("_")[0]).upper()
            if not rsym:
                continue
            closed_ts = float(rmeta.get("closed_ts") or 0.0)
            if not closed_ts:
                closed_str = str(rt.get("closed_at") or rt.get("settled_at") or "")
                if closed_str:
                    try:
                        closed_ts = datetime.datetime.fromisoformat(closed_str.replace("Z", "+00:00")).timestamp()
                    except Exception:
                        closed_ts = 0.0
            if closed_ts > 0:
                rpnl = float(rt.get("pnl_dollars") if rt.get("pnl_dollars") is not None else (rt.get("pnl") or 0.0))
                rer = str(rmeta.get("exit_reason") or rt.get("exit_reason") or "").upper()
                cd_sec = 1800.0 if (rpnl < 0 or "STOP_LOSS" in rer) else 900.0
                if (now_epoch - closed_ts) < cd_sec:
                    cooldown_symbols.add(rsym)

        available_symbols = [s for s in candidate_symbols if s not in open_symbols and s not in cooldown_symbols]
        if not available_symbols:
            return 0

        # Rank ALL available market symbols concurrently by account-growth expectancy score
        min_conf = float(user_config.get("investments_min_confidence", 72.0))
        scanned = self.desk.scanner.scan_watchlist(available_symbols)
        top_candidates = [
            item["symbol"] for item in scanned
            if item.get("bias") in ("BULLISH", "BEARISH")
            and float(item.get("confidence") or 0.0) >= min_conf
        ][:15]
        if not top_candidates:
            top_candidates = [item["symbol"] for item in scanned[:10] if item.get("bias") in ("BULLISH", "BEARISH")]

        # Evaluate top market setups & sort actionable EXECUTE signals best-first
        actionable = []
        for sym in top_candidates:
            opp = self.desk.evaluate_opportunity(sym, user_config, buying_power)
            if opp.get("decision") == "EXECUTE":
                actionable.append(opp)

        if not actionable:
            return 0

        actionable.sort(
            key=lambda o: (float(o.get("opportunity_score") or o.get("confidence") or 0.0), float(o.get("confidence") or 0.0)),
            reverse=True,
        )

        remaining_slots = max(0, max_open - len(open_trades))
        opened = 0
        for opp in actionable:
            if opened >= remaining_slots or (len(recent) + opened) >= max_daily_trades:
                break
            sym = opp["symbol"]
            sizing = opp.get("sizing", {})
            vehicle = sizing.get("vehicle", "STOCK")
            cost = float(sizing.get("cost_total") or 0.0)

            if cost <= 0 or cost > buying_power:
                continue
            if is_live_mode and (open_spent + cost) > daytrade_budget:
                continue

            cost_ok, cost_reason = RiskEngine.evaluate_new_order_safety(
                user_id=user_id,
                cost=cost,
                is_live=is_live_mode,
                equity=account_equity
            )
            if not cost_ok:
                logger.info(f"[InvestmentsExecutor] RiskEngine cost block {sym}: {cost_reason}")
                continue

            if is_live_mode:
                if cost < 1.0 or cost > buying_power:
                    logger.info(f"[InvestmentsExecutor] LIVE skip {sym}: cost ${cost:.2f} vs BP ${buying_power:.2f} (min $1)")
                    continue
                if not get_decision_quote(sym, client):
                    logger.warning(f"[InvestmentsExecutor] LIVE skip {sym}: no usable quote")
                    continue

            ticker_val = sizing.get("contract_ticker", f"{sym}_OPT") if vehicle == "OPTION" else sym
            intent_key = order_intents.account_key_for_user(user_id)
            intent_ticker = f"INV:{today_ny}:{ticker_val}"
            if is_live_mode:
                if not order_intents.claim(intent_key, intent_ticker, side="BUY"):
                    logger.info(f"[InvestmentsExecutor] Skipping {ticker_val} for user #{user_id}: cross-process order_intents claim already held.")
                    continue

            # Order submission
            try:
                if vehicle == "OPTION":
                    res = client.place_option_order(
                        symbol=sym,
                        action="BUY",
                        option_type=sizing.get("option_type", "CALL"),
                        strike=float(sizing.get("strike", 100)),
                        expiration=str(sizing.get("expiration")),
                        contracts=int(sizing.get("contracts", 1)),
                        position_effect="open"
                    )
                    count_val = sizing.get("contracts", 1)
                    entry_px = sizing.get("price_per_contract", 1.0)
                else:
                    res = client.place_stock_order(
                        symbol=sym,
                        action="BUY",
                        shares=float(sizing["shares"]),
                        order_type="MARKET",
                        dollar_amount=sizing.get("notional_dollars")
                    )
                    count_val = sizing["shares"]
                    entry_px = sizing["price"]
            except Exception as exc:
                logger.error(f"[InvestmentsExecutor] Order submission exception for {sym} (user #{user_id}): {exc}", exc_info=True)
                res = {"success": False, "ambiguous": True, "error": str(exc)}

            if is_live_mode:
                if res.get("success") and res.get("order_id"):
                    order_intents.mark(intent_key, intent_ticker, "filled", client_order_id=res.get("order_id"))
                elif res.get("success") or res.get("ambiguous"):
                    order_intents.mark(intent_key, intent_ticker, "ambiguous")
                else:
                    order_intents.release(intent_key, intent_ticker)

            if res.get("success"):
                trade_id = res.get("order_id")
                if not trade_id:
                    if is_live_mode:
                        logger.error(f"[InvestmentsExecutor] LIVE order for {sym} succeeded without order_id; refusing to record phantom trade.")
                        continue
                    trade_id = f"RH-INV-{sym}-{int(time.time()*1000)}"
                now_ny = datetime.datetime.now(NY_TZ).isoformat()
                broker_state = str(res.get("state") or res.get("status") or "").lower()
                pending_fill = is_live_mode and not (broker_state == "filled" and res.get("filled_price"))
                if is_live_mode and res.get("filled_price"):
                    entry_px = float(res["filled_price"])
                if is_live_mode and res.get("shares") and vehicle != "OPTION":
                    count_val = float(res["shares"])
                tp_target_px = round(entry_px * (1.0 + (float(sizing.get("tp_pct") or 2.5) / 100.0)), 2)
                sl_target_px = round(entry_px * (1.0 - (float(sizing.get("sl_pct") or 1.0) / 100.0)), 2)
                meta_payload = {
                    "universe": "INVESTMENTS",
                    "sub_desk": "DAYTRADE",
                    "vehicle": vehicle,
                    "symbol": sym,
                    "setup_type": opp.get("setup_type"),
                    "bias": opp.get("bias"),
                    "confidence": opp.get("confidence"),
                    "opportunity_score": opp.get("opportunity_score"),
                    "dossier": opp.get("dossier"),
                    "sizing": sizing,
                    "tp_pct": sizing.get("tp_pct"),
                    "sl_pct": sizing.get("sl_pct"),
                    "tp_target_price": tp_target_px,
                    "sl_target_price": sl_target_px,
                    "smart_bracket_active": True,
                    "highest_seen_price": entry_px,
                    "broker_state": broker_state or None,
                    "pending_fill": bool(pending_fill),
                    "estimated_entry": bool(pending_fill)
                }
                if vehicle == "OPTION":
                    meta_payload.update({
                        "strike": sizing.get("strike"),
                        "expiration": sizing.get("expiration"),
                        "option_type": sizing.get("option_type")
                    })

                trade_rec = {
                    "id": trade_id,
                    "user_id": user_id,
                    "ticker": ticker_val,
                    "side": "BUY",
                    "direction": opp.get("bias"),
                    "entry_price": entry_px,
                    "count": count_val,
                    "status": "OPEN",
                    "pnl": 0.0,
                    "mode": user_config.get("investments_trading_mode") or user_config.get("trading_mode", "PAPER"),
                    "reason": f"DayTrading Desk ({opp.get('setup_type')} • {opp.get('bias')})",
                    "trading_style": "DAYTRADE",
                    "signal_source": "GEMINI_AGENTIC_DESK",
                    "timestamp": now_ny,
                    "asset": "INVESTMENTS",
                    "metadata": json.dumps(meta_payload),
                    "ml_reasoning": json.dumps(opp.get("dossier") or {})
                }
                TradeStore.insert_trade(user_id, trade_rec)
                logger.info(f"[InvestmentsExecutor] DayTrading Opened top-ranked trade for User #{user_id}: {trade_id} on {ticker_val} (score={opp.get('opportunity_score')}, ${cost:.2f})")
                buying_power = max(0.0, buying_power - cost)
                open_spent += cost
                opened += 1

        return opened

    def _evaluate_and_execute_user(self, user_id: int, user_config: Dict[str, Any]) -> int:
        """Evaluates both Long-Term Dividend Investments and DayTrading Desk independently."""
        div_opened = self._evaluate_dividend_investments(user_id, user_config)
        day_opened = self._evaluate_daytrading_desk(user_id, user_config)
        return div_opened + day_opened
