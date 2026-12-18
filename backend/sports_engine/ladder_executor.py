"""

Sports Parlay Ladder Executor.

Manages autonomous execution, settlement monitoring, and compounding rollover across ladder steps.

"""



import json
import logging
import re
import time

from typing import Dict, Any, List, Optional

from datetime import datetime, timedelta

from zoneinfo import ZoneInfo



from backend.sports_engine.ladder_manager import LadderManager

from backend.sports_engine.ladder_picker import LadderPicker

from backend.database.trade_store import TradeStore

from backend.database.models import get_all_active_users, get_user_by_id



logger = logging.getLogger(__name__)


# ── Step sequencing + research requirements (Dec 14 audit) ─────────────────────────────────
# A step can only be placed after the previous step has WON, so every leg of step N+1 must start
# after step N's games are over and Kalshi has settled them. Steps staged on overlapping games
# could never execute and sat stuck (e.g. Compounder step 2 at 9:00 PM while step 1 ran to ~10:15 PM).
try:
    from backend.sports_engine.ladder_picker import LADDER_SETTLE_BUFFER_MIN as _SETTLE_MIN
except Exception:
    _SETTLE_MIN = 20
STEP_SETTLE_BUFFER = timedelta(minutes=_SETTLE_MIN)
_SPORT_GAME_HOURS = (
    ("KXNFL", 3.5), ("KXNCAAF", 3.75), ("KXNBA", 2.75), ("KXNCAAMB", 2.5), ("KXNCAAB", 2.5),
    ("KXNHL", 2.75), ("KXMLB", 3.25), ("KXATP", 3.0), ("KXWTA", 2.5), ("KXUFC", 4.0), ("KXMMA", 4.0),
)
_SOCCER_HINTS = ("EPL", "LALIGA", "SERIEA", "BUNDESLIGA", "LIGUE1", "UCL", "UEL", "UECL", "MLS", "LIGAMX",
                 "EREDIVISIE", "EFL", "SOC", "COPA", "FACUP", "DFB")


def _parse_et(val: Any) -> Optional[datetime]:
    if not val:
        return None
    try:
        dt = datetime.fromisoformat(str(val).replace("Z", "+00:00"))
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=ZoneInfo("America/New_York"))
        return dt.astimezone(ZoneInfo("America/New_York"))
    except Exception:
        return None


def _leg_game_hours(lg: Dict[str, Any]) -> float:
    try:
        d = float(lg.get("duration_hrs") or 0.0)
        if 0.5 <= d <= 8.0:
            return d
    except (TypeError, ValueError):
        pass
    tk = str(lg.get("ticker") or "").upper()
    for pfx, hrs in _SPORT_GAME_HOURS:
        if tk.startswith(pfx):
            return hrs
    if any(h in tk for h in _SOCCER_HINTS):
        return 2.25
    return 3.5


def leg_expected_end_et(lg: Dict[str, Any]) -> Optional[datetime]:
    """Best estimate of when a leg's game is over: stored estimate, else start + typical game length."""
    for key in ("est_end_dt", "est_end_time"):
        dt = _parse_et(lg.get(key))
        if dt:
            return dt
    st = _parse_et(lg.get("start_time") or lg.get("start_time_iso") or lg.get("start_dt"))
    if st:
        return st + timedelta(hours=_leg_game_hours(lg))
    return None


def step_expected_settle_et(legs: List[Dict[str, Any]]) -> Optional[datetime]:
    ends = [e for e in (leg_expected_end_et(l) for l in (legs or [])) if e]
    return (max(ends) + STEP_SETTLE_BUFFER) if ends else None


def step_earliest_start_et(legs: List[Dict[str, Any]]) -> Optional[datetime]:
    starts = [s for s in (_parse_et(l.get("start_time") or l.get("start_time_iso") or l.get("start_dt")) for l in (legs or [])) if s]
    return min(starts) if starts else None


def _is_placeholder_legs(legs: Any) -> bool:
    if not legs:
        return True
    return all(bool(l.get("placeholder")) or str(l.get("ticker") or "").upper().startswith("PLACEHOLDER-") for l in legs)


def sequencing_conflict(prev_legs: List[Dict[str, Any]], next_legs: List[Dict[str, Any]]) -> Optional[str]:
    """Returns a reason string if next_legs start before prev_legs can be settled, else None."""
    if _is_placeholder_legs(prev_legs) or _is_placeholder_legs(next_legs):
        return None
    settle_at = step_expected_settle_et(prev_legs)
    first_start = step_earliest_start_et(next_legs)
    if settle_at and first_start and first_start < settle_at:
        return (f"first game starts {first_start.strftime('%m/%d %I:%M %p')} but the previous step's games "
                f"are expected to be settled only by {settle_at.strftime('%m/%d %I:%M %p')} ET")
    return None


_RESEARCH_KEYS = ("l10_hit_rate", "historical_hit_rate", "season_hit_rate")


def leg_has_research(lg: Dict[str, Any], history_check: Optional[Dict[str, Any]] = None) -> bool:
    """A leg needs real hit-rate research behind it. Dec 14 audit: legs with no L10/season data won
    78% of the time while their prices implied 83.5%; every researched bucket beat its price."""
    for k in _RESEARCH_KEYS:
        v = lg.get(k)
        if v is None or v == "":
            continue
        try:
            float(v)
            return True
        except (TypeError, ValueError):
            continue
    return bool(history_check and history_check.get("verified"))





class LadderExecutor:

    """Orchestrates autonomous ladder execution and rollover."""



    @classmethod

    def execute_step(

        cls,

        challenge_id: str,

        step_number: int,

        user_id: int,

        explicit_legs: Optional[List[Dict[str, Any]]] = None,

        auto_mode: bool = False,

        allow_live: bool = False,

    ) -> Dict[str, Any]:

        """

        Executes a specific ladder step for a user:

        1. Formulates the parlay legs (if not already specified).

        2. Submits the parlay order via Kalshi or paper trading.

        3. Updates the ladder database with the active order.

        """

        user = get_user_by_id(user_id)

        if not user:

            return {"status": "error", "message": f"User {user_id} not found"}



        # Get active challenge by challenge_id directly, falling back to active challenge

        challenge = LadderManager.get_challenge(challenge_id)

        if not challenge:

            challenge = LadderManager.get_active_challenge(user_id)

        if not challenge or challenge["challenge_id"] != challenge_id:

            return {"status": "error", "message": "Active challenge not found"}



        ladder_type = str(challenge.get("ladder_type") or "STANDARD").upper()

        if int(challenge.get("is_enabled", 1)) == 0 or challenge.get("status") == "PAUSED":

            return {

                "status": "error",

                "message": f"{ladder_type} challenge is currently PAUSED / DISABLED. Enable ladder before placing bets."

            }

        if not LadderManager.is_ladder_visible(ladder_type, user_id=user_id):

            return {

                "status": "error",

                "message": f"{ladder_type} tab is currently HIDDEN / DISABLED. Unhide and enable tab before placing bets."

            }



        # Deduplication Guard 1: Step Already ACTIVE with an order

        existing_steps = LadderManager.get_ladder_steps(challenge_id)

        current_st = next((s for s in existing_steps if s.get("step_number") == step_number), None)

        if current_st and current_st.get("status") == "ACTIVE" and current_st.get("executed_order_id"):

            logger.info(

                f"[LadderExecutor] Step {step_number} ({ladder_type}) is already ACTIVE with order "

                f"{current_st.get('executed_order_id')}. Skipping duplicate execution."

            )

            return {

                "status": "ok",

                "message": f"Step {step_number} is already ACTIVE with order {current_st.get('executed_order_id')}.",

                "order_id": current_st.get("executed_order_id"),

                "step_number": step_number,

                "challenge_id": challenge_id,

            }



        # Deduplication Guard 2: Prevent rapid re-firing within 45 seconds

        try:

            user_trades = TradeStore.get_recent_trades(user_id, limit=20)

            now_ts = time.time()

            for t in user_trades:

                raw_str = str(t.get("raw_json", ""))

                if t.get("combo_id") or "combo_" in raw_str:

                    from backend.database.trade_store import _trade_epoch

                    trade_ts = _trade_epoch(t.get("timestamp"))

                    if 0 < (now_ts - trade_ts) < 45:

                        logger.warning(

                            f"[LadderExecutor] Dedup guard: recent parlay trade placed {int(now_ts - trade_ts)}s ago. "

                            f"Skipping duplicate execution for user {user_id}."

                        )

                        return {

                            "status": "error",

                            "message": f"Recent parlay trade placed {int(now_ts - trade_ts)}s ago. Deduplication guard active."

                        }

        except Exception as e:

            logger.debug(f"[LadderExecutor] Dedup check error: {e}")



        wager = float(challenge["current_bankroll"])

        if wager <= 0:

            wager = float(challenge["starting_stake"])



        legs_to_trade = explicit_legs

        combined_price = 0.77 if ladder_type == "SPEEDRUN_3H" else 0.562

        projected_payout = round(wager * (1.30 if ladder_type == "SPEEDRUN_3H" else 1.78), 2)



        # 1. First check if this step already has pre-staged legs in the database (and verify they are not stale or violating 2-leg 70-77c rules!)
        def _are_legs_stale(legs_list) -> bool:
            if not legs_list:
                return True
            if ladder_type == "STANDARD":
                std_cfg = LadderPicker.get_standard_custom_config()
                std_legs = int(std_cfg.get("legs_per_step") or 2)
                min_std_p, max_std_p = LadderPicker.get_standard_leg_bounds()
                is_custom_step = all(bool(_l.get("custom_override") or _l.get("step_locked")) for _l in legs_list)
                if not is_custom_step and len(legs_list) != std_legs:
                    return True
                if is_custom_step and not (1 <= len(legs_list) <= 8):
                    return True
                for _l in legs_list:
                    if not is_custom_step and not LadderPicker.is_standard_leg_allowed(str(_l.get("ticker") or ""), str(_l.get("side") or "YES"), std_cfg):
                        return True
                    _p = float(_l.get("price") or 0.0)
                    if is_custom_step:
                        if not (0.20 <= _p <= 0.98):
                            return True
                    elif not (min_std_p <= _p <= min(0.95, max_std_p + 0.02)):
                        return True
            if ladder_type == "COMPOUNDER_100":
                # 90%+ Rollover: require >=5 legs (or 1-8 legs if custom_override).
                # On thin waves, LadderPicker allows up to 2 distinct-market legs per canonical game.
                from backend.sports_engine.ladder_picker import extract_canonical_game_key as _r90_gk
                min_r90_floor = float(LadderPicker.get_rollover_90_custom_config(user_id=user_id).get("min_leg_floor") or 0.88)
                is_r90_custom = all(bool(_l.get("custom_override")) for _l in legs_list)
                if not is_r90_custom and len(legs_list) < 3:
                    return True
                if is_r90_custom and not (1 <= len(legs_list) <= 12):
                    return True
                _tks = set()
                _fams = set()
                _gk_counts = {}
                _game_evs = set()
                for _l in legs_list:
                    if not is_r90_custom and float(_l.get("price") or 0.0) < min_r90_floor:
                        return True
                    _tk = str(_l.get("ticker") or "")
                    _fam = _tk.rsplit("-", 1)[0]
                    _ev = str(_l.get("event_ticker") or _fam)
                    _is_game_mkt = any(m in _tk.upper() for m in ("SPREAD", "TOTAL", "GAME"))
                    if _tk in _tks or (not is_r90_custom and _fam in _fams):
                        return True
                    _tks.add(_tk)
                    _fams.add(_fam)
                    _is_locked_slate = all(bool(_x.get("custom_override") or _x.get("step_locked")) for _x in legs_list)
                    if not is_r90_custom and not _is_locked_slate:
                        _gk = _l.get("game_key") or _r90_gk(_l)
                        _gk_counts[_gk] = _gk_counts.get(_gk, 0) + 1
                        _gk_cap = 3 if len(legs_list) >= 9 else 2
                        if _gk_counts[_gk] > _gk_cap or (_is_game_mkt and _ev in _game_evs):
                            return True
                        if _is_game_mkt:
                            _game_evs.add(_ev)
            is_custom_override = all(bool(_l.get("custom_override") or _l.get("step_locked")) for _l in legs_list)
            import re as _re
            now_et_dt = datetime.now(ZoneInfo("America/New_York"))
            now_et_str = now_et_dt.strftime("%Y-%m-%d")
            _months = {'JAN':1, 'FEB':2, 'MAR':3, 'APR':4, 'MAY':5, 'JUN':6, 'JUL':7, 'AUG':8, 'SEP':9, 'OCT':10, 'NOV':11, 'DEC':12}
            for _l in legs_list:
                _tk = str(_l.get("ticker") or "").upper()
                _m = _re.search(r'-(\d{2})([A-Z]{3})(\d{2})', _tk)
                if _m:
                    try:
                        _slate = f"20{_m.group(1)}-{_months[_m.group(2)]:02d}-{int(_m.group(3)):02d}"
                        if _slate < now_et_str:
                            return True
                    except Exception:
                        pass
                _st = _l.get("start_time") or _l.get("start_time_iso")
                if _st and not is_custom_override:
                    try:
                        _dt = datetime.fromisoformat(str(_st).replace("Z", "+00:00")).astimezone(ZoneInfo("America/New_York"))
                        if (now_et_dt - _dt).total_seconds() > 60:
                            return True
                    except Exception:
                        pass
            return False

        if legs_to_trade and _are_legs_stale(legs_to_trade):
            logger.info(f"[LadderExecutor] Discarding stale explicit_legs from past slate for Step {step_number}")
            legs_to_trade = None

        if not legs_to_trade:
            if current_st and current_st.get("legs") and len(current_st.get("legs")) > 0 and not _are_legs_stale(current_st.get("legs")):
                legs_to_trade = current_st["legs"]
                combined_price = float(current_st.get("combined_odds") or (0.3567 if ladder_type == "SPEEDRUN_3H" else 0.562))
                projected_payout = float(current_st.get("potential_payout") or round(wager / max(0.01, combined_price), 2))
                logger.info(f"[LadderExecutor] Loaded {len(legs_to_trade)} pre-staged legs from DB for Step {step_number}")



        if not legs_to_trade:

            if ladder_type == "SPEEDRUN_3H":

                candidates = LadderPicker.extract_speedrun_candidates()

                parlay = LadderPicker.find_earliest_speedrun_step_parlay(candidates, target_wager=wager)

                if parlay:

                    legs_to_trade = parlay["legs"]

                    combined_price = parlay["combined_price"]

                    projected_payout = parlay["projected_payout"]

            elif ladder_type == "COMPOUNDER_100":
                candidates = LadderPicker.extract_rollover_90_candidates(user_id=user_id)
                parlay = LadderPicker.find_earliest_rollover_90_parlay(candidates, target_wager=wager, user_id=user_id)
                if parlay:
                    legs_to_trade = parlay["legs"]
                    combined_price = parlay["combined_price"]
                    projected_payout = parlay["projected_payout"]
            else:

                candidates = LadderPicker.extract_high_probability_candidates()

                parlay = LadderPicker.find_earliest_step_parlay(candidates, target_wager=wager)

                if not parlay:

                    windows = LadderPicker.partition_into_chronological_windows(candidates)

                    if windows:

                        parlay = LadderPicker.assemble_step_parlay(windows[0], target_wager=wager)

                if parlay:

                    legs_to_trade = parlay["legs"]

                    combined_price = parlay["combined_price"]

                    projected_payout = parlay["projected_payout"]



        # HARD PRE-GAME GUARD: Never execute a parlay step if any leg has already started or is live in-play (unless explicitly custom-staged)!
        now_check = datetime.now(ZoneInfo("America/New_York"))
        earliest_kick_dt: Optional[datetime] = None
        # Dec 14: hand-picked (custom_override) legs no longer skip the pre-game guard.
        allow_live_custom = False
        for _lg in (legs_to_trade or []):
            _st = _lg.get("start_time") or _lg.get("start_time_iso")
            if _st:
                try:
                    _dt = datetime.fromisoformat(str(_st).replace("Z", "+00:00")).astimezone(ZoneInfo("America/New_York"))
                    if earliest_kick_dt is None or _dt < earliest_kick_dt:
                        earliest_kick_dt = _dt
                    if not allow_live_custom and not allow_live and (now_check - _dt).total_seconds() > 120:
                        logger.warning(f"[LadderExecutor] BLOCKED execution of {ladder_type} Step {step_number}: Leg {_lg.get('ticker')} already started at {_st}!")
                        if auto_mode:
                            return {"status": "error", "message": f"Blocked: Leg {_lg.get('ticker')} has already started (in-play)."}
                        return {
                            "status": "needs_live_confirmation",
                            "needs_live_confirmation": True,
                            "message": f"Leg {_lg.get('ticker')} has already started (in-play). Do you want to place this live order anyway?",
                        }
                except Exception:
                    pass

        std_cfg = LadderPicker.get_standard_custom_config()
        std_legs = int(std_cfg.get("legs_per_step") or 2)
        r90_cfg = LadderPicker.get_rollover_90_custom_config(user_id=user_id)
        r90_legs = int(r90_cfg.get("legs_per_step") or 5)
        # Dec 14 audit: hand-picked legs (custom_override) did worse than auto picks (+2.6 vs +5.2 pts over
        # price) partly because they skipped the price band, combined-price cap and ESPN history check.
        # They now go through exactly the same checks as auto-picked legs.
        is_custom_trade = False
        min_required_legs = len(legs_to_trade) if is_custom_trade else (r90_legs if ladder_type == "COMPOUNDER_100" else (1 if ladder_type == "SPEEDRUN_3H" else std_legs))

        if not legs_to_trade or len(legs_to_trade) < min_required_legs:

            return {

                "status": "error",

                "message": f"Insufficient candidate legs available right now for {ladder_type} step {step_number}.",

            }

        # PRE-GAME 30-MINUTE EXECUTION WINDOW FOR AUTONOMOUS ROLLOVER/RECOVERY:
        # Stage the step as PENDING if earliest kickoff is > 30 minutes away so capital is not locked hours early.
        if auto_mode and earliest_kick_dt is not None:
            sec_until_kick = (earliest_kick_dt - now_check).total_seconds()
            if sec_until_kick > 1800:
                LadderManager.save_step(
                    challenge_id=challenge_id,
                    step_number=step_number,
                    wager=wager,
                    combined_odds=combined_price,
                    potential_payout=projected_payout,
                    legs=legs_to_trade,
                    status="PENDING",
                    executed_order_id=None,
                    start_time=earliest_kick_dt.isoformat(),
                )
                logger.info(
                    f"[LadderExecutor] Staged {ladder_type} Step {step_number} as PENDING for user {user_id} "
                    f"(kickoff in {int(sec_until_kick // 60)}m at {earliest_kick_dt.isoformat()}); will auto-deploy 30m before kickoff."
                )
                return {
                    "status": "deferred",
                    "message": f"Staged Step {step_number} as PENDING until 30m before kickoff ({earliest_kick_dt.isoformat()}).",
                    "step_number": step_number,
                    "challenge_id": challenge_id,
                }



        # PRE-EXECUTION QUICK AUDIT GATE (runs right before EVERY manual or auto order placement)
        # Verifies live Kalshi market status/liquidity, odds floor (catches late injury scratches),
        # bans/guards, duplicate games, and ESPN L10+H2H before touching Kalshi.
        _mconn = None
        try:
            import sqlite3
            from backend.engine.kalshi_market_cache import DB_PATH as _MKT_DB_PATH
            from backend.sports_engine.ladder_picker import (
                extract_canonical_game_key,
                is_series_banned,
                calc_kalshi_net_parlay_payout,
            )
            audit_failures = []
            seen_tks = set()
            seen_fams = set()
            seen_game_evs = set()
            seen_gk_counts = {}
            nhl_yes_cnt = 0
            r90_floor = float(LadderPicker.get_rollover_90_custom_config(user_id=user_id).get("min_leg_floor") or 0.88) if ladder_type == "COMPOUNDER_100" else 0.0
            is_custom_trade = False  # Dec 14: same audit for hand-picked and auto-picked legs
            max_legs_per_game = (3 if len(legs_to_trade) >= 9 else 2) if ladder_type == "COMPOUNDER_100" else 1
            _UEFA_1PICK_MVE = ("KXUCL", "KXUEL", "KXUECL")

            _mconn = sqlite3.connect(_MKT_DB_PATH, timeout=5.0)
            _mconn.row_factory = sqlite3.Row
            live_comb_prob = 1.0
            for _lg in legs_to_trade:
                _tk = str(_lg.get("ticker") or "")
                _tk_u = _tk.upper()
                _sd = str(_lg.get("side") or "YES").upper()
                if _tk_u.startswith("KXNHL") and _sd == "YES":
                    nhl_yes_cnt += 1
                _gk = _lg.get("game_key") or extract_canonical_game_key(_lg)
                _fam = _tk.rsplit("-", 1)[0]
                _ev = str(_lg.get("event_ticker") or _fam)
                _is_game_mkt = any(m in _tk_u for m in ("SPREAD", "TOTAL", "GAME"))
                if _tk in seen_tks:
                    audit_failures.append(f"{_tk}: duplicate market ({_tk})")
                seen_tks.add(_tk)
                if not is_custom_trade:
                    _next_gk_cnt = seen_gk_counts.get(_gk, 0) + 1
                    seen_gk_counts[_gk] = _next_gk_cnt
                    _is_uefa_1pick = any(_tk_u.startswith(p) for p in _UEFA_1PICK_MVE)
                    _eff_game_cap = 1 if _is_uefa_1pick else max_legs_per_game
                    if _fam in seen_fams:
                        audit_failures.append(f"{_tk}: duplicate market family ({_fam})")
                    elif _next_gk_cnt > _eff_game_cap:
                        audit_failures.append(f"{_tk}: duplicate game ({_gk})")
                    elif _is_game_mkt and _ev in seen_game_evs:
                        audit_failures.append(f"{_tk}: duplicate event ({_ev})")
                    seen_fams.add(_fam)
                    if _is_game_mkt:
                        seen_game_evs.add(_ev)

                if _lg.get("placeholder") or _tk_u.startswith("PLACEHOLDER-"):
                    audit_failures.append(f"{_tk}: roadmap placeholder cannot be executed")
                    continue

                # Pre-flight Kalshi MVE disallowed series guard (prevents combo materialization failure at kickoff)
                _MVE_DISALLOWED_PREFIXES = ("KXCOPADELREY", "KXDFBPOKALTOTAL", "KXCOPPAITALIATOTAL")
                if any(_tk_u.startswith(p) for p in _MVE_DISALLOWED_PREFIXES):
                    audit_failures.append(f"{_tk}: series disallowed in Kalshi MVE combos")

                if is_series_banned(_tk, _lg.get("event_ticker") or _tk, _lg.get("matchup") or _tk):
                    audit_failures.append(f"{_tk}: banned league/series")
                if ladder_type == "COMPOUNDER_100" and not is_custom_trade:
                    _tk_pfx_aud = _tk_u.split("-", 1)[0]
                    if "KXNBATOTAL" in _tk_u:
                        audit_failures.append(f"{_tk}: NBA Totals banned")
                    if any(p in _tk_pfx_aud for p in ("1H", "2H", "1P", "2P", "3P", "1Q", "2Q", "3Q", "4Q", "TEAMTOTAL")):
                        audit_failures.append(f"{_tk}: period/half/team-total prop banned")
                    if "KXNHLTOTAL" in _tk_u and _sd == "YES":
                        # Rule 4: Allow strictly vetted NHL Over 3.5 Goals (-4 YES); ban Over 4.5+ (-5, -6, etc.)
                        if not _tk_u.endswith("-4"):
                            audit_failures.append(f"{_tk}: NHL Over 4.5+ banned (only vetted Over 3.5 or Unders allowed)")
                    _soc_pfx = ("KXUCL", "KXUEL", "KXUECL", "KXEPL", "KXEFLCHAMPIONSHIP", "KXLALIGA", "KXSERIEA", "KXBUNDESLIGA", "KXLIGUE1", "KXEREDIVISIE", "KXMLS", "KXLIGAMX", "KXBRASILEIRO", "KXSCOTTISHPREM", "KXLIGAPORTUGAL", "KXSUPERLIG", "KXSAUDIPL")
                    if _sd == "YES" and "TOTAL" in _tk_u and any(_tk_u.startswith(p) for p in _soc_pfx):
                        import re as _re_soc
                        _ms = _re_soc.search(r'-(\d+(?:\.\d+)?)$', _tk_u)
                        _ss = ((float(_ms.group(1)) - 0.5) if float(_ms.group(1)).is_integer() else float(_ms.group(1))) if _ms else None
                        if (_ss is not None and _ss >= 2.5) or "OVER 2.5" in str(_lg.get("line") or "").upper():
                            audit_failures.append(f"{_tk}: soccer Over 2.5+ banned (only Over 0.5/1.5 or Under 4.5/5.5+ allowed)")

                _mrow = _mconn.execute(
                    "SELECT status, yes_bid, yes_ask, no_bid, no_ask FROM kalshi_markets WHERE ticker = ?",
                    (_tk,),
                ).fetchone()
                if not _mrow and _tk:
                    try:
                        import urllib.request as _ureq, json as _ujson
                        _req = _ureq.Request(
                            f"https://api.elections.kalshi.com/trade-api/v2/markets/{_tk}",
                            headers={"User-Agent": "Mozilla/5.0"},
                        )
                        with _ureq.urlopen(_req, timeout=4.0) as _resp:
                            _mdata = _ujson.loads(_resp.read().decode("utf-8")).get("market") or {}
                        if _mdata:
                            _yb = float(_mdata.get("yes_bid_dollars") or ((_mdata.get("yes_bid") or 0) / 100.0))
                            _ya = float(_mdata.get("yes_ask_dollars") or ((_mdata.get("yes_ask") or 0) / 100.0))
                            _nb = float(_mdata.get("no_bid_dollars") or ((_mdata.get("no_bid") or 0) / 100.0))
                            _na = float(_mdata.get("no_ask_dollars") or ((_mdata.get("no_ask") or 0) / 100.0))
                            if _nb <= 0 and _ya > 0:
                                _nb = max(0.01, round(1.0 - _ya, 2))
                            if _na <= 0 and _yb > 0:
                                _na = min(0.99, round(1.0 - _yb, 2))
                            _mrow = {
                                "status": _mdata.get("status"),
                                "yes_bid": _yb,
                                "yes_ask": _ya,
                                "no_bid": _nb,
                                "no_ask": _na,
                            }
                    except Exception:
                        _mrow = None
                if not _mrow:
                    audit_failures.append(f"{_tk}: market missing from live Kalshi cache")
                    live_comb_prob *= float(_lg.get("price") or 0.90)
                else:
                    if str(_mrow["status"] or "").lower() not in ("active", "open"):
                        audit_failures.append(f"{_tk}: market not open (status={_mrow['status']})")
                    _myb = float(_mrow["yes_bid"] or 0.0)
                    _mya = float(_mrow["yes_ask"] or 0.0)
                    _mnb = float(_mrow["no_bid"] or 0.0)
                    _mna = float(_mrow["no_ask"] or 0.0)
                    if _mna <= 0.0 and _myb > 0.0:
                        _mna = min(0.99, round(1.0 - _myb, 4))
                    if _mnb <= 0.0 and _mya > 0.0:
                        _mnb = max(0.01, round(1.0 - _mya, 4))
                    if _mya <= 0.0 and _mnb > 0.0:
                        _mya = min(0.99, round(1.0 - _mnb, 4))
                    if _myb <= 0.0 and _mna > 0.0:
                        _myb = max(0.01, round(1.0 - _mna, 4))
                    _live_ask = _mya if _sd == "YES" else _mna
                    _live_bid = _myb if _sd == "YES" else _mnb
                    _spread = round(_live_ask - _live_bid, 4)
                    if _live_ask <= 0.0 or _live_bid <= 0.0:
                        audit_failures.append(f"{_tk}: no active two-way liquidity (bid={_live_bid:.2f}, ask={_live_ask:.2f})")
                    elif ladder_type == "COMPOUNDER_100" and _spread > 0.051:
                        audit_failures.append(f"{_tk}: wide spread ({int(round(_spread*100))}c > 5c — likely in-play ask blowout)")
                    elif _spread > 0.081:
                        audit_failures.append(f"{_tk}: wide spread ({int(round(_spread*100))}c > 8c)")
                    if ladder_type == "COMPOUNDER_100" and not is_custom_trade and _live_ask > 0.0 and _live_ask < (r90_floor - 0.015):
                        audit_failures.append(f"{_tk}: live ask dropped below {int(round(r90_floor*100))}c floor ({int(round(_live_ask*100))}c — possible late scratch/line move)")
                    elif ladder_type == "COMPOUNDER_100" and is_custom_trade and _live_ask > 0.0 and _live_ask < 0.65:
                        audit_failures.append(f"{_tk}: custom leg live ask dropped below 65c ({int(round(_live_ask*100))}c)")
                    if ladder_type == "STANDARD" and not is_custom_trade and _live_ask > 0.0:
                        _min_std_b, _max_std_b = LadderPicker.get_standard_leg_bounds()
                        _min_leg_b = round(max(0.45, _min_std_b - 0.015), 3)
                        _max_leg_b = round(min(0.92, _max_std_b + 0.025), 3)
                        if _live_ask < _min_leg_b or _live_ask > _max_leg_b:
                            audit_failures.append(f"{_tk}: Core Ladder live ask outside {int(round(_min_std_b*100))}c-{int(round(_max_std_b*100))}c band ({int(round(_live_ask*100))}c)")
                    if _live_ask > 0.0:
                        _lg["price"] = round(_live_ask, 2)
                        _lg["odds_pct"] = int(round(_live_ask * 100))
                        live_comb_prob *= _live_ask
                    else:
                        live_comb_prob *= float(_lg.get("price") or 0.90)

                if ladder_type in ("COMPOUNDER_100", "STANDARD") and not is_custom_trade:
                    _hv = None
                    try:
                        from backend.sports_engine.espn_history_verifier import verify_rollover_leg_history
                        _hv = verify_rollover_leg_history(_lg, ladder_type=ladder_type)
                    except Exception as _hv_err:
                        _hv = {"verified": False, "passed": False, "note": f"ESPN verifier error: {_hv_err}"}
                    # Dec 15 fail-closed gate: block any leg where ESPN L10/H2H cannot be verified
                    if not _hv or not _hv.get("verified"):
                        audit_failures.append(
                            f"{_tk}: ESPN L10/H2H unverified ({(_hv or {}).get('note') or 'no ESPN history'})"
                        )
                    elif not _hv.get("passed", True):
                        audit_failures.append(f"{_tk}: failed ESPN L10/H2H ({_hv.get('note')})")
                    if not leg_has_research(_lg, _hv):
                        audit_failures.append(f"{_tk}: no research data (no L10/season hit rate)")
            _mconn.close()

            if ladder_type == "COMPOUNDER_100" and nhl_yes_cnt > 2:
                audit_failures.append(f"Step {step_number}: {nhl_yes_cnt} NHL Over legs (max 2 allowed)")
            if ladder_type in ("COMPOUNDER_100", "STANDARD") and not is_custom_trade:
                _seen_fams_exec = set()
                for _lg_chk in legs_to_trade:
                    _tk_chk = str(_lg_chk.get("ticker") or "").upper()
                    _fam_chk = _tk_chk.rsplit("-", 1)[0]
                    if _fam_chk in _seen_fams_exec:
                        audit_failures.append(f"{_tk_chk}: duplicate market family ({_fam_chk})")
                    _seen_fams_exec.add(_fam_chk)
                    _sd_chk = str(_lg_chk.get("side") or "YES").upper()
                    _is_nfl_pp_chk = _tk_chk.startswith("KXNFL") and any(x in _tk_chk for x in ("PASSYDS", "RECYDS", "RSHYDS", "RUSHYDS", "REC", "TD", "ANYTD", "COMP", "INT", "ATT")) and ("TOTAL" not in _tk_chk and "SPREAD" not in _tk_chk and "GAME" not in _tk_chk)
                    if _is_nfl_pp_chk and _sd_chk == "YES":
                        audit_failures.append(f"{_tk_chk}: NFL player prop Over (YES) banned due to in-game injury risk")
                    _is_any_pp_chk = any(x in _tk_chk for x in ("PTS", "REB", "3PT", "AST", "PASSYDS", "RECYDS", "RSHYDS", "RUSHYDS", "REC", "SOG", "GOAL", "TD")) and ("TOTAL" not in _tk_chk and "SPREAD" not in _tk_chk and "GAME" not in _tk_chk)
                    if _is_any_pp_chk and _sd_chk == "NO" and _tk_chk.endswith("-1"):
                        audit_failures.append(f"{_tk_chk}: U0.5 single-event player Under banned (must require 2+ to bust)")
            if ladder_type == "COMPOUNDER_100":
                _r90_net_chk = calc_kalshi_net_parlay_payout(max(10.0, wager), live_comb_prob)
                _r90_ceil_cfg = float(LadderPicker.get_rollover_90_custom_config(user_id=user_id).get("max_leg_ceiling") or 0.95)
                _r90_math_cap = min(0.590, max(0.45, min(0.78, round((_r90_ceil_cfg ** max(1, len(legs_to_trade))) * 1.02, 4))))
                _r90_min_roi = 65.0
                if not is_custom_trade and (live_comb_prob > _r90_math_cap or float(_r90_net_chk.get("net_roi_pct") or 0.0) < _r90_min_roi):
                    audit_failures.append(
                        f"Step {step_number}: Compounder live combined {live_comb_prob*100:.2f}c (net ROI +{_r90_net_chk.get('net_roi_pct', 0):.1f}%) violates >={_r90_min_roi:.0f}% net profit minimum (<={_r90_math_cap*100:.1f}c)"
                    )
                elif is_custom_trade and live_comb_prob > max(0.58, _r90_math_cap):
                    audit_failures.append(f"Step {step_number}: Locked Compounder live combined {int(round(live_comb_prob*100))}c > {int(round(max(0.58, _r90_math_cap)*100))}c (in-play/overnight blowout)")
            _is_locked_std = any(bool(_lg.get("step_locked") or _lg.get("custom_override")) for _lg in legs_to_trade)
            if ladder_type == "STANDARD" and not is_custom_trade:
                _req_legs = max(1, int(LadderPicker.get_standard_custom_config().get("legs_per_step") or 2))
                if len(legs_to_trade) != _req_legs:
                    audit_failures.append(f"Step {step_number}: Core Ladder requires strictly {_req_legs} legs (got {len(legs_to_trade)})")
                _std_cap = 0.62 if _is_locked_std else 0.555
                if live_comb_prob > _std_cap:
                    audit_failures.append(f"Step {step_number}: Core Ladder combined price {int(round(live_comb_prob*100))}c > {_std_cap*100:.1f}c (below ROI floor)")

            if audit_failures:
                _fail_summary = "; ".join(audit_failures[:4])
                logger.warning(
                    f"[LadderExecutor] PRE-EXECUTION AUDIT BLOCKED {ladder_type} Step {step_number} for user {user_id}: {_fail_summary}"
                )
                return {
                    "status": "error",
                    "message": f"Pre-Execution Audit BLOCKED Step {step_number}: {_fail_summary}",
                    "audit_failures": audit_failures,
                    "step_number": step_number,
                    "challenge_id": challenge_id,
                }

            # Refresh combined_price & realistic Kalshi net payout with verified live prices
            combined_price = round(live_comb_prob, 4)
            _net_pre = calc_kalshi_net_parlay_payout(wager, combined_price)
            projected_payout = _net_pre["net_payout"]
            logger.info(
                f"[LadderExecutor] Pre-Execution Audit PASSED for {ladder_type} Step {step_number} "
                f"({len(legs_to_trade)} legs | live_comb={combined_price:.4f} | net_payout=${projected_payout:.2f})"
            )
        except Exception as _audit_err:
            logger.error(f"[LadderExecutor] Pre-Execution Audit check error (FAIL-CLOSED): {_audit_err}")
            return {
                "status": "error",
                "message": f"Pre-Execution Audit error (fail-closed) on Step {step_number}: {_audit_err}",
                "step_number": step_number,
                "challenge_id": challenge_id,
            }
        finally:
            if _mconn is not None:
                try:
                    _mconn.close()
                except Exception:
                    pass

        # Place the order via engine_sports execution bridge
        from backend.database import order_intents
        from backend.database.models import get_user_universe_mode
        _ladder_mode = str(get_user_universe_mode(user, "SPORTS") or "PAPER").upper()
        _ladder_intent_key = order_intents.account_key_for_user(user_id)
        _ladder_intent_ticker = f"LADDER:{challenge_id}:STEP:{step_number}"

        # Auto-balance clamping (before order_intents.claim so an insufficient-balance bounce never leaks a claim)
        if _ladder_mode == "LIVE":
            try:
                from backend.btc.kalshi_trader import get_authenticated_trader_for_user as _get_kt
                _kt = _get_kt(user_id)
                if _kt and hasattr(_kt, "get_balance"):
                    _bal_raw = _kt.get_balance(force_refresh=True)
                    _breakdown = (_bal_raw.get("raw") or {}).get("balance_breakdown") if isinstance(_bal_raw, dict) else None
                    if _breakdown:
                        # Isolate Sports from Exchange 2 (Crypto 15M shard)
                        _avail_total = round(sum(
                            float(b.get("balance", 0.0))
                            for b in _breakdown
                            if int(b.get("exchange_index", 0)) != 2
                        ), 4)
                    else:
                        _avail_total = float(_bal_raw.get("balance_dollars", _bal_raw.get("balance", 0.0)) if isinstance(_bal_raw, dict) else (_bal_raw or 0.0))
                    _vault_locked = max(0.0, float(challenge.get("vault_balance") or 0.0))
                    _avail = max(0.0, round(_avail_total - _vault_locked, 2))
                    # Kalshi balance in get_balance() is in dollars; exclude vaulted cash & reserve small fee buffer
                    _fee_pad = 0.05 if _avail >= 2.00 else 0.02
                    _max_safe_wager = round(max(0.0, (_avail - _fee_pad) / 1.045), 2)
                    _min_live_wager = 0.10
                    if _max_safe_wager < _min_live_wager:
                        logger.warning(
                            f"[LadderExecutor] Insufficient Kalshi cash balance (${_avail:.2f}) for Step {step_number} (min ${_min_live_wager:.2f} required). Blocking live submit."
                        )
                        return {
                            "status": "error",
                            "message": f"Insufficient Kalshi cash balance (${_avail:.2f}) to execute Step {step_number} (min ${_min_live_wager:.2f} required).",
                            "step_number": step_number,
                            "challenge_id": challenge_id,
                        }
                    if _min_live_wager <= _max_safe_wager < wager:
                        logger.warning(
                            f"[LadderExecutor] Auto-clamping Step {step_number} wager from ${wager:.2f} -> ${_max_safe_wager:.2f} "
                            f"to fit live Kalshi balance ${_avail:.2f} + fee buffer."
                        )
                        wager = _max_safe_wager
                        projected_payout = round(float(calc_kalshi_net_parlay_payout(wager, combined_price)["net_payout"]), 2)
            except Exception as _bal_err:
                logger.debug(f"[LadderExecutor] Pre-trade balance clamp skipped: {_bal_err}")

        if _ladder_mode == "LIVE":
            if not order_intents.claim(_ladder_intent_key, _ladder_intent_ticker, side="YES"):
                return {
                    "status": "error",
                    "message": f"Ladder step {step_number} for challenge {challenge_id} already claimed (cross-process duplicate guard).",
                }

        try:

            from backend.routes.engine_sports import api_sports_combo_execute

            tickers_str = ",".join(l["ticker"] for l in legs_to_trade)

            teams_str = ",".join(str(l.get("team") or l.get("line") or l.get("matchup") or l["ticker"]).replace(",", " ") for l in legs_to_trade)

            sides_str = ",".join(l.get("side", "YES") for l in legs_to_trade)

            _is_step_locked = any(bool(_lg.get("step_locked")) for _lg in legs_to_trade)

            result = api_sports_combo_execute(
                event_tickers=tickers_str,
                teams=teams_str,
                sides=sides_str,
                user_id=user_id,
                trade_size=wager,
                ladder_type=ladder_type,
                step_number=step_number,
            )

            # Single automatic fee-drift retry if Kalshi still returns Insufficient funds due to exact fee rounding
            if not result.get("combo_executed") and _ladder_mode == "LIVE":
                import re as _re_bal
                _err_bal = str(result.get("error") or result.get("message") or "")
                _mb = _re_bal.search(r"Balance\s+\$(\d+(?:\.\d+)?)\s+is less than required\s+\$(\d+(?:\.\d+)?)", _err_bal, _re_bal.I)
                if _mb:
                    _avail_b = float(_mb.group(1))
                    _req_b = float(_mb.group(2))
                    _diff = max(0.05, round(_req_b - _avail_b + 0.05, 2))
                    _clamped_wager = round(wager - _diff, 2)
                    if _clamped_wager >= 0.10:
                        logger.warning(
                            f"[LadderExecutor] Fee-drift retry: clamping wager ${wager:.2f} -> ${_clamped_wager:.2f} (avail ${_avail_b:.2f})."
                        )
                        wager = _clamped_wager
                        projected_payout = round(float(calc_kalshi_net_parlay_payout(wager, combined_price)["net_payout"]), 2)
                        result = api_sports_combo_execute(
                            event_tickers=tickers_str,
                            teams=teams_str,
                            sides=sides_str,
                            user_id=user_id,
                            trade_size=wager,
                            ladder_type=ladder_type,
                            step_number=step_number,
                        )

            # Strict step_locked guard: NEVER substitute unapproved games on a locked step
            if not result.get("combo_executed") and _is_step_locked:
                logger.warning(
                    f"[LadderExecutor] Step {step_number} is step_locked=True — blocking auto-prune game substitution. "
                    f"Kalshi error: {result.get('error') or result.get('message')}"
                )

            # Auto-prune & retry loop if Kalshi MVE rejects a leg ("already been decided" / "isn't available in combos")
            if not result.get("combo_executed") and not _is_step_locked and ladder_type == "STANDARD":
                all_std_cands = LadderPicker.extract_high_probability_candidates()
                bad_std_tks = set()
                curr_std_legs = list(legs_to_trade)
                for _retry_s in range(10):
                    _err_s = str(result.get("error") or result.get("message") or "")
                    if "combo" not in _err_s.lower() and "decided" not in _err_s.lower():
                        break
                    for _lg in curr_std_legs:
                        if str(_lg.get("team") or "").lower() in _err_s.lower() or str(_lg.get("ticker") or "").lower() in _err_s.lower():
                            bad_std_tks.add(_lg["ticker"])
                    if not bad_std_tks and curr_std_legs:
                        bad_std_tks.add(curr_std_legs[0]["ticker"])
                    filt_std = [c for c in all_std_cands if c["ticker"] not in bad_std_tks]
                    new_std_parlay = LadderPicker.find_earliest_step_parlay(filt_std, target_wager=wager, skip_claude=True)
                    if not new_std_parlay or len(new_std_parlay.get("legs", [])) != std_legs:
                        break
                    curr_std_legs = new_std_parlay["legs"]
                    legs_to_trade = curr_std_legs
                    combined_price = new_std_parlay["combined_price"]
                    projected_payout = new_std_parlay["projected_payout"]
                    result = api_sports_combo_execute(
                        event_tickers=",".join(l["ticker"] for l in curr_std_legs),
                        teams=",".join(l.get("team", "") for l in curr_std_legs),
                        sides=",".join(l.get("side", "YES") for l in curr_std_legs),
                        user_id=user_id,
                        trade_size=wager,
                        ladder_type="STANDARD",
                        step_number=step_number,
                    )
                    if result.get("combo_executed"):
                        logger.info(f"[LadderExecutor] Standard 2-leg 70-75c MVE auto-prune succeeded on retry {_retry_s+1}!")
                        break

            if not result.get("combo_executed") and not _is_step_locked and ladder_type == "COMPOUNDER_100":
                import re as _re_mve
                all_cands = LadderPicker.extract_rollover_90_candidates(user_id=user_id)
                bad_tks = set()
                curr_legs = list(legs_to_trade)
                for _retry in range(15):
                    _err_str = str(result.get("error") or result.get("message") or "")
                    if "combo" not in _err_str.lower() and "decided" not in _err_str.lower():
                        break
                    _pruned = False
                    _m_t = _re_mve.search(r'in\s+([A-Z0-9]+)\s+vs\s+([A-Z0-9]+)', _err_str)
                    for _lg in curr_legs:
                        _ltk = str(_lg.get("ticker") or "").upper()
                        _ltm = str(_lg.get("team") or "")
                        if _m_t and _m_t.group(1) in _ltk and _m_t.group(2) in _ltk:
                            bad_tks.add(_lg["ticker"])
                            _pruned = True
                        elif _ltm and _ltm.lower() in _err_str.lower():
                            bad_tks.add(_lg["ticker"])
                            _pruned = True
                    if not _pruned and curr_legs:
                        bad_tks.add(curr_legs[0]["ticker"])
                    filtered_cands = [c for c in all_cands if c["ticker"] not in bad_tks]
                    new_parlay = LadderPicker.find_earliest_rollover_90_parlay(filtered_cands, target_wager=wager, skip_claude=True, user_id=user_id)
                    if not new_parlay or not new_parlay.get("legs"):
                        break
                    curr_legs = new_parlay["legs"]
                    legs_to_trade = curr_legs
                    combined_price = new_parlay["combined_price"]
                    projected_payout = new_parlay["projected_payout"]
                    result = api_sports_combo_execute(
                        event_tickers=",".join(l["ticker"] for l in curr_legs),
                        teams=",".join(l.get("team", "") for l in curr_legs),
                        sides=",".join(l.get("side", "YES") for l in curr_legs),
                        user_id=user_id,
                        trade_size=wager,
                        ladder_type="COMPOUNDER_100",
                        step_number=step_number,
                    )
                    if result.get("combo_executed"):
                        logger.info(f"[LadderExecutor] Auto-pruned MVE combo succeeded on retry {_retry+1}!")
                        break

            if not result.get("combo_executed"):
                if _ladder_mode == "LIVE":
                    _err_lower = str(result.get("error") or result.get("message") or "").lower()
                    if any(k in _err_lower for k in ("ambiguous", "timeout", "timed out")):
                        order_intents.mark(_ladder_intent_key, _ladder_intent_ticker, "ambiguous")
                    else:
                        order_intents.release(_ladder_intent_key, _ladder_intent_ticker)

                err_msg = (

                    result.get("message")

                    or result.get("error")

                    or "Combo order execution failed"

                )

                logger.error(

                    f"[LadderExecutor] Execution rejected for Step {step_number} (user {user_id}): {err_msg}"

                )

                return {

                    "status": "error",

                    "message": f"Execution failed: {err_msg}",

                    "execution_result": result,

                }



            order_id = (
                result.get("combo_id")
                or result.get("order_id")
                or f"order_{int(time.time())}"
            )
            if _ladder_mode == "LIVE":
                order_intents.mark(_ladder_intent_key, _ladder_intent_ticker, "filled", client_order_id=str(order_id))
            exec_trades = result.get("trades") or []
            recorded_wager = wager
            recorded_odds = combined_price
            if exec_trades and isinstance(exec_trades[0], dict):
                t0 = exec_trades[0]
                if t0.get("cost") and float(t0["cost"]) > 0:
                    recorded_wager = round(float(t0["cost"]), 2)
                if t0.get("entry_price") and 0.01 <= float(t0["entry_price"]) <= 0.99:
                    recorded_odds = round(float(t0["entry_price"]), 4)

            LadderManager.record_step_execution(
                challenge_id=challenge_id,
                step_number=step_number,
                order_id=order_id,
                wager=recorded_wager,
                combined_odds=recorded_odds,
                legs=legs_to_trade,
            )
            try:
                from backend.sports_engine.decision_log import log_bet
                log_bet(user_id, ladder_type or "LADDER", legs_to_trade, recorded_wager,
                        result=result, mode=_ladder_mode, combined_price=recorded_odds)
            except Exception:
                pass



            try:
                from backend.sports_engine.sports_push_notifier import notify_step_deployed
                notify_step_deployed(
                    user_id=user_id,
                    ladder_type=ladder_type,
                    step_num=step_number,
                    wager=recorded_wager,
                    projected_payout=projected_payout,
                    combined_price=recorded_odds,
                    exec_style=str(result.get("execution_style") or "TAKER_FALLBACK"),
                    saved_cents=float(result.get("price_improvement_cents") or 0.0),
                )
            except Exception:
                pass

            return {

                "status": "ok",

                "challenge_id": challenge_id,

                "step_number": step_number,

                "order_id": order_id,

                "wager": wager,

                "combined_price": combined_price,

                "projected_payout": projected_payout,

                "legs": legs_to_trade,

                "execution_result": result,

            }

        except Exception as e:
            if _ladder_mode == "LIVE":
                order_intents.mark(_ladder_intent_key, _ladder_intent_ticker, "ambiguous")
            logger.error(f"[LadderExecutor] Execution failed for Step {step_number}: {e}")

            return {"status": "error", "message": f"Execution error: {str(e)}"}



    @classmethod

    def check_and_settle_ladder(

        cls,

        user_id: int,

        challenge_id: Optional[str] = None,

        ladder_type: Optional[str] = None,

    ) -> Optional[Dict[str, Any]]:

        """

        Inspects active step for the user and settles trades if finished.

        Supports both challenge_id lookup and ladder_type routing (STANDARD or SPEEDRUN_3H).

        """

        challenge = None

        if challenge_id:

            challenge = LadderManager.get_challenge(challenge_id)

        elif ladder_type:

            challenge = LadderManager.get_active_challenge(user_id, ladder_type)

        else:

            # Default to checking standard first, then speedrun if standard is not active

            challenge = LadderManager.get_active_challenge(user_id, "STANDARD")

            if not challenge or challenge.get("status") not in ("ACTIVE", "WON_STEP", "PAUSED"):

                challenge = LadderManager.get_active_challenge(user_id, "SPEEDRUN_3H")

            if not challenge or challenge.get("status") not in ("ACTIVE", "WON_STEP", "PAUSED"):

                challenge = LadderManager.get_active_challenge(user_id, "COMPOUNDER_100")



        if not challenge or challenge.get("status") not in ("ACTIVE", "WON_STEP", "PAUSED"):

            return None



        challenge_id = challenge["challenge_id"]

        ladder_type_val = str(challenge.get("ladder_type") or "STANDARD").upper()

        current_step_num = int(challenge["current_step"])

        steps = LadderManager.get_ladder_steps(challenge_id)

        active_step = next(

            (s for s in steps if s["step_number"] == current_step_num and s["status"] == "ACTIVE"),

            None,

        )



        if not active_step:

            return None



        order_id = active_step.get("executed_order_id")

        if not order_id:

            return None



        # Check trades in TradeStore with direct DB fallback to avoid window starvation

        user_trades = TradeStore.get_recent_trades(user_id, limit=100)

        matching_trades = [

            t

            for t in user_trades

            if t.get("combo_id") == order_id or t.get("trade_id") == order_id or order_id in str(t.get("raw_json", ""))

        ]

        if not matching_trades:
            try:
                from backend.database.models import get_db_connection
                conn_ts = get_db_connection()
                c_ts = conn_ts.cursor()
                rows = c_ts.execute(
                    """
                    SELECT t.raw_json, t.user_id, u.username, t.status, t.pnl, t.exit_price, t.exit_reason, t.settled_at, t.mode
                    FROM trades t
                    LEFT JOIN users u ON t.user_id = u.id
                    WHERE t.user_id = ? AND (t.id = ? OR t.raw_json LIKE ?)
                    """,
                    (user_id, order_id, f"%{order_id}%")
                ).fetchall()
                for r in rows:
                    raw_json, uid, uname, col_status, col_pnl, col_exit_p, col_exit_r, col_settled, col_mode = r
                    parsed = json.loads(raw_json) if raw_json else {}
                    if isinstance(parsed, dict):
                        parsed["user_id"] = uid
                        if col_status:
                            parsed["status"] = col_status
                        if col_pnl is not None:
                            parsed["pnl"] = col_pnl
                        if col_exit_r:
                            parsed["exit_reason"] = col_exit_r
                        matching_trades.append(parsed)
            except Exception as e_ts:
                logger.debug(f"[LadderExecutor] Direct trades lookup error: {e_ts}")

        if not matching_trades:

            return None



        # Check if all constituent trades have settled

        all_settled = all(

            str(t.get("status", "")).upper() in ("SETTLED", "CLOSED")

            for t in matching_trades

        )



        if not all_settled:

            return None



        # Check win/loss across trades

        # In a parlay, all legs must win for the parlay to win
        all_voided = all(
            str(t.get("exit_reason") or "").upper() in ("VOIDED_MATCH_CANCELED", "VOIDED", "CANCELED")
            and abs(float(t.get("pnl") or 0.0)) < 1e-6
            for t in matching_trades
        )
        if all_voided:
            wager = float(active_step.get("wager") or challenge.get("current_bankroll") or 10.0)
            default_odds = 0.5714 if ladder_type_val == "COMPOUNDER_100" else (0.77 if ladder_type_val == "SPEEDRUN_3H" else 0.562)
            combined_odds = float(active_step.get("combined_odds") or default_odds)
            potential_payout = float(active_step.get("potential_payout") or round(wager / max(0.01, combined_odds), 2))
            LadderManager.save_step(
                challenge_id=challenge_id,
                step_number=current_step_num,
                wager=wager,
                combined_odds=combined_odds,
                potential_payout=potential_payout,
                legs=[],
                status="PENDING",
                executed_order_id=None,
            )
            logger.info(
                f"[LadderExecutor] Step {current_step_num} ({ladder_type_val}) order {order_id} was voided/canceled ($0 PnL). "
                f"Resetting Step {current_step_num} to PENDING while preserving bankroll (${wager:.2f})."
            )
            return {
                "status": "voided_reset",
                "challenge_id": challenge_id,
                "step_number": current_step_num,
                "bankroll": wager,
            }

        total_pnl = 0.0

        any_loss = False



        for t in matching_trades:

            pnl = float(t.get("pnl") or 0.0)

            total_pnl += pnl

            if pnl < 0 or str(t.get("exit_reason", "")).upper() == "LOSS":

                any_loss = True



        any_win = any(float(t.get("pnl") or 0.0) > 0 or str(t.get("exit_reason", "")).upper() == "WIN" for t in matching_trades)
        is_win = (not any_loss) and any_win

        wager = float(active_step.get("wager") or 10.0)



        # Record what the step actually returned: the stake plus the real P&L from the trade
        # ledger. Steps sold early (take-profit, manual close, reconciliation) and steps that
        # only partly lost used to be booked as the full payout or a full loss, so ladder
        # stats and the next step's bankroll drifted from the real money (audit Dec 14).
        has_real_pnl = any(t.get("pnl") is not None for t in matching_trades)
        if has_real_pnl:
            payout = round(max(0.0, wager + total_pnl), 2)
        elif is_win:
            potential_payout = float(active_step.get("potential_payout") or 0.0)
            default_odds = 0.5714 if ladder_type_val == "COMPOUNDER_100" else (0.77 if ladder_type_val == "SPEEDRUN_3H" else 0.562)
            combined_odds = float(active_step.get("combined_odds") or default_odds)
            payout = potential_payout if potential_payout > 0 else round(wager / max(0.01, combined_odds), 2)
        else:
            payout = 0.0

        settlement_result = LadderManager.record_step_settlement(

            challenge_id=challenge_id,

            step_number=current_step_num,

            is_win=is_win,

            actual_payout=payout,

            step_id=active_step.get("step_id"),

        )



        if not settlement_result or settlement_result.get("status") != "ok":

            return None

        # Auto-sweep skimmed Profit Vault cash to Exchange 0 (Main/Cash) on LIVE wins
        _vault_skim = round(float(settlement_result.get("vault_skim") or 0.0), 2)
        _is_live_settled = any(str(t.get("mode") or "").upper() == "LIVE" for t in matching_trades)
        if not _is_live_settled:
            try:
                from backend.database.models import get_user_by_id, get_user_universe_mode
                _u_obj = get_user_by_id(user_id)
                _is_live_settled = str(get_user_universe_mode(_u_obj, "SPORTS") or "").upper() == "LIVE"
            except Exception:
                pass
        if is_win and _vault_skim >= 0.01 and _is_live_settled:
            try:
                from backend.btc.kalshi_trader import get_authenticated_trader_for_user
                _kt_v = get_authenticated_trader_for_user(user_id)
                if _kt_v and hasattr(_kt_v, "get_exchange_breakdown") and hasattr(_kt_v, "transfer_between_exchanges"):
                    _ex_res = _kt_v.get_exchange_breakdown(force_refresh=True)
                    _exchanges = _ex_res.get("exchanges", []) if isinstance(_ex_res, dict) and _ex_res.get("success") else []
                    # Prefer sweeping from Exchange 1 (where MVE combos settle), then Exchange 3 (Sports), excluding Crypto Shard 2
                    _src_order = sorted(
                        [e for e in _exchanges if int(e.get("exchange_index", 0)) not in (0, 2) and float(e.get("balance", 0.0)) >= 0.01],
                        key=lambda e: (0 if int(e.get("exchange_index", 0)) == 1 else 1, -float(e.get("balance", 0.0))),
                    )
                    _rem_skim = _vault_skim
                    for _ex in _src_order:
                        if _rem_skim < 0.01:
                            break
                        _src_idx = int(_ex["exchange_index"])
                        _src_bal = float(_ex.get("balance", 0.0))
                        _amt = min(_rem_skim, round(max(0.0, _src_bal - 0.005), 2))
                        if _amt >= 0.01:
                            _tr = _kt_v.transfer_between_exchanges(_src_idx, 0, _amt)
                            if isinstance(_tr, dict) and _tr.get("success"):
                                _rem_skim = round(_rem_skim - _amt, 2)
                                logger.info(
                                    f"[LadderExecutor][ProfitVault] Swept ${_amt:.2f} from Exchange {_src_idx} -> Exchange 0 (Main/Cash) "
                                    f"for user {user_id} Step {current_step_num} (Vault total=${float(settlement_result.get('vault_balance') or 0.0):.2f})"
                                )
                            else:
                                logger.warning(f"[LadderExecutor][ProfitVault] Vault sweep ${_amt:.2f} Exchange {_src_idx}->0 failed: {_tr}")
            except Exception as _vs_err:
                logger.warning(f"[LadderExecutor][ProfitVault] Auto-sweep to Exchange 0 warning: {_vs_err}")

        try:
            from backend.sports_engine.sports_push_notifier import notify_step_settled
            notify_step_settled(
                user_id=user_id,
                ladder_type=ladder_type_val,
                step_num=current_step_num,
                is_win=is_win,
                payout=float(settlement_result.get("payout") or payout),
                vault_skim=float(settlement_result.get("vault_skim") or 0.0),
                vault_balance=float(settlement_result.get("vault_balance") or challenge.get("vault_balance") or 0.0),
            )
        except Exception:
            pass



        # Autonomous Rollover Trigger on Win (only if ladder is active and enabled)

        _r90_steps = int(LadderPicker.get_rollover_90_custom_config(user_id=user_id).get("target_steps") or 15)
        _std_steps = max(5, min(10, int(LadderPicker.get_standard_custom_config().get("target_steps") or 10)))
        max_steps = _r90_steps if ladder_type_val == "COMPOUNDER_100" else (5 if ladder_type_val == "SPEEDRUN_3H" else _std_steps)
        if is_win and challenge.get("auto_rollover") and current_step_num < max_steps:

            if challenge.get("is_enabled", 1) != 0 and challenge.get("status") != "PAUSED":

                logger.info(

                    f"[LadderExecutor] Autonomous rollover triggered ({ladder_type_val})! Advancing to Step {current_step_num + 1} with ${payout:.2f}"

                )

                # Deploy next step (or stage as PENDING if kickoff is > 30m away)

                cls.execute_step(

                    challenge_id=challenge_id,

                    step_number=current_step_num + 1,

                    user_id=user_id,

                    auto_mode=True,

                )

            else:

                logger.info(

                    f"[LadderExecutor] Step {current_step_num + 1} ({ladder_type_val}) not auto-deployed because ladder is PAUSED / DISABLED."

                )

        elif not is_win:

            logger.warning(

                f"[LadderExecutor] Loss detected for user {user_id} on Step {current_step_num} ({ladder_type_val}). "

                f"Challenge {challenge_id} archived as FAILED; fresh Step 1 spawned by record_step_settlement "

                f"({settlement_result.get('challenge_id')})."

            )



        return settlement_result



    _last_placeholder_fill_date: Dict[str, str] = {}
    _last_populate_attempt: Dict[str, float] = {}
    _last_t15_revet_ts: Dict[str, float] = {}
    _last_pre_t15_monitor_ts: Dict[str, float] = {}
    _last_pre_t15_rescan_ts: Dict[str, float] = {}

    @staticmethod
    def _fetch_live_quote(tk: str, side_u: str) -> Dict[str, Any]:
        """Fetches live Kalshi quote, bid/ask, spread, and market status for a leg."""
        import urllib.request
        try:
            url = f"https://api.elections.kalshi.com/trade-api/v2/markets/{tk}"
            req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
            with urllib.request.urlopen(req, timeout=4.5) as resp:
                km = json.loads(resp.read().decode("utf-8")).get("market", {})
            st = str(km.get("status") or "").lower()
            yb = float(km.get("yes_bid_dollars") or (km.get("yes_bid", 0) or 0) / 100.0)
            ya = float(km.get("yes_ask_dollars") or (km.get("yes_ask", 0) or 0) / 100.0)
            nb = float(km.get("no_bid_dollars") or (km.get("no_bid", 0) or 0) / 100.0)
            na = float(km.get("no_ask_dollars") or (km.get("no_ask", 0) or 0) / 100.0)
            if ya > 0 and nb == 0:
                nb = round(1.0 - ya, 4)
            if yb > 0 and na == 0:
                na = round(1.0 - yb, 4)
            bid = nb if side_u == "NO" else yb
            ask = na if side_u == "NO" else ya
            spr = round(ask - bid, 4) if (bid > 0 and ask > 0) else 9.99
            return {"ok": True, "status": st, "bid": bid, "ask": ask, "spread": spr, "volume": km.get("volume_fp") or km.get("volume") or 0}
        except Exception as qe:
            return {"ok": False, "error": str(qe)}

    @classmethod
    def _parse_iso_et(cls, val: Any) -> Optional[datetime]:
        if not val:
            return None
        try:
            dt = datetime.fromisoformat(str(val).replace("Z", "+00:00"))
            if dt.tzinfo is None:
                dt = dt.replace(tzinfo=ZoneInfo("America/New_York"))
            return dt.astimezone(ZoneInfo("America/New_York"))
        except Exception:
            return None

    @classmethod
    def _earliest_step_start_et(cls, step_rec: Dict[str, Any]) -> Optional[datetime]:
        dts: List[datetime] = []
        for lg in (step_rec.get("legs") or []):
            dt = cls._parse_iso_et(lg.get("start_time") or lg.get("start_time_iso"))
            if dt:
                dts.append(dt)
        if dts:
            return min(dts)
        return cls._parse_iso_et(step_rec.get("start_time"))

    @classmethod
    def enforce_step_sequencing(cls, challenge_id: str) -> List[int]:
        """Clears any unplaced step whose games start before the previous step can settle, so it
        gets re-staged on later games. Returns the step numbers that were cleared."""
        cleared: List[int] = []
        try:
            steps = sorted(LadderManager.get_ladder_steps(challenge_id), key=lambda r: int(r.get("step_number") or 0))
        except Exception:
            return cleared
        prev = None
        for rec in steps:
            st_u = str(rec.get("status") or "").upper()
            if st_u in ("SETTLED_WIN", "SETTLED_LOSS", "CANCELLED"):
                prev = None  # already resolved: imposes no timing constraint on the next step
                continue
            legs = rec.get("legs") or []
            if (prev is not None and st_u in ("PENDING", "STAGED") and not rec.get("executed_order_id")):
                why = sequencing_conflict(prev.get("legs") or [], legs)
                if why and LadderManager.clear_pending_step(challenge_id, int(rec["step_number"]), why):
                    cleared.append(int(rec["step_number"]))
                    legs = []
            prev = rec if not _is_placeholder_legs(legs) else prev
        return cleared

    @classmethod
    def ensure_upcoming_steps_populated(
        cls,
        user_id: int,
        challenge_id: str,
        ladder_type: str,
        force: bool = False,
    ) -> Dict[str, Any]:
        """
        Vets and populates the current PENDING step (e.g. Step 1 right after Reset, or next step
        after a win) plus immediately subsequent upcoming steps whenever Kalshi markets are open.
        Leaves steps blank only if Kalshi truly has no eligible upcoming markets yet.
        """
        norm_lt = str(ladder_type or "STANDARD").upper()
        challenge = LadderManager.get_challenge(challenge_id)
        if not challenge or str(challenge.get("status") or "").upper() in ("COMPLETED", "FAILED", "ARCHIVED"):
            return {"status": "skipped", "populated": []}
        # Skip hidden & paused ladders in background cycles so we never burn Gemini quota on unused tabs/users
        if not force:
            _is_en = int(challenge.get("is_enabled", 1)) == 1 and str(challenge.get("status") or "").upper() != "PAUSED"
            _is_vis = True
            try:
                _is_vis = LadderManager.is_ladder_visible(norm_lt, user_id=user_id)
            except Exception:
                pass
            if not _is_vis:
                return {"status": "skipped_hidden", "populated": []}

        cur_step = int(challenge.get("current_step") or 1)
        throttle_key = f"{challenge_id}:{cur_step}"
        now_ts = time.time()
        if not force and (now_ts - cls._last_populate_attempt.get(throttle_key, 0.0)) < 600.0:
            return {"status": "throttled", "populated": []}

        def _is_ph_legs(legs_arr: Any) -> bool:
            if not legs_arr:
                return True
            return all(
                bool(l.get("placeholder")) or str(l.get("ticker") or "").upper().startswith("PLACEHOLDER-")
                for l in legs_arr
            )

        _seq_cleared = cls.enforce_step_sequencing(challenge_id)
        if _seq_cleared:
            logger.warning(f"[LadderExecutor] {challenge_id} ({norm_lt}): cleared step(s) {_seq_cleared} that started before the previous step could settle; re-staging.")
            force = True

        existing_steps = LadderManager.get_ladder_steps(challenge_id)
        by_num = {int(s["step_number"]): s for s in existing_steps}
        cur_rec = by_num.get(cur_step)
        lookahead = 15 if norm_lt == "COMPOUNDER_100" else 2

        def _rec_needs_fill(rec: Optional[Dict[str, Any]]) -> bool:
            if rec is None:
                return True
            st_u = str(rec.get("status") or "PENDING").upper()
            return st_u in ("PENDING", "STAGED") and not rec.get("executed_order_id") and _is_ph_legs(rec.get("legs"))

        cur_needs = _rec_needs_fill(cur_rec)
        any_upcoming_needs = any(_rec_needs_fill(by_num.get(n)) for n in range(cur_step, cur_step + lookahead + 1))
        if not force and not any_upcoming_needs:
            return {"status": "already_populated", "populated": []}

        cls._last_populate_attempt[throttle_key] = now_ts
        try:
            if force:
                LadderPicker.clear_caches()
            active_legs = (
                list(cur_rec.get("legs") or [])
                if (cur_rec and not _is_ph_legs(cur_rec.get("legs")) and not cur_needs)
                else None
            )
            roadmap = LadderPicker.generate_roadmap(
                ladder_type=norm_lt,
                base_stake=float(challenge.get("starting_stake") or 10.0),
                current_bankroll=float(challenge.get("current_bankroll") or challenge.get("starting_stake") or 10.0),
                current_step=cur_step,
                active_step_legs=active_legs,
                user_id=user_id,
            ) or []

            populated: List[int] = []
            upgraded_placeholders: List[int] = []
            for rm_step in roadmap:
                s_num = int(rm_step.get("step_number") or 0)
                if s_num < cur_step or s_num > cur_step + lookahead:
                    continue
                rm_legs = rm_step.get("legs") or []
                if not rm_legs:
                    continue
                rm_is_ph = _is_ph_legs(rm_legs)
                ex = by_num.get(s_num)
                if ex:
                    if ex.get("executed_order_id") or str(ex.get("status") or "").upper() in ("ACTIVE", "SETTLED_WIN", "WON_STEP", "SETTLED_LOSS"):
                        continue
                    ex_legs = ex.get("legs") or []
                    ex_is_ph = _is_ph_legs(ex_legs)
                    # Never overwrite real staged/locked legs with placeholders, or unless forced on empty/stale cur_step
                    if not ex_is_ph and (rm_is_ph or not (force and s_num == cur_step and cur_needs)):
                        continue
                    # Date-window guard: when replacing an existing future placeholder, never jump to a later day's slate
                    _ex_dt = cls._earliest_step_start_et(ex)
                    _rm_dt = cls._earliest_step_start_et({"legs": rm_legs, "start_time": rm_step.get("start_time")})
                    if ex_is_ph and not rm_is_ph and _ex_dt and _rm_dt:
                        if _ex_dt > datetime.now(_ex_dt.tzinfo) and _rm_dt.date() > _ex_dt.date():
                            continue
                    # Same-day wave pinning: if existing real legs are still pre-kickoff today, never replace with a later day's slate
                    if not ex_is_ph and not rm_is_ph:
                        if _ex_dt and _rm_dt and _ex_dt > datetime.now(_ex_dt.tzinfo) and _rm_dt.date() > _ex_dt.date():
                            continue
                    # If both existing and new are placeholders, keep existing future placeholder unless start_time expired
                    if ex_is_ph and rm_is_ph and len(ex_legs) > 0:
                        if _ex_dt and _ex_dt > datetime.now(_ex_dt.tzinfo):
                            continue
                        if ex.get("start_time") == rm_step.get("start_time"):
                            continue
                    if ex_is_ph and not rm_is_ph and len(ex_legs) > 0:
                        upgraded_placeholders.append(s_num)
                wager_v = float(challenge.get("current_bankroll") or rm_step.get("wager") or 10.0) if s_num == cur_step else float(rm_step.get("wager") or 10.0)
                comb_v = float(rm_step.get("combined_price") or rm_step.get("combined_odds") or 0.48)
                payout_v = float(rm_step.get("projected_payout") or round(wager_v / max(0.01, comb_v), 2))
                if norm_lt == "STANDARD" and not rm_is_ph and rm_legs:
                    if comb_v > 0.555:
                        logger.info(f"[LadderExecutor][STANDARD] Skipping Step {s_num} during population: combined {comb_v*100:.1f}c > 55.5c")
                        continue
                    _std_bad = False
                    for _slg in rm_legs:
                        _stk = str(_slg.get("ticker") or "").upper()
                        _ssd = str(_slg.get("side") or "").upper()
                        _spr = float(_slg.get("price") or 0.0)
                        if _spr < 0.65 or _spr > 0.80:
                            logger.info(f"[LadderExecutor][STANDARD] Skipping Step {s_num}: {_stk} price {_spr*100:.0f}c outside 65c-80c")
                            _std_bad = True
                            break
                        if _ssd == "NO" and _stk.endswith("-1") and any(_stk.startswith(p) for p in ("KXNHLPTS-", "KXNHLAST-", "KXNHLGOAL-")):
                            logger.info(f"[LadderExecutor][STANDARD] Skipping Step {s_num}: {_stk} U0.5 single-event player Under banned")
                            _std_bad = True
                            break
                        try:
                            from backend.sports_engine.espn_history_verifier import verify_rollover_leg_history
                            _hv_std = verify_rollover_leg_history(_slg, ladder_type="STANDARD")
                            if _hv_std.get("verified") and not _hv_std.get("passed", True):
                                logger.info(f"[LadderExecutor][STANDARD] Skipping Step {s_num}: {_stk} failed ESPN L10/H2H ({_hv_std.get('note')})")
                                _std_bad = True
                                break
                            if _hv_std.get("note"):
                                _slg["history_note"] = _hv_std["note"]
                        except Exception as _hv_err:
                            logger.debug(f"[LadderExecutor][STANDARD] ESPN L10/H2H check skipped: {_hv_err}")
                    if _std_bad:
                        continue
                    if not all(bool(l.get("deploy_certified")) for l in rm_legs):
                        try:
                            from backend.sports_engine.compounder_step_researcher import CompounderStepResearcher
                            _pf_std = CompounderStepResearcher.certify_kalshi_mve_preflight(
                                legs=rm_legs,
                                user_id=user_id,
                                max_retries=2,
                            )
                            if _pf_std.get("certified") and _pf_std.get("legs"):
                                rm_legs = _pf_std["legs"]
                        except Exception as _pf_std_err:
                            logger.debug(f"[LadderExecutor][STANDARD] MVE pre-flight warning: {_pf_std_err}")
                if norm_lt == "COMPOUNDER_100" and not rm_is_ph and rm_legs:
                    if comb_v > 0.5700:
                        logger.info(f"[LadderExecutor][COMPOUNDER_100] Skipping Step {s_num} during auto-population: combined {comb_v*100:.1f}c > 57.0c (below +70% ROI floor)")
                        continue
                if norm_lt in ("STANDARD", "COMPOUNDER_100") and not rm_is_ph and rm_legs:
                    _no_research = []
                    for _rlg in rm_legs:
                        _hv_r = None
                        try:
                            from backend.sports_engine.espn_history_verifier import verify_rollover_leg_history
                            _hv_r = verify_rollover_leg_history(_rlg, ladder_type=norm_lt)
                        except Exception:
                            _hv_r = None
                        if not _hv_r or not _hv_r.get("verified") or not _hv_r.get("passed", False):
                            _no_research.append(str(_rlg.get("ticker") or "?"))
                            continue
                        if not leg_has_research(_rlg, _hv_r):
                            _no_research.append(str(_rlg.get("ticker") or "?"))
                    if _no_research:
                        logger.info(f"[LadderExecutor][{norm_lt}] Skipping Step {s_num}: fail-closed ESPN/research block for {', '.join(_no_research)}")
                        continue
                if not rm_is_ph and rm_legs and s_num > cur_step:
                    _prev_rec = by_num.get(s_num - 1)
                    _why_seq = sequencing_conflict((_prev_rec or {}).get("legs") or [], rm_legs)
                    if _why_seq:
                        logger.info(f"[LadderExecutor][{norm_lt}] Skipping Step {s_num}: {_why_seq}")
                        continue
                earliest_dt = cls._earliest_step_start_et({"legs": rm_legs, "start_time": rm_step.get("start_time")})
                st_iso = earliest_dt.isoformat() if earliest_dt else rm_step.get("start_time")
                LadderManager.save_step(
                    challenge_id=challenge_id,
                    step_number=s_num,
                    wager=round(wager_v, 2),
                    combined_odds=round(comb_v, 4),
                    potential_payout=round(payout_v, 2),
                    legs=rm_legs,
                    status="PENDING",
                    start_time=st_iso,
                )
                by_num[s_num] = {**(by_num.get(s_num) or {}), "step_number": s_num, "legs": rm_legs, "status": "PENDING"}
                populated.append(s_num)

            if upgraded_placeholders:
                logger.info(
                    f"[LadderExecutor] Auto-filled placeholder step(s) {upgraded_placeholders} -> live vetted legs for {challenge_id} ({norm_lt}, user {user_id})"
                )
            elif populated:
                logger.info(
                    f"[LadderExecutor] Auto-populated steps {populated} (including wave placeholders) for {challenge_id} ({norm_lt}, user {user_id})"
                )
            return {"status": "ok", "populated": populated, "upgraded_placeholders": upgraded_placeholders}
        except Exception as pop_err:
            logger.warning(f"[LadderExecutor] ensure_upcoming_steps_populated error ({challenge_id}, {norm_lt}): {pop_err}")
            return {"status": "error", "error": str(pop_err), "populated": []}

    @classmethod
    def revet_pending_step_at_t15(
        cls,
        user_id: int,
        challenge: Dict[str, Any],
        step_rec: Dict[str, Any],
        ladder_type: str,
    ) -> Optional[Dict[str, Any]]:
        """
        Runs automatically 15 minutes before the earliest leg's start time in a PENDING/STAGED step:
        1. Live-verifies every leg's Kalshi status, two-way bid/ask, spread, and price band.
        2. Fetches fresh ESPN injury reports for the step's matchups.
        3. Runs a live Gemini T-15 pre-kickoff re-vet comparing current legs against fresh verified
           same-window replacement candidates.
        4. Automatically swaps any broken, wide-spread, injured, or Gemini-flagged leg and persists
           updated legs, combined odds, payout, and start_time BEFORE execution triggers.
        """
        import urllib.request
        from datetime import timedelta

        if not step_rec or step_rec.get("executed_order_id"):
            return None
        if str(step_rec.get("status") or "").upper() not in ("PENDING", "STAGED"):
            return None
        legs = list(step_rec.get("legs") or [])
        from backend.sports_engine.compounder_step_researcher import is_placeholder_legs, get_dynamic_compounder_caps, CompounderStepResearcher
        if not legs or is_placeholder_legs(legs):
            return None

        now_et = datetime.now(ZoneInfo("America/New_York"))
        earliest_dt = cls._earliest_step_start_et(step_rec)
        if not earliest_dt:
            return None
        mins_to_start = (earliest_dt - now_et).total_seconds() / 60.0
        # Trigger window: 15 minutes before earliest leg start (1.0 .. 16.0 mins)
        if not (1.0 <= mins_to_start <= 16.0):
            return None

        chal_id = challenge["challenge_id"]
        step_num = int(step_rec["step_number"])
        norm_lt = str(ladder_type or "COMPOUNDER_100").upper()
        revet_key = f"{chal_id}:{step_num}:{earliest_dt.strftime('%Y%m%d%H%M')}"
        now_ts = time.time()
        if (now_ts - cls._last_t15_revet_ts.get(revet_key, 0.0)) < 1200.0:
            return None
        # Also check persisted stamp inside legs_json so restarts don't double-run T-15
        for lg in legs:
            _prev_rv = float(lg.get("t15_revet_at") or 0.0)
            if _prev_rv > 0 and (now_ts - _prev_rv) < 1200.0:
                cls._last_t15_revet_ts[revet_key] = _prev_rv
                return None

        cls._last_t15_revet_ts[revet_key] = now_ts
        is_locked_step = any(bool(l.get("step_locked") or l.get("custom_override")) for l in legs)
        max_spread = 0.05 if norm_lt == "COMPOUNDER_100" else 0.04
        if norm_lt == "COMPOUNDER_100":
            _r90_caps = get_dynamic_compounder_caps(user_id=user_id, leg_count=len(legs))
            min_p_ok = round(max(0.80, _r90_caps["min_leg_floor"] - 0.015), 4)
            max_p_ok = round(min(0.96, _r90_caps["max_leg_ceiling"] + 0.01), 4)
            max_comb_cap = max(0.58, _r90_caps["comb_cap"]) if is_locked_step else _r90_caps["comb_cap"]
        else:
            min_p_ok = 0.52
            max_p_ok = 0.76
            max_comb_cap = 0.535 if is_locked_step else 0.4800

        logger.info(
            f"[LadderExecutor][T-15 ReVet] Starting pre-kickoff verification for {chal_id} Step {step_num} "
            f"({norm_lt}, {mins_to_start:.1f}m before earliest start {earliest_dt.strftime('%I:%M %p ET')})"
        )

        # 1. Live Kalshi quote & status check per leg
        broken_indices: Dict[int, str] = {}
        audit_legs: List[Dict[str, Any]] = []
        for idx, lg in enumerate(legs):
            tk = str(lg.get("ticker") or "")
            side_u = str(lg.get("side") or "YES").upper()
            staged_p = float(lg.get("staged_price") or lg.get("price") or 0.0)
            if staged_p > 0 and not lg.get("staged_price"):
                lg["staged_price"] = round(staged_p, 4)
            q = cls._fetch_live_quote(tk, side_u)
            if q.get("ok"):
                st = q["status"]
                ask = float(q["ask"])
                bid = float(q["bid"])
                spr = float(q["spread"])
                if st not in ("active", "open"):
                    broken_indices[idx] = f"market status={st}"
                elif bid <= 0 or ask <= 0:
                    broken_indices[idx] = "empty orderbook"
                elif spr > max_spread:
                    broken_indices[idx] = f"wide spread {spr*100:.1f}c > {max_spread*100:.0f}c"
                elif staged_p > 0 and (staged_p - ask) >= 0.05:
                    # Universal Reverse-Steam Detector (ALL sports: Tennis, Soccer, NHL, NBA, NFL, MLB)
                    broken_indices[idx] = f"reverse steam crash ({staged_p*100:.0f}c -> {ask*100:.0f}c, -{(staged_p-ask)*100:.1f}c)"
                    lg["reverse_steam_alert"] = True
                elif not (min_p_ok <= ask <= max_p_ok):
                    broken_indices[idx] = f"price drifted to {ask*100:.0f}c"
                else:
                    lg["price"] = round(ask, 4)
                    lg["odds_pct"] = int(round(ask * 100))
                    lg["bid"] = round(bid, 4)
                    lg["spread"] = round(spr, 4)
            audit_legs.append({
                "idx": idx + 1,
                "ticker": tk,
                "sport": lg.get("sport"),
                "matchup": lg.get("matchup"),
                "pick": lg.get("team") or lg.get("line"),
                "side": side_u,
                "live_ask": lg.get("price"),
                "live_spread": q.get("spread") if q.get("ok") else None,
                "market_status": q.get("status") if q.get("ok") else "unknown",
                "history_note": lg.get("history_note"),
                "l10_hit_rate": lg.get("l10_hit_rate"),
                "h2h_hit_rate": lg.get("h2h_hit_rate"),
                "broken_reason": broken_indices.get(idx),
            })

        # 2. Gather fresh ESPN injury snapshot for relevant leagues today
        inj_snapshot: Dict[str, Any] = {}
        try:
            sport_paths = {
                "NFL": "football/nfl",
                "NBA": "basketball/nba",
                "NHL": "hockey/nhl",
                "MLB": "baseball/mlb",
            }
            needed_sports = {str(l.get("sport") or "").upper() for l in legs}
            date_ymd = now_et.strftime("%Y%m%d")
            for sp_k in needed_sports:
                sp_path = sport_paths.get(sp_k)
                if not sp_path:
                    continue
                sb_url = f"https://site.api.espn.com/apis/site/v2/sports/{sp_path}/scoreboard?dates={date_ymd}"
                sb = json.loads(urllib.request.urlopen(urllib.request.Request(sb_url, headers={"User-Agent": "Mozilla/5.0"}), timeout=4.0).read().decode("utf-8"))
                for ev in sb.get("events", []):
                    short_n = str(ev.get("shortName") or "")
                    # Match against step matchups loosely via team tokens
                    match_hit = any(
                        any(tok in str(l.get("matchup") or "").upper() or tok in str(l.get("ticker") or "").upper()
                            for tok in re.findall(r"[A-Z]{2,4}", short_n.upper()))
                        for l in legs if str(l.get("sport") or "").upper() == sp_k
                    )
                    if not match_hit:
                        continue
                    s_url = f"https://site.api.espn.com/apis/site/v2/sports/{sp_path}/summary?event={ev.get('id')}"
                    s_data = json.loads(urllib.request.urlopen(urllib.request.Request(s_url, headers={"User-Agent": "Mozilla/5.0"}), timeout=4.0).read().decode("utf-8"))
                    g_inj = {}
                    for ti in s_data.get("injuries", []):
                        ta = (ti.get("team") or {}).get("abbreviation") or "TM"
                        g_inj[ta] = [
                            f"{(ii.get('athlete') or {}).get('displayName','')} ({ii.get('status','')})"
                            for ii in (ti.get("injuries") or [])
                            if str(ii.get("status") or "").lower() in ("out", "doubtful", "questionable", "day-to-day", "injured reserve")
                        ][:10]
                    if g_inj:
                        inj_snapshot[f"{short_n} ({sp_k})"] = g_inj
        except Exception as inj_e:
            logger.debug(f"[LadderExecutor][T-15 ReVet] Injury fetch warning: {inj_e}")

        # 2b. T-15 Same-Position Teammate-Out Usage-Spike Check (catches late NFL 90-min inactives & NBA/NHL scratches)
        try:
            from backend.sports_engine.compounder_step_researcher import check_teammate_usage_spike_veto, _get_live_espn_injury_index
            _t15_out_set, _t15_team_pos = _get_live_espn_injury_index()
            for _idx_t15, _lg_t15 in enumerate(legs):
                if _idx_t15 in broken_indices:
                    continue
                _sp_veto = check_teammate_usage_spike_veto(_lg_t15, team_pos_out=_t15_team_pos)
                if _sp_veto:
                    broken_indices[_idx_t15] = _sp_veto
                    logger.warning(f"[LadderExecutor][T-15 ReVet] Flagged Step {step_num} leg {_lg_t15.get('ticker')}: {_sp_veto}")
        except Exception as _t15_sp_err:
            logger.debug(f"[LadderExecutor][T-15 ReVet] Teammate usage-spike check warning: {_t15_sp_err}")

        # 3. Build verified same-window replacement pool from fresh Kalshi candidates
        cur_tks = {str(l.get("ticker") or "") for l in legs}
        replacements: List[Dict[str, Any]] = []
        try:
            LadderPicker.clear_caches()
            raw_cands = (
                LadderPicker.extract_rollover_90_candidates(user_id=user_id)
                if norm_lt == "COMPOUNDER_100"
                else LadderPicker.extract_core_candidates()
            )
            win_floor = now_et + timedelta(minutes=3)
            win_ceil = earliest_dt + timedelta(hours=3.5)
            same_win = [
                c for c in raw_cands
                if str(c.get("ticker") or "") not in cur_tks
                and c.get("start_dt") is not None
                and win_floor <= c["start_dt"] <= win_ceil
                and min_p_ok <= float(c.get("price") or 0) <= max_p_ok
            ]
            from backend.sports_engine.espn_history_verifier import verify_rollover_leg_history
            import concurrent.futures
            shortlist = same_win[:18]
            if shortlist:
                with concurrent.futures.ThreadPoolExecutor(max_workers=min(8, len(shortlist))) as ex_p:
                    hvs = list(ex_p.map(verify_rollover_leg_history, shortlist))
                for cand, hv in zip(shortlist, hvs):
                    if not hv or not hv.get("verified") or not hv.get("passed", False):
                        continue
                    if "Milestone Player Prop" in str(hv.get("note") or ""):
                        continue
                    q_c = cls._fetch_live_quote(str(cand.get("ticker") or ""), str(cand.get("side") or "YES").upper())
                    if not q_c.get("ok") or q_c["status"] not in ("active", "open") or q_c["spread"] > max_spread:
                        continue
                    if not (min_p_ok <= float(q_c["ask"]) <= max_p_ok):
                        continue
                    replacements.append({
                        "ticker": cand["ticker"],
                        "event_ticker": cand.get("event_ticker") or cand["ticker"],
                        "sport": cand["sport"],
                        "matchup": cand.get("matchup") or cand.get("title", ""),
                        "team": cand.get("team") or cand.get("line", ""),
                        "line": cand.get("line") or cand.get("team", ""),
                        "side": str(cand.get("side") or "YES").upper(),
                        "price": round(float(q_c["ask"]), 4),
                        "odds_pct": int(round(float(q_c["ask"]) * 100)),
                        "bid": round(float(q_c["bid"]), 4),
                        "spread": round(float(q_c["spread"]), 4),
                        "start_time": cand.get("start_time_iso") or cand["start_dt"].isoformat(),
                        "l10_hit_rate": hv.get("l10_hit_rate"),
                        "h2h_hit_rate": hv.get("h2h_hit_rate"),
                        "historical_hit_rate": hv.get("l10_hit_rate") or 90.0,
                        "history_note": hv.get("note"),
                    })
            replacements.sort(key=lambda r: (-(float(r.get("l10_hit_rate") or 0)), float(r.get("spread") or 0.05)))
        except Exception as rep_e:
            logger.debug(f"[LadderExecutor][T-15 ReVet] Replacement scan warning: {rep_e}")

        # 4. Call live Gemini T-15 Re-Vet
        gemini_swaps: Dict[int, str] = {}
        gemini_conf = 90
        gemini_verdict = "APPROVE"
        try:
            from backend.sports_engine.gemini_sports_arbiter import call_gemini_rest, get_sports_gemini_key, is_sports_ai_available
            if is_sports_ai_available(norm_lt):
                prompt = (
                    f"T-15 MINUTE PRE-KICKOFF FINAL RE-VET ({norm_lt}, Step {step_num}, {mins_to_start:.0f}m to earliest start).\n"
                    "Audit every current leg for live quote/spread issues, newly released injuries/scratches (esp. teammate OUT usage spikes on player Unders!), or clearly superior verified replacements in the same kickoff window.\n"
                    "Return STRICT JSON ONLY:\n"
                    "{\"verdict\":\"APPROVE\"|\"SWAP\",\"confidence\":0-100,"
                    "\"reviews\":[{\"idx\":1,\"action\":\"KEEP\"|\"SWAP\",\"risk\":\"LOW\"|\"MED\"|\"HIGH\",\"replacement_ticker\":null|\"...\",\"reason\":\"...\"}]}\n\n"
                    f"CURRENT LEGS:\n{json.dumps(audit_legs, indent=2)}\n\n"
                    f"LIVE INJURIES:\n{json.dumps(inj_snapshot, indent=2)}\n\n"
                    f"VERIFIED SAME-WINDOW REPLACEMENTS:\n{json.dumps(replacements[:10], indent=2)}"
                )
                raw_g = call_gemini_rest(
                    prompt=prompt,
                    system_instruction="Institutional sharp sports risk arbiter. Return strict JSON only.",
                    api_key=get_sports_gemini_key(norm_lt),
                )
                if raw_g and "{" in raw_g:
                    gd = json.loads(raw_g[raw_g.find("{"):raw_g.rfind("}") + 1])
                    gemini_verdict = str(gd.get("verdict") or "APPROVE").upper()
                    gemini_conf = int(gd.get("confidence") or 90)
                    for rev in (gd.get("reviews") or []):
                        r_idx = int(rev.get("idx") or 0) - 1
                        r_act = str(rev.get("action") or "KEEP").upper()
                        r_risk = str(rev.get("risk") or "LOW").upper()
                        if 0 <= r_idx < len(legs) and r_act == "SWAP":
                            # On manually locked steps, NEVER auto-swap on Gemini opinions; only replace if market is actually broken/closed
                            if (not is_locked_step) or (r_idx in broken_indices):
                                gemini_swaps[r_idx] = str(rev.get("replacement_ticker") or "")
        except Exception as ge:
            logger.warning(f"[LadderExecutor][T-15 ReVet] Gemini check error (proceeding with quote guard): {ge}")

        # 5. Apply surgical replacements for any broken or Gemini-flagged leg
        from backend.sports_engine.ladder_picker import extract_canonical_game_key as _revet_gk
        swaps_made: List[str] = []
        used_tks = {str(l.get("ticker") or "") for l in legs}
        used_fams = {str(l.get("ticker") or "").rsplit("-", 1)[0] for l in legs}
        used_game_evs = {
            str(l.get("event_ticker") or str(l.get("ticker") or "").rsplit("-", 1)[0])
            for l in legs
            if any(m in str(l.get("ticker") or "").upper() for m in ("SPREAD", "TOTAL", "GAME"))
        }
        gk_counts: Dict[str, int] = {}
        for _lj in legs:
            _g = _lj.get("game_key") or _revet_gk(_lj)
            gk_counts[_g] = gk_counts.get(_g, 0) + 1
        max_per_game_revet = 2 if norm_lt == "COMPOUNDER_100" else 1
        rep_by_tk = {r["ticker"]: r for r in replacements}
        indices_to_swap = sorted(set(broken_indices.keys()) | set(gemini_swaps.keys()))

        for idx in indices_to_swap:
            old_leg = legs[idx]
            old_tk = str(old_leg.get("ticker") or "")
            old_fam = old_tk.rsplit("-", 1)[0]
            old_ev = str(old_leg.get("event_ticker") or old_fam)
            old_is_gm = any(m in old_tk.upper() for m in ("SPREAD", "TOTAL", "GAME"))
            old_gk = old_leg.get("game_key") or _revet_gk(old_leg)
            used_fams.discard(old_fam)
            if old_is_gm:
                used_game_evs.discard(old_ev)
            gk_counts[old_gk] = max(0, gk_counts.get(old_gk, 1) - 1)

            def _rep_allowed(cand_r: Dict[str, Any], allow_same_game: bool = False) -> bool:
                rtk = str(cand_r.get("ticker") or "")
                rfam = rtk.rsplit("-", 1)[0]
                rev = str(cand_r.get("event_ticker") or rfam)
                r_is_gm = any(m in rtk.upper() for m in ("SPREAD", "TOTAL", "GAME"))
                rgk = cand_r.get("game_key") or _revet_gk(cand_r)
                if rtk in used_tks or rfam in used_fams or (r_is_gm and rev in used_game_evs):
                    return False
                cnt = gk_counts.get(rgk, 0)
                if not allow_same_game:
                    return cnt == 0
                return cnt < max_per_game_revet

            pref_tk = gemini_swaps.get(idx) or ""
            chosen = None
            if pref_tk and pref_tk in rep_by_tk and _rep_allowed(rep_by_tk[pref_tk], allow_same_game=(norm_lt == "COMPOUNDER_100")):
                chosen = rep_by_tk[pref_tk]
            else:
                # Pick cleanest unused replacement keeping combined price <= max_comb_cap
                # Prefer completely unused canonical game first, then same-game fallback up to max_per_game_revet.
                other_prod = 1.0
                for j, lj in enumerate(legs):
                    if j != idx:
                        other_prod *= float(lj.get("price") or 0.85)
                for _allow_sg in (False, True) if norm_lt == "COMPOUNDER_100" else (False,):
                    for r in replacements:
                        if not _rep_allowed(r, allow_same_game=_allow_sg):
                            continue
                        if other_prod * float(r["price"]) <= max_comb_cap:
                            chosen = r
                            break
                    if chosen is not None:
                        break
                if chosen is None and idx in broken_indices:
                    for _allow_sg in (False, True) if norm_lt == "COMPOUNDER_100" else (False,):
                        for r in replacements:
                            if _rep_allowed(r, allow_same_game=_allow_sg):
                                chosen = r
                                break
                        if chosen is not None:
                            break
            if chosen:
                new_lg = dict(chosen)
                if is_locked_step:
                    new_lg["step_locked"] = True
                    new_lg["custom_override"] = True
                legs[idx] = new_lg
                used_tks.add(chosen["ticker"])
                _cfam = str(chosen["ticker"]).rsplit("-", 1)[0]
                used_fams.add(_cfam)
                if any(m in str(chosen["ticker"]).upper() for m in ("SPREAD", "TOTAL", "GAME")):
                    used_game_evs.add(str(chosen.get("event_ticker") or _cfam))
                _cgk = chosen.get("game_key") or _revet_gk(chosen)
                gk_counts[_cgk] = gk_counts.get(_cgk, 0) + 1
                reason_tag = broken_indices.get(idx) or "Gemini T-15 upgrade"
                swaps_made.append(f"{old_tk} -> {chosen['ticker']} ({reason_tag})")
            else:
                used_fams.add(old_fam)
                if old_is_gm:
                    used_game_evs.add(old_ev)
                gk_counts[old_gk] = gk_counts.get(old_gk, 0) + 1

        # Also enforce hardcoded >=100% net profit (<=48.0c) at T-15: if live asks drifted above cap on an auto step,
        # swap the priciest/lowest-probability leg for the highest-probability replacement that restores <= max_comb_cap.
        cur_comb_after = 1.0
        for lg in legs:
            cur_comb_after *= float(lg.get("price") or 0.85)
        if (not is_locked_step) and cur_comb_after > max_comb_cap and replacements:
            # Try swapping 1 leg (starting from lowest empirical hit rate / highest price) to restore <= max_comb_cap with max probability
            cand_order = sorted(
                range(len(legs)),
                key=lambda i: (float(legs[i].get("l10_hit_rate") or legs[i].get("historical_hit_rate") or 85.0), -float(legs[i].get("price") or 0.85)),
            )
            for idx_fix in cand_order:
                fix_leg = legs[idx_fix]
                fix_tk = str(fix_leg.get("ticker") or "")
                fix_fam = fix_tk.rsplit("-", 1)[0]
                fix_ev = str(fix_leg.get("event_ticker") or fix_fam)
                fix_gm = any(m in fix_tk.upper() for m in ("SPREAD", "TOTAL", "GAME"))
                fix_gk = fix_leg.get("game_key") or _revet_gk(fix_leg)
                used_fams.discard(fix_fam)
                if fix_gm:
                    used_game_evs.discard(fix_ev)
                gk_counts[fix_gk] = max(0, gk_counts.get(fix_gk, 1) - 1)

                other_p = 1.0
                for j, lj in enumerate(legs):
                    if j != idx_fix:
                        other_p *= float(lj.get("price") or 0.85)
                best_fix = None
                for _allow_sg in (False, True) if norm_lt == "COMPOUNDER_100" else (False,):
                    for r in replacements:
                        rtk = str(r.get("ticker") or "")
                        rfam = rtk.rsplit("-", 1)[0]
                        rev = str(r.get("event_ticker") or rfam)
                        rgm = any(m in rtk.upper() for m in ("SPREAD", "TOTAL", "GAME"))
                        rgk = r.get("game_key") or _revet_gk(r)
                        if rtk in used_tks or rfam in used_fams or (rgm and rev in used_game_evs):
                            continue
                        if not _allow_sg and gk_counts.get(rgk, 0) > 0:
                            continue
                        if _allow_sg and gk_counts.get(rgk, 0) >= max_per_game_revet:
                            continue
                        np_tot = round(other_p * float(r["price"]), 4)
                        if np_tot <= max_comb_cap:
                            f_score = (-float(r.get("l10_hit_rate") or 85.0), -np_tot)
                            if best_fix is None or f_score < best_fix[0]:
                                best_fix = (f_score, r)
                    if best_fix:
                        break
                if best_fix:
                    chosen_fix = best_fix[1]
                    legs[idx_fix] = dict(chosen_fix)
                    used_tks.add(chosen_fix["ticker"])
                    _cfam = str(chosen_fix["ticker"]).rsplit("-", 1)[0]
                    used_fams.add(_cfam)
                    if any(m in str(chosen_fix["ticker"]).upper() for m in ("SPREAD", "TOTAL", "GAME")):
                        used_game_evs.add(str(chosen_fix.get("event_ticker") or _cfam))
                    _cgk = chosen_fix.get("game_key") or _revet_gk(chosen_fix)
                    gk_counts[_cgk] = gk_counts.get(_cgk, 0) + 1
                    swaps_made.append(f"{fix_tk} -> {chosen_fix['ticker']} (restored >=100% net ROI <=48.0c)")
                    break
                else:
                    used_fams.add(fix_fam)
                    if fix_gm:
                        used_game_evs.add(fix_ev)
                    gk_counts[fix_gk] = gk_counts.get(fix_gk, 0) + 1

        # Re-certify Kalshi MVE combo pre-flight on COMPOUNDER_100 & STANDARD whenever T-15 swapped any leg or step wasn't yet certified
        if norm_lt in ("COMPOUNDER_100", "STANDARD") and (swaps_made or not all(bool(l.get("deploy_certified")) for l in legs)):
            try:
                _pf_t15 = CompounderStepResearcher.certify_kalshi_mve_preflight(
                    legs=legs,
                    user_id=user_id,
                    fallback_pool=(None if is_locked_step else replacements),
                    max_retries=4,
                )
                if _pf_t15.get("certified") and _pf_t15.get("legs"):
                    legs = _pf_t15["legs"]
                    if _pf_t15.get("swaps"):
                        swaps_made.extend([f"MVE pre-flight: {s}" for s in _pf_t15["swaps"]])
            except Exception as _pf_err:
                logger.debug(f"[LadderExecutor][T-15 ReVet] MVE pre-flight warning: {_pf_err}")

        # Recalculate combined odds, realistic net payout, earliest start_time, and stamp T-15 verification
        from backend.sports_engine.ladder_picker import calc_kalshi_net_parlay_payout
        new_comb = 1.0
        for lg in legs:
            lg["t15_revet_at"] = round(now_ts, 1)
            lg["t15_revet_verdict"] = gemini_verdict
            lg["gemini_confidence"] = gemini_conf
            lg["gemini_vetted"] = True
            new_comb *= float(lg.get("price") or 0.85)
        new_comb = round(new_comb, 4)
        wager_v = float(challenge.get("current_bankroll") or step_rec.get("wager") or 10.0)
        new_payout = float(calc_kalshi_net_parlay_payout(wager_v, new_comb)["net_payout"])
        new_earliest = cls._earliest_step_start_et({"legs": legs, "start_time": step_rec.get("start_time")})
        new_st_iso = new_earliest.isoformat() if new_earliest else step_rec.get("start_time")

        LadderManager.save_step(
            challenge_id=chal_id,
            step_number=step_num,
            wager=round(wager_v, 2),
            combined_odds=new_comb,
            potential_payout=new_payout,
            legs=legs,
            status=str(step_rec.get("status") or "PENDING"),
            start_time=new_st_iso,
        )
        logger.info(
            f"[LadderExecutor][T-15 ReVet] Completed {chal_id} Step {step_num} ({norm_lt}): "
            f"verdict={gemini_verdict} ({gemini_conf}%), comb={new_comb*100:.2f}c, swaps={len(swaps_made)} {swaps_made}"
        )
        try:
            from backend.sports_engine.sports_push_notifier import notify_t15_revet
            notify_t15_revet(
                user_id=user_id,
                ladder_type=norm_lt,
                step_num=step_num,
                swaps=swaps_made,
                combined_price=new_comb,
                verdict=gemini_verdict,
            )
        except Exception:
            pass
        return {
            "status": "ok",
            "verdict": gemini_verdict,
            "confidence": gemini_conf,
            "combined_odds": new_comb,
            "swaps": swaps_made,
        }

    @classmethod
    def monitor_and_refresh_pending_step(
        cls,
        user_id: int,
        challenge: Dict[str, Any],
        step_rec: Dict[str, Any],
        ladder_type: str,
    ) -> Optional[Dict[str, Any]]:
        """
        Continuously monitors staged PENDING/STAGED steps every ~5 min from staging right up until T-15:
        - Refreshes live Kalshi quotes & payouts.
        - On auto-staged steps, triggers fresh day-capacity + Gemini re-staging every ~15 min or immediately
          whenever any leg breaks (inactive/wide spread/drifted price/already started).
        - On custom-locked steps, preserves locked user legs unless broken while updating live asks cleanly.
        """
        if not step_rec or step_rec.get("executed_order_id"):
            return None
        if str(step_rec.get("status") or "").upper() not in ("PENDING", "STAGED"):
            return None
        legs = list(step_rec.get("legs") or [])
        from backend.sports_engine.compounder_step_researcher import is_placeholder_legs, get_dynamic_compounder_caps
        if not legs or is_placeholder_legs(legs):
            return None
        now_et = datetime.now(ZoneInfo("America/New_York"))
        earliest_dt = cls._earliest_step_start_et(step_rec)
        if not earliest_dt:
            return None
        mins_to_start = (earliest_dt - now_et).total_seconds() / 60.0
        if mins_to_start <= 16.0:
            return None  # Handled by revet_pending_step_at_t15

        chal_id = challenge["challenge_id"]
        step_num = int(step_rec["step_number"])
        norm_lt = str(ladder_type or "COMPOUNDER_100").upper()
        mon_key = f"{chal_id}:{step_num}"
        now_ts = time.time()
        if (now_ts - cls._last_pre_t15_monitor_ts.get(mon_key, 0.0)) < 300.0:
            return None
        cls._last_pre_t15_monitor_ts[mon_key] = now_ts

        is_locked = any(bool(l.get("step_locked") or l.get("custom_override")) for l in legs)
        max_spread = 0.05 if norm_lt == "COMPOUNDER_100" else 0.04
        if norm_lt == "COMPOUNDER_100":
            _m_caps = get_dynamic_compounder_caps(user_id=user_id, leg_count=len(legs))
            min_p = round(max(0.80, _m_caps["min_leg_floor"] - 0.015), 4)
            max_p = round(min(0.96, _m_caps["max_leg_ceiling"] + 0.01), 4)
            max_comb = max(0.58, _m_caps["comb_cap"]) if is_locked else _m_caps["comb_cap"]
        else:
            min_p = 0.52
            max_p = 0.76
            max_comb = 0.535 if is_locked else 0.4805

        needs_rebuild = False
        new_comb = 1.0
        for lg in legs:
            staged_p = float(lg.get("staged_price") or lg.get("price") or 0.0)
            if staged_p > 0 and not lg.get("staged_price"):
                lg["staged_price"] = round(staged_p, 4)
            q = cls._fetch_live_quote(str(lg.get("ticker") or ""), str(lg.get("side") or "YES").upper())
            if q.get("ok"):
                st, ask, bid, spr = q["status"], float(q["ask"]), float(q["bid"]), float(q["spread"])
                rev_steam = bool(staged_p > 0 and (staged_p - ask) >= 0.05)
                if rev_steam:
                    lg["reverse_steam_alert"] = True
                    logger.warning(
                        f"[LadderExecutor][ReverseSteam] {chal_id} Step {step_num} {lg.get('ticker')}: "
                        f"ask crashed {staged_p*100:.0f}c -> {ask*100:.0f}c (-{(staged_p-ask)*100:.1f}c)"
                    )
                if st not in ("active", "open") or bid <= 0 or ask <= 0 or spr > max_spread or rev_steam or (not is_locked and not (min_p <= ask <= max_p)):
                    needs_rebuild = True
                else:
                    lg["price"] = round(ask, 4)
                    lg["odds_pct"] = int(round(ask * 100))
                    lg["bid"] = round(bid, 4)
                    lg["spread"] = round(spr, 4)
            new_comb *= float(lg.get("price") or 0.85)
        new_comb = round(new_comb, 4)
        if not is_locked and new_comb > max_comb:
            needs_rebuild = True

        # Seed rescan timer on first sight of a valid staged step so server restarts don't immediately wipe & rescan
        if mon_key not in cls._last_pre_t15_rescan_ts:
            cls._last_pre_t15_rescan_ts[mon_key] = now_ts

        rescan_due = (not is_locked) and ((now_ts - cls._last_pre_t15_rescan_ts.get(mon_key, 0.0)) >= 900.0)
        if not is_locked and (needs_rebuild or rescan_due):
            cls._last_pre_t15_rescan_ts[mon_key] = now_ts
            # NEVER destructively DELETE existing real vetted steps before verifying a real non-placeholder replacement exists!
            # Previously, deleting step_number >= step_num first wiped vetted Steps 4-7 and replaced them with PLACEHOLDERs
            # whenever a single wave rescan came up short.
            LadderPicker.clear_caches()
            roadmap_check = LadderPicker.generate_roadmap(
                ladder_type=norm_lt,
                base_stake=float(challenge.get("starting_stake") or 10.0),
                current_bankroll=float(challenge.get("current_bankroll") or challenge.get("starting_stake") or 10.0),
                current_step=step_num,
                active_step_legs=None,
                user_id=user_id,
            ) or []
            rm_cur = next((s for s in roadmap_check if int(s.get("step_number") or 0) == step_num), None)
            rm_cur_legs = (rm_cur or {}).get("legs") or []
            rm_cur_is_real = bool(rm_cur_legs) and not is_placeholder_legs(rm_cur_legs)
            if rm_cur_is_real:
                # Only replace THIS step with the verified non-placeholder legs; preserve future vetted steps!
                wager_v = float(challenge.get("current_bankroll") or step_rec.get("wager") or 10.0)
                comb_v = float(rm_cur.get("combined_price") or rm_cur.get("combined_odds") or 0.54)
                from backend.sports_engine.ladder_picker import calc_kalshi_net_parlay_payout
                payout_v = float(rm_cur.get("projected_payout") or calc_kalshi_net_parlay_payout(wager_v, comb_v)["net_payout"])
                LadderManager.save_step(
                    challenge_id=chal_id,
                    step_number=step_num,
                    wager=round(wager_v, 2),
                    combined_odds=round(comb_v, 4),
                    potential_payout=round(payout_v, 2),
                    legs=rm_cur_legs,
                    status=str(step_rec.get("status") or "PENDING"),
                    start_time=rm_cur.get("start_time") or (rm_cur_legs[0].get("start_time") if rm_cur_legs else None),
                )
                logger.info(
                    f"[LadderExecutor][Pre-T15 Monitor] Upgraded {chal_id} Step {step_num} "
                    f"({'broken/drifted' if needs_rebuild else '15m rescan'}) -> {len(rm_cur_legs)} real legs (preserved future steps)"
                )
                return {"status": "refreshed", "step_number": step_num, "leg_count": len(rm_cur_legs)}
            elif needs_rebuild:
                # Only log warning & keep existing step intact if no real non-placeholder replacement is available
                logger.warning(
                    f"[LadderExecutor][Pre-T15 Monitor] {chal_id} Step {step_num} needs rebuild, "
                    "but rescan produced only placeholders — refusing to overwrite real legs with PLACEHOLDER."
                )
            else:
                logger.info(
                    f"[LadderExecutor][Pre-T15 Monitor] 15m rescan for {chal_id} Step {step_num} returned no better real bundle; "
                    "keeping existing vetted legs intact."
                )

        from backend.sports_engine.ladder_picker import calc_kalshi_net_parlay_payout
        wager_v = float(challenge.get("current_bankroll") or step_rec.get("wager") or 10.0)
        new_payout = float(calc_kalshi_net_parlay_payout(wager_v, new_comb)["net_payout"])
        LadderManager.save_step(
            challenge_id=chal_id,
            step_number=step_num,
            wager=round(wager_v, 2),
            combined_odds=new_comb,
            potential_payout=round(new_payout, 2),
            legs=legs,
            status=str(step_rec.get("status") or "PENDING"),
            start_time=earliest_dt.isoformat(),
        )
        return {"status": "monitored", "combined_odds": new_comb, "locked": is_locked}

    @classmethod

    def run_ladder_cycle(cls) -> None:

        """Periodic background cycle for all active users across both ladder types."""

        users = get_all_active_users()
        now_et = datetime.now(ZoneInfo("America/New_York"))
        today_str = now_et.strftime("%Y-%m-%d")

        # Periodic housekeeping (every 10 min): auto-expire past-kickoff PENDING sports_daily_singles
        _now_ep = time.time()
        if (_now_ep - getattr(cls, "_last_singles_expiry_ts", 0.0)) >= 600.0:
            cls._last_singles_expiry_ts = _now_ep
            try:
                import sqlite3 as _sq_exp
                from backend.sports_engine.ladder_manager import LADDER_DB_PATH as _LDB
                with _sq_exp.connect(_LDB, timeout=10.0) as _ec:
                    _ec.execute(
                        "UPDATE sports_daily_singles SET status = 'EXPIRED' "
                        "WHERE status = 'PENDING' AND start_time IS NOT NULL AND start_time < ?",
                        (now_et.isoformat(),),
                    )
                    _ec.commit()
            except Exception as _exp_err:
                logger.debug(f"[LadderExecutor] Stale singles expiry sweep skipped: {_exp_err}")

        for u in users:

            uid = u.get("id")

            if not uid:

                continue

            for l_type in ("STANDARD", "SPEEDRUN_3H", "COMPOUNDER_100"):

                try:

                    challenge = LadderManager.get_active_challenge(uid, ladder_type=l_type)

                    if not challenge:

                        continue

                    # 0. Automated 7:30 AM ET Morning Placeholder Filler (runs once daily per user)
                    fill_key = f"{uid}:{l_type}"
                    if (
                        l_type == "STANDARD"
                        and (now_et.hour > 7 or (now_et.hour == 7 and now_et.minute >= 30))
                        and cls._last_placeholder_fill_date.get(fill_key) != today_str
                    ):
                        cls._last_placeholder_fill_date[fill_key] = today_str
                        try:
                            from backend.sports_engine.morning_placeholder_filler import fill_todays_placeholders
                            _fill_res = fill_todays_placeholders(user_id=uid, ladder_type=l_type)
                            if _fill_res.get("filled"):
                                logger.info(f"[LadderExecutor] Morning Placeholder Filler staged {len(_fill_res['filled'])} step(s) for user {uid}: {_fill_res['filled']}")
                        except Exception as _pf_err:
                            logger.warning(f"[LadderExecutor] Morning Placeholder Filler error for user {uid}: {_pf_err}")

                    # 1. Always settle existing active step if trades finished (even if paused or hidden)

                    cls.check_and_settle_ladder(uid, challenge_id=challenge["challenge_id"], ladder_type=l_type)

                    # STRICT HIDDEN-TAB GUARD: If tab is hidden, skip pre-staging, T-15 re-vet, and all new deployments
                    try:
                        _tab_is_visible = LadderManager.is_ladder_visible(l_type, user_id=uid)
                    except Exception:
                        _tab_is_visible = True
                    if not _tab_is_visible:
                        continue

                    # 1b. Always keep current/upcoming PENDING steps vetted & populated (even while paused)
                    #     and run automatic T-15 min pre-kickoff verify/re-vet/update before earliest start time.
                    try:
                        challenge = LadderManager.get_challenge(challenge["challenge_id"]) or challenge
                        cls.ensure_upcoming_steps_populated(uid, challenge["challenge_id"], l_type, force=False)
                        _cur_n = int(challenge.get("current_step") or 1)
                        _steps_now = LadderManager.get_ladder_steps(challenge["challenge_id"])
                        _cur_rec = next((s for s in _steps_now if int(s["step_number"]) == _cur_n), None)
                        if _cur_rec and str(_cur_rec.get("status") or "").upper() in ("PENDING", "STAGED") and not _cur_rec.get("executed_order_id"):
                            cls.monitor_and_refresh_pending_step(uid, challenge, _cur_rec, l_type)
                            cls.revet_pending_step_at_t15(uid, challenge, _cur_rec, l_type)
                    except Exception as _rv_err:
                        logger.debug(f"[LadderExecutor] Pre-stage/T-15 re-vet check warning ({l_type}): {_rv_err}")

                    # STRICT OFF GUARD: If user turned ladder OFF, skip new deployments!

                    is_enabled = int(challenge.get("is_enabled", 1))

                    chal_status = str(challenge.get("status", "")).upper()

                    if is_enabled == 0 or chal_status == "PAUSED":

                        continue

                    # Re-verify challenge after settlement/re-vet check in case status changed

                    challenge = LadderManager.get_challenge(challenge["challenge_id"])

                    if not challenge or int(challenge.get("is_enabled", 1)) == 0 or str(challenge.get("status", "")).upper() == "PAUSED":

                        continue

                    # 2. Autonomous deployment loop for PENDING steps when auto_rollover is enabled

                    if (

                        challenge.get("status") in ("ACTIVE", "WON_STEP")

                        and bool(challenge.get("auto_rollover", 1))

                    ):

                        current_step_num = int(challenge.get("current_step") or 1)

                        _r90_steps_c = int(LadderPicker.get_rollover_90_custom_config(user_id=uid).get("target_steps") or 15)
                        _std_steps_c = max(5, min(10, int(LadderPicker.get_standard_custom_config().get("target_steps") or 10)))
                        max_steps_cycle = _r90_steps_c if l_type == "COMPOUNDER_100" else (5 if l_type == "SPEEDRUN_3H" else _std_steps_c)
                        if 1 <= current_step_num <= max_steps_cycle:
                            steps = LadderManager.get_ladder_steps(challenge["challenge_id"])

                            current_step_rec = next(

                                (s for s in steps if s["step_number"] == current_step_num),

                                None,

                            )

                            # Only deploy if step is strictly PENDING and has no executed_order_id!

                            if current_step_rec and current_step_rec.get("status") in ("PENDING", "STAGED") and not current_step_rec.get("executed_order_id"):

                                # Safety Check: deploy within 14 minutes BEFORE earliest leg start time (right AFTER T-15 min re-vet finishes!);
                                # NEVER deploy if game has already started (past kickoff)!

                                st_dt = cls._earliest_step_start_et(current_step_rec)

                                should_deploy = True

                                if st_dt:

                                    try:

                                        now_dt = datetime.now(ZoneInfo("America/New_York"))

                                        sec_until_kick = (st_dt - now_dt).total_seconds()
                                        if sec_until_kick > 840 or sec_until_kick < -60:
                                            should_deploy = False

                                    except Exception:

                                        pass



                                if should_deploy:

                                    staged_legs = current_step_rec.get("legs")

                                    res = cls.execute_step(

                                        challenge_id=challenge["challenge_id"],

                                        step_number=current_step_num,

                                        user_id=uid,

                                        explicit_legs=staged_legs,

                                        auto_mode=True,

                                    )

                                    if res.get("status") == "ok":

                                        logger.info(

                                            f"[LadderExecutor] Autonomous deployment ({l_type}) succeeded for user {uid} Step {current_step_num}"

                                        )

                                    else:

                                        logger.debug(

                                            f"[LadderExecutor] Autonomous deployment ({l_type}) deferred for user {uid} Step {current_step_num}: {res.get('message')}"

                                        )

                            elif not current_step_rec and challenge.get("status") in ("ACTIVE", "WON_STEP"):
                                # Autonomous Step Recovery: Automatically attempt to generate/execute missing step
                                try:
                                    logger.info(
                                        f"[LadderExecutor] Auto-recovering missing Step {current_step_num} for challenge {challenge['challenge_id']} (User {uid})"
                                    )
                                    res = cls.execute_step(
                                        challenge_id=challenge["challenge_id"],
                                        step_number=current_step_num,
                                        user_id=uid,
                                        auto_mode=True,
                                    )
                                    if res.get("status") == "ok":
                                        logger.info(
                                            f"[LadderExecutor] Autonomous recovery succeeded for user {uid} Step {current_step_num}"
                                        )
                                    else:
                                        logger.debug(
                                            f"[LadderExecutor] Autonomous recovery deferred for user {uid} Step {current_step_num}: {res.get('message')}"
                                        )
                                except Exception as rec_err:
                                    logger.debug(f"[LadderExecutor] Missing step recovery failed for Step {current_step_num}: {rec_err}")

                            elif current_step_rec and challenge.get("status") == "WON_STEP":
                                # Self-healing recovery: challenge is WON_STEP and auto_rollover is True,
                                # but current step record is already settled/won and next step has not been created or executed yet.
                                has_active_subsequent = any(
                                    s.get("step_number") > current_step_num and (s.get("status") in ("ACTIVE", "PENDING", "STAGED") or s.get("executed_order_id"))
                                    for s in steps
                                )
                                if not has_active_subsequent and current_step_num < max_steps_cycle:
                                    next_step_target = current_step_num + 1
                                    try:
                                        logger.info(
                                            f"[LadderExecutor] Self-healing rollover: Challenge {challenge['challenge_id']} is WON_STEP with auto_rollover=True but lacks active Step {next_step_target}. Resuming rollover automatically."
                                        )
                                        res = cls.execute_step(
                                            challenge_id=challenge["challenge_id"],
                                            step_number=next_step_target,
                                            user_id=uid,
                                            auto_mode=True,
                                        )
                                        if res.get("status") == "ok":
                                            logger.info(
                                                f"[LadderExecutor] Self-healing rollover deployment succeeded for user {uid} Step {next_step_target}"
                                            )
                                        else:
                                            logger.debug(
                                                f"[LadderExecutor] Self-healing rollover deferred for user {uid} Step {next_step_target}: {res.get('message')}"
                                            )
                                    except Exception as self_heal_err:
                                        logger.debug(f"[LadderExecutor] Self-healing rollover failed for Step {next_step_target}: {self_heal_err}")

                except Exception as e:

                    logger.debug(f"[LadderExecutor] Cycle error for user {uid} ({l_type}): {e}")

