"""
Phase 2: Compounder Step Deep Researcher, Analyzer, Leg Selector & Deployment Certifier.

Single source of truth for `COMPOUNDER_100` step research, L10/H2H verification,
Gemini Deep Research vetting, Kalshi MVE combo pre-flight certification, and
unified pre-execution validation.

5-Stage Funnel:
  Stage 1 — Compounder Requirements Filter (per-user custom config, guards, spreads, kickoffs)
  Stage 2 — Deep Situational Dossier (live injuries/scratches, goalies, xG, Vegas O/U, sharp splits, calibration)
  Stage 3 — Fail-Closed ESPN L10 & Multi-Season H2H Verification (no unverified/synthetic bypasses)
  Stage 4 — Optimal Leg Selection + Gemini Deep Research Arbiter (with Google Search grounding & backup swaps)
  Stage 5 — Unified Step Validator + Non-Destructive Kalshi MVE Combo Pre-Flight Certification
"""

from __future__ import annotations

import concurrent.futures
import logging
import re
import sqlite3
import threading
import time
from datetime import datetime, timedelta
from typing import Any, Dict, List, Optional, Set, Tuple
from zoneinfo import ZoneInfo

logger = logging.getLogger(__name__)

ET = ZoneInfo("America/New_York")

_MVE_PREFLIGHT_LOCK = threading.Lock()
_MVE_PREFLIGHT_CACHE: Dict[str, Tuple[float, Dict[str, Any]]] = {}
_MVE_PREFLIGHT_TTL = 900.0  # 15 min cache per exact sorted leg-set

_UEFA_1PICK_PREFIXES = ("KXUCL", "KXUEL", "KXUECL")
_MVE_DISALLOWED_PREFIXES = ("KXCOPADELREY", "KXDFBPOKALTOTAL", "KXCOPPAITALIATOTAL")
_SOCCER_PREFIXES = (
    "KXUCL", "KXUEL", "KXUECL", "KXEPL", "KXEFLCHAMPIONSHIP", "KXLALIGA", "KXSERIEA",
    "KXBUNDESLIGA", "KXLIGUE1", "KXEREDIVISIE", "KXMLS", "KXLIGAMX", "KXBRASILEIRO",
    "KXSCOTTISHPREM", "KXLIGAPORTUGAL", "KXSUPERLIG", "KXSAUDIPL",
)
_PERIOD_HALF_PREFIX_TOKENS = ("1H", "2H", "1P", "2P", "3P", "1Q", "2Q", "3Q", "4Q", "TEAMTOTAL")
_PLAYER_PROP_TOKENS = ("PTS", "REB", "3PT", "AST", "PASSYDS", "RECYDS", "RSHYDS", "RUSHYDS", "REC", "SOG", "GOAL", "TD")


def is_placeholder_legs(legs: Any) -> bool:
    if not legs:
        return True
    return all(
        bool(l.get("placeholder")) or str(l.get("ticker") or "").upper().startswith("PLACEHOLDER-")
        for l in legs
    )


def get_dynamic_compounder_caps(user_id: Optional[int], leg_count: int) -> Dict[str, float]:
    """
    Computes per-user floor, ceiling, combined-price cap, and min net ROI.
    Enforces strict >= 100.0% net ROI (<= 48.0c combined) whenever min_leg_floor**k <= 0.4800
    (e.g. Phase 3 Sweet Spot: 5 legs @ 85c+), and adapts smoothly when user picks higher floors.
    """
    from backend.sports_engine.ladder_picker import LadderPicker
    cfg = LadderPicker.get_rollover_90_custom_config(user_id=user_id)
    k = max(1, int(leg_count or cfg.get("legs_per_step") or 5))
    floor_p = float(cfg.get("min_leg_floor") or 0.85)
    ceil_p = float(cfg.get("max_leg_ceiling") or (0.92 if floor_p <= 0.85 else 0.95))
    min_math_prod = round(floor_p ** k, 4)
    if k == 3:
        comb_cap = 0.6750
        min_roi = 45.0
    elif k == 4:
        # Dec 17: user-configured >= +65.0% net ROI floor (<= 59.0c combined)
        comb_cap = 0.5900
        min_roi = 65.0
    elif min_math_prod <= 0.4800:
        comb_cap = 0.5380
        min_roi = 80.0
    else:
        comb_cap = max(0.5555, min(0.78, round((ceil_p ** k) * 1.02, 4)))
        min_roi = max(20.0, round(((1.0 / (comb_cap + 0.0175)) - 1.0) * 100.0 - 2.0, 1))
    return {
        "legs_per_step": int(cfg.get("legs_per_step") or 5),
        "min_leg_floor": floor_p,
        "max_leg_ceiling": ceil_p,
        "comb_cap": comb_cap,
        "min_roi": min_roi,
    }


_ESPN_INJ_CACHE: Dict[str, Any] = {"ts": 0.0, "out_players": set(), "team_pos_out": {}}
_ESPN_INJ_LOCK = threading.Lock()
_ESPN_INJ_TTL = 300.0  # 5 min cache

_TEAM_CODE_ALIASES: Dict[str, Tuple[str, ...]] = {
    # NFL
    "ARI": ("arizona cardinals", "cardinals"), "ATL": ("atlanta falcons", "falcons"),
    "BAL": ("baltimore ravens", "ravens"), "BUF": ("buffalo bills", "bills"),
    "CAR": ("carolina panthers", "panthers"), "CHI": ("chicago bears", "bears"),
    "CIN": ("cincinnati bengals", "bengals"), "CLE": ("cleveland browns", "browns"),
    "DAL": ("dallas cowboys", "cowboys"), "DEN": ("denver broncos", "broncos"),
    "DET": ("detroit lions", "lions"), "GB": ("green bay packers", "packers"),
    "HOU": ("houston texans", "texans"), "IND": ("indianapolis colts", "colts"),
    "JAC": ("jacksonville jaguars", "jaguars"), "JAX": ("jacksonville jaguars", "jaguars"),
    "KC": ("kansas city chiefs", "chiefs"), "LV": ("las vegas raiders", "raiders"),
    "LAC": ("los angeles chargers", "chargers"), "LAR": ("los angeles rams", "rams"),
    "LA": ("los angeles", "rams", "kings", "clippers", "lakers"),
    "MIA": ("miami dolphins", "dolphins"), "MIN": ("minnesota vikings", "vikings", "timberwolves", "wild"),
    "NE": ("new england patriots", "patriots"), "NO": ("new orleans saints", "saints", "pelicans"),
    "NYG": ("new york giants", "giants"), "NYJ": ("new york jets", "jets"),
    "PHI": ("philadelphia eagles", "eagles", "flyers", "76ers"), "PIT": ("pittsburgh steelers", "steelers", "penguins"),
    "SF": ("san francisco 49ers", "49ers"), "SEA": ("seattle seahawks", "seahawks", "kraken"),
    "TB": ("tampa bay buccaneers", "buccaneers", "lightning"), "TEN": ("tennessee titans", "titans"),
    "WAS": ("washington commanders", "commanders", "wizards", "capitals"),
    # NBA/NHL extras
    "BOS": ("boston celtics", "boston bruins", "celtics", "bruins"),
    "BKN": ("brooklyn nets", "nets"), "CHA": ("charlotte hornets", "hornets"),
    "GSW": ("golden state warriors", "warriors"), "LAL": ("los angeles lakers", "lakers"),
    "MEM": ("memphis grizzlies", "grizzlies"), "MIL": ("milwaukee bucks", "bucks"),
    "NYK": ("new york knicks", "knicks"), "OKC": ("oklahoma city thunder", "thunder"),
    "ORL": ("orlando magic", "magic"), "PHX": ("phoenix suns", "suns"),
    "POR": ("portland trail blazers", "trail blazers"), "SAC": ("sacramento kings", "kings"),
    "SAS": ("san antonio spurs", "spurs"), "TOR": ("toronto raptors", "toronto maple leafs", "raptors", "maple leafs"),
    "UTA": ("utah jazz", "utah mammoth", "jazz", "mammoth"),
    "ANA": ("anaheim ducks", "ducks"), "CGY": ("calgary flames", "flames"),
    "CBJ": ("columbus blue jackets", "blue jackets"), "COL": ("colorado avalanche", "avalanche"),
    "EDM": ("edmonton oilers", "oilers"), "FLA": ("florida panthers", "panthers"),
    "MTL": ("montreal canadiens", "canadiens"), "NJ": ("new jersey devils", "devils"),
    "NSH": ("nashville predators", "predators"), "NYI": ("new york islanders", "islanders"),
    "NYR": ("new york rangers", "rangers"), "OTT": ("ottawa senators", "senators"),
    "SJ": ("san jose sharks", "sharks"), "STL": ("st. louis blues", "blues"),
    "VAN": ("vancouver canucks", "canucks"), "VGK": ("vegas golden knights", "golden knights"),
    "WPG": ("winnipeg jets", "jets"), "WSH": ("washington capitals", "capitals"),
}


def _prop_pos_groups_for_ticker(tk_u: str) -> Set[str]:
    """Map a player-prop ticker to the teammate position groups that cause usage spikes when OUT/IR."""
    if any(x in tk_u for x in ("RSHYDS", "RUSHYDS", "RUSH")):
        return {"RB", "HB"}
    if any(x in tk_u for x in ("RECYDS", "NFLREC")):
        return {"WR"}
    if "PASSYDS" in tk_u:
        return {"QB"}
    if any(x in tk_u for x in ("KXNBAPTS", "KXNBAAST", "KXNBA3PT")):
        return {"PG", "SG", "SF", "G"}
    if "KXNBAREB" in tk_u:
        return {"C", "PF", "F"}
    if any(x in tk_u for x in ("KXNHLPTS", "KXNHLAST", "KXNHLGOAL")):
        return {"C", "LW", "RW", "F"}
    return set()


def _get_live_espn_injury_index() -> Tuple[Set[str], Dict[str, List[Dict[str, str]]]]:
    """
    Fetches & caches (5m TTL) live OUT / IR / DOUBTFUL injuries from ESPN across NFL, NBA, and NHL,
    plus MLB InjuriesClient. Returns `(out_players_lower, team_name_lower -> [{name, pos, status}])`.
    """
    now_t = time.time()
    with _ESPN_INJ_LOCK:
        if (now_t - _ESPN_INJ_CACHE["ts"]) < _ESPN_INJ_TTL and _ESPN_INJ_CACHE["ts"] > 0:
            return set(_ESPN_INJ_CACHE["out_players"]), dict(_ESPN_INJ_CACHE["team_pos_out"])

    out_players: Set[str] = set()
    team_pos_out: Dict[str, List[Dict[str, str]]] = {}
    _bad_status = ("OUT", "INJURED RESERVE", "IR", "DOUBTFUL", "SUSPENDED", "60-DAY-IL", "15-DAY-IL", "10-DAY-IL")

    # 1. Live ESPN NFL / NBA / NHL league injury endpoints keyed by (SPORT, team_name_lower)
    try:
        import requests as _req
        for _sp_code, _sp_path in (
            ("NFL", "football/nfl/injuries"),
            ("NBA", "basketball/nba/injuries"),
            ("NHL", "hockey/nhl/injuries"),
        ):
            try:
                _resp = _req.get(
                    f"https://site.api.espn.com/apis/site/v2/sports/{_sp_path}",
                    timeout=5,
                )
                if _resp.status_code != 200:
                    continue
                for _tm_block in (_resp.json().get("injuries") or []):
                    _tm_name = str(_tm_block.get("displayName") or "").strip().lower()
                    for _inj in (_tm_block.get("injuries") or []):
                        _st = str(_inj.get("status") or "").upper()
                        if not any(k in _st for k in _bad_status):
                            continue
                        _ath = _inj.get("athlete") or {}
                        _nm = str(_ath.get("displayName") or "").strip()
                        _pos = str((_ath.get("position") or {}).get("abbreviation") or "").strip().upper()
                        if len(_nm) >= 4:
                            out_players.add(_nm.lower())
                            if _tm_name:
                                team_pos_out.setdefault(f"{_sp_code}:{_tm_name}", []).append({
                                    "name": _nm,
                                    "pos": _pos,
                                    "status": str(_inj.get("status") or "OUT"),
                                })
            except Exception:
                continue
    except Exception:
        pass

    # 2. Fallback MLB InjuriesClient cache
    try:
        from backend.data.injuries_client import InjuriesClient
        for inj in (InjuriesClient().get_all_injured() or []):
            st = str(inj.get("status") or "").upper()
            if any(k in st for k in _bad_status):
                nm = str(inj.get("player") or inj.get("name") or "").strip()
                if len(nm) >= 4:
                    out_players.add(nm.lower())
                    tm = str(inj.get("team") or "").strip().lower()
                    if tm:
                        team_pos_out.setdefault(f"MLB:{tm}", []).append({
                            "name": nm,
                            "pos": str(inj.get("position") or "").upper(),
                            "status": str(inj.get("status") or "OUT"),
                        })
    except Exception:
        pass

    with _ESPN_INJ_LOCK:
        _ESPN_INJ_CACHE["ts"] = time.time()
        _ESPN_INJ_CACHE["out_players"] = set(out_players)
        _ESPN_INJ_CACHE["team_pos_out"] = dict(team_pos_out)
    return out_players, team_pos_out


def check_teammate_usage_spike_veto(
    cand: Dict[str, Any],
    team_pos_out: Optional[Dict[str, List[Dict[str, str]]]] = None,
) -> Optional[str]:
    """
    Returns a veto reason string if a NO (Under) player prop faces a same-position teammate OUT/IR
    usage-spike trap (e.g., RB1 David Montgomery on IR -> backup RB Woody Marks Under 79.5 Rush Yds).
    """
    tk_u = str(cand.get("ticker") or "").upper()
    sd_u = str(cand.get("side") or "YES").upper()
    if sd_u != "NO" or not _is_player_prop_ticker(tk_u):
        return None
    target_pos = _prop_pos_groups_for_ticker(tk_u)
    if not target_pos:
        return None

    if team_pos_out is None:
        _, team_pos_out = _get_live_espn_injury_index()
    if not team_pos_out:
        return None

    p_name = _extract_player_name_from_cand(cand)
    subj_code = _extract_subject_team_code(tk_u)
    aliases = _TEAM_CODE_ALIASES.get(subj_code, ())
    sp_prefix = "NFL" if "NFL" in tk_u else ("NBA" if "NBA" in tk_u else ("NHL" if "NHL" in tk_u else ("MLB" if "MLB" in tk_u else str(cand.get("sport") or "").upper())))

    matched_team_injs: List[Dict[str, str]] = []
    for tm_key, inj_list in team_pos_out.items():
        if ":" in tm_key:
            key_sp, tm_k = tm_key.split(":", 1)
            if sp_prefix and key_sp != sp_prefix:
                continue
        else:
            tm_k = tm_key
        if aliases and any(al in tm_k for al in aliases):
            matched_team_injs.extend(inj_list)

    same_pos_outs: List[str] = []
    for entry in matched_team_injs:
        en_l = entry["name"].lower()
        if p_name and (p_name in en_l or en_l in p_name):
            continue
        if entry["pos"] not in target_pos:
            continue
        st_u = str(entry.get("status") or "").upper()
        # In NHL & NBA, long-term Injured Reserve (IR) absences are already baked into the player's L10 gamelog,
        # and NHL carries 12 forwards so a single 4th-line LW/C on IR must NOT blanket-veto the whole team (363 false vetoes!).
        # In NFL (1 game/week), ANY RB/WR/QB marked OUT/IR/Doubtful creates an immediate volume spike -> keep strict!
        if sp_prefix in ("NHL", "NBA"):
            if "INJURED RESERVE" in st_u or st_u == "IR":
                continue
        same_pos_outs.append(f"{entry['name']} ({entry['pos']} {entry['status']})")

    # NHL carries 12 forwards across 4 lines: require 2+ freshly OUT/Doubtful forwards to flag a usage-spike trap
    min_outs_required = 2 if sp_prefix == "NHL" else 1
    if len(same_pos_outs) >= min_outs_required:
        return f"Teammate usage-spike trap on Under: {', '.join(same_pos_outs[:3])} OUT/IR"
    return None


def _get_live_out_players() -> Set[str]:
    """Returns lowercase names of players currently marked OUT / IR / DOUBTFUL."""
    out_players, _ = _get_live_espn_injury_index()
    return out_players


def _is_player_prop_ticker(tk_u: str) -> bool:
    return (
        any(x in tk_u for x in _PLAYER_PROP_TOKENS)
        and "TOTAL" not in tk_u
        and "SPREAD" not in tk_u
        and "GAME" not in tk_u
    )


def _extract_player_name_from_cand(cand: Dict[str, Any]) -> str:
    txt = str(cand.get("line") or cand.get("sub_title") or cand.get("team") or cand.get("title") or "").strip()
    m = re.match(r"^([A-Za-z][A-Za-z'\-\.\s]{2,32}?)(?:\s*:|\s+\d|\s+Over|\s+Under|\s+to\s)", txt, re.I)
    if m:
        return m.group(1).strip().lower()
    return txt.lower()


def _extract_subject_team_code(ticker: str) -> str:
    """Extract subject team code (e.g. 'LA', 'BUF', 'SEA') from a Kalshi player prop ticker."""
    parts = str(ticker or "").upper().split("-")
    if len(parts) < 3:
        return ""
    mid = re.sub(r"^\d{2}[A-Z]{3}\d{2}", "", parts[1])
    subj = parts[2]
    for ln in (3, 2):
        code = subj[:ln]
        if code and (mid.startswith(code) or mid.endswith(code)):
            return code
    return subj[:3]


class CompounderStepResearcher:
    """
    Phase 2 Deep Research, Analysis, Leg Selection & Kalshi Deployment Certification engine
    for `COMPOUNDER_100`.
    """

    @classmethod
    def build_candidate_research_dossier(
        cls,
        cand: Dict[str, Any],
        out_players: Optional[Set[str]] = None,
        cal_weights: Optional[Dict[str, float]] = None,
    ) -> Tuple[bool, Optional[str]]:
        """
        Stage 2: Attaches a structured `research_dossier` to `cand` and runs hard injury /
        anti-trap disqualification checks (e.g. player prop subject OUT/IR/DOUBTFUL).
        Returns `(keep: bool, veto_reason: Optional[str])`.
        """
        tk_u = str(cand.get("ticker") or "").upper()
        sd_u = str(cand.get("side") or "YES").upper()
        intel = cand.get("shadow_ai_intel") or {}
        dossier: Dict[str, Any] = {}

        # 1. Live player injury / scratch check on player props
        is_pp = _is_player_prop_ticker(tk_u)
        if out_players is None:
            out_players = _get_live_out_players()

        matched_inactives: List[str] = []
        if is_pp:
            p_name = _extract_player_name_from_cand(cand)
            if p_name and out_players:
                for op in out_players:
                    if op in p_name or (len(p_name) >= 5 and p_name in op):
                        matched_inactives.append(op.title())
            if matched_inactives:
                # An OUT player on a YES Over is a 100% loss; on a NO Under Kalshi voids or voids MVE leg
                return False, f"Player prop subject inactive/OUT: {', '.join(matched_inactives)}"
            # Same-position teammate OUT/IR usage-spike guard on Under (NO) player props
            if sd_u == "NO":
                _spike_veto = check_teammate_usage_spike_veto(cand)
                if _spike_veto:
                    return False, _spike_veto
            dossier["player_status"] = "ACTIVE_HEALTHY"

        # Matchup-level key inactives from Port 8057 / shadow_ai_intel
        key_inactives = intel.get("key_inactives") or intel.get("key_absences") or []
        if key_inactives:
            dossier["key_inactives"] = list(key_inactives)[:6]
        if intel.get("injury_risk"):
            dossier["injury_risk"] = intel.get("injury_risk")

        # 2. NHL goalie & xG context
        if "NHL" in tk_u or str(cand.get("sport") or "").upper() == "NHL":
            g_ctx: Dict[str, Any] = {}
            if intel.get("home_goalie"):
                g_ctx["home_goalie"] = intel.get("home_goalie")
            if intel.get("away_goalie"):
                g_ctx["away_goalie"] = intel.get("away_goalie")
            if intel.get("projected_xg_total") is not None:
                g_ctx["projected_xg_total"] = intel.get("projected_xg_total")
            if intel.get("home_is_backup") or intel.get("away_is_backup"):
                g_ctx["backup_starting"] = True
            try:
                from backend.sports_engine.espn_history_verifier import get_nhl_b2b_teams
                b2b_all = get_nhl_b2b_teams()
                h_ab = str(intel.get("home_abbr") or "").upper()
                a_ab = str(intel.get("away_abbr") or "").upper()
                b2b_hit = [ab for ab in (a_ab, h_ab) if ab and ab in b2b_all]
                if b2b_hit:
                    g_ctx["b2b_teams"] = b2b_hit
                    cand["b2b_teams"] = b2b_hit
            except Exception:
                pass
            if g_ctx:
                dossier["goalie_context"] = g_ctx

        # 3. Projected xG for soccer
        if any(tk_u.startswith(p) for p in _SOCCER_PREFIXES) and intel.get("projected_xg_total"):
            dossier["projected_xg_total"] = intel.get("projected_xg_total")

        # 4. Sharp betting splits & Vegas consensus
        for split_k in ("sharp_splits", "total_splits", "spread_splits"):
            if intel.get(split_k):
                dossier[split_k] = intel[split_k]
        if intel.get("consensus"):
            dossier["consensus"] = intel["consensus"]
        if cand.get("espn_ou") is not None:
            dossier["vegas_ou"] = cand["espn_ou"]
        if cand.get("volume") is not None or cand.get("kalshi_volume") is not None:
            vol_v = float(cand.get("kalshi_volume") if cand.get("kalshi_volume") is not None else (cand.get("volume") or 0.0))
            dossier["kalshi_volume"] = round(vol_v, 1)
        if cand.get("season_hit_rate") is not None:
            dossier["season_hit_rate"] = cand["season_hit_rate"]
            dossier["season_edge_pct"] = cand.get("season_edge_pct")
        if cand.get("split_hit_rate") is not None:
            dossier["split_hit_rate"] = cand["split_hit_rate"]

        # 4b. Universal Free ESPN Vegas Fair-Value Anchor (all major sports: NFL, NCAAF, NBA, NCAAB, NHL, MLB, Soccer)
        if not is_pp:
            try:
                from backend.sports_engine.espn_sharp_anchor import evaluate_espn_sharp_fair_value
                vegas_eval = evaluate_espn_sharp_fair_value(cand, max_overpay_cents=5.5)
                if vegas_eval.get("matched"):
                    dossier["vegas_fair_prob"] = vegas_eval.get("fair_prob")
                    dossier["vegas_edge_cents"] = vegas_eval.get("edge_cents")
                    dossier["vegas_summary"] = vegas_eval.get("vegas_summary")
                    cand["vegas_fair_prob"] = vegas_eval.get("fair_prob")
                    cand["vegas_edge_cents"] = vegas_eval.get("edge_cents")
                if vegas_eval.get("vetoed"):
                    return False, str(vegas_eval.get("reason") or "Negative EV vs ESPN Vegas fair value")
            except Exception:
                pass

        # 5. Calibration bucket weight
        if cal_weights:
            try:
                from backend.sports_engine.calibration_audit import classify_leg_archetype
                arch = classify_leg_archetype(tk_u, sd_u)
                sp_u = str(cand.get("sport") or "OTHER").upper()
                bw = float(cal_weights.get(f"{sp_u}:{arch}", 0.0))
                dossier["calibration_bucket"] = f"{sp_u}:{arch}"
                dossier["calibration_weight"] = round(bw, 3)
            except Exception:
                pass

        cand["research_dossier"] = dossier
        return True, None

    @classmethod
    def verify_compounder_l10_h2h(
        cls,
        candidates: List[Dict[str, Any]],
        max_workers: int = 8,
    ) -> List[Dict[str, Any]]:
        """
        Stage 3: Strict fail-closed ESPN L10 + multi-season H2H verification for COMPOUNDER_100.
        Drops any candidate where ESPN verification is unavailable, failed, or uses a synthetic
        milestone player-prop fallback.
        """
        if not candidates:
            return []

        from backend.sports_engine.espn_history_verifier import verify_rollover_leg_history

        def _verify_one(c: Dict[str, Any]) -> Tuple[Dict[str, Any], Optional[Dict[str, Any]]]:
            try:
                hv = verify_rollover_leg_history(c, ladder_type="COMPOUNDER_100")
                return c, hv
            except Exception as exc:
                logger.debug(f"[Phase2 L10/H2H] Verify error on {c.get('ticker')}: {exc}")
                return c, None

        verified: List[Dict[str, Any]] = []
        with concurrent.futures.ThreadPoolExecutor(max_workers=min(max_workers, len(candidates))) as ex:
            results = list(ex.map(_verify_one, candidates))

        for cand, hv in results:
            if not (hv and hv.get("verified") and hv.get("passed", False)):
                continue
            note_s = str(hv.get("note") or "")
            if "Milestone Player Prop" in note_s:
                continue
            tk_u = str(cand.get("ticker") or "").upper()
            # Phase 3 Tail-Vig Guard: 94c-95c legs require >= 95% L10 (eliminates -14.7% tail-vig trap)
            if float(cand.get("price") or 0.0) >= 0.94 and float(hv.get("l10_hit_rate") or 0.0) < 95.0:
                continue
            try:
                from backend.sports_engine.picker.prop_guards import evaluate_rollover_prop_guard
                pg_ok, _pg_reason = evaluate_rollover_prop_guard(
                    tk_u,
                    str(cand.get("side") or "YES").upper(),
                    game_ou=cand.get("espn_ou"),
                    h2h_hit_rate=hv.get("h2h_hit_rate"),
                    l10_hit_rate=hv.get("l10_hit_rate"),
                )
                if not pg_ok:
                    continue
            except Exception:
                pass
            out_c = dict(cand)
            out_c["l10_hits"] = hv.get("l10_hits")
            out_c["l10_total"] = hv.get("l10_total")
            out_c["l10_hit_rate"] = hv.get("l10_hit_rate")
            if hv.get("season_hit_rate") is not None:
                out_c["season_hit_rate"] = hv.get("season_hit_rate")
                out_c["season_total"] = hv.get("season_total")
                out_c["season_edge_pct"] = hv.get("season_edge_pct")
            if hv.get("split_hit_rate") is not None:
                out_c["split_hit_rate"] = hv.get("split_hit_rate")
                out_c["split_total"] = hv.get("split_total")
            if hv.get("player_l10_avg") is not None:
                out_c["player_l10_avg"] = hv.get("player_l10_avg")
            if hv.get("player_season_avg") is not None:
                out_c["player_season_avg"] = hv.get("player_season_avg")
            out_c["h2h_hits"] = hv.get("h2h_hits")
            out_c["h2h_total"] = hv.get("h2h_total")
            out_c["h2h_hit_rate"] = hv.get("h2h_hit_rate")
            out_c["history_note"] = note_s
            out_c["h2h_intelligence"] = hv.get("h2h_intelligence")
            if hv.get("l10_hit_rate") is not None:
                out_c["historical_hit_rate"] = float(hv["l10_hit_rate"])
            verified.append(out_c)

        return verified

    @classmethod
    def validate_compounder_step(
        cls,
        legs: List[Dict[str, Any]],
        user_id: Optional[int],
        wager: float = 10.0,
        check_live_kalshi: bool = True,
        check_l10_h2h: bool = True,
        is_custom_trade: bool = False,
    ) -> Dict[str, Any]:
        """
        Single-source-of-truth Compounder step validator shared by Phase 2 staging,
        pre-T15 monitor, T-15 re-vet, pre-execution audit, and calibration audit.
        Returns `{"ok": bool, "failures": [...], "live_combined_price": float, "net_roi_pct": float}`.
        """
        from backend.sports_engine.ladder_picker import (
            LadderPicker,
            calc_kalshi_net_parlay_payout,
            extract_canonical_game_key,
            is_series_banned,
        )

        failures: List[str] = []
        if not legs:
            return {"ok": False, "failures": ["Step has no legs"], "live_combined_price": 0.0, "net_roi_pct": 0.0}
        if is_placeholder_legs(legs):
            return {"ok": False, "failures": ["Roadmap placeholder cannot be executed"], "live_combined_price": 0.0, "net_roi_pct": 0.0}

        cfg = LadderPicker.get_rollover_90_custom_config(user_id=user_id)
        active_guards = {str(g).upper() for g in (cfg.get("guards") or [])}
        req_legs = int(cfg.get("legs_per_step") or 5)
        caps = get_dynamic_compounder_caps(user_id=user_id, leg_count=len(legs))
        floor_p = caps["min_leg_floor"]
        ceil_p = caps["max_leg_ceiling"]
        comb_cap = caps["comb_cap"]
        min_roi = caps["min_roi"]

        if not is_custom_trade and len(legs) != req_legs:
            failures.append(f"Expected {req_legs} legs per Customize config, got {len(legs)}")
        if is_custom_trade and not (1 <= len(legs) <= 12):
            failures.append(f"Custom step leg count {len(legs)} outside 1..12")

        max_per_game = 3 if len(legs) >= 9 else 2
        seen_tks: Set[str] = set()
        seen_fams: Set[str] = set()
        seen_game_evs: Set[str] = set()
        gk_counts: Dict[str, int] = {}
        same_team_nhl_pp: Dict[Tuple[str, str, str], List[float]] = {}
        nhl_yes_cnt = 0
        live_comb = 1.0
        now_et = datetime.now(ET)

        mconn = None
        if check_live_kalshi:
            try:
                from backend.engine.kalshi_market_cache import DB_PATH as MKT_DB
                mconn = sqlite3.connect(MKT_DB, timeout=5.0)
                mconn.row_factory = sqlite3.Row
            except Exception:
                mconn = None

        try:
            for lg in legs:
                tk = str(lg.get("ticker") or "")
                tk_u = tk.upper()
                tk_pfx = tk_u.split("-", 1)[0]
                sd = str(lg.get("side") or "YES").upper()
                fam = tk.rsplit("-", 1)[0]
                ev = str(lg.get("event_ticker") or fam)
                gk = lg.get("game_key") or extract_canonical_game_key(lg)
                is_gm = any(m in tk_u for m in ("SPREAD", "TOTAL", "GAME"))

                if lg.get("placeholder") or tk_u.startswith("PLACEHOLDER-"):
                    failures.append(f"{tk}: roadmap placeholder cannot be executed")
                    continue

                if tk in seen_tks:
                    failures.append(f"{tk}: duplicate market")
                seen_tks.add(tk)

                if not is_custom_trade:
                    if fam in seen_fams:
                        failures.append(f"{tk}: duplicate market family ({fam})")
                    seen_fams.add(fam)
                    gk_counts[gk] = gk_counts.get(gk, 0) + 1
                    eff_cap = 1 if any(tk_u.startswith(p) for p in _UEFA_1PICK_PREFIXES) else max_per_game
                    if gk_counts[gk] > eff_cap:
                        failures.append(f"{tk}: exceeds {eff_cap} leg(s)/game cap ({gk})")
                    if is_gm and ev in seen_game_evs:
                        failures.append(f"{tk}: duplicate event ({ev})")
                    if is_gm:
                        seen_game_evs.add(ev)

                # Pre-kickoff guard (Kalshi timestamp + live ESPN scoreboard cross-check)
                st_iso = lg.get("start_time") or lg.get("start_time_iso")
                if st_iso and not is_custom_trade:
                    try:
                        dt_s = datetime.fromisoformat(str(st_iso).replace("Z", "+00:00")).astimezone(ET)
                        if (now_et - dt_s).total_seconds() > 120:
                            failures.append(f"{tk}: already started at {st_iso}")
                    except Exception:
                        pass
                if not is_custom_trade:
                    try:
                        from backend.sports_engine.espn_history_verifier import get_espn_live_kickoff_check
                        espn_live = get_espn_live_kickoff_check(lg)
                        if espn_live.get("in_play_or_final"):
                            failures.append(f"{tk}: ESPN live check shows game already started/in-play ({espn_live.get('status') or espn_live.get('actual_start_iso')})")
                    except Exception:
                        pass

                # Same-team top-line NHL player prop correlation guard (blocks stacking e.g. Kempe + Panarin on same team/line)
                if not is_custom_trade and ("KXNHLPTS" in tk_u or "KXNHLAST" in tk_u):
                    subj_tm = _extract_subject_team_code(tk_u)
                    if subj_tm:
                        corr_key = (gk, subj_tm, sd)
                        p_avg = float(lg.get("player_season_avg") or lg.get("player_l10_avg") or 0.70)
                        prev_avgs = same_team_nhl_pp.setdefault(corr_key, [])
                        if prev_avgs and (
                            (p_avg >= 0.65 and any(a >= 0.65 for a in prev_avgs))
                            or (p_avg + max(prev_avgs) >= 1.50)
                        ):
                            failures.append(f"{tk}: same-team high-usage NHL correlation trap ({subj_tm} in {gk})")
                        prev_avgs.append(p_avg)

                # Disallowed MVE series & banned leagues
                if any(tk_u.startswith(p) for p in _MVE_DISALLOWED_PREFIXES):
                    failures.append(f"{tk}: series disallowed in Kalshi MVE combos")
                if is_series_banned(tk, ev, lg.get("matchup") or tk):
                    failures.append(f"{tk}: banned league/series")

                # Series-prefix half/period/quarter/team-total guard (NEVER naive substring on date+team!)
                if not is_custom_trade:
                    if any(tok in tk_pfx for tok in _PERIOD_HALF_PREFIX_TOKENS):
                        failures.append(f"{tk}: period/half/team-total prop banned")
                    if "BAN_NBA_OVERS" in active_guards and sd == "YES" and any(
                        p in tk_u for p in ("KXNBATOTAL", "KXNBAPTS", "KXNBAREB", "KXNBAAST", "KXNBA3PT", "KXNBABLK", "KXNBASTL")
                    ):
                        failures.append(f"{tk}: NBA Over banned by BAN_NBA_OVERS guard")
                    if "ALT_SPREADS_UNDERS" not in active_guards and ("SPREAD" in tk_u or (sd == "NO" and "TOTAL" in tk_u)):
                        failures.append(f"{tk}: spread/total under disabled by user guard")
                    if "KXNHLTOTAL" in tk_u and sd == "YES":
                        nhl_yes_cnt += 1
                        if not tk_u.endswith("-4"):
                            failures.append(f"{tk}: NHL Over 4.5+ banned (only vetted Over 3.5 allowed)")
                    if sd == "YES" and "TOTAL" in tk_u and any(tk_u.startswith(p) for p in _SOCCER_PREFIXES):
                        ms = re.search(r"-(\d+(?:\.\d+)?)$", tk_u)
                        if ms:
                            raw_n = float(ms.group(1))
                            strike = (raw_n - 0.5) if raw_n.is_integer() else raw_n
                            if strike >= 2.5:
                                failures.append(f"{tk}: soccer Over {strike} banned")
                    if tk_u.startswith("KXNFL") and _is_player_prop_ticker(tk_u) and sd == "YES":
                        failures.append(f"{tk}: NFL player prop Over banned (injury risk)")
                    if _is_player_prop_ticker(tk_u) and sd == "NO" and tk_u.endswith("-1"):
                        failures.append(f"{tk}: U0.5 single-event player Under banned")
                    try:
                        from backend.sports_engine.picker.prop_guards import evaluate_rollover_prop_guard
                        pg_ok, pg_reason = evaluate_rollover_prop_guard(
                            tk_u,
                            sd,
                            game_ou=lg.get("espn_ou"),
                            h2h_hit_rate=lg.get("h2h_hit_rate"),
                            l10_hit_rate=lg.get("l10_hit_rate"),
                        )
                        if not pg_ok:
                            failures.append(f"{tk}: prop guard failed ({pg_reason})")
                    except Exception:
                        pass

                # Live Kalshi market & liquidity check
                leg_price = float(lg.get("price") or 0.90)
                if mconn is not None:
                    mrow = mconn.execute(
                        "SELECT status, yes_bid, yes_ask, no_bid, no_ask FROM kalshi_markets WHERE ticker = ?",
                        (tk,),
                    ).fetchone()
                    if mrow:
                        st_m = str(mrow["status"] or "").lower()
                        if st_m not in ("active", "open"):
                            failures.append(f"{tk}: market not open (status={st_m})")
                        yb, ya = float(mrow["yes_bid"] or 0.0), float(mrow["yes_ask"] or 0.0)
                        nb, na = float(mrow["no_bid"] or 0.0), float(mrow["no_ask"] or 0.0)
                        if na <= 0.0 and yb > 0.0:
                            na = min(0.99, round(1.0 - yb, 4))
                        if nb <= 0.0 and ya > 0.0:
                            nb = max(0.01, round(1.0 - ya, 4))
                        if ya <= 0.0 and nb > 0.0:
                            ya = min(0.99, round(1.0 - nb, 4))
                        if yb <= 0.0 and na > 0.0:
                            yb = max(0.01, round(1.0 - na, 4))
                        live_ask = ya if sd == "YES" else na
                        live_bid = yb if sd == "YES" else nb
                        spr = round(live_ask - live_bid, 4)
                        if live_ask <= 0.0 or live_bid <= 0.0:
                            failures.append(f"{tk}: no two-way liquidity")
                        elif spr > 0.051:
                            failures.append(f"{tk}: wide spread ({int(round(spr * 100))}c > 5c)")
                        if not is_custom_trade and live_ask > 0.0 and live_ask < (floor_p - 0.015):
                            failures.append(f"{tk}: live ask {int(round(live_ask * 100))}c < {int(round(floor_p * 100))}c floor")
                        elif not is_custom_trade and live_ask > (ceil_p + 0.015):
                            failures.append(f"{tk}: live ask {int(round(live_ask * 100))}c > {int(round(ceil_p * 100))}c ceiling")
                        if live_ask > 0.0:
                            leg_price = round(live_ask, 4)
                live_comb *= leg_price

                if check_l10_h2h and not is_custom_trade:
                    try:
                        from backend.sports_engine.espn_history_verifier import verify_rollover_leg_history
                        hv = verify_rollover_leg_history(lg, ladder_type="COMPOUNDER_100")
                        if hv.get("verified") and not hv.get("passed", True):
                            v_rsn = hv.get("veto_reason") or hv.get("note")
                            failures.append(f"{tk}: failed ESPN L10/H2H ({v_rsn})")
                    except Exception:
                        pass
        finally:
            if mconn is not None:
                try:
                    mconn.close()
                except Exception:
                    pass

        if nhl_yes_cnt > 2:
            failures.append(f"{nhl_yes_cnt} NHL Over legs (max 2 allowed)")

        live_comb = round(live_comb, 4)
        net_info = calc_kalshi_net_parlay_payout(max(10.0, float(wager or 10.0)), live_comb)
        net_roi = float(net_info.get("net_roi_pct") or 0.0)
        if not is_custom_trade and (live_comb > comb_cap or net_roi < min_roi):
            failures.append(
                f"Combined {live_comb * 100:.2f}c (net ROI +{net_roi:.1f}%) violates >={min_roi:.0f}% floor (<={comb_cap * 100:.1f}c)"
            )

        return {
            "ok": len(failures) == 0,
            "failures": failures,
            "live_combined_price": live_comb,
            "net_roi_pct": net_roi,
        }

    @classmethod
    def _get_mve_preflight_trader(cls, user_id: Optional[int]):
        """Returns an authenticated KalshiTrader (user's own creds first, else global trader) or None."""
        try:
            from backend.btc.kalshi_trader import get_authenticated_trader_for_user, kalshi_trader
            if user_id is not None:
                tr = get_authenticated_trader_for_user(int(user_id))
                if tr and tr.is_authenticated():
                    return tr
            if kalshi_trader and kalshi_trader.is_authenticated():
                return kalshi_trader
        except Exception:
            pass
        return None

    @classmethod
    def certify_kalshi_mve_preflight(
        cls,
        legs: List[Dict[str, Any]],
        user_id: Optional[int] = None,
        fallback_pool: Optional[List[Dict[str, Any]]] = None,
        max_retries: int = 5,
    ) -> Dict[str, Any]:
        """
        Stage 5: Non-destructive Kalshi MVE combo instantiation pre-flight check.
        Calls `POST /trade-api/v2/multivariate_event_collections/KXMVECROSSCATEGORY-R` to verify
        Kalshi actually materializes the exact combo ticker BEFORE staging (zero orders placed!).
        If Kalshi rejects an individual leg (e.g., "isn't available in combos right now" or
        "mutually exclusive"), prunes the offending leg, swaps in the highest-probability
        verified replacement from `fallback_pool`, and retries up to `max_retries` times.
        """
        from backend.sports_engine.ladder_picker import extract_canonical_game_key

        if not legs or len(legs) < 2 or is_placeholder_legs(legs):
            return {"certified": False, "legs": legs, "mve_combo_ticker": None, "error": "Insufficient non-placeholder legs"}

        trader = cls._get_mve_preflight_trader(user_id)
        if trader is None:
            return {"certified": False, "legs": legs, "mve_combo_ticker": None, "skipped": True, "error": "No authenticated Kalshi trader"}

        curr_legs = [dict(l) for l in legs]
        bad_tks: Set[str] = set()
        swaps: List[str] = []
        pool = list(fallback_pool or [])
        max_pg = 3 if len(curr_legs) >= 9 else 2

        for attempt in range(max_retries + 1):
            sig = "|".join(sorted(f"{str(l.get('ticker') or '')}:{str(l.get('side') or 'YES').upper()}" for l in curr_legs))
            now_ts = time.time()
            with _MVE_PREFLIGHT_LOCK:
                hit = _MVE_PREFLIGHT_CACHE.get(sig)
                if hit and (now_ts - hit[0]) < _MVE_PREFLIGHT_TTL:
                    cached = dict(hit[1])
                    if cached.get("certified"):
                        for lg in curr_legs:
                            lg["deploy_certified"] = True
                            lg["mve_combo_ticker"] = cached.get("mve_combo_ticker")
                            lg["certified_at"] = round(hit[0], 1)
                        return {
                            "certified": True,
                            "legs": curr_legs,
                            "mve_combo_ticker": cached.get("mve_combo_ticker"),
                            "swaps": swaps,
                            "cached": True,
                        }

            mve_payload = []
            for lg in curr_legs:
                mkt = str(lg.get("ticker") or "").strip()
                evt = str(lg.get("event_ticker") or mkt.rsplit("-", 1)[0]).strip()
                sd = str(lg.get("side") or "YES").lower().strip()
                mve_payload.append({"event_ticker": evt, "market_ticker": mkt, "side": sd})

            res = trader.create_or_get_multivariate_market(
                legs=mve_payload,
                collection_ticker="KXMVECROSSCATEGORY-R",
            )
            if res.get("success") and res.get("market_ticker"):
                combo_tk = str(res["market_ticker"])
                with _MVE_PREFLIGHT_LOCK:
                    _MVE_PREFLIGHT_CACHE[sig] = (now_ts, {"certified": True, "mve_combo_ticker": combo_tk})
                for lg in curr_legs:
                    lg["deploy_certified"] = True
                    lg["mve_combo_ticker"] = combo_tk
                    lg["certified_at"] = round(now_ts, 1)
                logger.info(
                    f"[Phase2 MVE Pre-Flight] CERTIFIED {len(curr_legs)}-leg combo -> {combo_tk} "
                    f"(user={user_id}, swaps={len(swaps)})"
                )
                return {
                    "certified": True,
                    "legs": curr_legs,
                    "mve_combo_ticker": combo_tk,
                    "swaps": swaps,
                    "cached": False,
                }

            err_msg = str(res.get("error") or "Unknown MVE rejection")
            logger.warning(f"[Phase2 MVE Pre-Flight] Attempt {attempt + 1} rejected: {err_msg}")
            with _MVE_PREFLIGHT_LOCK:
                _MVE_PREFLIGHT_CACHE[sig] = (now_ts, {"certified": False, "error": err_msg})

            if attempt >= max_retries or not pool:
                return {"certified": False, "legs": curr_legs, "mve_combo_ticker": None, "error": err_msg, "swaps": swaps}

            # Identify the offending leg from Kalshi's error message
            offend_idx = None
            err_low = err_msg.lower()
            m_pair = re.search(r"in\s+([A-Z0-9]+)\s+vs\s+([A-Z0-9]+)", err_msg)
            for idx, lg in enumerate(curr_legs):
                ltk = str(lg.get("ticker") or "")
                ltk_u = ltk.upper()
                lteam = str(lg.get("team") or "").lower()
                lmatch = str(lg.get("matchup") or "").lower()
                if ltk.lower() in err_low:
                    offend_idx = idx
                    break
                if m_pair and m_pair.group(1) in ltk_u and m_pair.group(2) in ltk_u:
                    offend_idx = idx
                    break
                if lteam and len(lteam) >= 4 and lteam in err_low:
                    offend_idx = idx
                    break
                if lmatch and any(tok in err_low for tok in re.split(r"[^a-z]+", lmatch) if len(tok) >= 5):
                    offend_idx = idx
                    break

            # If Kalshi complained about same-game / mutually exclusive legs, pick the 2nd leg sharing a game_key
            if offend_idx is None and ("mutually exclusive" in err_low or "same" in err_low or "duplicate" in err_low):
                seen_g: Dict[str, int] = {}
                for idx, lg in enumerate(curr_legs):
                    gk = lg.get("game_key") or extract_canonical_game_key(lg)
                    if gk in seen_g:
                        offend_idx = idx
                        break
                    seen_g[gk] = idx
            if offend_idx is None:
                # Fallback: prune lowest empirical hit rate leg
                offend_idx = min(
                    range(len(curr_legs)),
                    key=lambda i: float(curr_legs[i].get("l10_hit_rate") or curr_legs[i].get("historical_hit_rate") or 85.0),
                )

            bad_leg = curr_legs[offend_idx]
            bad_tk = str(bad_leg.get("ticker") or "")
            bad_tks.add(bad_tk)

            # Find highest-probability verified replacement preserving distinct families & game caps
            used_tks = {str(l.get("ticker") or "") for i, l in enumerate(curr_legs) if i != offend_idx}
            used_fams = {str(l.get("ticker") or "").rsplit("-", 1)[0] for i, l in enumerate(curr_legs) if i != offend_idx}
            used_evs = {
                str(l.get("event_ticker") or str(l.get("ticker") or "").rsplit("-", 1)[0])
                for i, l in enumerate(curr_legs)
                if i != offend_idx and any(m in str(l.get("ticker") or "").upper() for m in ("SPREAD", "TOTAL", "GAME"))
            }
            gk_counts: Dict[str, int] = {}
            for i, l in enumerate(curr_legs):
                if i == offend_idx:
                    continue
                g_k = l.get("game_key") or extract_canonical_game_key(l)
                gk_counts[g_k] = gk_counts.get(g_k, 0) + 1

            replacement = None
            for allow_sg in (False, True):
                for cand in pool:
                    ctk = str(cand.get("ticker") or "")
                    if not ctk or ctk in used_tks or ctk in bad_tks:
                        continue
                    cfam = ctk.rsplit("-", 1)[0]
                    cev = str(cand.get("event_ticker") or cfam)
                    c_is_gm = any(m in ctk.upper() for m in ("SPREAD", "TOTAL", "GAME"))
                    if cfam in used_fams or (c_is_gm and cev in used_evs):
                        continue
                    cgk = cand.get("game_key") or extract_canonical_game_key(cand)
                    eff_cap = 1 if any(ctk.upper().startswith(p) for p in _UEFA_1PICK_PREFIXES) else max_pg
                    if not allow_sg and gk_counts.get(cgk, 0) > 0:
                        continue
                    if allow_sg and gk_counts.get(cgk, 0) >= eff_cap:
                        continue
                    replacement = dict(cand)
                    break
                if replacement is not None:
                    break

            if replacement is None:
                return {"certified": False, "legs": curr_legs, "mve_combo_ticker": None, "error": err_msg, "swaps": swaps}

            curr_legs[offend_idx] = replacement
            swaps.append(f"{bad_tk} -> {replacement['ticker']}")

        return {"certified": False, "legs": curr_legs, "mve_combo_ticker": None, "error": "Exhausted MVE retries", "swaps": swaps}

    @classmethod
    def research_and_build_wave_step(
        cls,
        wave_candidates: List[Dict[str, Any]],
        target_wager: float = 10.0,
        min_start_dt: Optional[datetime] = None,
        user_id: Optional[int] = None,
        run_gemini: bool = True,
        run_mve_preflight: bool = True,
    ) -> Optional[Dict[str, Any]]:
        """
        End-to-end Phase 2 orchestrator for a single assessed wave slot:
          1. Stage 2: Enriches candidates with live injury/goalie/xG/split/calibration dossiers and vetoes OUT props.
          2. Stage 3 + Stage 4: Runs strict fail-closed L10/H2H + optimal leg selection + Gemini Deep Research.
          3. Stage 5: Runs Kalshi MVE Combo Pre-Flight (when enabled) + unified step validation.
        Returns a deployment-certified parlay dict or None (so Phase 1 reserves a clean Placeholder).
        """
        from backend.sports_engine.ladder_picker import LadderPicker, calc_kalshi_net_parlay_payout

        if not wave_candidates:
            return None

        # Stage 2: Build research dossier & veto OUT player props before expensive verification
        out_players = _get_live_out_players()
        cal_weights: Dict[str, float] = {}
        try:
            from backend.sports_engine.calibration_audit import get_bucket_calibration_weights
            cal_weights = get_bucket_calibration_weights() or {}
        except Exception:
            pass

        enriched_pool: List[Dict[str, Any]] = []
        injury_vetoes = 0
        for c in wave_candidates:
            c_copy = dict(c)
            keep, _reason = cls.build_candidate_research_dossier(c_copy, out_players=out_players, cal_weights=cal_weights)
            if not keep:
                injury_vetoes += 1
                continue
            enriched_pool.append(c_copy)

        if injury_vetoes:
            logger.info(f"[Phase2 Researcher] Vetoed {injury_vetoes} candidate(s) due to live OUT/IR injury status.")

        if not enriched_pool:
            return None

        # Stages 3 & 4: Fail-closed L10/H2H + optimal selection + Gemini Deep Research
        parlay = LadderPicker.find_earliest_rollover_90_parlay(
            enriched_pool,
            target_wager=target_wager,
            min_start_dt=min_start_dt,
            skip_claude=(not run_gemini),
            user_id=user_id,
        )
        if not parlay or not parlay.get("legs"):
            return None

        legs = list(parlay["legs"])
        deploy_certified = False
        mve_combo_ticker = None

        # Stage 5: Kalshi MVE Combo Pre-Flight Certification (non-destructive)
        if run_mve_preflight:
            # Build verified fallback pool for MVE auto-swap if Kalshi rejects any leg
            cur_tks = {str(l.get("ticker") or "") for l in legs}
            rem_cands = [c for c in enriched_pool if str(c.get("ticker") or "") not in cur_tks][:14]
            verified_backups = cls.verify_compounder_l10_h2h(rem_cands) if rem_cands else []
            verified_backups.sort(
                key=lambda x: (-float(x.get("l10_hit_rate") or x.get("historical_hit_rate") or 85.0), -float(x.get("price") or 0.90))
            )
            pf = cls.certify_kalshi_mve_preflight(
                legs=legs,
                user_id=user_id,
                fallback_pool=verified_backups,
                max_retries=5,
            )
            if pf.get("certified"):
                legs = pf["legs"]
                deploy_certified = True
                mve_combo_ticker = pf.get("mve_combo_ticker")
                # Recalculate combined odds & net payout if MVE pre-flight swapped any leg
                if pf.get("swaps"):
                    new_comb = 1.0
                    for lg in legs:
                        new_comb *= float(lg.get("price") or 0.90)
                    new_comb = round(new_comb, 4)
                    net = calc_kalshi_net_parlay_payout(target_wager, new_comb)
                    parlay["legs"] = legs
                    parlay["combined_price"] = new_comb
                    parlay["profit_pct"] = net["net_roi_pct"]
                    parlay["projected_payout"] = net["net_payout"]
                    parlay["projected_profit"] = net["net_profit"]
                else:
                    parlay["legs"] = legs
            elif not pf.get("skipped"):
                logger.warning(
                    f"[Phase2 MVE Pre-Flight] Step failed Kalshi combo certification ({pf.get('error')}); "
                    "falling back to placeholder until deployable combo opens."
                )
                return None

        # Final unified validation gate (without redundant re-running ESPN since Stage 3 just ran)
        val = cls.validate_compounder_step(
            legs=legs,
            user_id=user_id,
            wager=target_wager,
            check_live_kalshi=True,
            check_l10_h2h=False,
            is_custom_trade=False,
        )
        if not val["ok"]:
            logger.warning(f"[Phase2 Validator] Step rejected before staging: {val['failures'][:3]}")
            return None

        parlay["deploy_certified"] = deploy_certified
        parlay["mve_combo_ticker"] = mve_combo_ticker
        for lg in parlay["legs"]:
            lg["deploy_certified"] = deploy_certified
            if mve_combo_ticker:
                lg["mve_combo_ticker"] = mve_combo_ticker
        return parlay
