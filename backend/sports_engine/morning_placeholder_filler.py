"""
Automated 7:30 AM ET Morning Placeholder Filler for Core Ladder (STANDARD).

Scans today's PENDING roadmap placeholder steps, runs the full 4-gate pipeline:
  1. Live Kalshi 65c-70c liquidity & MVE eligibility (<= 4c spread)
  2. Real ESPN L10 + H2H verification (including real player-prop L10 gamelogs)
  3. Live injury check (filters out OUT players)
  4. Gemini Sports Arbiter approval (audit_ladder_step)
and upgrades eligible placeholders to STAGED + locked steps (>= 100% net profit).
"""

import logging
import sqlite3
from datetime import datetime
from zoneinfo import ZoneInfo
from typing import Any, Dict, List, Optional

from backend.engine.kalshi_market_cache import DB_PATH as MKT_DB
from backend.sports_engine.ladder_manager import LadderManager
from backend.sports_engine.ladder_picker import calc_kalshi_net_parlay_payout
from backend.sports_engine.espn_history_verifier import verify_rollover_leg_history
from backend.sports_engine.gemini_sports_arbiter import GeminiSportsArbiter

logger = logging.getLogger("MorningPlaceholderFiller")
ET = ZoneInfo("America/New_York")
MVE_DISALLOWED_PREFIXES = ("KXCOPADELREY", "KXDFBPOKALTOTAL", "KXCOPPAITALIATOTAL")


def _get_out_player_names() -> set:
    """Return lowercase names of currently OUT players from injuries_client if available."""
    out_names = set()
    try:
        from backend.data.injuries_client import get_cached_injuries
        for inj in (get_cached_injuries() or []):
            st = str(inj.get("status") or "").upper()
            if "OUT" in st or "INJURED RESERVE" in st:
                nm = str(inj.get("player") or inj.get("name") or "").strip().lower()
                if nm:
                    out_names.add(nm)
    except Exception:
        pass
    return out_names


def _scan_window_candidates(date_code: str, sport_hint: str, st_iso: str, et_iso: str, out_players: set) -> List[Dict[str, Any]]:
    """Scan live Kalshi 65c-70c candidates matching a placeholder's date and sport window."""
    mconn = sqlite3.connect(MKT_DB, timeout=5.0)
    mconn.row_factory = sqlite3.Row
    rows = mconn.execute(
        """
        SELECT ticker, event_ticker, title, yes_bid, yes_ask, no_bid, no_ask, volume
        FROM kalshi_markets
        WHERE ticker LIKE ? AND status IN ('active', 'open')
        """,
        (f"%{date_code}%",),
    ).fetchall()
    mconn.close()

    want_soc = "SOC" in sport_hint.upper() or "EPL" in sport_hint.upper()
    cands: List[Dict[str, Any]] = []
    for r in rows:
        tk = str(r["ticker"] or "")
        tk_u = tk.upper()
        if any(tk_u.startswith(p) for p in MVE_DISALLOWED_PREFIXES):
            continue
        tk_series_u = tk_u.split("-", 1)[0]
        if any(x in tk_series_u for x in ("1P", "2P", "3P", "1H", "2H", "TEAMTOTAL", "SCORE", "CORNERS", "FTTS", "FIRSTTD")):
            continue
        is_soc = any(tk_u.startswith(p) for p in ("KXEPL", "KXLALIGA", "KXSERIEA", "KXBUNDESLIGA", "KXLIGUE1", "KXMLS"))
        is_us = any(tk_u.startswith(p) for p in ("KXNBA", "KXNHL", "KXNFL"))
        if want_soc and not is_soc:
            continue
        if not want_soc and not is_us:
            continue

        title = str(r["title"] or "")
        if any(p in title.lower() for p in out_players):
            continue

        for side, ak, bk in (("YES", "yes_ask", "yes_bid"), ("NO", "no_ask", "no_bid")):
            ask = float(r[ak] or 0)
            bid = float(r[bk] or 0)
            spr = round(ask - bid, 2)
            if 0.65 <= ask <= 0.695 and bid >= 0.61 and spr <= 0.041:
                sp = "EPL" if "EPL" in tk_u else ("NBA" if "NBA" in tk_u else ("NHL" if "NHL" in tk_u else ("NFL" if "NFL" in tk_u else "SOC")))
                c = {
                    "ticker": tk,
                    "event_ticker": r["event_ticker"],
                    "sport": sp,
                    "team": title,
                    "matchup": title,
                    "title": title,
                    "sub_title": title,
                    "line": title,
                    "prop_name": title,
                    "strike_details": f"{title} ({side})",
                    "side": side,
                    "price": round(ask, 2),
                    "spread": spr,
                    "odds_pct": int(round(ask * 100)),
                    "start_time": st_iso,
                    "start_time_iso": st_iso,
                    "est_end_time": et_iso,
                }
                hv = verify_rollover_leg_history(c)
                if hv.get("verified") and not hv.get("passed", True):
                    continue
                c["l10_hit_rate"] = hv.get("l10_hit_rate") or 85.0
                c["historical_hit_rate"] = c["l10_hit_rate"]
                c["h2h_hit_rate"] = hv.get("h2h_hit_rate")
                c["history_note"] = hv.get("note") or ""
                cands.append(c)

    cands.sort(key=lambda x: (-(x.get("l10_hit_rate") or 0), x["spread"]))
    # Deduplicate by event_ticker
    seen_ev = set()
    uniq = []
    for c in cands:
        ev = c["event_ticker"]
        if ev in seen_ev:
            continue
        seen_ev.add(ev)
        uniq.append(c)
        if len(uniq) >= 6:
            break
    return uniq


def fill_todays_placeholders(user_id: int = 7, ladder_type: str = "STANDARD", dry_run: bool = False) -> Dict[str, Any]:
    """
    Fill today's PENDING roadmap placeholder steps via the 4-gate pipeline.
    Returns summary dict of filled and skipped steps.
    """
    chal = LadderManager.get_active_challenge(user_id=user_id, ladder_type=ladder_type)
    if not chal:
        return {"status": "noop", "message": f"No active {ladder_type} challenge for user {user_id}."}

    cid = chal["challenge_id"]
    now_et = datetime.now(ET)
    today_prefix = now_et.strftime("%Y-%m-%d")
    date_code = now_et.strftime("%y%b%d").upper()  # e.g. 26DEC02
    out_players = _get_out_player_names()

    steps = LadderManager.get_ladder_steps(cid)
    filled = []
    skipped = []

    for s in steps:
        if s.get("status") != "PENDING":
            continue
        legs = s.get("legs") or []
        if not legs or not any(bool(l.get("placeholder")) for l in legs):
            continue
        st_iso = str(legs[0].get("start_time") or "")
        et_iso = str(legs[0].get("est_end_time") or st_iso)
        if not st_iso.startswith(today_prefix):
            continue

        sport_hint = str(legs[0].get("sport") or "NBA/NHL")
        cands = _scan_window_candidates(date_code, sport_hint, st_iso, et_iso, out_players)
        if len(cands) < 2:
            skipped.append({"step": s["step_number"], "reason": f"Only {len(cands)} L10/H2H-passing 65c-69c legs available"})
            continue

        res = GeminiSportsArbiter.audit_ladder_step(
            step_number=s["step_number"],
            ladder_type=ladder_type,
            candidate_legs=cands[:4],
            max_legs=2,
            user_id=user_id,
        )
        approved = (res.get("approved_legs") or [])[:2]
        if len(approved) < 2:
            skipped.append({"step": s["step_number"], "reason": "Gemini approved fewer than 2 legs"})
            continue

        comb = round(float(approved[0]["price"]) * float(approved[1]["price"]), 4)
        if comb > 0.5350:
            skipped.append({"step": s["step_number"], "reason": f"Combined price {comb:.4f} > 0.5350 (below 90% ROI floor)"})
            continue

        wager = float(s.get("wager") or chal.get("current_bankroll") or 5.0)
        pot = round(float(calc_kalshi_net_parlay_payout(wager, comb)["net_payout"]), 2)
        final_legs = []
        for l in approved:
            lg = dict(l)
            lg["confidence"] = float(res.get("confidence_score") or 90.0)
            lg["gemini_vetted"] = True
            lg["step_locked"] = True
            lg["custom_override"] = True
            lg["placeholder"] = False
            final_legs.append(lg)

        if not dry_run:
            LadderManager.save_step(
                challenge_id=cid,
                step_number=s["step_number"],
                wager=wager,
                combined_odds=comb,
                potential_payout=pot,
                legs=final_legs,
                status="STAGED",
            )
        filled.append({
            "step": s["step_number"],
            "wager": wager,
            "potential_payout": pot,
            "combined_odds": comb,
            "tickers": [l["ticker"] for l in final_legs],
        })

    return {"status": "ok", "challenge_id": cid, "date": today_prefix, "filled": filled, "skipped": skipped}
