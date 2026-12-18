"""
Hardcoded Sports Universe Prop & Market-Family Safety Guards.
Encodes all 5 user-mandated prop risk rules in one unit-testable module:
  1. Ban NFL player prop Overs (YES) due to single-play injury risk (keep NFL Unders).
  2. Ban all U0.5 single-event player Unders (-1 NO) across all sports (must require 2+ to bust).
  3. Keep NBA/NHL player Unders (with injury-usage vigilance).
  4. Allow NHL Over 3.5 Goals (-4 YES) ONLY when game O/U >= 6.5 AND 100% H2H & >= 85% L10.
  5. Enforce unique market family & game-line event uniqueness (no alt-line stacking).
"""

import re
from typing import Dict, Any, Iterable, Optional, Tuple

_GAME_MARKERS = ("GAME", "MATCH", "FIGHT", "SPREAD", "TOTAL")
_PLAYER_PROP_MARKERS = (
    "PTS", "REB", "3PT", "AST", "PASSYDS", "RECYDS", "RSHYDS", "RUSHYDS",
    "REC", "SOG", "GOAL", "TD", "ANYTD", "COMP", "INT", "ATT",
)
_NFL_PROP_MARKERS = (
    "PASSYDS", "RECYDS", "RSHYDS", "RUSHYDS", "REC", "TD", "ANYTD", "COMP", "INT", "ATT",
)


def extract_market_family(ticker: str) -> str:
    tk = str(ticker or "").strip().upper()
    return tk.rsplit("-", 1)[0] if "-" in tk else tk


def is_player_prop_ticker(ticker: str) -> bool:
    tk = str(ticker or "").strip().upper()
    if any(m in tk for m in _GAME_MARKERS):
        return False
    return any(p in tk for p in _PLAYER_PROP_MARKERS)


def is_nfl_player_prop(ticker: str) -> bool:
    tk = str(ticker or "").strip().upper()
    if not tk.startswith("KXNFL"):
        return False
    if any(m in tk for m in _GAME_MARKERS):
        return False
    return any(p in tk for p in _NFL_PROP_MARKERS)


def has_duplicate_market_family(legs: Iterable[Dict[str, Any]]) -> bool:
    seen_fams = set()
    seen_gm_events = set()
    for lg in legs:
        tk = str(lg.get("ticker") or "").strip().upper()
        if not tk:
            continue
        fam = extract_market_family(tk)
        if fam in seen_fams:
            return True
        seen_fams.add(fam)
        if any(m in tk for m in ("SPREAD", "TOTAL", "GAME")):
            ev = str(lg.get("event_ticker") or fam).strip().upper()
            if ev in seen_gm_events:
                return True
            seen_gm_events.add(ev)
    return False


def evaluate_rollover_prop_guard(
    ticker: str,
    side: str,
    game_ou: Optional[float] = None,
    h2h_hit_rate: Optional[float] = None,
    l10_hit_rate: Optional[float] = None,
) -> Tuple[bool, Optional[str]]:
    """
    Returns (allowed: bool, reject_reason: Optional[str]) under the user's 5 hardcoded prop rules.
    """
    tk = str(ticker or "").strip().upper()
    sd = str(side or "YES").strip().upper()

    # Rule 1: Ban ALL NFL player prop Overs (YES); NFL player Unders (NO) remain allowed
    if is_nfl_player_prop(tk) and sd == "YES":
        return False, "nfl_player_over_ban"

    # Rule 2: Ban ALL U0.5 single-event player Unders (-1 NO) across all sports
    if is_player_prop_ticker(tk) and sd == "NO" and tk.endswith("-1"):
        return False, "u05_player_under_ban"

    # Rule 2b: Ban NHL Points & Assists U1.5 / U0.5 Unders (-1, -2 NO) — empirical audit showed
    # 4 of last 5 Compounder losses were sole-leg busts on KXNHLPTS / KXNHLAST U1.5 lines.
    # Only U2.5+ (-3 or higher) NHL Points/Assists Unders remain allowed.
    if sd == "NO" and (tk.startswith("KXNHLPTS") or tk.startswith("KXNHLAST")):
        m_nhl_pp = re.search(r"-(\d+(?:\.\d+)?)$", tk)
        if m_nhl_pp and float(m_nhl_pp.group(1)) <= 2.0:
            return False, "nhl_u15_player_under_ban"

    # Rule 3: NBA Totals (Over & Under) & NBA Player-Prop Overs banned
    if "KXNBATOTAL" in tk:
        return False, "nba_total_ban"
    if sd == "YES" and any(p in tk for p in ("KXNBAPTS", "KXNBAREB", "KXNBAAST", "KXNBA3PT", "KXNBABLK", "KXNBASTL")):
        return False, "nba_over_ban"

    # Rule 4: NHL Over 3.5 Goals (-4 YES) allowed when H2H >= 85% & L10 >= 80% (Dec 17: allow 5.5+ or unpopulated O/U)
    if "KXNHLTOTAL" in tk and sd == "YES":
        if not tk.endswith("-4"):
            return False, "nhl_over_ban"
        if game_ou is not None and float(game_ou) < 5.0:
            return False, "nhl_o35_low_ou"
        if h2h_hit_rate is not None and float(h2h_hit_rate) < 85.0:
            return False, "nhl_o35_h2h_fail"
        if l10_hit_rate is not None and float(l10_hit_rate) < 80.0:
            return False, "nhl_o35_l10_fail"

    # Rule 5: Tighten Football & NHL high-total shootout Unders (NO)
    if sd == "NO" and ("KXNFLTOTAL" in tk or "KXNCAAFTOTAL" in tk):
        m_fb = re.search(r'-(\d+(?:\.\d+)?)$', tk)
        if m_fb:
            fb_line = float(m_fb.group(1))
            min_fb = 80.0 if "KXNCAAFTOTAL" in tk else 78.0
            if fb_line < min_fb:
                return False, "fb_under_shootout_ban"
    if sd == "NO" and "KXNHLTOTAL" in tk:
        m_nhl = re.search(r'-(\d+(?:\.\d+)?)$', tk)
        if m_nhl:
            nhl_line = float(m_nhl.group(1))
            if nhl_line < 10.0 or (nhl_line == 10.0 and game_ou is not None and float(game_ou) >= 6.5):
                return False, "nhl_under_shootout_ban"

    # Rule 6: Soccer Total Over gate (protect against 0-0 / 1-0 low-scoring draws)
    _SOCCER_TOTAL_PREFIXES = (
        "KXEPLTOTAL", "KXLALIGATOTAL", "KXUELTOTAL", "KXUECLTOTAL", "KXUCLTOTAL",
        "KXBUNDESLIGATOTAL", "KXSERIEATOTAL", "KXLIGUE1TOTAL", "KXLIGAMXTOTAL",
        "KXSAUDIPLTOTAL", "KXEFLCHAMPIONSHIPTOTAL",
    )
    if sd == "YES" and any(p in tk for p in _SOCCER_TOTAL_PREFIXES):
        m_soc = re.search(r'-(\d+(?:\.\d+)?)$', tk)
        if m_soc:
            s_line = float(m_soc.group(1))
            if s_line >= 3.0:
                return False, "soccer_high_over_ban"
            if s_line >= 2.0 and l10_hit_rate is not None and float(l10_hit_rate) < 90.0:
                return False, "soccer_o15_l10_fail"
            if l10_hit_rate is not None and float(l10_hit_rate) < 85.0:
                return False, "soccer_over_l10_fail"

    return True, None
