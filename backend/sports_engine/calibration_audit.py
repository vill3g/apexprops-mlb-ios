"""
Sports Universe Calibration, PnL, and Rule-Compliance Audit Engine.
Computes live step win rates, Brier calibration, rule-compliance checks, and DB integrity
metrics so operators can monitor Sports Universe health via API or CLI at any time.
"""

import json
import os
import sqlite3
import threading
import time
from typing import Dict, Any, List, Tuple

from backend.sports_engine.picker.prop_guards import (
    evaluate_rollover_prop_guard,
    has_duplicate_market_family,
    is_player_prop_ticker,
)

_DATA_DIR = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "data")
_LADDER_DB = os.path.join(_DATA_DIR, "sports_ladder.db")
_USERS_DB = os.path.join(_DATA_DIR, "users.db")

_WEIGHT_CACHE_LOCK = threading.Lock()
_WEIGHT_CACHE: Dict[int, Tuple[float, Dict[str, float]]] = {}
_WEIGHT_CACHE_TTL = 900.0  # 15 minutes


def classify_leg_archetype(ticker: str, side: str = "YES") -> str:
    """Classify a Kalshi sports leg into a canonical market archetype for calibration learning."""
    tk = str(ticker or "").upper()
    sd = str(side or "YES").upper()
    if is_player_prop_ticker(tk):
        return "PLAYER_UNDER" if sd == "NO" else "PLAYER_OVER"
    if "SPREAD" in tk:
        return "SPREAD_NO" if sd == "NO" else "SPREAD_YES"
    if "TOTAL" in tk:
        return "TOTAL_NO" if sd == "NO" else "TOTAL_YES"
    return "MONEYLINE"


def classify_price_tier(price: float) -> str:
    p = float(price or 0.0)
    if p < 0.80:
        return "<80c"
    if p <= 0.835:
        return "80-83c"
    if p <= 0.875:
        return "84-87c"
    return "88-90c"


def compute_bucket_calibration(user_id: int = 7) -> Dict[str, Any]:
    """
    Self-Learning Bucket Calibration (#5):
    Grades settled ladder step legs by (sport, archetype) and price_tier.
    Computes empirical vs implied hit rate and bounded auto-weights (-4.0 to +4.0)
    strictly requiring n >= 8 settled observations before applying any non-zero weight.
    """
    buckets: Dict[str, Dict[str, Any]] = {}
    tiers: Dict[str, Dict[str, Any]] = {}
    weights: Dict[str, float] = {}

    if not os.path.exists(_LADDER_DB):
        return {"by_bucket": {}, "by_price_tier": {}, "weights": {}}

    with sqlite3.connect(_LADDER_DB, timeout=10.0) as conn:
        conn.row_factory = sqlite3.Row
        cur = conn.cursor()
        cur.execute("""
            SELECT s.status, s.legs_json
            FROM sports_ladder_steps s
            JOIN sports_ladder_challenge c ON c.challenge_id = s.challenge_id
            WHERE c.user_id = ? AND s.status IN ('SETTLED_WIN', 'WON_STEP', 'SETTLED_LOSS')
        """, (user_id,))
        for r in cur.fetchall():
            step_won = str(r["status"] or "").upper() in ("SETTLED_WIN", "WON_STEP")
            try:
                legs = json.loads(r["legs_json"] or "[]")
            except Exception:
                continue
            for lg in legs:
                tk = str(lg.get("ticker") or "")
                sd = str(lg.get("side") or "YES").upper()
                sp = str(lg.get("sport") or "OTHER").upper()
                px = float(lg.get("price") or 0.85)
                if not (0.05 <= px <= 0.99):
                    continue
                # Determine leg outcome: if step won, all legs won; if step lost, check explicit leg status if recorded
                leg_st = str(lg.get("status") or "").upper()
                if step_won or leg_st in ("WON", "HIT"):
                    leg_hit = 1.0
                elif leg_st in ("LOST", "MISS"):
                    leg_hit = 0.0
                else:
                    # Unknown individual leg on a lost parlay -> skip to avoid blaming winning legs!
                    continue

                arch = classify_leg_archetype(tk, sd)
                bkey = f"{sp}:{arch}"
                b = buckets.setdefault(bkey, {"n": 0, "hits": 0.0, "implied_sum": 0.0})
                b["n"] += 1
                b["hits"] += leg_hit
                b["implied_sum"] += px

                tkey = classify_price_tier(px)
                t = tiers.setdefault(tkey, {"n": 0, "hits": 0.0, "implied_sum": 0.0})
                t["n"] += 1
                t["hits"] += leg_hit
                t["implied_sum"] += px

    def _finalize(d: Dict[str, Dict[str, Any]], compute_w: bool) -> Dict[str, Dict[str, Any]]:
        out = {}
        for k, v in sorted(d.items(), key=lambda x: -x[1]["n"]):
            n = v["n"]
            act = round((v["hits"] / max(1, n)) * 100.0, 1)
            imp = round((v["implied_sum"] / max(1, n)) * 100.0, 1)
            delta = round(act - imp, 1)
            w_adj = 0.0
            if compute_w and n >= 8:
                # Bounded self-learning adjustment (-4.0 to +4.0 pts)
                if delta >= 3.0:
                    w_adj = round(min(4.0, (delta - 2.0) * 0.4), 2)
                elif delta <= -4.0:
                    w_adj = round(max(-4.0, (delta + 2.0) * 0.4), 2)
                weights[k] = w_adj
            out[k] = {
                "n": n,
                "actual_hit_pct": act,
                "implied_pct": imp,
                "edge_delta_pct": delta,
                "auto_weight": w_adj,
            }
        return out

    return {
        "by_bucket": _finalize(buckets, compute_w=True),
        "by_price_tier": _finalize(tiers, compute_w=False),
        "weights": weights,
    }


def get_bucket_calibration_weights(user_id: int = 7) -> Dict[str, float]:
    """Cached 15-min lookup of bounded self-learning bucket weights for LadderPicker scoring."""
    now = time.time()
    with _WEIGHT_CACHE_LOCK:
        hit = _WEIGHT_CACHE.get(user_id)
        if hit and (now - hit[0]) < _WEIGHT_CACHE_TTL:
            return dict(hit[1])
    try:
        res = compute_bucket_calibration(user_id=user_id).get("weights", {})
    except Exception:
        res = {}
    with _WEIGHT_CACHE_LOCK:
        _WEIGHT_CACHE[user_id] = (now, dict(res))
    return dict(res)


def generate_sports_universe_audit(user_id: int = 7) -> Dict[str, Any]:
    """Build a real-time calibration, performance, and rule-compliance scorecard."""
    ladder_stats: Dict[str, Dict[str, Any]] = {}
    brier_terms: List[float] = []
    rule_violations: List[str] = []
    db_health: Dict[str, Any] = {}

    if os.path.exists(_LADDER_DB):
        with sqlite3.connect(_LADDER_DB, timeout=10.0) as conn:
            conn.row_factory = sqlite3.Row
            cur = conn.cursor()

            # Executed step performance & Brier calibration
            cur.execute("""
                SELECT c.ladder_type, s.status, s.combined_odds, s.wager, s.actual_payout
                FROM sports_ladder_steps s
                JOIN sports_ladder_challenge c ON c.challenge_id = s.challenge_id
                WHERE c.user_id = ? AND s.executed_order_id IS NOT NULL AND s.executed_order_id != ''
            """, (user_id,))
            for r in cur.fetchall():
                lt = str(r["ladder_type"] or "STANDARD")
                st = str(r["status"] or "").upper()
                bucket = ladder_stats.setdefault(lt, {"wins": 0, "losses": 0, "cancelled": 0, "active": 0})
                if st in ("SETTLED_WIN", "WON_STEP"):
                    bucket["wins"] += 1
                    p = float(r["combined_odds"] or 0.5)
                    if 0.05 <= p <= 0.99:
                        brier_terms.append((p - 1.0) ** 2)
                elif st == "SETTLED_LOSS":
                    bucket["losses"] += 1
                    p = float(r["combined_odds"] or 0.5)
                    if 0.05 <= p <= 0.99:
                        brier_terms.append((p - 0.0) ** 2)
                elif st == "CANCELLED":
                    bucket["cancelled"] += 1
                elif st == "ACTIVE":
                    bucket["active"] += 1

            for lt, b in ladder_stats.items():
                decided = b["wins"] + b["losses"]
                b["win_rate_pct"] = round((b["wins"] / decided) * 100.0, 1) if decided > 0 else 0.0

            # Rule compliance on all active/pending steps for this user
            cur.execute("""
                SELECT c.challenge_id, c.ladder_type, s.step_number, s.combined_odds, s.legs_json
                FROM sports_ladder_steps s
                JOIN sports_ladder_challenge c ON c.challenge_id = s.challenge_id
                WHERE c.user_id = ? AND c.status != 'ARCHIVED'
                  AND s.status = 'PENDING' AND s.step_number = c.current_step
            """, (user_id,))
            for r in cur.fetchall():
                lt = str(r["ladder_type"] or "")
                legs = json.loads(r["legs_json"] or "[]")
                if not legs or all(bool(l.get("placeholder")) or str(l.get("ticker") or "").upper().startswith("PLACEHOLDER-") for l in legs):
                    continue
                if has_duplicate_market_family(legs):
                    rule_violations.append(f"{r['challenge_id']} S{r['step_number']}: duplicate market family")
                if lt == "COMPOUNDER_100":
                    from backend.sports_engine.ladder_picker import LadderPicker as _LP_aud
                    _r90_c = _LP_aud.get_rollover_90_custom_config(user_id=user_id)
                    _r90_mx = float(_r90_c.get("max_leg_ceiling") or 0.95)
                    _r90_cap = max(0.5555, min(0.78, round((_r90_mx ** max(1, len(legs))) * 1.02, 4)))
                    if float(r["combined_odds"] or 0.0) > _r90_cap and not any(l.get("custom_override") for l in legs):
                        rule_violations.append(f"{r['challenge_id']} S{r['step_number']}: combined_odds > {_r90_cap}")
                    for lg in legs:
                        ok, reason = evaluate_rollover_prop_guard(
                            lg.get("ticker", ""),
                            lg.get("side", "YES"),
                            game_ou=7.0 if str(lg.get("ticker", "")).upper().endswith("-4") else None,
                            h2h_hit_rate=lg.get("h2h_hit_rate"),
                            l10_hit_rate=lg.get("l10_hit_rate"),
                        )
                        if not ok:
                            rule_violations.append(f"{r['challenge_id']} S{r['step_number']} {lg.get('ticker')}: {reason}")

            cur.execute("SELECT COUNT(*) FROM sports_ladder_challenge WHERE status != 'ARCHIVED' AND user_id = 'COMPOUNDER_100'")
            db_health["corrupt_challenges"] = cur.fetchone()[0]
            cur.execute("SELECT COUNT(*) FROM sports_daily_singles WHERE status = 'PENDING' AND start_time < datetime('now', '-1 day')")
            db_health["stale_pending_singles"] = cur.fetchone()[0]

    live_strategies: Dict[str, Dict[str, Any]] = {}
    if os.path.exists(_USERS_DB):
        with sqlite3.connect(_USERS_DB, timeout=10.0) as uconn:
            uc = uconn.cursor()
            uc.execute("""
                SELECT trading_style, COUNT(*),
                       SUM(CASE WHEN pnl > 0 THEN 1 ELSE 0 END),
                       SUM(CASE WHEN pnl < 0 THEN 1 ELSE 0 END),
                       ROUND(SUM(COALESCE(pnl, 0)), 2)
                FROM trades
                WHERE user_id = ? AND mode = 'LIVE'
                  AND ticker LIKE 'KX%'
                  AND ticker NOT LIKE 'KXBTC%' AND ticker NOT LIKE 'KXETH%'
                  AND ticker NOT LIKE 'KXSOL%' AND ticker NOT LIKE 'KXXRP%'
                  AND status IN ('CLOSED', 'SETTLED')
                GROUP BY trading_style
            """, (user_id,))
            for style, cnt, w, l, pnl in uc.fetchall():
                dec = (w or 0) + (l or 0)
                live_strategies[str(style or "UNKNOWN")] = {
                    "trades": cnt,
                    "wins": w or 0,
                    "losses": l or 0,
                    "win_rate_pct": round(((w or 0) / dec) * 100.0, 1) if dec else 0.0,
                    "net_pnl": float(pnl or 0.0),
                }
            uc.execute("SELECT COUNT(*) FROM trades WHERE status IN ('WIN','LOSS','CLOSED','SETTLED') AND (settled_at IS NULL OR settled_at = '')")
            db_health["null_settled_at"] = uc.fetchone()[0]

    return {
        "status": "ok",
        "user_id": user_id,
        "ladder_performance": ladder_stats,
        "brier_score": round(sum(brier_terms) / len(brier_terms), 4) if brier_terms else None,
        "calibrated_samples": len(brier_terms),
        "bucket_calibration": compute_bucket_calibration(user_id=user_id),
        "live_strategies": live_strategies,
        "rule_violations": rule_violations,
        "db_health": db_health,
        "compliant": len(rule_violations) == 0 and db_health.get("corrupt_challenges", 0) == 0,
    }
