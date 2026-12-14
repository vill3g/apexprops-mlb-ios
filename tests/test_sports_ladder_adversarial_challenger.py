"""
Adversarial Stress-Testing Suite for Milestone M1 Pick Engine (LadderPicker).
Conducted by Challenger 2 (teamwork_preview_challenger_m1_2).

Mission:
1. Adversarial Correlation Testing:
   - Multiple player props (points, rebounds, assists) and game totals from the same match
     with different titles, descriptions, and market types.
   - Verify assemble_step_parlay NEVER includes > 1 leg per canonical match code.
2. Adversarial Futures & Period Testing:
   - Inject subtle futures (season wins, division champions, playoff qualifiers)
     and period/inning props (1st period, 1st half, 1st inning, NRFI/YRFI)
     with attractive odds (0.80) and high confidence (85%).
   - Verify extract_high_probability_candidates purges 100% of these markets.
3. Adversarial Tier Prioritization:
   - Mix Floor Totals with low confidence (75%) and Moneylines with very high confidence (95%).
   - Verify Tier 1 floor totals are strictly chosen before Tier 3 moneylines.
"""

import re
import random
import pytest
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo
from unittest.mock import patch
from typing import Dict, Any, List, Optional

from backend.sports_engine.ladder_picker import (
    LadderPicker,
    extract_canonical_game_key,
    is_futures_or_period,
    classify_candidate_safety_tier,
    MAX_COMBINED_PRICE,
)


# ============================================================================
# 1. ADVERSARIAL CORRELATION STRESS HARNESS
# ============================================================================

def test_adversarial_correlation_player_props_and_totals():
    """
    Stress-tests that assemble_step_parlay NEVER selects more than 1 leg from the same match,
    even when candidates comprise multiple player props (points, rebounds, assists) and game totals
    with completely distinct event titles, descriptions, and market types.
    """
    now_et = datetime.now(ZoneInfo("America/New_York"))
    start_time = now_et + timedelta(hours=1)

    # Match A: 26OCT26LALBOS (5 props from same game)
    match_a_props = [
        {
            "ticker": "KXNBAPTS-26OCT26LALBOS-LBJ22",
            "event_ticker": "KXNBAPTS-26OCT26LALBOS",
            "game_key": "26OCT26LALBOS",
            "sport": "NBA",
            "team": "LeBron James",
            "side": "YES",
            "price": 0.74,
            "confidence": 88.0,
            "priority_tier": 2,
            "prop_type": "Milestone Props",
            "line": "22.5 Pts",
            "matchup": "LeBron James Points",
            "start_dt": start_time,
            "start_time_iso": start_time.isoformat(),
        },
        {
            "ticker": "KXNBAREB-26OCT26LALBOS-AD11",
            "event_ticker": "KXNBAREB-26OCT26LALBOS",
            "game_key": "26OCT26LALBOS",
            "sport": "NBA",
            "team": "Anthony Davis",
            "side": "YES",
            "price": 0.75,
            "confidence": 87.0,
            "priority_tier": 2,
            "prop_type": "Milestone Props",
            "line": "11.5 Reb",
            "matchup": "Anthony Davis Rebounds",
            "start_dt": start_time,
            "start_time_iso": start_time.isoformat(),
        },
        {
            "ticker": "KXNBAAST-26OCT26LALBOS-DLO5",
            "event_ticker": "KXNBAAST-26OCT26LALBOS",
            "game_key": "26OCT26LALBOS",
            "sport": "NBA",
            "team": "D'Angelo Russell",
            "side": "YES",
            "price": 0.73,
            "confidence": 86.0,
            "priority_tier": 2,
            "prop_type": "Milestone Props",
            "line": "5.5 Ast",
            "matchup": "D'Angelo Russell Assists",
            "start_dt": start_time,
            "start_time_iso": start_time.isoformat(),
        },
        {
            "ticker": "KXNBATOT-26OCT26LALBOS-O215",
            "event_ticker": "KXNBATOT-26OCT26LALBOS",
            "game_key": "26OCT26LALBOS",
            "sport": "NBA",
            "team": "Over 215.5",
            "side": "YES",
            "price": 0.75,
            "confidence": 85.0,
            "priority_tier": 1,
            "prop_type": "Floor Totals",
            "line": "215.5",
            "matchup": "Los Angeles Lakers vs Boston Celtics Total",
            "start_dt": start_time,
            "start_time_iso": start_time.isoformat(),
        },
        {
            "ticker": "KXNBAPTS-26OCT26LALBOS-TAT25",
            "event_ticker": "KXNBAPTS-26OCT26LALBOS",
            "game_key": "26OCT26LALBOS",
            "sport": "NBA",
            "team": "Jayson Tatum",
            "side": "YES",
            "price": 0.74,
            "confidence": 89.0,
            "priority_tier": 2,
            "prop_type": "Milestone Props",
            "line": "25.5 Pts",
            "matchup": "Jayson Tatum Points",
            "start_dt": start_time,
            "start_time_iso": start_time.isoformat(),
        },
    ]

    # Additional distinct matches in the same window
    match_b = {
        "ticker": "KXNBATOT-26OCT26GSWDEN-O210",
        "event_ticker": "KXNBATOT-26OCT26GSWDEN",
        "game_key": "26OCT26GSWDEN",
        "sport": "NBA",
        "team": "Over 210.5",
        "side": "YES",
        "price": 0.74,
        "confidence": 80.0,
        "priority_tier": 1,
        "prop_type": "Floor Totals",
        "line": "210.5",
        "matchup": "Golden State Warriors vs Denver Nuggets",
        "start_dt": start_time,
        "start_time_iso": start_time.isoformat(),
    }
    match_c = {
        "ticker": "KXSOCTOT-26OCT26MCICHE-O05",
        "event_ticker": "KXSOCTOT-26OCT26MCICHE",
        "game_key": "26OCT26MCICHE",
        "sport": "SOC",
        "team": "Over 0.5",
        "side": "YES",
        "price": 0.75,
        "confidence": 81.0,
        "priority_tier": 1,
        "prop_type": "Floor Totals",
        "line": "0.5",
        "matchup": "Manchester City vs Chelsea",
        "start_dt": start_time,
        "start_time_iso": start_time.isoformat(),
    }
    match_d = {
        "ticker": "KXNHLTOT-26OCT26NYRBOS-O25",
        "event_ticker": "KXNHLTOT-26OCT26NYRBOS",
        "game_key": "26OCT26NYRBOS",
        "sport": "NHL",
        "team": "Over 2.5",
        "side": "YES",
        "price": 0.76,
        "confidence": 79.0,
        "priority_tier": 1,
        "prop_type": "Floor Totals",
        "line": "2.5",
        "matchup": "NY Rangers vs Boston Bruins",
        "start_dt": start_time,
        "start_time_iso": start_time.isoformat(),
    }

    all_candidates = match_a_props + [match_b, match_c, match_d]

    # Deterministic test
    parlay = LadderPicker.assemble_step_parlay(all_candidates, target_wager=10.0)
    assert parlay is not None, "Failed to assemble parlay from valid candidates"
    game_keys = [l["game_key"] for l in parlay["legs"]]
    assert len(game_keys) == len(set(game_keys)), f"Duplicate game keys found in parlay: {game_keys}"
    assert game_keys.count("26OCT26LALBOS") <= 1, f"Multiple legs from 26OCT26LALBOS in parlay: {game_keys}"

    # Randomized stress test: 500 trials with randomized order, prices, and confidences
    rng = random.Random(42)
    for trial in range(500):
        # Perturb prices and confidences slightly
        shuffled = list(all_candidates)
        rng.shuffle(shuffled)
        test_cands = []
        for c in shuffled:
            cand_copy = dict(c)
            cand_copy["price"] = round(rng.uniform(0.72, 0.82), 2)
            cand_copy["confidence"] = round(rng.uniform(75.0, 92.0), 1)
            test_cands.append(cand_copy)

        res = LadderPicker.assemble_step_parlay(test_cands, target_wager=10.0)
        if res is not None:
            res_keys = [l["game_key"] for l in res["legs"]]
            assert len(res_keys) == len(set(res_keys)), f"Trial {trial}: duplicate game keys {res_keys}"
            assert res_keys.count("26OCT26LALBOS") <= 1, f"Trial {trial}: multiple legs from match A: {res_keys}"
            assert res["combined_price"] <= MAX_COMBINED_PRICE


# ============================================================================
# 2. ADVERSARIAL FUTURES & PERIOD PROPS STRESS HARNESS
# ============================================================================

ADVERSARIAL_FUTURES_AND_PERIOD_PAYLOADS = [
    # 1. Season wins with standard ticker
    {
        "ticker": "KXNFLWINS-26KC-12",
        "event_ticker": "KXNFLWINS-26KC-12",
        "sport": "NFL",
        "title": "Kansas City Chiefs 2026 Season Wins",
        "sub_title": "Regular Season Total",
        "prop_type": "Futures",
        "ai_pick": "Over 11.5",
        "confidence_pct": 85.0,
        "price": 0.80,
    },
    # 2. Season wins with non-standard ticker (no 'WINS' in ticker, title has 'Season Wins')
    {
        "ticker": "KXNFL-26KC-O11",
        "event_ticker": "KXNFL-26KC-O11",
        "sport": "NFL",
        "title": "Kansas City Chiefs 2026 Season Wins Over 11.5",
        "prop_type": "Special",
        "ai_pick": "Chiefs",
        "confidence_pct": 85.0,
        "price": 0.80,
    },
    # 3. Division Champion with DIV in ticker
    {
        "ticker": "KXNFLDIV-26BUF",
        "event_ticker": "KXNFLDIV-26BUF",
        "sport": "NFL",
        "title": "AFC East Division Champion",
        "prop_type": "Special",
        "ai_pick": "Bills",
        "confidence_pct": 85.0,
        "price": 0.80,
    },
    # 4. Division Winner (title has 'Division Winner', ticker has 'KXNFL-26BUF-DIV')
    {
        "ticker": "KXNFL-26BUF-DIV",
        "event_ticker": "KXNFL-26BUF-DIV",
        "sport": "NFL",
        "title": "Buffalo Bills AFC East Division Winner",
        "prop_type": "Special",
        "ai_pick": "Bills",
        "confidence_pct": 85.0,
        "price": 0.80,
    },
    # 5. Playoff Qualifier
    {
        "ticker": "KXNFLPO-26KC",
        "event_ticker": "KXNFLPO-26KC",
        "sport": "NFL",
        "title": "Kansas City Chiefs Playoff Qualifier",
        "prop_type": "Special",
        "ai_pick": "Chiefs",
        "confidence_pct": 85.0,
        "price": 0.80,
    },
    # 6. NBA to Make Playoffs
    {
        "ticker": "KXNBAPLAYOFF-26LAL",
        "event_ticker": "KXNBAPLAYOFF-26LAL",
        "sport": "NBA",
        "title": "Los Angeles Lakers to Make Playoffs",
        "prop_type": "Special",
        "ai_pick": "Lakers",
        "confidence_pct": 85.0,
        "price": 0.80,
    },
    # 7. Championship futures (Super Bowl)
    {
        "ticker": "KXNFL-26SUPERBOWL",
        "event_ticker": "KXNFL-26SUPERBOWL",
        "sport": "NFL",
        "title": "Super Bowl LXI Winner",
        "prop_type": "Special",
        "ai_pick": "Chiefs",
        "confidence_pct": 85.0,
        "price": 0.80,
    },
    # 8. 1st Period Winner with 1P in ticker
    {
        "ticker": "KXNHL1P-26OCT26BOSNYR",
        "event_ticker": "KXNHL1P-26OCT26BOSNYR",
        "sport": "NHL",
        "title": "1st Period Winner",
        "prop_type": "Period",
        "ai_pick": "Bruins",
        "confidence_pct": 85.0,
        "price": 0.80,
    },
    # 9. 1st Period Goals with P1 in ticker (non-standard 1P)
    {
        "ticker": "KXNHL-26OCT26BOSNYR-P1",
        "event_ticker": "KXNHL-26OCT26BOSNYR-P1",
        "sport": "NHL",
        "title": "1st Period Goals Over 1.5",
        "prop_type": "Goals",
        "ai_pick": "Over 1.5",
        "confidence_pct": 85.0,
        "price": 0.80,
    },
    # 10. 1st Half Over with 1H in ticker
    {
        "ticker": "KXNBA1H-26OCT26LALBOS",
        "event_ticker": "KXNBA1H-26OCT26LALBOS",
        "sport": "NBA",
        "title": "1st Half Over 110.5",
        "prop_type": "Period",
        "ai_pick": "Over 110.5",
        "confidence_pct": 85.0,
        "price": 0.80,
    },
    # 11. 1st Half with HALF1 in ticker
    {
        "ticker": "KXNBA-26OCT26LALBOS-HALF1",
        "event_ticker": "KXNBA-26OCT26LALBOS-HALF1",
        "sport": "NBA",
        "title": "1st Half Total Points Over 110.5",
        "prop_type": "Total",
        "ai_pick": "Over 110.5",
        "confidence_pct": 85.0,
        "price": 0.80,
    },
    # 12. 1st Inning Runs with INNING in ticker
    {
        "ticker": "KXMLB1INNING-26OCT26NYYTOR",
        "event_ticker": "KXMLB1INNING-26OCT26NYYTOR",
        "sport": "MLB",
        "title": "1st Inning Runs",
        "prop_type": "Inning",
        "ai_pick": "Over 0.5",
        "confidence_pct": 85.0,
        "price": 0.80,
    },
    # 13. 1st Inning Runs with INN1 in ticker
    {
        "ticker": "KXMLB-26OCT26NYYTOR-INN1",
        "event_ticker": "KXMLB-26OCT26NYYTOR-INN1",
        "sport": "MLB",
        "title": "1st Inning Over 0.5 Runs",
        "prop_type": "Total",
        "ai_pick": "Over 0.5",
        "confidence_pct": 85.0,
        "price": 0.80,
    },
    # 14. NRFI (No Run First Inning)
    {
        "ticker": "KXMLBNRFI-26OCT26NYYTOR",
        "event_ticker": "KXMLBNRFI-26OCT26NYYTOR",
        "sport": "MLB",
        "title": "NRFI - No Run First Inning",
        "prop_type": "Total",
        "ai_pick": "YES",
        "confidence_pct": 85.0,
        "price": 0.80,
    },
]


def test_adversarial_futures_and_period_purge():
    """
    Stress-tests that extract_high_probability_candidates purges 100% of subtle futures
    (season wins, division champions, playoff qualifiers) and period/inning props
    (1st period, 1st half, 1st inning, NRFI/YRFI) with attractive odds (0.80) and high confidence (85%).
    FAILS when markets leak through the filter!
    """
    now_et = datetime.now(ZoneInfo("America/New_York"))
    future_epoch = (now_et + timedelta(hours=3)).timestamp()

    adversarial_markets = []
    for m in ADVERSARIAL_FUTURES_AND_PERIOD_PAYLOADS:
        item = dict(m)
        item["start_epoch"] = future_epoch
        item["status"] = "active"
        item["markets"] = [{"ticker": item["ticker"], "yes_ask_dollars": item["price"], "side": "YES"}]
        adversarial_markets.append(item)

    # Valid candidate to ensure pipeline functions and doesn't return empty for everything
    valid_market = {
        "ticker": "KXSOCTOT-26OCT26MCICHE-O05",
        "event_ticker": "KXSOCTOT-26OCT26MCICHE",
        "sport": "SOC",
        "title": "Manchester City vs Chelsea Over 0.5 Goals",
        "prop_type": "Floor Totals",
        "strategy_tag": "FLOOR_TOTALS",
        "ai_pick": "Over 0.5",
        "confidence_pct": 80.0,
        "price": 0.75,
        "start_epoch": future_epoch,
        "status": "active",
        "markets": [{"ticker": "KXSOCTOT-26OCT26MCICHE-O05", "yes_ask_dollars": 0.75, "side": "YES"}],
    }
    adversarial_markets.append(valid_market)

    with patch("backend.routes.engine_sports.fetch_sports_events_data", return_value=adversarial_markets):
        candidates = LadderPicker.extract_high_probability_candidates()

    cand_tickers = [c["ticker"] for c in candidates]

    # The valid game total must pass
    assert "KXSOCTOT-26OCT26MCICHE-O05" in cand_tickers, "Valid Floor Total was erroneously dropped"

    purged_tickers = [m["ticker"] for m in ADVERSARIAL_FUTURES_AND_PERIOD_PAYLOADS]
    leaked = [t for t in purged_tickers if t in cand_tickers]

    print(f"\n[FUTURES_PERIOD_PURGE_AUDIT] Leaked markets count: {len(leaked)}/{len(purged_tickers)}")
    print(f"[FUTURES_PERIOD_PURGE_AUDIT] Leaked tickers: {leaked}")

    # EMPIRICAL ORACLE: 100% of these markets must be purged!
    assert len(leaked) == 0, f"extract_high_probability_candidates leaked {len(leaked)} futures/period markets: {leaked}"


# ============================================================================
# 3. ADVERSARIAL TIER PRIORITIZATION STRESS HARNESS
# ============================================================================

def test_adversarial_tier_prioritization_floor_totals_vs_moneylines():
    """
    Stress-tests that assemble_step_parlay strictly chooses Tier 1 floor totals
    before Tier 3 moneylines, even when floor totals have minimum confidence (75%)
    and moneylines have very high confidence (95%).
    """
    now_et = datetime.now(ZoneInfo("America/New_York"))
    start_time = now_et + timedelta(hours=1)

    # 3 Floor Totals with low confidence (75%)
    floor_totals = [
        {
            "ticker": f"FLOOR_TOTAL_{i}",
            "event_ticker": f"KXSOC-26OCT26GM{i}",
            "game_key": f"26OCT26GM{i}",
            "sport": "SOC",
            "team": "Over 0.5",
            "side": "YES",
            "price": 0.74,
            "confidence": 75.0,  # Minimum required confidence
            "priority_tier": 1,
            "prop_type": "Floor Totals",
            "line": "0.5",
            "matchup": f"Soccer Match {i}",
            "start_dt": start_time,
            "start_time_iso": start_time.isoformat(),
        }
        for i in range(1, 4)
    ]

    # 3 Moneylines with very high confidence (95%)
    moneylines = [
        {
            "ticker": f"MONEYLINE_{i}",
            "event_ticker": f"KXNBA-26OCT26ML{i}",
            "game_key": f"26OCT26ML{i}",
            "sport": "NBA",
            "team": f"Team {i}",
            "side": "YES",
            "price": 0.75,
            "confidence": 95.0,  # Very high confidence
            "priority_tier": 3,
            "prop_type": "Heavy Moneyline",
            "line": "ML",
            "matchup": f"NBA Game {i}",
            "start_dt": start_time,
            "start_time_iso": start_time.isoformat(),
        }
        for i in range(1, 4)
    ]

    all_cands = floor_totals + moneylines

    # Test 1: Standard 2-leg parlay assembly
    parlay = LadderPicker.assemble_step_parlay(all_cands, target_wager=10.0)
    assert parlay is not None
    selected_tickers = [l["ticker"] for l in parlay["legs"]]
    selected_tiers = [l["priority_tier"] for l in parlay["legs"]]

    # Both legs must be Tier 1 Floor Totals!
    assert all(t == 1 for t in selected_tiers), f"Expected strictly Tier 1 legs, got tiers: {selected_tiers}"
    assert "FLOOR_TOTAL_1" in selected_tickers
    assert "FLOOR_TOTAL_2" in selected_tickers
    assert not any("MONEYLINE" in t for t in selected_tickers), f"Moneylines erroneously selected: {selected_tickers}"

    # Test 2: Auto-escalation scenario (2 legs @ 0.78 exceed 0.5714 -> need 3rd leg)
    # 3 Floor Totals @ 0.78 (product = 0.4746 <= 0.5714)
    # 3 Moneylines @ 0.75 (conf 95%)
    floor_totals_hi = [
        {
            "ticker": f"FLOOR_TOTAL_HI_{i}",
            "event_ticker": f"KXSOC-26OCT26GM{i}",
            "game_key": f"26OCT26GM{i}",
            "sport": "SOC",
            "team": "Over 0.5",
            "side": "YES",
            "price": 0.78,
            "confidence": 75.0,
            "priority_tier": 1,
            "prop_type": "Floor Totals",
            "line": "0.5",
            "matchup": f"Soccer Match {i}",
            "start_dt": start_time,
            "start_time_iso": start_time.isoformat(),
        }
        for i in range(1, 4)
    ]
    escalation_cands = floor_totals_hi + moneylines
    parlay_esc = LadderPicker.assemble_step_parlay(escalation_cands, target_wager=10.0)
    assert parlay_esc is not None
    assert parlay_esc["leg_count"] == 3
    esc_tiers = [l["priority_tier"] for l in parlay_esc["legs"]]
    assert all(t == 1 for t in esc_tiers), f"Expected all 3 legs to be Tier 1, got tiers: {esc_tiers}"
    assert not any("MONEYLINE" in l["ticker"] for l in parlay_esc["legs"])

    # Test 3: Randomized stress test: 200 trials with randomized order
    rng = random.Random(1337)
    for trial in range(200):
        mixed = list(all_cands)
        rng.shuffle(mixed)
        res = LadderPicker.assemble_step_parlay(mixed, target_wager=10.0)
        assert res is not None
        assert all(l["priority_tier"] == 1 for l in res["legs"]), (
            f"Trial {trial}: Non-Tier-1 leg selected in parlay: {[l['ticker'] for l in res['legs']]}"
        )
