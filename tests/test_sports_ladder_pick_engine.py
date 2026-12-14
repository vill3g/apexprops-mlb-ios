"""
Comprehensive Unit Verification Suite for Sports Ladder Pick Engine.
Verifies all 6 core features of Milestone M1:
1. Strict Implied Odds (0.72 <= P <= 0.86) & Confidence (>= 75.0%) Filters
2. Upstream Price (up to 0.86) & Moneyline Un-Clamping for ladder/combo strategies
3. High-Floor Category Prioritization (Tiers 1-3) & Futures/Period Purge
4. Genuine Parlay Pricing Math (raw_combo <= 0.5714, auto-escalation, no clamping)
5. Exact Timestamp Parsing (start_epoch) & Non-Overlapping Windows (sport durations + 20m buffer)
6. Canonical Game Key Correlation Prevention (strictly <= 1 leg per match)
"""

import math
import pytest
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo
from unittest.mock import patch

from backend.sports_engine.ladder_picker import (
    LadderPicker,
    parse_event_start_time,
    extract_canonical_game_key,
    is_futures_or_period,
    classify_candidate_safety_tier,
    get_sport_duration_hours,
    test_ladder_math as verify_ladder_math_fn,
    MAX_COMBINED_PRICE,
    MIN_LEG_ODDS,
    MAX_LEG_ODDS,
    MIN_CONFIDENCE_PCT,
)
from backend.routes.engine_sports import is_event_allowed_for_user


# ============================================================================
# Math Proof Test
# ============================================================================

def test_ladder_math_proof():
    """Verifies that 2-leg (75c) and 3-leg (82c) combinations yield >= 75%-80% ROI."""
    assert verify_ladder_math_fn() is True


# ============================================================================
# FEATURE 1: Strict Implied Odds & Confidence Filters
# ============================================================================

def test_leg_odds_and_confidence_filter():
    """
    Verifies that candidates must satisfy 0.72 <= price <= 0.86 and confidence >= 75.0%.
    Under-probability picks (price < 0.72, price > 0.86, or conf < 75.0%) must be rejected.
    """
    now_et = datetime.now(ZoneInfo("America/New_York"))
    future_epoch = (now_et + timedelta(hours=2)).timestamp()

    mock_events = [
        # Valid candidate: 0.75 price, 78.0% conf -> ACCEPT
        {
            "ticker": "KXSOC-26OCT26MCICHE",
            "event_ticker": "KXSOC-26OCT26MCICHE",
            "sport": "SOC",
            "ai_pick": "Man City",
            "confidence_pct": 78.0,
            "start_epoch": future_epoch,
            "status": "active",
            "markets": [{"ticker": "KXSOC-26OCT26MCICHE", "yes_ask_dollars": 0.75, "side": "YES"}],
            "title": "Manchester City vs Chelsea",
            "prop_type": "Floor Totals",
            "strategy_tag": "FLOOR_TOTALS",
        },
        # Valid boundary lower: 0.72 price, 75.0% conf -> ACCEPT
        {
            "ticker": "KXNBA-26OCT26BOSNYK",
            "event_ticker": "KXNBA-26OCT26BOSNYK",
            "sport": "NBA",
            "ai_pick": "Celtics",
            "confidence_pct": 75.0,
            "start_epoch": future_epoch,
            "status": "active",
            "markets": [{"ticker": "KXNBA-26OCT26BOSNYK", "yes_ask_dollars": 0.72, "side": "YES"}],
            "title": "Boston Celtics vs NY Knicks",
            "strategy_tag": "FLOOR_TOTALS",
        },
        # Valid boundary upper: 0.86 price, 82.0% conf -> ACCEPT
        {
            "ticker": "KXNHL-26OCT26LANYR",
            "event_ticker": "KXNHL-26OCT26LANYR",
            "sport": "NHL",
            "ai_pick": "Rangers",
            "confidence_pct": 82.0,
            "start_epoch": future_epoch,
            "status": "active",
            "markets": [{"ticker": "KXNHL-26OCT26LANYR", "yes_ask_dollars": 0.86, "side": "YES"}],
            "title": "LA Kings vs NY Rangers",
            "strategy_tag": "FLOOR_TOTALS",
        },
        # REJECT: price 0.71 (below 0.72 floor) even with 90% confidence
        {
            "ticker": "KXSOC-26OCT26ARSTOT",
            "event_ticker": "KXSOC-26OCT26ARSTOT",
            "sport": "SOC",
            "ai_pick": "Arsenal",
            "confidence_pct": 90.0,
            "start_epoch": future_epoch,
            "status": "active",
            "markets": [{"ticker": "KXSOC-26OCT26ARSTOT", "yes_ask_dollars": 0.71, "side": "YES"}],
            "title": "Arsenal vs Tottenham",
        },
        # REJECT: price 0.88 (above 0.86 ceiling)
        {
            "ticker": "KXNBA-26OCT26MILCHI",
            "event_ticker": "KXNBA-26OCT26MILCHI",
            "sport": "NBA",
            "ai_pick": "Bucks",
            "confidence_pct": 85.0,
            "start_epoch": future_epoch,
            "status": "active",
            "markets": [{"ticker": "KXNBA-26OCT26MILCHI", "yes_ask_dollars": 0.88, "side": "YES"}],
            "title": "Bucks vs Bulls",
        },
        # REJECT: confidence 74.5% (below 75.0% floor) even with 0.75 price
        {
            "ticker": "KXNFL-26OCT26DALPHI",
            "event_ticker": "KXNFL-26OCT26DALPHI",
            "sport": "NFL",
            "ai_pick": "Eagles",
            "confidence_pct": 74.5,
            "start_epoch": future_epoch,
            "status": "active",
            "markets": [{"ticker": "KXNFL-26OCT26DALPHI", "yes_ask_dollars": 0.75, "side": "YES"}],
            "title": "Cowboys vs Eagles",
        },
        # REJECT: loose price down to 0.50 (legacy bug check)
        {
            "ticker": "KXMLB-26OCT26LADSFG",
            "event_ticker": "KXMLB-26OCT26LADSFG",
            "sport": "MLB",
            "ai_pick": "Dodgers",
            "confidence_pct": 79.0,
            "start_epoch": future_epoch,
            "status": "active",
            "markets": [{"ticker": "KXMLB-26OCT26LADSFG", "yes_ask_dollars": 0.50, "side": "YES"}],
            "title": "Dodgers vs Giants",
        },
        # REJECT: legacy 68.0% confidence pick
        {
            "ticker": "KXNHL-26OCT26EDMCGY",
            "event_ticker": "KXNHL-26OCT26EDMCGY",
            "sport": "NHL",
            "ai_pick": "Oilers",
            "confidence_pct": 68.0,
            "start_epoch": future_epoch,
            "status": "active",
            "markets": [{"ticker": "KXNHL-26OCT26EDMCGY", "yes_ask_dollars": 0.75, "side": "YES"}],
            "title": "Oilers vs Flames",
        },
    ]

    with patch("backend.routes.engine_sports.fetch_sports_events_data", return_value=mock_events):
        candidates = LadderPicker.extract_high_probability_candidates()

    tickers = [c["ticker"] for c in candidates]
    assert "KXSOC-26OCT26MCICHE" in tickers
    assert "KXNBA-26OCT26BOSNYK" in tickers
    assert "KXNHL-26OCT26LANYR" in tickers

    assert "KXSOC-26OCT26ARSTOT" not in tickers
    assert "KXNBA-26OCT26MILCHI" not in tickers
    assert "KXNFL-26OCT26DALPHI" not in tickers
    assert "KXMLB-26OCT26LADSFG" not in tickers
    assert "KXNHL-26OCT26EDMCGY" not in tickers

    for c in candidates:
        assert 0.72 <= c["price"] <= 0.86, f"Candidate price {c['price']} out of [0.72, 0.86]"
        assert c["confidence"] >= 75.0, f"Candidate conf {c['confidence']} below 75.0"


# ============================================================================
# FEATURE 2: Upstream Price & Moneyline Un-Clamping
# ============================================================================

def test_upstream_price_and_moneyline_unclamping():
    """
    Verifies that is_event_allowed_for_user in engine_sports.py:
    1. Rejects prices > 0.75 for standard strategies.
    2. Allows prices up to 0.86 for ladder/combo strategies.
    3. Rejects major sport moneylines for standard strategies.
    4. Exempts major sport moneylines for ladder/combo strategies.
    """
    # Event with price 0.82 (above standard 0.75 clamp)
    evt_82 = {
        "has_ai_prediction": True,
        "ai_pick": "Boston Celtics",
        "confidence_pct": 80.0,
        "market_ask": 0.82,
        "sport": "NBA",
        "market_type": "MONEYLINE",
        "ticker": "KXNBAML-26OCT26BOSMIA",
    }

    # Standard strategy -> rejected because 0.82 > 0.75 and moneyline is banned
    assert not is_event_allowed_for_user(evt_82, user=None, strategy=None)

    # Ladder / combo strategy -> allowed!
    assert is_event_allowed_for_user(evt_82, user=None, strategy="POWER_COMBO")
    assert is_event_allowed_for_user(evt_82, user=None, strategy="FLOOR_TOTALS")
    assert is_event_allowed_for_user(evt_82, user=None, strategy="MILESTONE_PROPS")
    assert is_event_allowed_for_user(evt_82, user=None, strategy="LADDER")

    # Boundary test: price 0.86 is allowed in combo
    evt_86 = dict(evt_82, market_ask=0.86)
    assert is_event_allowed_for_user(evt_86, user=None, strategy="POWER_COMBO")

    # Above 0.86 (e.g. 0.88) is rejected even in combo
    evt_88 = dict(evt_82, market_ask=0.88)
    assert not is_event_allowed_for_user(evt_88, user=None, strategy="POWER_COMBO")

    # High-variance spread without prop/floor marker remains rejected even in combo
    evt_spread = {
        "has_ai_prediction": True,
        "ai_pick": "Celtics -8.5",
        "confidence_pct": 80.0,
        "market_ask": 0.75,
        "sport": "NBA",
        "market_type": "SPREAD",
        "ticker": "KXNBASPR-26OCT26BOSMIA",
    }
    assert not is_event_allowed_for_user(evt_spread, user=None, strategy="POWER_COMBO")


# ============================================================================
# FEATURE 3: High-Floor Category Prioritization & Futures Purge
# ============================================================================

def test_futures_and_period_purge():
    """
    Verifies that long-dated season futures (e.g. 2027 season wins) and period/inning props are rejected.
    """
    # 2027 season wins futures
    ev_wins = {
        "ticker": "KXNFLWINS-27DEN-11",
        "event_ticker": "KXNFLWINS-27DEN-11",
        "prop_type": "Futures",
        "title": "Denver Broncos 2027 Season Wins",
    }
    assert is_futures_or_period(ev_wins)

    # Championship futures
    ev_champ = {
        "ticker": "KXSOCCER-26OCT26CHAMPION",
        "event_ticker": "KXSOCCER-26OCT26CHAMPION",
        "title": "Premier League Champion 2026/27",
    }
    assert is_futures_or_period(ev_champ)

    # 1st Period prop
    ev_1p = {
        "ticker": "KXNHL-26OCT261PBOSNYR",
        "event_ticker": "KXNHL-26OCT261PBOSNYR",
        "prop_type": "Period",
        "title": "1st Period Winner",
    }
    assert is_futures_or_period(ev_1p)

    # 1st Half prop
    ev_1h = {
        "ticker": "KXNBA-26OCT261HLALBOS",
        "event_ticker": "KXNBA-26OCT261HLALBOS",
        "title": "1st Half Over 110.5",
    }
    assert is_futures_or_period(ev_1h)

    # Inning prop
    ev_inning = {
        "ticker": "KXMLB-26OCT26INNING1",
        "event_ticker": "KXMLB-26OCT26INNING1",
        "prop_type": "Inning",
        "title": "1st Inning Runs",
    }
    assert is_futures_or_period(ev_inning)

    # Legitimate Floor Total -> NOT futures/period
    ev_floor = {
        "ticker": "KXSOC-26OCT26MCICHE-OVER1",
        "event_ticker": "KXSOC-26OCT26MCICHE",
        "prop_type": "Floor Totals",
        "title": "Over 0.5 Goals",
    }
    assert not is_futures_or_period(ev_floor)


def test_safety_tier_classification():
    """
    Verifies 3 safety tiers:
    Tier 1: Floor Totals (Soccer O0.5/1.5, NBA O200.5/205.5, NHL O2.5/3.5, NFL O31.5/34.5, MLB O5.5/6.5)
    Tier 2: Milestone Player Props (MLB 1+ HRR, NBA baseline rebounds/points, NHL 1+ pts/20+ saves, NFL 1+ TD)
    Tier 3: Heavy Moneyline Favorites (0.75 <= P <= 0.86, conf >= 75%)
    """
    # Tier 1: Soccer Over 0.5
    tier, cat = classify_candidate_safety_tier(
        {"sport": "SOC", "market_type": "TOTAL", "title": "Over 0.5 Goals", "ticker": "KXSOCTOT-26OCT26MCICHE"},
        price=0.82,
        conf=80.0,
    )
    assert tier == 1
    assert cat == "Floor Totals"

    # Tier 1: NBA Over 200.5
    tier, cat = classify_candidate_safety_tier(
        {"sport": "NBA", "market_type": "TOTAL", "title": "Over 200.5 Points", "ticker": "KXNBATOT-26OCT26BOSMIA"},
        price=0.76,
        conf=78.0,
    )
    assert tier == 1
    assert cat == "Floor Totals"

    # Tier 1: NHL Over 2.5
    tier, cat = classify_candidate_safety_tier(
        {"sport": "NHL", "market_type": "TOTAL", "title": "Over 2.5 Goals", "ticker": "KXNHLTOT-26OCT26LANYR"},
        price=0.78,
        conf=79.0,
    )
    assert tier == 1
    assert cat == "Floor Totals"

    # Tier 2: MLB 1+ HRR
    tier, cat = classify_candidate_safety_tier(
        {"sport": "MLB", "market_type": "PROP", "title": "Aaron Judge: 1+ Hits+Runs+RBIs", "ticker": "KXMLBHRR-26OCT26NYYTOR"},
        price=0.75,
        conf=77.0,
    )
    assert tier == 2
    assert cat == "Milestone Props"

    # Tier 2: NBA Baseline Rebounds
    tier, cat = classify_candidate_safety_tier(
        {"sport": "NBA", "market_type": "PROP", "title": "Nikola Jokic: 4+ Rebounds", "ticker": "KXNBAREB-26OCT26DENGAL"},
        price=0.80,
        conf=81.0,
    )
    assert tier == 2
    assert cat == "Milestone Props"

    # Tier 2: NHL 20+ Saves
    tier, cat = classify_candidate_safety_tier(
        {"sport": "NHL", "market_type": "PROP", "title": "Igor Shesterkin: 20+ Saves", "ticker": "KXNHLSAVE-26OCT26NYRBOS"},
        price=0.81,
        conf=80.0,
    )
    assert tier == 2
    assert cat == "Milestone Props"

    # Tier 2: NFL 1+ Passing TD
    tier, cat = classify_candidate_safety_tier(
        {"sport": "NFL", "market_type": "PROP", "title": "Patrick Mahomes: 1+ Passing Touchdown", "ticker": "KXNFLTD-26OCT26KCBUF"},
        price=0.83,
        conf=82.0,
    )
    assert tier == 2
    assert cat == "Milestone Props"

    # Tier 3: Heavy Moneyline Favorite (P = 0.80, conf = 80%)
    tier, cat = classify_candidate_safety_tier(
        {"sport": "NBA", "market_type": "MONEYLINE", "title": "Boston Celtics ML", "ticker": "KXNBAML-26OCT26BOSDET"},
        price=0.80,
        conf=80.0,
    )
    assert tier == 3
    assert cat == "Heavy Moneyline"


def test_tier_prioritization_in_assembly():
    """
    Verifies that assemble_step_parlay sorts candidates by (priority_tier, -confidence, -price),
    so Tier 1 floor totals are chosen before Tier 2 props or Tier 3 moneylines.
    """
    now_et = datetime.now(ZoneInfo("America/New_York"))

    candidates = [
        # Tier 3 candidate (Heavy ML)
        {
            "ticker": "ML_LEG",
            "event_ticker": "KXNBA-26OCT26GM1",
            "game_key": "26OCT26GM1",
            "sport": "NBA",
            "team": "Team A",
            "side": "YES",
            "price": 0.74,
            "confidence": 90.0,
            "priority_tier": 3,
            "prop_type": "Heavy Moneyline",
            "line": "ML",
            "matchup": "Team A vs Team B",
            "start_dt": now_et + timedelta(hours=1),
            "start_time_iso": (now_et + timedelta(hours=1)).isoformat(),
        },
        # Tier 1 candidate (Floor Total)
        {
            "ticker": "FLOOR_LEG_1",
            "event_ticker": "KXSOC-26OCT26GM2",
            "game_key": "26OCT26GM2",
            "sport": "SOC",
            "team": "Over 0.5",
            "side": "YES",
            "price": 0.74,
            "confidence": 76.0,
            "priority_tier": 1,
            "prop_type": "Floor Totals",
            "line": "0.5",
            "matchup": "Soccer Match 1",
            "start_dt": now_et + timedelta(hours=1),
            "start_time_iso": (now_et + timedelta(hours=1)).isoformat(),
        },
        # Tier 1 candidate (Floor Total)
        {
            "ticker": "FLOOR_LEG_2",
            "event_ticker": "KXSOC-26OCT26GM3",
            "game_key": "26OCT26GM3",
            "sport": "SOC",
            "team": "Over 1.5",
            "side": "YES",
            "price": 0.75,
            "confidence": 77.0,
            "priority_tier": 1,
            "prop_type": "Floor Totals",
            "line": "1.5",
            "matchup": "Soccer Match 2",
            "start_dt": now_et + timedelta(hours=1),
            "start_time_iso": (now_et + timedelta(hours=1)).isoformat(),
        },
    ]

    ticket = LadderPicker.assemble_step_parlay(candidates, target_wager=10.0)
    assert ticket is not None
    assert ticket["leg_count"] == 2
    selected_tickers = [l["ticker"] for l in ticket["legs"]]
    # Should pick both Tier 1 legs over Tier 3 leg despite Tier 3 having 90% confidence
    assert "FLOOR_LEG_1" in selected_tickers
    assert "FLOOR_LEG_2" in selected_tickers
    assert "ML_LEG" not in selected_tickers


# ============================================================================
# FEATURE 4: Genuine Parlay Pricing Math (P_combo <= 0.5714)
# ============================================================================

def test_genuine_parlay_pricing_math_and_auto_escalation():
    """
    Verifies that:
    1. Joint product raw_combo = prod(l["price"]) <= 0.5714 is enforced.
    2. If 2 legs exceed 0.5714 (e.g. 0.78 * 0.80 = 0.624), auto-escalates to 3 legs (0.624 * 0.80 = 0.4992).
    3. If combo product cannot reach <= 0.5714, combo is rejected (returns None).
    4. NO artificial clamping to 0.571.
    """
    now_et = datetime.now(ZoneInfo("America/New_York"))

    # Case A: 2 legs with prices 0.74 and 0.75 -> 0.74 * 0.75 = 0.5550 <= 0.5714
    cand_2leg = [
        {
            "ticker": "L1",
            "event_ticker": "KX-26OCT26G1",
            "game_key": "26OCT26G1",
            "sport": "SOC",
            "team": "A",
            "side": "YES",
            "price": 0.74,
            "confidence": 80.0,
            "priority_tier": 1,
            "prop_type": "Floor Totals",
            "line": "0.5",
            "matchup": "Match 1",
            "start_dt": now_et + timedelta(hours=1),
        },
        {
            "ticker": "L2",
            "event_ticker": "KX-26OCT26G2",
            "game_key": "26OCT26G2",
            "sport": "NBA",
            "team": "B",
            "side": "YES",
            "price": 0.75,
            "confidence": 80.0,
            "priority_tier": 1,
            "prop_type": "Floor Totals",
            "line": "200.5",
            "matchup": "Match 2",
            "start_dt": now_et + timedelta(hours=1),
        },
    ]

    ticket_2leg = LadderPicker.assemble_step_parlay(cand_2leg, target_wager=10.0)
    assert ticket_2leg is not None
    assert ticket_2leg["leg_count"] == 2
    assert ticket_2leg["combined_price"] == 0.555  # 0.74 * 0.75
    assert ticket_2leg["profit_pct"] >= 75.0  # (1 - 0.555) / 0.555 * 100 = 80.18%
    assert ticket_2leg["projected_payout"] == round(10.0 / 0.555, 2)  # 18.02

    # Case B: 2 legs exceed 0.5714 (0.78 and 0.80 -> 0.624).
    # With a 3rd distinct leg at 0.80 -> 0.78 * 0.80 * 0.80 = 0.4992 <= 0.5714. Auto-escalate!
    cand_3leg = [
        {
            "ticker": "L1",
            "event_ticker": "KX-26OCT26G1",
            "game_key": "26OCT26G1",
            "sport": "SOC",
            "team": "A",
            "side": "YES",
            "price": 0.78,
            "confidence": 80.0,
            "priority_tier": 1,
            "prop_type": "Floor Totals",
            "line": "0.5",
            "matchup": "Match 1",
            "start_dt": now_et + timedelta(hours=1),
        },
        {
            "ticker": "L2",
            "event_ticker": "KX-26OCT26G2",
            "game_key": "26OCT26G2",
            "sport": "NBA",
            "team": "B",
            "side": "YES",
            "price": 0.80,
            "confidence": 80.0,
            "priority_tier": 1,
            "prop_type": "Floor Totals",
            "line": "200.5",
            "matchup": "Match 2",
            "start_dt": now_et + timedelta(hours=1),
        },
        {
            "ticker": "L3",
            "event_ticker": "KX-26OCT26G3",
            "game_key": "26OCT26G3",
            "sport": "NHL",
            "team": "C",
            "side": "YES",
            "price": 0.80,
            "confidence": 80.0,
            "priority_tier": 1,
            "prop_type": "Floor Totals",
            "line": "2.5",
            "matchup": "Match 3",
            "start_dt": now_et + timedelta(hours=1),
        },
    ]

    ticket_3leg = LadderPicker.assemble_step_parlay(cand_3leg, target_wager=10.0)
    assert ticket_3leg is not None
    assert ticket_3leg["leg_count"] == 3
    assert ticket_3leg["combined_price"] == 0.4992  # Actual product: 0.78 * 0.80 * 0.80
    assert ticket_3leg["profit_pct"] >= 75.0  # (1 - 0.4992) / 0.4992 * 100 = 100.32%

    # Case C: Only 2 legs available with prices 0.82 and 0.82 (product 0.6724 > 0.5714)
    # No 3rd leg available -> MUST REJECT (return None), not artificially clamp to 0.571!
    cand_fail = [cand_3leg[0], cand_3leg[1]]  # 0.78 and 0.80 -> 0.624 > 0.5714
    ticket_fail = LadderPicker.assemble_step_parlay(cand_fail, target_wager=10.0)
    assert ticket_fail is None, "Should reject combo when product > 0.5714 and no 3rd leg brings it <= 0.5714"


# ============================================================================
# FEATURE 5: Exact Timestamp Parsing & Non-Overlapping Windows
# ============================================================================

def test_exact_timestamp_parsing_from_start_epoch():
    """
    Verifies that parse_event_start_time inspects start_epoch first and converts to America/New_York.
    Avoids the midnight 00:00:00 bug caused by falling back to event_date.
    """
    # Specific epoch: Oct 26, 2026, 8:00 PM EDT (UTC: Oct 27, 2026 00:00:00 UTC)
    # 1793059200 corresponds to a real future epoch
    test_epoch = 1793059200.0  # 2026-10-26 20:00:00-04:00
    ev = {
        "start_epoch": test_epoch,
        "event_date": "2026-10-26",  # string would parse to 00:00:00 if epoch ignored!
    }
    parsed_dt = parse_event_start_time(ev)
    assert parsed_dt.tzinfo is not None
    assert parsed_dt.hour == 20  # 8 PM ET, NOT midnight (00:00)!
    assert parsed_dt.minute == 0


def test_sport_specific_game_durations():
    """
    Verifies sport durations:
    Soccer: 2.25h
    NBA: 2.50h
    NHL: 2.50h
    MLB: 2.75h
    NFL: 3.25h
    """
    assert get_sport_duration_hours("SOC") == 2.25
    assert get_sport_duration_hours("SOCCER") == 2.25
    assert get_sport_duration_hours("NBA") == 2.5
    assert get_sport_duration_hours("NHL") == 2.5
    assert get_sport_duration_hours("MLB") == 2.75
    assert get_sport_duration_hours("NFL") == 3.25


def test_chronological_non_overlapping_windows():
    """
    Verifies that partition_into_chronological_windows guarantees:
    Window N+1 start time >= Window N max conclusion time + 20 min buffer!
    """
    now_et = datetime.now(ZoneInfo("America/New_York"))
    # Base start: 1:00 PM ET
    t_1pm = now_et.replace(hour=13, minute=0, second=0, microsecond=0)
    # Slate 1: Soccer match (duration 2.25h -> concludes at 3:15 PM ET)
    # Settlement buffer 20m -> minimum start for Window 2 is 3:35 PM ET!

    c1 = {
        "ticker": "C1",
        "sport": "SOC",
        "start_dt": t_1pm,
        "est_end_dt": t_1pm + timedelta(hours=2.25),  # 3:15 PM
    }
    c2 = {
        "ticker": "C2",
        "sport": "SOC",
        "start_dt": t_1pm + timedelta(minutes=15),  # 1:15 PM (joins Window 1)
        "est_end_dt": t_1pm + timedelta(minutes=15) + timedelta(hours=2.25),  # 3:30 PM (max conclusion of W1)
    }
    # Game at 2:30 PM (starts before W1 concludes; overlaps with W1 -> should be skipped)
    c_overlap = {
        "ticker": "C_OVERLAP",
        "sport": "SOC",
        "start_dt": t_1pm + timedelta(hours=1, minutes=30),  # 2:30 PM
        "est_end_dt": t_1pm + timedelta(hours=3, minutes=45),
    }
    # Slate 2: Starts at 4:00 PM ET (>= 3:30 PM + 20m buffer = 3:50 PM -> VALID Window 2)
    t_4pm = t_1pm + timedelta(hours=3)  # 4:00 PM
    c3 = {
        "ticker": "C3",
        "sport": "NBA",
        "start_dt": t_4pm,
        "est_end_dt": t_4pm + timedelta(hours=2.5),  # 6:30 PM
    }
    c4 = {
        "ticker": "C4",
        "sport": "NBA",
        "start_dt": t_4pm + timedelta(minutes=10),
        "est_end_dt": t_4pm + timedelta(minutes=10) + timedelta(hours=2.5),
    }

    candidates = [c1, c2, c_overlap, c3, c4]
    windows = LadderPicker.partition_into_chronological_windows(candidates)

    assert len(windows) == 2, f"Expected exactly 2 sequential windows, got {len(windows)}"

    w1 = windows[0]
    w2 = windows[1]

    w1_tickers = [c["ticker"] for c in w1]
    w2_tickers = [c["ticker"] for c in w2]

    assert "C1" in w1_tickers
    assert "C2" in w1_tickers
    assert "C_OVERLAP" not in w1_tickers and "C_OVERLAP" not in w2_tickers
    assert "C3" in w2_tickers
    assert "C4" in w2_tickers

    # Mathematical non-overlapping verification:
    w1_max_end = max(c["est_end_dt"] for c in w1)
    w2_min_start = min(c["start_dt"] for c in w2)

    buffer_seconds = (w2_min_start - w1_max_end).total_seconds()
    assert buffer_seconds >= 20 * 60, f"Window 2 start {w2_min_start} is not >= Window 1 max end {w1_max_end} + 20m (diff: {buffer_seconds}s)"


# ============================================================================
# FEATURE 6: Canonical Game Key Correlation Prevention
# ============================================================================

def test_canonical_game_key_extraction():
    """
    Verifies that extract_canonical_game_key extracts canonical date-team game codes
    from Kalshi tickers using regex -(2\\d[A-Z]{3}\\d{2}(?:\\d{4})?[A-Z]{4,8}).
    """
    assert extract_canonical_game_key({"event_ticker": "KXSOCCER-26OCT26MCICHE"}) == "26OCT26MCICHE"
    assert extract_canonical_game_key({"ticker": "KXMLBHRR-26OCT262000MILTB"}) == "26OCT262000MILTB"
    assert extract_canonical_game_key({"event_ticker": "KXNBASTL-26OCT26CHIBOS"}) == "26OCT26CHIBOS"

    # Fallback to matchup string
    assert extract_canonical_game_key({"matchup": "New York Rangers vs LA Kings"}) == "newyorkrangersvslakings"


def test_intra_game_correlation_prevention():
    """
    Verifies that assemble_step_parlay enforces strictly <= 1 leg per canonical game_key,
    preventing correlated player props and game totals from the same match.
    """
    now_et = datetime.now(ZoneInfo("America/New_York"))

    # Three candidates in the same window:
    # 2 legs are from the same Lakers vs Celtics game (same canonical game_key: 26OCT26LALBOS)
    # 1 leg is from a different match (26OCT26GSWDEN)
    cand_correlated = [
        {
            "ticker": "LALBOS_PROP_LEBRON",
            "event_ticker": "KXNBAPTS-26OCT26LALBOS",
            "game_key": "26OCT26LALBOS",
            "sport": "NBA",
            "team": "LeBron James",
            "side": "YES",
            "price": 0.74,
            "confidence": 85.0,
            "priority_tier": 2,
            "prop_type": "Milestone Props",
            "line": "15+ Pts",
            "matchup": "LeBron James - Points",
            "start_dt": now_et + timedelta(hours=1),
        },
        {
            "ticker": "LALBOS_TOTAL_OVER",
            "event_ticker": "KXNBATOT-26OCT26LALBOS",
            "game_key": "26OCT26LALBOS",  # SAME MATCH!
            "sport": "NBA",
            "team": "Over 205.5",
            "side": "YES",
            "price": 0.75,
            "confidence": 84.0,
            "priority_tier": 1,
            "prop_type": "Floor Totals",
            "line": "205.5",
            "matchup": "Lakers vs Celtics",
            "start_dt": now_et + timedelta(hours=1),
        },
        {
            "ticker": "GSWDEN_TOTAL_OVER",
            "event_ticker": "KXNBATOT-26OCT26GSWDEN",
            "game_key": "26OCT26GSWDEN",  # DIFFERENT MATCH!
            "sport": "NBA",
            "team": "Over 200.5",
            "side": "YES",
            "price": 0.74,
            "confidence": 82.0,
            "priority_tier": 1,
            "prop_type": "Floor Totals",
            "line": "200.5",
            "matchup": "Warriors vs Nuggets",
            "start_dt": now_et + timedelta(hours=1),
        },
    ]

    ticket = LadderPicker.assemble_step_parlay(cand_correlated, target_wager=10.0)
    assert ticket is not None
    assert ticket["leg_count"] == 2

    game_keys_in_ticket = [l["game_key"] for l in ticket["legs"]]
    # Strictly unique game keys!
    assert len(game_keys_in_ticket) == len(set(game_keys_in_ticket))
    assert len(set(game_keys_in_ticket)) == 2

    # Verify both legs are from DIFFERENT matches
    assert "26OCT26LALBOS" in game_keys_in_ticket
    assert "26OCT26GSWDEN" in game_keys_in_ticket


# ============================================================================
# ROADMAP TEST: Full 10-Step Schedule Generation
# ============================================================================

def test_generate_full_10_step_roadmap():
    """
    Verifies that generate_full_10_step_roadmap builds a complete 10-step schedule
    projecting 100% rollover payouts without runtime errors.
    """
    steps = LadderPicker.generate_full_10_step_roadmap(
        base_stake=10.0, current_bankroll=10.0, current_step=1
    )
    assert len(steps) == 10
    assert steps[0]["step_number"] == 1
    assert steps[0]["status"] == "ACTIVE"
    assert steps[0]["wager"] == 10.0
    assert steps[0]["profit_pct"] >= 75.0

    # Rollover bankroll should compound across steps
    for i in range(1, 10):
        assert steps[i]["step_number"] == i + 1
        assert steps[i]["wager"] >= steps[i - 1]["wager"]
        assert steps[i]["combined_price"] <= 0.5714
