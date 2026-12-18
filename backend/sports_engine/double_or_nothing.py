"""
Double or Nothing Engine (Standalone 6-Leg 100%+ Net ROI Parlay).

Selects the top 6 vetted sports picks (85c-93c band first, fallback 80c-93c on thin slates)
using ESPN L10/H2H verification, Prop Guards, and Multi-Sport Anti-Trap Veto Gates so
combined implied price stays <= 0.4800 (>= 100% net ROI after Kalshi fees) on a single
manual flat-wager trade. Resets flat after every win or loss.
"""

from __future__ import annotations

import concurrent.futures
import json
import logging
import sqlite3
import time
import uuid
from datetime import datetime, timedelta
from itertools import combinations
from typing import Any, Dict, List, Optional, Tuple
from zoneinfo import ZoneInfo

from backend.sports_engine.espn_history_verifier import verify_rollover_leg_history
from backend.sports_engine.ladder_manager import _get_connection
from backend.sports_engine.ladder_picker import (
    LadderPicker,
    calc_kalshi_net_parlay_payout,
    extract_canonical_game_key,
    get_mve_combo_eligibility_map,
    is_leg_mve_combo_eligible,
    is_series_banned,
    mark_mve_event_ineligible,
)

logger = logging.getLogger(__name__)

DON_ET = ZoneInfo("America/New_York")
DON_MAX_COMB_PRICE = 0.4800
DON_MIN_LEGS = 6


def _now_et() -> datetime:
    return datetime.now(DON_ET)


def _init_don_tables() -> None:
    with _get_connection() as conn:
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS double_or_nothing_config (
                user_id INTEGER PRIMARY KEY,
                default_wager REAL NOT NULL DEFAULT 10.0,
                updated_at TEXT NOT NULL
            )
            """
        )
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS double_or_nothing_trades (
                trade_id TEXT PRIMARY KEY,
                user_id INTEGER NOT NULL,
                status TEXT NOT NULL DEFAULT 'READY',
                wager REAL NOT NULL DEFAULT 10.0,
                combined_price REAL NOT NULL DEFAULT 0.47,
                net_roi_pct REAL NOT NULL DEFAULT 100.0,
                projected_payout REAL NOT NULL DEFAULT 20.0,
                est_contracts INTEGER NOT NULL DEFAULT 20,
                legs_json TEXT NOT NULL,
                executed_order_id TEXT,
                combo_market_ticker TEXT,
                actual_payout REAL DEFAULT 0.0,
                pnl REAL DEFAULT 0.0,
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                settled_at TEXT
            )
            """
        )
        conn.commit()


_init_don_tables()


def _leg_emp_prob(leg: Dict[str, Any]) -> float:
    l10 = float(leg.get("l10_hit_rate") or leg.get("historical_hit_rate") or 85.0)
    h2h = leg.get("h2h_hit_rate")
    if h2h is not None:
        return (l10 * 0.65) + (float(h2h) * 0.35)
    return l10


def _is_player_prop_ticker(tk: str) -> bool:
    tk_u = str(tk or "").upper()
    return any(
        x in tk_u
        for x in ("PTS", "REB", "3PT", "AST", "PASSYDS", "RECYDS", "RSHYDS", "RUSHYDS", "REC", "SOG")
    ) and ("TOTAL" not in tk_u and "SPREAD" not in tk_u and "GAME" not in tk_u)


def _serialize_leg(c: Dict[str, Any]) -> Dict[str, Any]:
    p = round(float(c.get("price") or 0.88), 2)
    return {
        "ticker": c.get("ticker"),
        "event_ticker": c.get("event_ticker") or str(c.get("ticker") or "").rsplit("-", 1)[0],
        "game_key": c.get("game_key") or extract_canonical_game_key(c),
        "sport": c.get("sport") or "SPORTS",
        "team": c.get("team") or c.get("line") or c.get("matchup") or c.get("ticker"),
        "side": str(c.get("side") or "YES").upper(),
        "price": p,
        "odds_pct": int(round(p * 100)),
        "confidence": float(c.get("confidence") or round(p * 100, 1)),
        "historical_hit_rate": float(c.get("historical_hit_rate") or 85.0),
        "edge": float(c.get("edge") or 0.0),
        "prop_type": "Double or Nothing (6 Legs)",
        "line": c.get("line") or c.get("sub_title") or "",
        "matchup": c.get("matchup") or c.get("title") or "",
        "start_time": c.get("start_time") or c.get("start_time_iso") or "",
        "history_note": c.get("history_note") or "",
        "l10_hit_rate": c.get("l10_hit_rate"),
        "h2h_hit_rate": c.get("h2h_hit_rate"),
        "h2h_intelligence": c.get("h2h_intelligence"),
    }


def _are_legs_stale(legs: List[Dict[str, Any]]) -> bool:
    if not legs or len(legs) != DON_MIN_LEGS:
        return True
    now_dt = _now_et()
    today_str = now_dt.strftime("%Y-%m-%d")
    months = {"JAN": 1, "FEB": 2, "MAR": 3, "APR": 4, "MAY": 5, "JUN": 6, "JUL": 7, "AUG": 8, "SEP": 9, "OCT": 10, "NOV": 11, "DEC": 12}
    import re
    mve_map = get_mve_combo_eligibility_map()
    for lg in legs:
        tk = str(lg.get("ticker") or "").upper()
        ev_tk = str(lg.get("event_ticker") or (tk.rsplit("-", 1)[0] if "-" in tk else "")).upper()
        sd = str(lg.get("side") or "YES").upper()
        if not is_leg_mve_combo_eligible(ev_tk, side=sd, ticker=tk, mve_map=mve_map):
            return True
        m = re.search(r"-(\d{2})([A-Z]{3})(\d{2})", tk)
        if m:
            try:
                slate = f"20{m.group(1)}-{months[m.group(2)]:02d}-{int(m.group(3)):02d}"
                if slate < today_str:
                    return True
            except Exception:
                pass
        st = lg.get("start_time") or lg.get("start_time_iso")
        if st:
            try:
                dt = datetime.fromisoformat(str(st).replace("Z", "+00:00")).astimezone(DON_ET)
                if dt <= (now_dt + timedelta(minutes=3)):
                    return True
            except Exception:
                pass
    return False


class DoubleOrNothingManager:
    """Manages standalone 6-leg 100%+ net ROI Double or Nothing tickets and executions."""

    @staticmethod
    def get_user_wager(user_id: int) -> float:
        _init_don_tables()
        with _get_connection() as conn:
            row = conn.execute(
                "SELECT default_wager FROM double_or_nothing_config WHERE user_id = ?",
                (user_id,),
            ).fetchone()
            if row and row[0] is not None:
                return round(max(0.10, min(10000.0, float(row[0]))), 2)
        return 10.0

    @staticmethod
    def set_user_wager(user_id: int, wager: float) -> float:
        _init_don_tables()
        clean_w = round(max(0.10, min(10000.0, float(wager or 10.0))), 2)
        now_iso = _now_et().isoformat()
        with _get_connection() as conn:
            conn.execute(
                """
                INSERT INTO double_or_nothing_config (user_id, default_wager, updated_at)
                VALUES (?, ?, ?)
                ON CONFLICT(user_id) DO UPDATE SET
                    default_wager = excluded.default_wager,
                    updated_at = excluded.updated_at
                """,
                (user_id, clean_w, now_iso),
            )
            # Re-price any unexecuted READY ticket with the updated wager immediately
            ready_rows = conn.execute(
                "SELECT trade_id, combined_price FROM double_or_nothing_trades WHERE user_id = ? AND status = 'READY'",
                (user_id,),
            ).fetchall()
            for r in ready_rows:
                net = calc_kalshi_net_parlay_payout(clean_w, float(r["combined_price"] or 0.47))
                conn.execute(
                    """
                    UPDATE double_or_nothing_trades
                    SET wager = ?, net_roi_pct = ?, projected_payout = ?, est_contracts = ?, updated_at = ?
                    WHERE trade_id = ?
                    """,
                    (clean_w, net["net_roi_pct"], net["net_payout"], net["contracts"], now_iso, r["trade_id"]),
                )
            conn.commit()
        return clean_w

    @classmethod
    def build_top_6_ticket(
        cls,
        wager: float = 10.0,
        exclude_tickers: Optional[set] = None,
    ) -> Optional[Dict[str, Any]]:
        """
        Builds a 6-leg 100%+ net ROI parlay from the highest-probability vetted picks.
        Tries strict 85c-93c band first, falling back to 80c-93c only if sparse.
        """
        now_et = _now_et()
        floor_dt = now_et + timedelta(minutes=5)
        excl = {str(t).upper() for t in (exclude_tickers or set())}

        hv_cache: Dict[str, Dict[str, Any]] = {}
        for band_lo, band_hi in ((0.85, 0.93), (0.80, 0.93)):
            cands = LadderPicker.extract_rollover_90_candidates(
                min_price_override=band_lo,
                max_price_override=band_hi,
            )
            valid = [
                c for c in cands
                if c.get("start_dt") and c["start_dt"] >= floor_dt
                and band_lo <= float(c.get("price") or 0.0) <= band_hi
                and str(c.get("ticker") or "").upper() not in excl
            ]
            if len(valid) < DON_MIN_LEGS:
                continue

            valid.sort(key=lambda c: (c.get("est_end_dt") or c["start_dt"], c["start_dt"]))
            earliest_end = min((c.get("est_end_dt") or c["start_dt"]) for c in valid)

            wave_specs = (
                (2.0, 3.0, DON_MAX_COMB_PRICE, 0.34),
                (4.0, 5.5, DON_MAX_COMB_PRICE, 0.34),
                (8.5, 10.0, DON_MAX_COMB_PRICE, 0.34),
                (24.0, 24.0, DON_MAX_COMB_PRICE, 0.32),
                (48.0, 48.0, DON_MAX_COMB_PRICE, 0.30),
            )

            for end_slack_hrs, max_span_hrs, prod_cap, min_prod_floor in wave_specs:
                wave_cap = earliest_end + timedelta(hours=end_slack_hrs)
                wave_cands = [c for c in valid if (c.get("est_end_dt") or c["start_dt"]) <= wave_cap]
                if len(wave_cands) < DON_MIN_LEGS:
                    continue
                wave_games = {c.get("game_key") or extract_canonical_game_key(c) for c in wave_cands}
                max_per_game = 1 if len(wave_games) >= DON_MIN_LEGS else 2
                if len(wave_games) * max_per_game < DON_MIN_LEGS:
                    continue

                # Keep balanced price tiers per distinct game (sweet-spot <=88.5c AND >=89c) so 6-leg product easily stays <= 0.4800
                by_game: Dict[str, List[Dict[str, Any]]] = {}
                for c in wave_cands:
                    gk = c.get("game_key") or extract_canonical_game_key(c)
                    rank_k = (
                        1 if _is_player_prop_ticker(c.get("ticker") or "") else 0,
                        round(abs(float(c["price"]) - 0.880), 3),
                        -float(c.get("historical_hit_rate") or 0.0),
                        -float(c["price"]),
                    )
                    by_game.setdefault(gk, []).append({**c, "_rank": rank_k, "game_key": gk})

                lo_pool: List[Dict[str, Any]] = []
                hi_pool: List[Dict[str, Any]] = []
                for gk, gcands in by_game.items():
                    lo_c = sorted([x for x in gcands if float(x["price"]) <= 0.885], key=lambda x: (-float(x.get("historical_hit_rate") or 0.0), -float(x["price"])))
                    hi_c = sorted([x for x in gcands if float(x["price"]) > 0.885], key=lambda x: (-float(x.get("historical_hit_rate") or 0.0), float(x["price"])))
                    if lo_c:
                        lo_pool.append(lo_c[0])
                        if len(lo_c) > 1:
                            lo_pool.append(lo_c[1])
                    if hi_c:
                        hi_pool.append(hi_c[0])
                lo_pool.sort(key=lambda x: x["_rank"])
                hi_pool.sort(key=lambda x: x["_rank"])
                pool: List[Dict[str, Any]] = []
                seen_p = set()
                for idx_p in range(max(len(lo_pool), len(hi_pool))):
                    for bkt in (lo_pool, hi_pool):
                        if idx_p < len(bkt) and len(pool) < 36:
                            tk_p = bkt[idx_p]["ticker"]
                            if tk_p not in seen_p:
                                seen_p.add(tk_p)
                                pool.append(bkt[idx_p])

                # Fail-closed ESPN L10 + H2H verification (cached across waves)
                verified_pool: List[Dict[str, Any]] = []
                try:
                    to_fetch = [pc for pc in pool if str(pc.get("ticker") or "") not in hv_cache]
                    if to_fetch:
                        with concurrent.futures.ThreadPoolExecutor(max_workers=min(10, max(1, len(to_fetch)))) as ex:
                            for pc_f, hv_f in zip(to_fetch, ex.map(verify_rollover_leg_history, to_fetch)):
                                hv_cache[str(pc_f.get("ticker") or "")] = hv_f
                    for pc in pool:
                        hv = hv_cache.get(str(pc.get("ticker") or ""))
                        if not (hv and hv.get("verified") and hv.get("passed", False)):
                            continue
                        note_s = str(hv.get("note") or "")
                        if "Milestone Player Prop" in note_s:
                            continue
                        pc_u = str(pc.get("ticker") or "").upper()
                        if "KXNHLTOTAL" in pc_u and str(pc.get("side") or "").upper() == "YES":
                            if (hv.get("h2h_hit_rate") is not None and float(hv.get("h2h_hit_rate")) < 85.0) or float(hv.get("l10_hit_rate") or 0.0) < 80.0:
                                continue
                        pc["l10_hit_rate"] = hv["l10_hit_rate"]
                        pc["h2h_hit_rate"] = hv["h2h_hit_rate"]
                        pc["season_hit_rate"] = hv.get("season_hit_rate")
                        pc["season_edge_pct"] = hv.get("season_edge_pct")
                        pc["history_note"] = note_s
                        pc["historical_hit_rate"] = float(hv["l10_hit_rate"]) if hv.get("l10_hit_rate") is not None else float(pc.get("historical_hit_rate") or 85.0)
                        verified_pool.append(pc)
                except Exception as exc:
                    logger.warning(f"[DoubleOrNothing] ESPN verify error: {exc}")
                    verified_pool = []

                if len(verified_pool) < DON_MIN_LEGS:
                    continue

                # Interleave highest empirical legs below and above 88.5c so 6-leg product easily stays <= 0.4800
                emp_sort = lambda x: (-_leg_emp_prob(x), 1 if _is_player_prop_ticker(x.get("ticker") or "") else 0, -float(x["price"]))
                lower_tier = sorted([x for x in verified_pool if float(x["price"]) <= 0.88], key=emp_sort)[:11]
                upper_tier = sorted([x for x in verified_pool if float(x["price"]) > 0.88], key=emp_sort)[:11]
                combo_pool: List[Dict[str, Any]] = []
                seen_cp = set()
                for idx in range(max(len(lower_tier), len(upper_tier))):
                    for bucket in (lower_tier, upper_tier):
                        if idx < len(bucket):
                            t_id = bucket[idx]["ticker"]
                            if t_id not in seen_cp:
                                seen_cp.add(t_id)
                                combo_pool.append(bucket[idx])
                if len(combo_pool) < DON_MIN_LEGS:
                    combo_pool = sorted(verified_pool, key=emp_sort)[:22]

                best_score = None
                best_combo = None
                for combo in combinations(combo_pool[:22], DON_MIN_LEGS):
                    tks_s, fams_s, ev_s = set(), set(), set()
                    gk_cnt: Dict[str, int] = {}
                    bad = False
                    for lg in combo:
                        tk_l = str(lg.get("ticker") or "")
                        fam_l = tk_l.rsplit("-", 1)[0]
                        ev_l = str(lg.get("event_ticker") or fam_l)
                        gk_l = lg.get("game_key") or extract_canonical_game_key(lg)
                        is_gm = any(m in tk_l.upper() for m in ("SPREAD", "TOTAL", "GAME"))
                        if tk_l in tks_s or fam_l in fams_s or (is_gm and ev_l in ev_s):
                            bad = True
                            break
                        tks_s.add(tk_l)
                        fams_s.add(fam_l)
                        if is_gm:
                            ev_s.add(ev_l)
                        gk_cnt[gk_l] = gk_cnt.get(gk_l, 0) + 1
                        if gk_cnt[gk_l] > max_per_game:
                            bad = True
                            break
                    if bad:
                        continue
                    if sum(1 for l in combo if "KXNHLTOTAL" in str(l.get("ticker") or "").upper() and str(l.get("side") or "").upper() == "YES") > 2:
                        continue
                    c_times = [l["start_dt"] for l in combo]
                    if ((max(c_times) - min(c_times)).total_seconds() / 3600.0) > max_span_hrs:
                        continue
                    prod = 1.0
                    for lg in combo:
                        prod *= float(lg["price"])
                    prod = round(prod, 4)
                    if not (min_prod_floor <= prod <= prod_cap):
                        continue
                    net_ref = calc_kalshi_net_parlay_payout(max(10.0, float(wager)), prod)
                    if float(net_ref.get("net_roi_pct") or 0.0) < 100.0:
                        continue

                    min_emp = min(_leg_emp_prob(l) for l in combo)
                    avg_emp = sum(_leg_emp_prob(l) for l in combo) / float(DON_MIN_LEGS)
                    pp_cnt = sum(1 for l in combo if _is_player_prop_ticker(l.get("ticker") or ""))
                    score = (min_emp, round(avg_emp, 2), -pp_cnt, prod)
                    if best_score is None or score > best_score:
                        best_score = score
                        best_combo = list(combo)

                if best_combo:
                    comb_r = 1.0
                    for lg in best_combo:
                        comb_r *= float(lg["price"])
                    comb_r = round(comb_r, 4)
                    net_w = calc_kalshi_net_parlay_payout(float(wager), comb_r)
                    ser_legs = [_serialize_leg(lg) for lg in sorted(best_combo, key=lambda x: x["start_dt"])]
                    return {
                        "wager": round(float(wager), 2),
                        "combined_price": comb_r,
                        "net_roi_pct": net_w["net_roi_pct"],
                        "projected_payout": net_w["net_payout"],
                        "est_contracts": net_w["contracts"],
                        "legs": ser_legs,
                        "band": f"{int(band_lo*100)}c-{int(band_hi*100)}c",
                    }
        return None

    @classmethod
    def _sync_active_settlements(cls, user_id: int) -> None:
        """Marks any ACTIVE Double or Nothing trade as SETTLED_WIN/SETTLED_LOSS once settled in trades DB."""
        from backend.database.trade_store import TradeStore
        with _get_connection() as conn:
            active_rows = conn.execute(
                "SELECT * FROM double_or_nothing_trades WHERE user_id = ? AND status = 'ACTIVE'",
                (user_id,),
            ).fetchall()
            if not active_rows:
                return
            user_trades = TradeStore.get_recent_sports_trades(user_id, limit=100) or []
            by_id: Dict[str, Dict[str, Any]] = {}
            for t in user_trades:
                for k in (t.get("combo_id"), t.get("order_id"), t.get("id")):
                    if k:
                        by_id[str(k)] = t
            now_iso = _now_et().isoformat()
            for r in active_rows:
                oid = str(r["executed_order_id"] or "")
                t_rec = by_id.get(oid)
                if not t_rec:
                    continue
                st = str(t_rec.get("status") or "").upper()
                if st in ("WON", "WIN", "SETTLED_WIN", "CLOSED_WIN"):
                    w = float(r["wager"] or 10.0)
                    pnl = float(t_rec.get("pnl") or (float(r["projected_payout"] or w * 2) - w))
                    act_pay = round(w + pnl, 2)
                    conn.execute(
                        """
                        UPDATE double_or_nothing_trades
                        SET status = 'SETTLED_WIN', actual_payout = ?, pnl = ?, updated_at = ?, settled_at = ?
                        WHERE trade_id = ?
                        """,
                        (act_pay, round(pnl, 2), now_iso, now_iso, r["trade_id"]),
                    )
                elif st in ("LOST", "LOSS", "SETTLED_LOSS", "CLOSED_LOSS"):
                    w = float(r["wager"] or 10.0)
                    pnl = float(t_rec.get("pnl") or -w)
                    conn.execute(
                        """
                        UPDATE double_or_nothing_trades
                        SET status = 'SETTLED_LOSS', actual_payout = 0.0, pnl = ?, updated_at = ?, settled_at = ?
                        WHERE trade_id = ?
                        """,
                        (round(pnl, 2), now_iso, now_iso, r["trade_id"]),
                    )
            conn.commit()

    @classmethod
    def get_current_state(
        cls,
        user_id: int,
        wager_override: Optional[float] = None,
        force_refresh: bool = False,
    ) -> Dict[str, Any]:
        _init_don_tables()
        cls._sync_active_settlements(user_id)
        if wager_override is not None:
            wager = cls.set_user_wager(user_id, wager_override)
        else:
            wager = cls.get_user_wager(user_id)

        with _get_connection() as conn:
            active_row = conn.execute(
                "SELECT * FROM double_or_nothing_trades WHERE user_id = ? AND status = 'ACTIVE' ORDER BY created_at DESC LIMIT 1",
                (user_id,),
            ).fetchone()
            ready_row = conn.execute(
                "SELECT * FROM double_or_nothing_trades WHERE user_id = ? AND status = 'READY' ORDER BY updated_at DESC LIMIT 1",
                (user_id,),
            ).fetchone()

        current_trade = None
        if active_row:
            d = dict(active_row)
            d["legs"] = json.loads(d.pop("legs_json", "[]") or "[]")
            current_trade = d
        else:
            need_rebuild = force_refresh or not ready_row
            prev_tickers = set()
            if ready_row and not need_rebuild:
                r_dict = dict(ready_row)
                r_legs = json.loads(r_dict.pop("legs_json", "[]") or "[]")
                if _are_legs_stale(r_legs):
                    need_rebuild = True
                else:
                    r_dict["legs"] = r_legs
                    current_trade = r_dict
            elif ready_row and force_refresh:
                try:
                    prev_legs = json.loads(ready_row["legs_json"] or "[]")
                    prev_tickers = {str(l.get("ticker") or "") for l in prev_legs}
                except Exception:
                    pass

            if need_rebuild:
                built = cls.build_top_6_ticket(wager=wager, exclude_tickers=prev_tickers if force_refresh else None)
                if not built and force_refresh and len(prev_tickers) > 3:
                    # Thin slate fallback: exclude only half of prior legs
                    built = cls.build_top_6_ticket(wager=wager, exclude_tickers=set(list(prev_tickers)[:3]))
                if not built and force_refresh:
                    built = cls.build_top_6_ticket(wager=wager)
                if built:
                    now_iso = _now_et().isoformat()
                    tid = f"don_{int(time.time())}_{uuid.uuid4().hex[:6]}"
                    with _get_connection() as conn:
                        conn.execute(
                            "UPDATE double_or_nothing_trades SET status = 'EXPIRED', updated_at = ? WHERE user_id = ? AND status = 'READY'",
                            (now_iso, user_id),
                        )
                        conn.execute(
                            """
                            INSERT INTO double_or_nothing_trades
                            (trade_id, user_id, status, wager, combined_price, net_roi_pct, projected_payout, est_contracts, legs_json, created_at, updated_at)
                            VALUES (?, ?, 'READY', ?, ?, ?, ?, ?, ?, ?, ?)
                            """,
                            (
                                tid,
                                user_id,
                                built["wager"],
                                built["combined_price"],
                                built["net_roi_pct"],
                                built["projected_payout"],
                                built["est_contracts"],
                                json.dumps(built["legs"]),
                                now_iso,
                                now_iso,
                            ),
                        )
                        conn.commit()
                    current_trade = {
                        "trade_id": tid,
                        "user_id": user_id,
                        "status": "READY",
                        **built,
                        "created_at": now_iso,
                        "updated_at": now_iso,
                    }

        with _get_connection() as conn:
            hist_rows = conn.execute(
                """
                SELECT trade_id, status, wager, combined_price, net_roi_pct, projected_payout,
                       actual_payout, pnl, legs_json, executed_order_id, created_at, settled_at
                FROM double_or_nothing_trades
                WHERE user_id = ? AND status IN ('SETTLED_WIN', 'SETTLED_LOSS')
                ORDER BY settled_at DESC, updated_at DESC
                LIMIT 10
                """,
                (user_id,),
            ).fetchall()
        history = []
        for h in hist_rows:
            hd = dict(h)
            hd["legs"] = json.loads(hd.pop("legs_json", "[]") or "[]")
            history.append(hd)

        wins = sum(1 for h in history if h["status"] == "SETTLED_WIN")
        losses = sum(1 for h in history if h["status"] == "SETTLED_LOSS")
        total_pnl = round(sum(float(h.get("pnl") or 0.0) for h in history), 2)

        return {
            "status": "ok",
            "ladder_type": "DOUBLE_OR_NOTHING",
            "user_id": user_id,
            "default_wager": wager,
            "current_trade": current_trade,
            "history": history,
            "stats": {
                "wins": wins,
                "losses": losses,
                "net_pnl": total_pnl,
            },
        }

    @classmethod
    def execute_trade(cls, user_id: int, wager_override: Optional[float] = None) -> Dict[str, Any]:
        """Executes the current READY 6-leg Double or Nothing ticket on Kalshi (single flat trade)."""
        state = cls.get_current_state(user_id, wager_override=wager_override, force_refresh=False)
        trade = state.get("current_trade")
        if not trade:
            return {"status": "error", "message": "No qualifying 6-leg 100%+ ROI ticket available right now."}
        if trade.get("status") == "ACTIVE":
            return {"status": "error", "message": "A Double or Nothing trade is already in play."}

        legs = trade.get("legs") or []
        if len(legs) != DON_MIN_LEGS:
            return {"status": "error", "message": f"Double or Nothing requires {DON_MIN_LEGS} legs (got {len(legs)})."}

        wager = float(trade.get("wager") or state.get("default_wager") or 10.0)
        now_et = _now_et()
        for lg in legs:
            st = lg.get("start_time")
            if st:
                try:
                    dt = datetime.fromisoformat(str(st).replace("Z", "+00:00")).astimezone(DON_ET)
                    if (now_et - dt).total_seconds() > 60:
                        return {"status": "error", "message": f"Leg {lg.get('ticker')} has already started. Refresh Top 6 first."}
                except Exception:
                    pass

        # Verify live Kalshi 2-way quotes, MVE combo eligibility, <=5c spread, and >=100% net ROI
        from backend.engine.kalshi_market_cache import DB_PATH as _MKT_DB_PATH
        mve_map = get_mve_combo_eligibility_map()
        live_comb = 1.0
        failures = []
        mconn = sqlite3.connect(_MKT_DB_PATH, timeout=5.0)
        mconn.row_factory = sqlite3.Row
        for lg in legs:
            tk = str(lg.get("ticker") or "")
            ev_tk = str(lg.get("event_ticker") or (tk.rsplit("-", 1)[0] if "-" in tk else ""))
            sd = str(lg.get("side") or "YES").upper()
            if is_series_banned(tk, ev_tk or tk, lg.get("matchup") or tk):
                failures.append(f"{tk}: banned series")
            if not is_leg_mve_combo_eligible(ev_tk, side=sd, ticker=tk, mve_map=mve_map):
                failures.append(f"{tk}: not eligible for Kalshi combos right now")
            mrow = mconn.execute("SELECT status, yes_bid, yes_ask, no_bid, no_ask FROM kalshi_markets WHERE ticker = ?", (tk,)).fetchone()
            if not mrow:
                failures.append(f"{tk}: missing from live market cache")
                live_comb *= float(lg.get("price") or 0.88)
                continue
            if str(mrow["status"] or "").lower() not in ("active", "open"):
                failures.append(f"{tk}: market status={mrow['status']}")
            yb, ya = float(mrow["yes_bid"] or 0.0), float(mrow["yes_ask"] or 0.0)
            nb, na = float(mrow["no_bid"] or 0.0), float(mrow["no_ask"] or 0.0)
            if na <= 0 and yb > 0:
                na = min(0.99, round(1.0 - yb, 4))
            if nb <= 0 and ya > 0:
                nb = max(0.01, round(1.0 - ya, 4))
            l_ask = ya if sd == "YES" else na
            l_bid = yb if sd == "YES" else nb
            spr = round(l_ask - l_bid, 4)
            if l_ask <= 0 or l_bid <= 0 or spr > 0.051:
                failures.append(f"{tk}: invalid book/spread (bid={l_bid:.2f}, ask={l_ask:.2f})")
            if l_ask > 0:
                lg["price"] = round(l_ask, 2)
                live_comb *= l_ask
        mconn.close()

        net_chk = calc_kalshi_net_parlay_payout(max(10.0, wager), live_comb)
        if live_comb > 0.4805 or float(net_chk.get("net_roi_pct") or 0.0) < 100.0:
            failures.append(f"Live combined {live_comb*100:.2f}c (ROI +{net_chk.get('net_roi_pct', 0):.1f}%) dropped below 100% minimum")
        if failures:
            return {"status": "error", "message": "Pre-execution check failed: " + "; ".join(failures[:3])}

        from backend.database import order_intents
        from backend.database.models import get_user_by_id, get_user_universe_mode
        user = get_user_by_id(user_id)
        mode = str(get_user_universe_mode(user, "SPORTS") or "PAPER").upper()
        if mode == "LIVE":
            try:
                from backend.btc.kalshi_trader import get_authenticated_trader_for_user
                kt = get_authenticated_trader_for_user(user_id)
                if kt and hasattr(kt, "get_balance"):
                    bal_raw = kt.get_balance(force_refresh=True)
                    bd = (bal_raw.get("raw") or {}).get("balance_breakdown") if isinstance(bal_raw, dict) else None
                    avail = (
                        sum(float(b.get("balance", 0.0)) for b in bd if int(b.get("exchange_index", 0)) != 2)
                        if bd else float(bal_raw.get("balance_dollars", 0.0) if isinstance(bal_raw, dict) else 0.0)
                    )
                    fee_pad = 0.05 if avail >= 2.0 else 0.02
                    max_safe = round(max(0.0, (avail - fee_pad) / 1.045), 2)
                    if max_safe < 0.10:
                        return {"status": "error", "message": f"Insufficient Sports shard cash (${avail:.2f}) to place Double or Nothing trade."}
                    if max_safe < wager:
                        wager = max_safe
            except Exception as exc:
                logger.debug(f"[DoubleOrNothing] balance clamp skipped: {exc}")

            intent_key = order_intents.account_key_for_user(user_id)
            if not order_intents.claim(intent_key, f"DON:{trade['trade_id']}", side="YES"):
                return {"status": "error", "message": "Trade already claimed (duplicate guard)."}

        from backend.routes.engine_sports import api_sports_combo_execute
        curr_legs = list(legs)
        curr_live_comb = float(live_comb)
        bad_tks: set = set()
        try:
            res = api_sports_combo_execute(
                event_tickers=",".join(l["ticker"] for l in curr_legs),
                teams=",".join(str(l.get("team") or l["ticker"]).replace(",", " ") for l in curr_legs),
                sides=",".join(l.get("side", "YES") for l in curr_legs),
                user_id=user_id,
                trade_size=wager,
                ladder_type="DOUBLE_OR_NOTHING",
            )
        except Exception:
            if mode == "LIVE":
                order_intents.release(intent_key, f"DON:{trade['trade_id']}")
            raise

        # Auto-prune & retry if Kalshi MVE rejects a specific leg ("isn't available in combos" / "decided")
        for _retry in range(3):
            if res.get("combo_executed"):
                break
            err_msg = str(res.get("error") or res.get("message") or "")
            err_low = err_msg.lower()
            if not any(k in err_low for k in ("combo", "not available", "decided", "multivariate")):
                break
            pruned_any = False
            for lg in curr_legs:
                ltk = str(lg.get("ticker") or "")
                lev = str(lg.get("event_ticker") or (ltk.rsplit("-", 1)[0] if "-" in ltk else ""))
                cand_strs = [
                    str(lg.get("team") or "").strip().lower(),
                    str(lg.get("line") or "").strip().lower(),
                    str(lg.get("matchup") or "").strip().rstrip("?").lower(),
                    ltk.lower(),
                ]
                if any(s and len(s) >= 4 and s in err_low for s in cand_strs):
                    bad_tks.add(ltk.upper())
                    if lev:
                        mark_mve_event_ineligible(lev)
                    pruned_any = True
                    logger.warning(f"[DoubleOrNothing] Auto-pruned MVE-rejected leg {ltk} ({lg.get('team')}) on retry {_retry + 1}")
            if not pruned_any:
                break
            rebuilt = cls.build_top_6_ticket(wager=wager, exclude_tickers=bad_tks)
            if not rebuilt or len(rebuilt.get("legs") or []) != DON_MIN_LEGS:
                break
            curr_legs = rebuilt["legs"]
            curr_live_comb = float(rebuilt["combined_price"])
            res = api_sports_combo_execute(
                event_tickers=",".join(l["ticker"] for l in curr_legs),
                teams=",".join(str(l.get("team") or l["ticker"]).replace(",", " ") for l in curr_legs),
                sides=",".join(l.get("side", "YES") for l in curr_legs),
                user_id=user_id,
                trade_size=wager,
                ladder_type="DOUBLE_OR_NOTHING",
            )
            if res.get("combo_executed"):
                logger.info(f"[DoubleOrNothing] Auto-pruned 6-leg ticket succeeded on retry {_retry + 1} for user {user_id}!")
                break

        legs = curr_legs
        live_comb = curr_live_comb

        if mode == "LIVE":
            if res.get("combo_executed"):
                order_intents.settle_outcome(intent_key, f"DON:{trade['trade_id']}", {"success": True})
            else:
                # Release intent on clean Kalshi MVE/validation rejection so user can retry immediately
                err_l = str(res.get("error") or res.get("message") or "").lower()
                if any(k in err_l for k in ("ambiguous", "timeout", "timed out")):
                    order_intents.mark(intent_key, f"DON:{trade['trade_id']}", "ambiguous")
                else:
                    order_intents.release(intent_key, f"DON:{trade['trade_id']}")
        if not res.get("combo_executed"):
            return {"status": "error", "message": res.get("error") or res.get("message") or "Kalshi execution failed."}
        try:
            from backend.sports_engine.decision_log import log_bet
            log_bet(user_id, "DOUBLE_OR_NOTHING", legs, wager, result=res, mode=mode,
                    combined_price=round(live_comb, 4))
        except Exception:
            pass

        net_final = calc_kalshi_net_parlay_payout(wager, round(live_comb, 4))
        now_iso = _now_et().isoformat()
        order_id = str(res.get("combo_id") or res.get("kalshi_market_ticker") or f"don_ord_{int(time.time())}")
        with _get_connection() as conn:
            conn.execute(
                """
                UPDATE double_or_nothing_trades
                SET status = 'ACTIVE', wager = ?, combined_price = ?, net_roi_pct = ?, projected_payout = ?,
                    est_contracts = ?, legs_json = ?, executed_order_id = ?, combo_market_ticker = ?, updated_at = ?
                WHERE trade_id = ?
                """,
                (
                    wager,
                    round(live_comb, 4),
                    net_final["net_roi_pct"],
                    net_final["net_payout"],
                    net_final["contracts"],
                    json.dumps(legs),
                    order_id,
                    res.get("kalshi_market_ticker"),
                    now_iso,
                    trade["trade_id"],
                ),
            )
            conn.commit()
        return {
            "status": "ok",
            "combo_executed": True,
            "order_id": order_id,
            "kalshi_market_ticker": res.get("kalshi_market_ticker"),
            "wager": wager,
            "projected_payout": net_final["net_payout"],
            "trade_id": trade["trade_id"],
        }
