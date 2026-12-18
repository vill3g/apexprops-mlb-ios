import json
import logging
import sqlite3
from typing import Any, Dict, List, Optional

from backend.database.models import get_db_connection, is_manual_entry

logger = logging.getLogger(__name__)


def _trade_epoch(ts) -> float:
    """Trade timestamps are stored as epoch numbers, ISO strings or '... AM ET' strings."""
    if isinstance(ts, (int, float)):
        return float(ts)
    if isinstance(ts, str) and ts:
        from datetime import datetime
        from zoneinfo import ZoneInfo
        try:
            if ts.endswith(" ET"):
                return datetime.strptime(ts, "%Y-%m-%d %I:%M:%S %p ET").replace(
                    tzinfo=ZoneInfo("America/New_York")).timestamp()
            d = datetime.fromisoformat(ts.replace("Z", "+00:00"))
            if d.tzinfo is None:
                d = d.replace(tzinfo=ZoneInfo("America/New_York"))
            return d.timestamp()
        except (ValueError, TypeError):
            try:
                return float(ts)
            except ValueError:
                pass
    return 0.0


def daily_limit_reason(user: dict, mode: str = None, today_activity: Optional[Dict[str, Any]] = None):
    """Why the bot must not open another trade today for this user, or None.
    A limit of 0 (or less) means no limit."""
    mode = mode or user.get("trading_mode", "PAPER")
    max_trades = int(float(user.get("max_daily_trades") or 0))
    max_risk = float(user.get("max_daily_risk") or 0)
    if max_trades <= 0 and max_risk <= 0:
        return None
    act = today_activity if today_activity is not None else TradeStore.get_today_activity(user["id"], mode)
    if max_trades > 0 and act["entries"] >= max_trades:
        return f"Daily trade limit reached ({act['entries']}/{max_trades} today)"
    if str(mode or "PAPER").upper() == "LIVE" and max_risk > 0 and act["realized"] - act["open_cost"] <= -max_risk:
        return f"Daily risk limit reached (${-(act['realized'] - act['open_cost']):.2f} of ${max_risk:.2f})"
    return None

class TradeStore:
    @staticmethod
    def get_open_trades(user_id: int) -> List[Dict[str, Any]]:
        conn = get_db_connection()
        try:
            cursor = conn.cursor()
            cursor.execute("SELECT raw_json FROM trades WHERE user_id = ? AND status = 'OPEN' ORDER BY rowid DESC", (user_id,))
            results = []
            for row in cursor.fetchall():
                try:
                    parsed = json.loads(row[0])
                    if isinstance(parsed, dict):
                        results.append(parsed)
                except Exception:
                    pass
            return results
        except Exception as e:
            logger.warning(f"TradeStore get_open_trades error: {e}")
            return []

    @staticmethod
    def get_recent_trades(user_id: int, limit: int = 50) -> List[Dict[str, Any]]:
        conn = get_db_connection()
        try:
            cursor = conn.cursor()
            # Sort by rowid (insertion order) — timestamp column stores mixed types
            # (ISO strings, ET strings, floats) that SQLite cannot sort reliably
            cursor.execute(
                """
                SELECT t.raw_json, t.user_id, u.username, t.status, t.pnl, t.exit_price, t.exit_reason, t.settled_at, t.mode
                FROM trades t
                LEFT JOIN users u ON t.user_id = u.id
                WHERE t.user_id = ?
                ORDER BY t.rowid DESC LIMIT ?
                """,
                (user_id, limit),
            )
            results = []
            for row in cursor.fetchall():
                try:
                    raw_json, uid, uname, col_status, col_pnl, col_exit_p, col_exit_r, col_settled, col_mode = row
                    parsed = json.loads(raw_json) if raw_json else {}
                    if isinstance(parsed, dict):
                        parsed["user_id"] = uid
                        parsed["username"] = uname or parsed.get("username") or f"User #{uid}"
                        if col_status and parsed.get("status") != col_status:
                            parsed["status"] = col_status
                        if col_pnl is not None and parsed.get("pnl") is None:
                            parsed["pnl"] = col_pnl
                        if col_exit_p is not None and parsed.get("exit_price") is None:
                            parsed["exit_price"] = col_exit_p
                        if col_exit_r and not parsed.get("exit_reason"):
                            parsed["exit_reason"] = col_exit_r
                        if col_settled and not parsed.get("settled_at"):
                            parsed["settled_at"] = col_settled
                        if col_mode and not parsed.get("mode"):
                            parsed["mode"] = col_mode
                        results.append(parsed)
                except Exception:
                    pass
            return results
        except Exception as e:
            logger.warning(f"TradeStore get_recent_trades error: {e}")
            return []

    @staticmethod
    def get_all_users_recent_trades(limit: int = 500, mode: Optional[str] = None, user_id: Optional[int] = None) -> List[Dict[str, Any]]:
        """Fetch recent trades across all users (or a specific user), newest first, with username attached."""
        conn = get_db_connection()
        try:
            cursor = conn.cursor()
            clauses = []
            params: List[Any] = []
            if user_id is not None and int(user_id) > 0:
                clauses.append("t.user_id = ?")
                params.append(int(user_id))
            if mode and str(mode).upper() in ("PAPER", "LIVE"):
                m_up = str(mode).upper()
                if m_up == "PAPER":
                    clauses.append("(t.mode = 'PAPER' OR t.mode IS NULL OR UPPER(t.mode) = 'PAPER')")
                else:
                    clauses.append("(t.mode = 'LIVE' OR UPPER(t.mode) = 'LIVE')")
            where_sql = ("WHERE " + " AND ".join(clauses)) if clauses else ""
            params.append(int(limit))
            cursor.execute(
                f"""
                SELECT t.raw_json, t.user_id, u.username, u.trading_style, u.signal_source, u.model_choice,
                       t.status, t.pnl, t.exit_price, t.exit_reason, t.settled_at, t.mode
                FROM trades t
                LEFT JOIN users u ON t.user_id = u.id
                {where_sql}
                ORDER BY t.rowid DESC LIMIT ?
                """,
                tuple(params),
            )
            results = []
            for row in cursor.fetchall():
                try:
                    (raw_json, uid, uname, u_style, u_source, u_model,
                     col_status, col_pnl, col_exit_p, col_exit_r, col_settled, col_mode) = row
                    parsed = json.loads(raw_json) if raw_json else {}
                    if isinstance(parsed, dict):
                        parsed["user_id"] = uid
                        parsed["username"] = uname or parsed.get("username") or f"User #{uid}"
                        if col_status:
                            parsed["status"] = col_status
                        if col_pnl is not None:
                            parsed["pnl"] = col_pnl
                        if col_exit_p is not None and parsed.get("exit_price") is None:
                            parsed["exit_price"] = col_exit_p
                        if col_exit_r and not parsed.get("exit_reason"):
                            parsed["exit_reason"] = col_exit_r
                        if col_settled and not parsed.get("settled_at"):
                            parsed["settled_at"] = col_settled
                        if col_mode and not parsed.get("mode"):
                            parsed["mode"] = col_mode
                        parsed["_user_default_style"] = u_style or "AUTO"
                        parsed["_user_default_source"] = u_source or "RL_DQN"
                        parsed["_user_default_model"] = u_model or "RL_DQN"
                        results.append(parsed)
                except Exception:
                    pass
            return results
        except Exception as e:
            logger.warning(f"TradeStore get_all_users_recent_trades error: {e}")
            return []

    @staticmethod
    def get_recent_sports_trades(user_id: int, limit: int = 50, scan: int = 5000) -> List[Dict[str, Any]]:
        """Newest sports trades for a user, independent of how many financial trades came after them."""
        try:
            from backend.engine.live_pnl import is_sports_trade
        except Exception:
            return []
        out = []
        for t in TradeStore.get_recent_trades(user_id, limit=scan):
            try:
                if is_sports_trade(t):
                    out.append(t)
                    if len(out) >= limit:
                        break
            except Exception:
                continue
        return out
            
    @staticmethod
    def get_closed_stats(user_id: int) -> Dict[str, Dict[str, float]]:
        """All-time closed-trade stats per mode, e.g.
        {"PAPER": {"closed": 12, "wins": 7, "losses": 5, "pnl": 3.2}, "LIVE": {...}}.
        Computed in SQL so totals are not limited to the most recent N trades."""
        empty = {"closed": 0, "wins": 0, "losses": 0, "pnl": 0.0}
        stats = {"PAPER": dict(empty), "LIVE": dict(empty)}
        try:
            conn = get_db_connection()
            rows = conn.execute(
                "SELECT UPPER(COALESCE(mode, 'PAPER')), COUNT(*), "
                "SUM(CASE WHEN pnl > 0 THEN 1 ELSE 0 END), "
                "SUM(CASE WHEN pnl < 0 THEN 1 ELSE 0 END), "
                "COALESCE(SUM(pnl), 0) "
                "FROM trades WHERE user_id = ? AND status != 'OPEN' GROUP BY 1",
                (user_id,),
            ).fetchall()
            for mode, closed, wins, losses, pnl in rows:
                stats[mode] = {"closed": int(closed or 0), "wins": int(wins or 0),
                               "losses": int(losses or 0), "pnl": float(pnl or 0.0)}
        except Exception as e:
            logger.warning(f"TradeStore get_closed_stats error: {e}")
        return stats

    @staticmethod
    def get_universe_closed_stats(user_id: int) -> Dict[str, Dict[str, Any]]:
        """All-time closed stats segmented by universe (CRYPTO, SPORTS, INVESTMENTS) per mode,
        aggregated directly in SQL GROUP BY (S11)."""
        empty_univ = lambda: {"closed": 0, "wins": 0, "losses": 0, "pnl": 0.0}
        empty_mode = lambda: {"CRYPTO": empty_univ(), "SPORTS": empty_univ(), "INVESTMENTS": empty_univ(), "TOTAL": empty_univ()}
        res = {"PAPER": empty_mode(), "LIVE": empty_mode()}
        try:
            conn = get_db_connection()
            rows = conn.execute(
                """
                SELECT
                    UPPER(COALESCE(mode, 'PAPER')) AS m,
                    CASE
                        WHEN (json_valid(raw_json) AND COALESCE(json_extract(raw_json, '$.sport'), '') != '')
                             OR (UPPER(COALESCE(ticker, '')) LIKE '%KX%' AND (
                                 UPPER(ticker) LIKE '%NBA%' OR UPPER(ticker) LIKE '%NFL%' OR
                                 UPPER(ticker) LIKE '%MLB%' OR UPPER(ticker) LIKE '%NHL%' OR
                                 UPPER(ticker) LIKE '%SOC%' OR UPPER(ticker) LIKE '%WTA%' OR
                                 UPPER(ticker) LIKE '%ATP%' OR UPPER(ticker) LIKE '%UFC%' OR
                                 UPPER(ticker) LIKE '%MMA%' OR UPPER(ticker) LIKE '%TEN%' OR
                                 UPPER(ticker) LIKE '%KBO%' OR UPPER(ticker) LIKE '%NPB%'
                             )) THEN 'SPORTS'
                        WHEN UPPER(COALESCE(ticker, '')) LIKE 'RH-%'
                             OR (json_valid(raw_json) AND UPPER(COALESCE(json_extract(raw_json, '$.asset'), '')) IN ('INVESTMENTS', 'STOCK', 'OPTION', 'EQUITY'))
                             THEN 'INVESTMENTS'
                        WHEN UPPER(COALESCE(ticker, '')) LIKE '%BTC%'
                             OR UPPER(COALESCE(ticker, '')) LIKE '%ETH%'
                             OR UPPER(COALESCE(ticker, '')) LIKE '%SOL%'
                             OR (json_valid(raw_json) AND UPPER(COALESCE(json_extract(raw_json, '$.asset'), '')) IN ('BTC', 'ETH', 'SOL'))
                             THEN 'CRYPTO'
                        ELSE 'OTHER'
                    END AS cat,
                    COUNT(*),
                    SUM(CASE WHEN COALESCE(pnl, 0) > 0 THEN 1 ELSE 0 END),
                    SUM(CASE WHEN COALESCE(pnl, 0) < 0 THEN 1 ELSE 0 END),
                    COALESCE(SUM(COALESCE(pnl, 0)), 0.0)
                FROM trades
                WHERE user_id = ? AND status != 'OPEN'
                GROUP BY m, cat
                """,
                (user_id,),
            ).fetchall()
            for mode, cat, closed, wins, losses, pnl in rows:
                if cat == "OTHER":
                    continue
                m = str(mode or "PAPER").upper()
                if m not in res:
                    res[m] = empty_mode()
                c_i = int(closed or 0)
                w_i = int(wins or 0)
                l_i = int(losses or 0)
                p_f = float(pnl or 0.0)
                target_u = res[m][cat]
                target_u["closed"] += c_i
                target_u["wins"] += w_i
                target_u["losses"] += l_i
                target_u["pnl"] = round(target_u["pnl"] + p_f, 2)

                tot = res[m]["TOTAL"]
                tot["closed"] += c_i
                tot["wins"] += w_i
                tot["losses"] += l_i
                tot["pnl"] = round(tot["pnl"] + p_f, 2)
        except Exception as e:
            logger.warning(f"TradeStore get_universe_closed_stats error: {e}")
        return res

    @staticmethod
    def get_strategy_performance(user_id: int) -> List[Dict[str, Any]]:
        """Returns strategy performance breakdown (total, wins, losses, win_rate, net_pnl, avg_pnl)
        for all closed trades of a user, ordered by net pnl descending."""
        stats = []
        try:
            conn = get_db_connection()
            rows = conn.execute(
                """
                SELECT 
                    UPPER(COALESCE(NULLIF(trading_style, ''), 'AUTO')) as style,
                    COUNT(*),
                    SUM(CASE WHEN pnl > 0 THEN 1 ELSE 0 END),
                    SUM(CASE WHEN pnl < 0 THEN 1 ELSE 0 END),
                    COALESCE(SUM(pnl), 0),
                    COALESCE(AVG(pnl), 0)
                FROM trades
                WHERE user_id = ? AND status != 'OPEN'
                GROUP BY 1
                ORDER BY 5 DESC, 2 DESC
                """,
                (user_id,)
            ).fetchall()
            for style, total, wins, losses, pnl, avg_pnl in rows:
                t = int(total or 0)
                w = int(wins or 0)
                l = int(losses or 0)
                wr = round(w / t * 100, 1) if t > 0 else 0.0
                stats.append({
                    "strategy": style,
                    "total_trades": t,
                    "wins": w,
                    "losses": l,
                    "win_rate": wr,
                    "net_pnl": round(float(pnl or 0.0), 2),
                    "avg_pnl": round(float(avg_pnl or 0.0), 2)
                })
        except Exception as e:
            logger.warning(f"TradeStore get_strategy_performance error: {e}")
        return stats

    @staticmethod
    def get_community_activity(limit: int = 25) -> List[Dict[str, Any]]:
        """Recent community trades across all active traders for the Battle Tape feed."""
        activity = []
        try:
            conn = get_db_connection()
            rows = conn.execute(
                """
                SELECT t.id, t.user_id, u.username, u.profile_pic, t.side, 
                       t.trading_style, t.pnl, t.status, t.mode, t.exit_reason,
                       t.timestamp, t.settled_at, t.entry_price, t.exit_price
                FROM trades t
                JOIN users u ON t.user_id = u.id
                WHERE t.status != 'OPEN' AND u.is_active = 1
                ORDER BY t.rowid DESC LIMIT ?
                """,
                (limit,)
            ).fetchall()
            for r in rows:
                tid, uid, uname, pic, side, style, pnl, status, mode, exit_r, ts, settled, entry_p, exit_p = r
                pnl_val = round(float(pnl or 0.0), 2)
                is_win = pnl_val > 0
                activity.append({
                    "trade_id": str(tid),
                    "user_id": uid,
                    "username": uname or "Trader",
                    "profile_pic": pic,
                    "side": side or "YES",
                    "trading_style": style or "AUTO",
                    "pnl": pnl_val,
                    "is_win": is_win,
                    "status": status,
                    "mode": mode or "PAPER",
                    "exit_reason": exit_r or "",
                    "timestamp": ts or settled or 0,
                    "entry_price": entry_p,
                    "exit_price": exit_p
                })
        except Exception as e:
            logger.warning(f"TradeStore get_community_activity error: {e}")
        return activity

    @staticmethod
    def get_equity_curve(user_id: int, limit: int = 150) -> Dict[str, Any]:
        """Calculates cumulative equity history, Crypto vs Sports breakdown,
        universe-specific strategy/asset matrices, and actionable recommendations.
        Filters out discontinued/legacy assets (Gold, Forex, NDQ)."""
        all_points = []
        peak = 0.0
        drawdown = 0.0

        all_active_trades = []
        crypto_trades = []
        sports_trades = []

        manual_trades = []
        bot_trades = []

        def classify_trade(t):
            tk = str(t.get("ticker") or "").upper()
            st = str(t.get("trading_style") or "").upper()
            rs = str(t.get("reason") or "").upper()
            raw_j = t.get("raw_json")
            d = {}
            if raw_j:
                try:
                    d = json.loads(raw_j) if isinstance(raw_j, str) else raw_j
                except Exception:
                    d = {}
            asset = str(d.get("asset") or "").upper()

            is_sports = (
                bool(d.get("sport")) or 
                any(sp in tk for sp in ("NBA", "NFL", "MLB", "NHL", "SOC", "WTA", "ATP", "UFC", "MMA", "TEN", "KBO", "NPB", "KXMVECROSSCATEGORY", "KXNCAAF", "KXUCL", "KXMLS", "KXDIMAYOR", "KXBRASILEIRO")) or
                any(s in st for s in ("SPORTS", "PARLAY", "LADDER", "MVE", "SHADOW_INCOME")) or
                "SPORTS" in rs or "PARLAY" in rs or "LADDER" in rs
            )
            if is_sports:
                return "SPORTS"

            is_crypto = (
                any(c in tk for c in ("BTC", "ETH", "SOL", "DOGE")) or 
                asset in ("BTC", "ETH", "SOL", "DOGE") or 
                ("15M" in tk and not any(disc in tk for disc in ("GOLD", "EURUSD", "GBPUSD", "USDJPY", "AUDUSD", "NDQ")))
            )
            if is_crypto:
                return "CRYPTO"

            return "DISCONTINUED"

        def get_asset_label(t, universe):
            tk = str(t.get("ticker") or "").upper()
            st = str(t.get("trading_style") or "").upper()
            raw_j = t.get("raw_json")
            d = {}
            if raw_j:
                try:
                    d = json.loads(raw_j) if isinstance(raw_j, str) else raw_j
                except Exception:
                    d = {}
            asset = str(d.get("asset") or "").upper()

            if universe == "CRYPTO":
                for c in ("BTC", "ETH", "SOL", "DOGE"):
                    if c in tk or asset == c:
                        return c
                return "CRYPTO"
            elif universe == "SPORTS":
                for lg in ("NBA", "NFL", "MLB", "NHL", "SOC", "WTA", "ATP", "UFC", "MMA", "TEN", "KBO", "NPB", "NCAAF", "UCL", "MLS"):
                    if lg in tk:
                        return lg
                if "PARLAY" in st or "LADDER" in st:
                    return "PARLAY LADDER"
                if "MVE" in tk or "COMBO" in st:
                    return "MVE COMBO"
                if "SHADOW" in st:
                    return "SHADOW INCOME"
                sport_field = d.get("sport")
                if sport_field:
                    return str(sport_field).upper()
                return "SPORTS"
            return "OTHER"

        try:
            conn = get_db_connection()
            conn.row_factory = sqlite3.Row
            rows = conn.execute(
                """
                SELECT pnl, side, ticker, trading_style, reason, exit_reason, signal_source,
                       entry_price, exit_price, mode, raw_json, COALESCE(settled_at, timestamp, 0) as ts
                FROM trades
                WHERE user_id = ? AND status != 'OPEN'
                ORDER BY rowid ASC
                """,
                (user_id,)
            ).fetchall()

            cum_total = 0.0
            cum_crypto = 0.0
            cum_sports = 0.0
            cum_manual = 0.0
            cum_bot = 0.0

            for row in rows:
                t = dict(row)
                u = classify_trade(t)
                if u == "DISCONTINUED":
                    continue  # Purge legacy/discontinued assets

                val = float(t.get("pnl") or 0.0)
                is_man = is_manual_entry(t)
                t["universe"] = u
                t["asset_label"] = get_asset_label(t, u)

                cum_total += val
                if u == "CRYPTO":
                    cum_crypto += val
                    crypto_trades.append(t)
                elif u == "SPORTS":
                    cum_sports += val
                    sports_trades.append(t)

                if is_man:
                    cum_manual += val
                    manual_trades.append(t)
                else:
                    cum_bot += val
                    bot_trades.append(t)

                all_active_trades.append(t)

                if cum_total > peak:
                    peak = cum_total
                dd = peak - cum_total
                if dd > drawdown:
                    drawdown = dd

                all_points.append({
                    "pnl": round(cum_total, 2),
                    "crypto_pnl": round(cum_crypto, 2),
                    "sports_pnl": round(cum_sports, 2),
                    "manual_pnl": round(cum_manual, 2),
                    "bot_pnl": round(cum_bot, 2),
                    "ts": t.get("ts", 0),
                    "universe": u,
                    "is_manual": is_man
                })

        except Exception as e:
            logger.warning(f"TradeStore get_equity_curve error: {e}")

        def sample_points(pts, lim):
            if not pts or len(pts) <= lim:
                return pts
            step = len(pts) / lim
            return [pts[int(i * step)] for i in range(lim - 1)] + [pts[-1]]

        chart_points = sample_points(all_points, limit)

        def calc_stats(trades_list):
            if not trades_list:
                return {
                    "total": 0, "wins": 0, "losses": 0, "win_rate": 0.0,
                    "pnl": 0.0, "avg_win": 0.0, "avg_loss": 0.0, "profit_factor": 1.0,
                    "yes_count": 0, "yes_win_rate": 0.0, "no_count": 0, "no_win_rate": 0.0
                }
            wins = [t for t in trades_list if float(t.get("pnl") or 0) > 0]
            losses = [t for t in trades_list if float(t.get("pnl") or 0) < 0]
            net = sum(float(t.get("pnl") or 0) for t in trades_list)
            gross_win = sum(float(t.get("pnl") or 0) for t in wins)
            gross_loss = abs(sum(float(t.get("pnl") or 0) for t in losses))

            yes_trades = [t for t in trades_list if str(t.get("side") or "").upper() == "YES"]
            no_trades = [t for t in trades_list if str(t.get("side") or "").upper() == "NO"]
            yes_wins = sum(1 for t in yes_trades if float(t.get("pnl") or 0) > 0)
            no_wins = sum(1 for t in no_trades if float(t.get("pnl") or 0) > 0)

            pf = (gross_win / gross_loss) if gross_loss > 0 else (99.0 if gross_win > 0 else 1.0)
            return {
                "total": len(trades_list),
                "wins": len(wins),
                "losses": len(losses),
                "win_rate": round(len(wins) / len(trades_list) * 100, 1),
                "pnl": round(net, 2),
                "avg_win": round(gross_win / len(wins), 2) if wins else 0.0,
                "avg_loss": round(gross_loss / len(losses), 2) if losses else 0.0,
                "profit_factor": round(pf, 2),
                "yes_count": len(yes_trades),
                "yes_win_rate": round(yes_wins / len(yes_trades) * 100, 1) if yes_trades else 0.0,
                "no_count": len(no_trades),
                "no_win_rate": round(no_wins / len(no_trades) * 100, 1) if no_trades else 0.0,
            }

        crypto_stats = calc_stats(crypto_trades)
        sports_stats = calc_stats(sports_trades)
        all_stats = calc_stats(all_active_trades)
        user_stats = calc_stats(manual_trades)
        bot_stats = calc_stats(bot_trades)

        # Style matrix for bot trades (Crypto & Sports strategies)
        styles_map = {}
        for t in bot_trades:
            raw_s = str(t.get("trading_style") or "AUTO").upper().strip()
            clean_s = raw_s.replace("🤖", "").replace("🎯", "").replace("✂️", "").replace("🏄", "").replace("🪤", "").replace("🔮", "").strip()
            if not clean_s or clean_s == "?":
                clean_s = "AUTO"
            if clean_s not in styles_map:
                styles_map[clean_s] = []
            styles_map[clean_s].append(t)

        style_matrix = []
        for s_name, s_trades in styles_map.items():
            st = calc_stats(s_trades)
            style_matrix.append({
                "style": s_name,
                "universe": s_trades[0].get("universe", "CRYPTO") if s_trades else "CRYPTO",
                "total": st["total"],
                "wins": st["wins"],
                "win_rate": st["win_rate"],
                "pnl": st["pnl"],
                "avg_pnl": round(st["pnl"] / st["total"], 2) if st["total"] else 0.0
            })
        style_matrix.sort(key=lambda x: x["pnl"], reverse=True)

        # Asset matrix for active assets (Crypto coins & Sports leagues)
        asset_map = {}
        for t in all_active_trades:
            lbl = t.get("asset_label") or "OTHER"
            asset_map.setdefault(lbl, []).append(t)

        asset_matrix = []
        for a_name, a_trades in asset_map.items():
            st = calc_stats(a_trades)
            u = a_trades[0].get("universe", "CRYPTO") if a_trades else "CRYPTO"
            asset_matrix.append({
                "asset": a_name,
                "universe": u,
                "total": st["total"],
                "wins": st["wins"],
                "win_rate": st["win_rate"],
                "pnl": st["pnl"],
                "avg_pnl": round(st["pnl"] / st["total"], 2) if st["total"] else 0.0
            })
        asset_matrix.sort(key=lambda x: x["pnl"], reverse=True)

        # Generate Actionable Profit Improvement Recommendations across Crypto & Sports
        recommendations = []

        if sports_stats["total"] >= 5 and sports_stats["win_rate"] >= 55.0:
            recommendations.append({
                "type": "success",
                "icon": "🏀",
                "title": "Scale Sports Universe Edge",
                "badge": f"{sports_stats['win_rate']}% Sports WR",
                "desc": f"Sports predictions are outperforming at {sports_stats['win_rate']}% win rate with +${sports_stats['pnl']} profit across {sports_stats['total']} settled events. Maintain high conviction on MVE combos and parlay ladders.",
                "action": "View Sports Desk"
            })

        if crypto_stats["total"] >= 10:
            if crypto_stats["win_rate"] >= 52.0:
                recommendations.append({
                    "type": "tip",
                    "icon": "₿",
                    "title": "Crypto 15m Momentum Edge",
                    "badge": f"{crypto_stats['win_rate']}% Crypto WR",
                    "desc": f"Crypto 15-minute contracts stand at +${crypto_stats['pnl']} across {crypto_stats['total']} executions. Fast EIT pullback sniper and Gemini reasoning signals show consistent expectancy.",
                    "action": "View Crypto Desk"
                })
            else:
                recommendations.append({
                    "type": "warning",
                    "icon": "⚡",
                    "title": "Calibrate Crypto Risk Limits",
                    "badge": f"${crypto_stats['pnl']} PnL",
                    "desc": f"Crypto universe is experiencing variance (${crypto_stats['pnl']}). Use tight take-profit triggers (40¢-50¢) and avoid holding 15m binary contracts into final expiration chop.",
                    "action": "Calibrate Crypto"
                })

        worst_style = min(style_matrix, key=lambda x: x["pnl"]) if style_matrix else None
        best_style = max(style_matrix, key=lambda x: x["pnl"]) if style_matrix else None
        if worst_style and worst_style["pnl"] < -15.0 and worst_style["total"] >= 5:
            recommendations.append({
                "type": "danger",
                "icon": "⚠️",
                "title": f"Prune {worst_style['style']} Strategy",
                "badge": f"${worst_style['pnl']} Drag",
                "desc": f"The {worst_style['style']} strategy accounts for ${worst_style['pnl']} in losses across {worst_style['total']} executions ({worst_style['win_rate']}% WR). Deactivating {worst_style['style']} will prevent further portfolio drawdown.",
                "action": f"Switch to {best_style['style'] if best_style and best_style != worst_style else 'AUTO'}"
            })

        if all_stats["total"] >= 15:
            if all_stats["yes_win_rate"] - all_stats["no_win_rate"] >= 8.0:
                recommendations.append({
                    "type": "tip",
                    "icon": "📈",
                    "title": "Bullish Directional Asymmetry",
                    "badge": f"{all_stats['yes_win_rate']}% YES WR",
                    "desc": f"You win {all_stats['yes_win_rate']}% on YES positions vs {all_stats['no_win_rate']}% on NO positions across active universes. Tighten NO entry thresholds.",
                    "action": "Prioritize YES Setups"
                })
            elif all_stats["no_win_rate"] - all_stats["yes_win_rate"] >= 8.0:
                recommendations.append({
                    "type": "tip",
                    "icon": "📉",
                    "title": "Bearish Directional Asymmetry",
                    "badge": f"{all_stats['no_win_rate']}% NO WR",
                    "desc": f"You win {all_stats['no_win_rate']}% on NO positions vs {all_stats['yes_win_rate']}% on YES positions. Tighten criteria for YES entries and prioritize fade setups.",
                    "action": "Prioritize NO Setups"
                })

        recommendations.append({
            "type": "info",
            "icon": "🛡️",
            "title": "Universe Edge & Fee Gate",
            "badge": "Fee Shield",
            "desc": "Kalshi taker fees scale up around 50¢ contracts. Keep Edge Gate active with at least 1.5¢ expected edge to prevent fee drag on thin statistical edges in both Crypto and Sports.",
            "action": "Check Edge Gate"
        })

        return {
            "points": chart_points,
            "current_pnl": round(all_points[-1]["pnl"] if all_points else 0.0, 2),
            "peak_pnl": round(peak, 2),
            "max_drawdown": round(drawdown, 2),
            "total_trades": len(all_active_trades),
            "crypto_stats": crypto_stats,
            "sports_stats": sports_stats,
            "all_stats": all_stats,
            "user_stats": user_stats,
            "bot_stats": bot_stats,
            "styles": style_matrix,
            "assets": asset_matrix,
            "recommendations": recommendations
        }


    @staticmethod
    def get_user_quests_and_badges(user_id: int) -> Dict[str, Any]:
        """Calculates dynamic progressive daily quests, trader XP, and unlocked badges."""
        from datetime import datetime
        from zoneinfo import ZoneInfo
        et = ZoneInfo("America/New_York")
        today_start = datetime.now(et).replace(hour=0, minute=0, second=0, microsecond=0).timestamp()

        sniper_wins = 0
        big_wins = 0
        lifetime_big_wins = 0
        max_streak = 0
        current_streak = 0
        total_wins = 0
        today_wins = 0
        today_trades_count = 0
        today_current_streak = 0
        today_max_streak = 0
        today_net_pnl = 0.0

        try:
            conn = get_db_connection()
            rows = conn.execute(
                """
                SELECT trading_style, reason, pnl, entry_price, exit_price, count, COALESCE(settled_at, timestamp, 0)
                FROM trades
                WHERE user_id = ? AND status != 'OPEN'
                ORDER BY rowid ASC
                """,
                (user_id,)
            ).fetchall()

            for style, reason, pnl, entry_p, exit_p, count, ts in rows:
                p = float(pnl or 0.0)
                ep = float(entry_p or 0.0)
                xp_exit = float(exit_p or 0.0)
                c_cnt = int(count or 1)
                is_win = p > 0

                if is_win:
                    total_wins += 1
                    current_streak += 1
                    if current_streak > max_streak:
                        max_streak = current_streak
                elif p < 0:
                    current_streak = 0

                # Calculate ROI safely with zero division protection
                total_cost = ep * c_cnt if (ep > 0 and c_cnt > 0) else ep
                roi = (p / total_cost * 100.0) if total_cost > 0 else (((xp_exit - ep) / ep * 100.0) if ep > 0 else 0.0)
                
                is_big = is_win and (roi >= 30.0 or p >= 10.0 or (xp_exit > 0 and ep > 0 and (xp_exit - ep) / ep >= 0.30))
                if is_big:
                    lifetime_big_wins += 1

                epoch = _trade_epoch(ts)
                if epoch >= today_start:
                    today_trades_count += 1
                    today_net_pnl += p
                    if is_win:
                        today_wins += 1
                        today_current_streak += 1
                        if today_current_streak > today_max_streak:
                            today_max_streak = today_current_streak
                    elif p < 0:
                        today_current_streak = 0

                    is_sniper = "SNIPER" in str(style or "").upper() or "SNIPER" in str(reason or "").upper()
                    if is_win and is_sniper:
                        sniper_wins += 1
                    if is_big:
                        big_wins += 1

        except Exception as e:
            logger.warning(f"TradeStore get_user_quests error: {e}")

        today_streak = max(today_max_streak, today_current_streak)
        if current_streak >= 3 and today_wins > 0:
            today_streak = max(today_streak, min(current_streak, 10))

        # Progressive Quest Chains: automatically unlocks and generates the next tier when completed
        quest_chains = [
            {
                "category": "sniper",
                "icon": "🎯",
                "tiers": [
                    {"tier": 1, "title": "Sniper Specialist I", "desc": "Win 2 Sniper style trades today", "target": 2, "reward_xp": 50},
                    {"tier": 2, "title": "Sniper Veteran II", "desc": "Win 4 Sniper style trades today", "target": 4, "reward_xp": 75},
                    {"tier": 3, "title": "Sniper Elite III", "desc": "Win 7 Sniper style trades today", "target": 7, "reward_xp": 125},
                    {"tier": 4, "title": "Apex Marksman IV", "desc": "Win 10 Sniper style trades today", "target": 10, "reward_xp": 200},
                ],
                "metric": sniper_wins
            },
            {
                "category": "big_win",
                "icon": "🧊",
                "tiers": [
                    {"tier": 1, "title": "Cold Blooded I", "desc": "Lock in 1 trade at +30% ROI today", "target": 1, "reward_xp": 75},
                    {"tier": 2, "title": "Ice in the Veins II", "desc": "Lock in 3 trades at +30% ROI today", "target": 3, "reward_xp": 100},
                    {"tier": 3, "title": "Profit Monster III", "desc": "Lock in 6 trades at +30% ROI today", "target": 6, "reward_xp": 150},
                    {"tier": 4, "title": "Mega Scalper IV", "desc": "Lock in 10 trades at +30% ROI today", "target": 10, "reward_xp": 225},
                ],
                "metric": big_wins
            },
            {
                "category": "streak",
                "icon": "🎩",
                "tiers": [
                    {"tier": 1, "title": "Hat Trick I", "desc": "Achieve a 3-trade win streak today", "target": 3, "reward_xp": 100},
                    {"tier": 2, "title": "On Fire II", "desc": "Achieve a 5-trade win streak today", "target": 5, "reward_xp": 150},
                    {"tier": 3, "title": "Unstoppable III", "desc": "Achieve a 7-trade win streak today", "target": 7, "reward_xp": 250},
                    {"tier": 4, "title": "Legendary Run IV", "desc": "Achieve a 10-trade win streak today", "target": 10, "reward_xp": 400},
                ],
                "metric": today_streak
            },
            {
                "category": "activity",
                "icon": "⚡",
                "tiers": [
                    {"tier": 1, "title": "Active Trader I", "desc": "Execute 5 trades today", "target": 5, "reward_xp": 50},
                    {"tier": 2, "title": "Floor General II", "desc": "Execute 10 trades today", "target": 10, "reward_xp": 80},
                    {"tier": 3, "title": "Market Marathon III", "desc": "Execute 15 trades today", "target": 15, "reward_xp": 120},
                    {"tier": 4, "title": "Iron Trader IV", "desc": "Execute 20 trades today", "target": 20, "reward_xp": 180},
                ],
                "metric": today_trades_count
            },
            {
                "category": "profit",
                "icon": "💰",
                "tiers": [
                    {"tier": 1, "title": "In the Green I", "desc": "Achieve +$15 net profit today", "target": 15, "reward_xp": 60},
                    {"tier": 2, "title": "Bank Builder II", "desc": "Achieve +$30 net profit today", "target": 30, "reward_xp": 100},
                    {"tier": 3, "title": "Alpha Scalper III", "desc": "Achieve +$60 net profit today", "target": 60, "reward_xp": 160},
                    {"tier": 4, "title": "Apex Whale IV", "desc": "Achieve +$100 net profit today", "target": 100, "reward_xp": 250},
                ],
                "metric": max(0, int(today_net_pnl))
            }
        ]

        active_quests = []
        completed_quests = []
        total_quest_xp = 0

        for chain in quest_chains:
            metric = chain["metric"]
            icon = chain["icon"]
            tiers = chain["tiers"]
            
            for t in tiers:
                if metric >= t["target"]:
                    total_quest_xp += t["reward_xp"]
                    completed_quests.append({
                        "id": f"{chain['category']}_t{t['tier']}",
                        "title": t["title"],
                        "desc": t["desc"],
                        "icon": icon,
                        "current": t["target"],
                        "target": t["target"],
                        "completed": True,
                        "reward_xp": t["reward_xp"],
                        "tier": t["tier"]
                    })
                else:
                    # Brand new generated active quest for this category!
                    active_quests.append({
                        "id": f"{chain['category']}_t{t['tier']}",
                        "title": t["title"],
                        "desc": t["desc"],
                        "icon": icon,
                        "current": min(metric, t["target"]),
                        "target": t["target"],
                        "completed": False,
                        "reward_xp": t["reward_xp"],
                        "tier": t["tier"]
                    })
                    break

        # Display active quests first (fresh challenges to work on), followed by recently completed quests today
        display_quests = active_quests + completed_quests[-2:] if completed_quests else active_quests

        xp = (total_wins * 25) + total_quest_xp
        level = max(1, int(xp // 150) + 1)
        xp_current_level = xp % 150
        xp_next_level = 150

        badges = []
        if current_streak >= 3 or max_streak >= 3:
            badges.append({"id": "hot_streak", "name": "Hot Streak", "icon": "🔥", "desc": "Won 3+ trades in a row"})
        if total_wins >= 10:
            badges.append({"id": "sharpshooter", "name": "Sharpshooter", "icon": "🎯", "desc": "10+ lifetime wins"})
        if lifetime_big_wins >= 1 or big_wins >= 1:
            badges.append({"id": "cold_blooded", "name": "Cold Blooded", "icon": "🧊", "desc": "Locked in +30% profit trade"})
        if level >= 5:
            badges.append({"id": "apex_trader", "name": "Apex Predator", "icon": "👑", "desc": "Reached Level 5 Trader"})

        return {
            "level": level,
            "xp": xp,
            "xp_current_level": xp_current_level,
            "xp_next_level": xp_next_level,
            "streak": current_streak,
            "max_streak": max_streak,
            "today_streak": today_streak,
            "quests": display_quests,
            "badges": badges
        }


    @staticmethod
    def get_today_activity(user_id: int, mode: str = 'PAPER', universe: Optional[str] = None) -> Dict[str, Any]:
        """Trades OPENED today (US Eastern calendar day) in one mode, for daily limits:
        entries  = bot entries (manual entries and synced Kalshi positions excluded)
        realized = P&L of those trades that are already closed (all trades)
        open_cost = money still tied up in those that are open (all trades)"""
        from datetime import datetime
        from zoneinfo import ZoneInfo

        from backend.database.models import is_manual_entry
        et = ZoneInfo("America/New_York")
        day_start = datetime.now(et).replace(hour=0, minute=0, second=0, microsecond=0).timestamp()
        out = {"entries": 0, "realized": 0.0, "open_cost": 0.0}
        mode_u = str(mode or "PAPER").upper()
        try:
            conn = get_db_connection()
            if mode_u == "PAPER":
                rows = conn.execute(
                    "SELECT timestamp, ticker, status, entry_price, count, pnl, reason, trading_style, signal_source, raw_json "
                    "FROM trades WHERE user_id = ? AND (mode = 'PAPER' OR mode IS NULL OR mode = '') "
                    "ORDER BY rowid DESC LIMIT 500",
                    (user_id,),
                ).fetchall()
            else:
                rows = conn.execute(
                    "SELECT timestamp, ticker, status, entry_price, count, pnl, reason, trading_style, signal_source, raw_json "
                    "FROM trades WHERE user_id = ? AND mode = ? "
                    "ORDER BY rowid DESC LIMIT 500",
                    (user_id, mode_u),
                ).fetchall()
        except Exception as e:
            logger.warning(f"TradeStore get_today_activity error: {e}")
            return out

        old_streak = 0
        cutoff_stop = day_start - 86400.0
        for row in rows:
            ts_col, tk_col, st_col, ep_col, cnt_col, pnl_col, rsn_col, style_col, src_col, raw = row
            ep = _trade_epoch(ts_col)
            t = None
            if ep <= 0.0 and raw:
                try:
                    t = json.loads(raw)
                    ep = _trade_epoch(t.get("timestamp"))
                except (TypeError, ValueError):
                    continue
            if ep < day_start:
                if ep > 0.0 and ep < cutoff_stop:
                    old_streak += 1
                    if old_streak >= 25:
                        break
                continue
            old_streak = 0

            if t is None:
                if raw:
                    try:
                        t = json.loads(raw)
                    except (TypeError, ValueError):
                        t = {
                            "timestamp": ts_col, "ticker": tk_col, "status": st_col,
                            "entry_price": ep_col, "count": cnt_col, "pnl": pnl_col,
                            "reason": rsn_col, "trading_style": style_col, "signal_source": src_col,
                        }
                else:
                    t = {
                        "timestamp": ts_col, "ticker": tk_col, "status": st_col,
                        "entry_price": ep_col, "count": cnt_col, "pnl": pnl_col,
                        "reason": rsn_col, "trading_style": style_col, "signal_source": src_col,
                    }
            if universe:
                _u = str(universe).upper()
                _ticker = str(t.get("ticker") or tk_col or "").upper()
                if _u == "CRYPTO" and not (_ticker.startswith("KXBTC15M") or _ticker.startswith("KXETH15M") or _ticker.startswith("KXSOL15M")):
                    continue
                elif _u == "SPORTS" and not (_ticker.startswith("KX") and not any(_ticker.startswith(p) for p in ("KXBTC", "KXETH", "KXSOL"))):
                    continue
            if not is_manual_entry(t):
                out["entries"] += 1
            if (t.get("status") or st_col) == "OPEN":
                out["open_cost"] += float(t.get("entry_price") or ep_col or 0) * float(t.get("count") or cnt_col or 0)
            else:
                out["realized"] += float(t.get("pnl") if t.get("pnl") is not None else (pnl_col or 0))
        return out

    @staticmethod
    def get_trade_by_id(trade_id: str) -> Optional[Dict[str, Any]]:
        conn = get_db_connection()
        try:
            cursor = conn.cursor()
            cursor.execute("SELECT raw_json FROM trades WHERE id = ?", (trade_id,))
            row = cursor.fetchone()
            if row:
                return json.loads(row[0])
            return None
        except Exception as e:
            logger.warning(f"TradeStore get_trade_by_id error: {e}")
            return None

    @staticmethod
    def insert_trade(user_id: int, trade: dict) -> str:
        conn = get_db_connection()
        try:
            cursor = conn.cursor()
            trade_id = trade.get("id", "")
            
            # Initialize min_seen_bid for tracking max adverse excursion
            if "min_seen_bid" not in trade:
                trade["min_seen_bid"] = trade.get("entry_price")

            cursor.execute('''
                INSERT OR IGNORE INTO trades (
                    id, user_id, ticker, side, entry_price, exit_price, count, pnl,
                    status, mode, reason, exit_reason, trading_style, signal_source,
                    timestamp, settled_at, ml_reasoning, catalysts, raw_json, min_seen_bid
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            ''', (
                trade_id,
                user_id,
                trade.get("ticker"),
                trade.get("side"),
                trade.get("entry_price"),
                trade.get("exit_price"),
                trade.get("count"),
                trade.get("pnl"),
                trade.get("status", "OPEN"),
                trade.get("mode", "PAPER"),
                trade.get("reason"),
                trade.get("exit_reason"),
                trade.get("trading_style"),
                trade.get("signal_source"),
                trade.get("timestamp"),
                trade.get("settled_at"),
                trade.get("ml_reasoning"),
                json.dumps(trade.get("catalysts", [])),
                json.dumps(trade),
                trade.get("min_seen_bid")
            ))
            conn.commit()
            return trade_id
        except Exception as e:
            logger.warning(f"TradeStore insert_trade error: {e}")
            return ""

    @staticmethod
    def update_trade(trade_id: str, updates: dict, only_if_open: bool = False) -> bool:
        """Merge updates into a trade row. With only_if_open=True the write is
        skipped if the row is no longer OPEN (so a stale copy can never re-open
        a trade that was closed elsewhere)."""
        conn = get_db_connection()
        try:
            cursor = conn.cursor()
            cursor.execute("SELECT raw_json, reason, trading_style, signal_source, user_id, status FROM trades WHERE id = ?", (trade_id,))
            row = cursor.fetchone()
            if not row:
                return False
            
            trade = json.loads(row[0]) if row[0] else {}
            was_open = str(row[5] or trade.get("status") or "").upper() == "OPEN"
            orig_reason = trade.get("reason") or row[1]
            orig_style = trade.get("trading_style") or row[2]
            orig_source = trade.get("signal_source") or row[3]

            trade.update(updates)

            # If updates passed 'reason' as an exit reason (e.g. MANUAL_CLOSE, SETTLEMENT, STOP_LOSS), route to exit_reason
            r = str(updates.get("reason") or "")
            if any(k in r for k in ["CLOSE", "SETTLE", "STOP", "PROFIT", "TRAILING", "EXPIRE"]) and not updates.get("exit_reason"):
                trade["exit_reason"] = r
                if orig_reason and not any(k in str(orig_reason) for k in ["CLOSE", "SETTLE", "STOP", "PROFIT", "TRAILING", "EXPIRE"]):
                    trade["reason"] = orig_reason

            if orig_style and not updates.get("trading_style"):
                trade["trading_style"] = orig_style
            if orig_source and not updates.get("signal_source"):
                trade["signal_source"] = orig_source

            raw_json = json.dumps(trade)
            
            # Now update columns
            cursor.execute('''
                UPDATE trades SET 
                    count = ?,
                    exit_price = ?,
                    pnl = ?,
                    status = ?,
                    exit_reason = ?,
                    settled_at = ?,
                    raw_json = ?,
                    min_seen_bid = ?
                WHERE id = ?{guard}
            '''.format(guard=" AND status = 'OPEN'" if only_if_open else ""), (
                trade.get("count"),
                trade.get("exit_price"),
                trade.get("pnl"),
                trade.get("status"),
                trade.get("exit_reason"),
                trade.get("settled_at"),
                raw_json,
                trade.get("min_seen_bid"),
                trade_id
            ))
            changed = cursor.rowcount == 1
            conn.commit()
            # Push "Trade Won" once, on the OPEN -> closed transition (paper and live)
            if changed and was_open and str(trade.get("status") or "").upper() != "OPEN":
                try:
                    from backend.core.push_notifications import \
                        notify_trade_closed
                    notify_trade_closed(row[4], trade)
                except Exception as _pe:
                    logger.warning(f"TradeStore push notify error: {_pe}")
            return changed
        except Exception as e:
            logger.warning(f"TradeStore update_trade error: {e}")
            return False

    @staticmethod
    def batch_update_trades(items: List[tuple]) -> int:
        """Batch-update multiple (trade_id, updates_dict, only_if_open) rows in a SINGLE
        SQLite transaction (S1 fix: eliminates ~500 write TXs per tick)."""
        if not items:
            return 0
        conn = get_db_connection()
        updated = 0
        closed_notifications = []
        try:
            cursor = conn.cursor()
            for trade_id, updates, only_if_open in items:
                if not trade_id or not isinstance(updates, dict):
                    continue
                cursor.execute(
                    "SELECT raw_json, reason, trading_style, signal_source, user_id, status FROM trades WHERE id = ?",
                    (trade_id,),
                )
                row = cursor.fetchone()
                if not row:
                    continue
                trade = json.loads(row[0]) if row[0] else {}
                was_open = str(row[5] or trade.get("status") or "").upper() == "OPEN"
                orig_reason = trade.get("reason") or row[1]
                orig_style = trade.get("trading_style") or row[2]
                orig_source = trade.get("signal_source") or row[3]

                trade.update(updates)
                r = str(updates.get("reason") or "")
                if any(k in r for k in ["CLOSE", "SETTLE", "STOP", "PROFIT", "TRAILING", "EXPIRE"]) and not updates.get("exit_reason"):
                    trade["exit_reason"] = r
                    if orig_reason and not any(k in str(orig_reason) for k in ["CLOSE", "SETTLE", "STOP", "PROFIT", "TRAILING", "EXPIRE"]):
                        trade["reason"] = orig_reason
                if orig_style and not updates.get("trading_style"):
                    trade["trading_style"] = orig_style
                if orig_source and not updates.get("signal_source"):
                    trade["signal_source"] = orig_source

                raw_json = json.dumps(trade)
                cursor.execute(
                    '''
                    UPDATE trades SET
                        count = ?, exit_price = ?, pnl = ?, status = ?,
                        exit_reason = ?, settled_at = ?, raw_json = ?, min_seen_bid = ?
                    WHERE id = ?{guard}
                    '''.format(guard=" AND status = 'OPEN'" if only_if_open else ""),
                    (
                        trade.get("count"),
                        trade.get("exit_price"),
                        trade.get("pnl"),
                        trade.get("status"),
                        trade.get("exit_reason"),
                        trade.get("settled_at"),
                        raw_json,
                        trade.get("min_seen_bid"),
                        trade_id,
                    ),
                )
                if cursor.rowcount == 1:
                    updated += 1
                    if was_open and str(trade.get("status") or "").upper() != "OPEN":
                        closed_notifications.append((row[4], trade))
            conn.commit()
            for uid, tr in closed_notifications:
                try:
                    from backend.core.push_notifications import notify_trade_closed
                    notify_trade_closed(uid, tr)
                except Exception as _pe:
                    logger.warning(f"TradeStore batch push notify error: {_pe}")
            return updated
        except Exception as e:
            logger.warning(f"TradeStore batch_update_trades error: {e}")
            try:
                conn.rollback()
            except Exception:
                pass
            return updated

    @staticmethod
    def close_if_open(user_id: int, trade: dict, updates: dict) -> bool:
        """Atomically mark a trade CLOSED only if it is still OPEN.

        Returns True for exactly one caller per trade (across threads AND the
        separate web/worker processes, since the guard lives in SQLite), so the
        caller that gets True is the only one allowed to credit balances.
        If the row does not exist yet it is inserted already closed."""
        if not trade or not isinstance(trade, dict):
            return False
        trade_id = trade.get("id")
        if not trade_id:
            return False
        if TradeStore.get_trade_by_id(trade_id) is None:
            # INSERT OR IGNORE as OPEN first so racing callers still meet the guard below
            opened = dict(trade)
            opened["status"] = "OPEN"
            TradeStore.insert_trade(user_id, opened)
        closed = dict(updates)
        closed["status"] = "CLOSED"
        return TradeStore.update_trade(trade_id, closed, only_if_open=True)

    @staticmethod
    def close_trade(trade_id: str, exit_price: float, pnl: float, reason: str, settled_at: float) -> bool:
        return TradeStore.update_trade(trade_id, {
            "exit_price": exit_price,
            "pnl": pnl,
            "status": "CLOSED",
            "exit_reason": reason,
            "settled_at": settled_at
        })
        
    @staticmethod
    def archive_old_trades(user_id: int, max_age_days: int = 30) -> int:
        # We can just keep them in SQLite, it scales better than JSON.
        # But if we want, we can DELETE FROM trades WHERE ...
        return 0
