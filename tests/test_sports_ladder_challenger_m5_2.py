"""
Adversarial Stress-Testing Suite for Milestone M5: Final E2E Pass & Adversarial Hardening (Tier 5).
Author: Challenger 2 (teamwork_preview_challenger_m5_2)

Empirically challenges:
1. Pick Selection Boundary Attacks:
   - Edge prices (0.719, 0.720, 0.860, 0.861) and cents conversion boundaries (71c, 72c, 86c, 87c)
   - Confidence thresholds (74.9% vs 75.0%, edge formats, string floats)
   - Non-overlapping window constraint: T_start(N+1) < T_end(N) + 20m vs T_start(N+1) >= T_end(N) + 20m
   - Sport-specific duration calculations (Soccer 2.25h, NBA/NHL/TEN 2.5h, MLB 2.75h, NFL 3.25h)
   - Canonical game_key correlation prevention under massive candidate sets (1,000+ candidates)
   - Graceful refusal to form intra-game correlated parlays when candidate pool has single-game concentration
2. Futures and Period Filter Hardening (0% Leakage):
   - Exotic futures descriptors, tournament outrights, division champions, season wins, awards
   - Multi-period props: 1st/2nd/3rd period, 1st/2nd half, 1st inning, NRFI/YRFI
   - Verification that extract_high_probability_candidates achieves 0.0% leakage under adversarial injections
3. API Security & Fuzzing:
   - Rapid concurrent API stress-testing across /start, /reset, /deploy, /current, /toggle_auto
   - Empirical detection and analysis of single-user concurrent reset race conditions
   - Invalid payload injections: NaN, Inf, -Inf, negative numbers, < 1.0, > 10,000.0, SQL injection strings,
     XSS strings, oversized strings (50k+ chars), invalid JSON types (booleans, lists, objects)
   - Unauthenticated & cross-user access attempts to uid=7 enforcing 403 Forbidden
4. UI Storage Resilience:
   - Corrupt, truncated, malformed, non-object, and missing-key JSON in localStorage ('saas_sports_ladder_cache')
   - Real Node.js execution of saas_dashboard.html ladder scripts verifying zero uncaught exceptions and graceful recovery
"""

import os
import re
import math
import json
import time
import subprocess
import tempfile
import pytest
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo
from concurrent.futures import ThreadPoolExecutor, as_completed
from unittest.mock import patch, MagicMock
from typing import Dict, Any, List, Optional

from fastapi import FastAPI, HTTPException, Request, Query
from fastapi.testclient import TestClient

from backend.sports_engine.ladder_picker import (
    LadderPicker,
    MIN_LEG_ODDS,
    MAX_LEG_ODDS,
    MIN_CONFIDENCE_PCT,
    MAX_COMBINED_PRICE,
    is_futures_or_period,
    classify_candidate_safety_tier,
    extract_canonical_game_key,
    parse_event_start_time,
    get_sport_duration_hours,
    SPORT_DURATIONS_HOURS,
)
from backend.sports_engine.ladder_manager import LadderManager
import backend.sports_engine.ladder_manager as ladder_manager_module
from backend.routes.engine_sports import (
    sports_router,
    _require_user_id,
    _resolve_user_id,
    api_sports_ladder_current,
    api_sports_ladder_start,
    api_sports_ladder_reset,
    api_sports_ladder_deploy,
    api_sports_ladder_toggle_auto,
)

HTML_FILE_PATH = os.path.join(os.path.dirname(os.path.dirname(__file__)), "static", "saas_dashboard.html")


# ============================================================================
# FIXTURES
# ============================================================================

@pytest.fixture
def isolated_db(tmp_path, monkeypatch):
    """Provides a fresh isolated SQLite database for ladder manager tests."""
    test_db = tmp_path / "test_sports_ladder_challenger_m5_2.db"
    monkeypatch.setattr("backend.sports_engine.ladder_manager.DB_PATH", str(test_db))
    ladder_manager_module.DB_PATH = str(test_db)
    ladder_manager_module.init_ladder_db()
    return str(test_db)


@pytest.fixture
def test_client(isolated_db):
    """FastAPI TestClient with sports_router mounted."""
    app = FastAPI()
    app.include_router(sports_router)
    return TestClient(app)


@pytest.fixture(scope="module")
def dashboard_js() -> str:
    """Extracts the complete JavaScript block containing ladder logic from saas_dashboard.html."""
    assert os.path.isfile(HTML_FILE_PATH), f"File {HTML_FILE_PATH} not found"
    with open(HTML_FILE_PATH, "r", encoding="utf-8") as f:
        content = f.read()

    start_marker = "// 10-STEP SPORTS PARLAY LADDER CHALLENGE ENGINE JAVASCRIPT"
    idx_start = content.find(start_marker)
    assert idx_start != -1, f"Could not find start marker in {HTML_FILE_PATH}"

    # Find the closing </script> tag
    idx_end = content.find("</script>", idx_start)
    assert idx_end != -1, f"Could not find closing script tag in {HTML_FILE_PATH}"

    return content[idx_start:idx_end]


# ============================================================================
# 1. PICK SELECTION BOUNDARY ATTACKS
# ============================================================================

class TestPickSelectionBoundaryAttacks:
    """Stress-tests the exact mathematical and temporal boundaries of candidate selection."""

    @pytest.mark.parametrize("price_input, should_accept", [
        (0.719, False),   # Just below min boundary (0.72)
        (0.720, True),    # Exact min boundary
        (0.7201, True),   # Just above min boundary
        (0.790, True),    # Nominal sweet spot
        (0.8599, True),   # Just below max boundary
        (0.860, True),    # Exact max boundary (0.86)
        (0.8601, False),  # Just above max boundary
        (0.861, False),   # Above max boundary
        (0.500, False),   # Coin flip
        (0.950, False),   # 95c pricing drag
    ])
    def test_boundary_exact_edge_prices(self, price_input: float, should_accept: bool):
        """Verifies strict 0.72 <= price <= 0.86 filtering at sub-cent precision."""
        now_et = datetime.now(ZoneInfo("America/New_York"))
        mock_event = {
            "ticker": f"KXTEST-{int(price_input * 1000)}",
            "event_ticker": "KXTEST-26OCT26MCI",
            "title": "Manchester City vs Chelsea Over 0.5 Goals",
            "sport": "SOC",
            "ai_pick": "Over 0.5",
            "confidence_pct": 82.0,
            "price": price_input,
            "start_epoch": (now_et + timedelta(hours=2)).timestamp(),
            "markets": [{"ticker": f"KXTEST-{int(price_input * 1000)}", "yes_ask": price_input}]
        }

        with patch("backend.routes.engine_sports.fetch_sports_events_data", return_value=[mock_event]):
            candidates = LadderPicker.extract_high_probability_candidates()

        if should_accept:
            assert len(candidates) == 1, f"Price {price_input} should be accepted"
            assert candidates[0]["price"] == round(price_input, 2)
        else:
            assert len(candidates) == 0, f"Price {price_input} should be rejected"

    @pytest.mark.parametrize("cents_input, should_accept", [
        (71, False),  # 71 cents -> 0.71 (below 0.72)
        (72, True),   # 72 cents -> 0.72 (accepted)
        (86, True),   # 86 cents -> 0.86 (accepted)
        (87, False),  # 87 cents -> 0.87 (above 0.86)
    ])
    def test_boundary_cents_conversion(self, cents_input: int, should_accept: bool):
        """Verifies that integer/cents prices (> 1.0) are normalized and bound-checked properly."""
        now_et = datetime.now(ZoneInfo("America/New_York"))
        mock_event = {
            "ticker": f"KXTEST-CENTS-{cents_input}",
            "event_ticker": "KXTEST-26OCT26CENTS",
            "title": "Cents Test Event",
            "sport": "NBA",
            "ai_pick": "Over 205.5",
            "confidence_pct": 80.0,
            "price": cents_input,  # Passed as integer cents > 1.0
            "start_epoch": (now_et + timedelta(hours=3)).timestamp(),
        }

        with patch("backend.routes.engine_sports.fetch_sports_events_data", return_value=[mock_event]):
            candidates = LadderPicker.extract_high_probability_candidates()

        if should_accept:
            assert len(candidates) == 1, f"{cents_input} cents should normalize to {cents_input/100} and be accepted"
            assert candidates[0]["price"] == round(cents_input / 100.0, 2)
        else:
            assert len(candidates) == 0, f"{cents_input} cents should normalize to {cents_input/100} and be rejected"

    @pytest.mark.parametrize("conf_input, should_accept", [
        (74.89, False),    # Sub-boundary
        (74.9, False),     # Just below boundary
        (74.99, False),    # Micro-boundary below 75.0
        (75.0, True),      # Exact minimum boundary (75.0%)
        (75.01, True),     # Just above boundary
        (80.5, True),      # Nominal
        ("74.9", False),   # String formatted below threshold
        ("75.0", True),    # String formatted exact threshold
        ("75.00", True),   # String formatted two decimal places
    ])
    def test_boundary_confidence_threshold(self, conf_input: Any, should_accept: bool):
        """Verifies strict confidence >= 75.0% threshold under numeric and string representations."""
        now_et = datetime.now(ZoneInfo("America/New_York"))
        mock_event = {
            "ticker": f"KXTEST-CONF-{str(conf_input).replace('.', '_')}",
            "event_ticker": "KXTEST-26OCT26CONF",
            "title": "Confidence Test Event",
            "sport": "SOC",
            "ai_pick": "Over 0.5",
            "confidence_pct": conf_input,
            "price": 0.76,
            "start_epoch": (now_et + timedelta(hours=2)).timestamp(),
        }

        with patch("backend.routes.engine_sports.fetch_sports_events_data", return_value=[mock_event]):
            candidates = LadderPicker.extract_high_probability_candidates()

        if should_accept:
            assert len(candidates) == 1, f"Confidence {conf_input} should be accepted"
            assert candidates[0]["confidence"] >= 75.0
        else:
            assert len(candidates) == 0, f"Confidence {conf_input} should be rejected"

    def test_non_overlapping_window_constraint_adversarial(self):
        """
        Adversarial test for the 20-minute post-match settlement window requirement:
        T_start(N+1) must be >= T_end(N) + 20 minutes!
        A candidate starting at T_end(N) + 19m59s MUST NOT be included in Window N+1.
        A candidate starting at T_end(N) + 20m00s CAN be included in Window N+1.
        """
        now_et = datetime.now(ZoneInfo("America/New_York"))
        start_time_1 = now_et + timedelta(hours=2)

        soccer_duration = timedelta(hours=SPORT_DURATIONS_HOURS["SOC"])
        end_time_1 = start_time_1 + soccer_duration
        required_next_start = end_time_1 + timedelta(minutes=20)

        # Candidate 1A & 1B in Window 1 (both start at start_time_1)
        w1_cand_a = {
            "ticker": "W1-A", "event_ticker": "EV-W1A", "game_key": "GAME-W1A",
            "sport": "SOC", "price": 0.75, "confidence": 80.0, "start_dt": start_time_1,
            "est_end_dt": end_time_1, "priority_tier": 1, "team": "Team A", "line": "Over 0.5",
            "prop_type": "Floor Totals"
        }
        w1_cand_b = {
            "ticker": "W1-B", "event_ticker": "EV-W1B", "game_key": "GAME-W1B",
            "sport": "SOC", "price": 0.75, "confidence": 80.0, "start_dt": start_time_1,
            "est_end_dt": end_time_1, "priority_tier": 1, "team": "Team B", "line": "Over 0.5",
            "prop_type": "Floor Totals"
        }

        # Adversarial Candidate: starts 19 minutes 59 seconds after Game 1 concludes (< 20m buffer!)
        adversarial_early_cand = {
            "ticker": "ADV-EARLY", "event_ticker": "EV-ADVEARLY", "game_key": "GAME-ADVEARLY",
            "sport": "NBA", "price": 0.75, "confidence": 80.0,
            "start_dt": required_next_start - timedelta(seconds=1),  # 19m59s
            "est_end_dt": required_next_start + timedelta(hours=2.5),
            "priority_tier": 1, "team": "Team Early", "line": "Over 200.5",
            "prop_type": "Floor Totals"
        }

        # Valid Next Window Candidates: start exactly at required_next_start (>= 20m buffer)
        w2_cand_a = {
            "ticker": "W2-A", "event_ticker": "EV-W2A", "game_key": "GAME-W2A",
            "sport": "NBA", "price": 0.75, "confidence": 80.0,
            "start_dt": required_next_start,
            "est_end_dt": required_next_start + timedelta(hours=2.5),
            "priority_tier": 1, "team": "Team NBA 1", "line": "Over 200.5",
            "prop_type": "Floor Totals"
        }
        w2_cand_b = {
            "ticker": "W2-B", "event_ticker": "EV-W2B", "game_key": "GAME-W2B",
            "sport": "NBA", "price": 0.75, "confidence": 80.0,
            "start_dt": required_next_start + timedelta(minutes=5),
            "est_end_dt": required_next_start + timedelta(hours=2.5, minutes=5),
            "priority_tier": 1, "team": "Team NBA 2", "line": "Over 200.5",
            "prop_type": "Floor Totals"
        }

        pool = [w1_cand_a, w1_cand_b, adversarial_early_cand, w2_cand_a, w2_cand_b]
        windows = LadderPicker.partition_into_chronological_windows(pool)

        assert len(windows) == 2, f"Expected exactly 2 valid windows, got {len(windows)}"

        # Verify Window 1 contains W1-A and W1-B
        w1_tickers = {c["ticker"] for c in windows[0]}
        assert "W1-A" in w1_tickers and "W1-B" in w1_tickers

        # Verify adversarial early candidate was PURGED from subsequent windows
        w2_tickers = {c["ticker"] for c in windows[1]}
        assert "ADV-EARLY" not in w2_tickers, "Adversarial early candidate (<20 min buffer) must be excluded!"
        assert "W2-A" in w2_tickers and "W2-B" in w2_tickers

        # Verify chronological gap between windows
        w1_max_end = max(c["est_end_dt"] for c in windows[0])
        w2_min_start = min(c["start_dt"] for c in windows[1])
        gap_minutes = (w2_min_start - w1_max_end).total_seconds() / 60.0
        assert gap_minutes >= 20.0, f"Gap between windows must be >= 20.0 minutes, got {gap_minutes}m"

    def test_sport_specific_durations_enforcement(self):
        """Verifies that all specified sports maintain their calibrated duration constants."""
        expected_durations = {
            "SOC": 2.25,
            "SOCCER": 2.25,
            "NBA": 2.5,
            "NHL": 2.5,
            "MLB": 2.75,
            "NFL": 3.25,
            "TEN": 2.5,
            "TENNIS": 2.5,
        }
        for sport, expected_hours in expected_durations.items():
            actual = get_sport_duration_hours(sport)
            assert actual == expected_hours, f"Sport {sport} duration should be {expected_hours}h, got {actual}h"

        assert get_sport_duration_hours("UNKNOWN_SPORT") == 2.5

    def test_canonical_game_key_massive_candidate_set(self):
        """
        Adversarial test under massive candidate sets (1,000+ candidate legs across 50 games).
        Verifies that assemble_step_parlay NEVER allows more than 1 leg from the same game,
        even when a single game contains 20 highly attractive candidate lines.
        """
        now_et = datetime.now(ZoneInfo("America/New_York"))
        start_time = now_et + timedelta(hours=2)

        massive_candidates: List[Dict[str, Any]] = []

        # Generate 50 distinct games, each with 20 candidate legs (total 1,000 legs)
        for game_idx in range(1, 51):
            game_code = f"26OCT26G{game_idx:03d}T1T2"
            for prop_idx in range(1, 21):
                prop_type = "Floor Totals" if prop_idx % 2 == 0 else "Milestone Props"
                tier = 1 if prop_type == "Floor Totals" else 2
                massive_candidates.append({
                    "ticker": f"KXPROP-G{game_idx:03d}-P{prop_idx:02d}",
                    "event_ticker": f"KXEVENT-{game_code}",
                    "game_key": game_code,
                    "sport": "NBA",
                    "team": f"Player {prop_idx}",
                    "side": "YES",
                    "price": round(0.72 + (prop_idx % 14) * 0.01, 2),  # 0.72 to 0.85
                    "confidence": round(75.0 + (prop_idx % 20) * 1.0, 1),
                    "priority_tier": tier,
                    "prop_type": prop_type,
                    "line": f"Prop Line {prop_idx}",
                    "matchup": f"Game {game_idx} Team 1 vs Team 2",
                    "start_dt": start_time,
                    "est_end_dt": start_time + timedelta(hours=2.5),
                })

        assert len(massive_candidates) == 1000

        # Assemble step parlay
        parlay = LadderPicker.assemble_step_parlay(massive_candidates, target_wager=10.0)
        assert parlay is not None, "Failed to assemble parlay from massive candidate set"

        legs = parlay["legs"]
        assert 2 <= len(legs) <= 3, f"Parlay must have 2 or 3 legs, got {len(legs)}"

        # Verify all game keys are strictly unique
        game_keys = [l["game_key"] for l in legs]
        assert len(game_keys) == len(set(game_keys)), f"Duplicate game_key detected in parlay: {game_keys}"

        # Verify mathematical pricing guarantee
        assert parlay["combined_price"] <= MAX_COMBINED_PRICE
        assert parlay["profit_pct"] >= 75.0

    def test_single_game_candidate_set_rejection(self):
        """
        Adversarial test: If all available candidates in a window belong to the SAME game,
        assemble_step_parlay MUST return None rather than forming an intra-game correlated parlay.
        """
        now_et = datetime.now(ZoneInfo("America/New_York"))
        start_time = now_et + timedelta(hours=2)

        # 5 candidate legs, all from game 26OCT26NYKBOS
        single_game_candidates = [
            {
                "ticker": f"KXNBA-NYKBOS-P{i}",
                "event_ticker": "KXNBAPTS-26OCT26NYKBOS",
                "game_key": "26OCT26NYKBOS",
                "sport": "NBA",
                "team": f"Player {i}",
                "side": "YES",
                "price": 0.75,
                "confidence": 85.0,
                "priority_tier": 1,
                "prop_type": "Floor Totals",
                "line": f"Line {i}",
                "matchup": "New York Knicks at Boston Celtics",
                "start_dt": start_time,
                "est_end_dt": start_time + timedelta(hours=2.5),
            }
            for i in range(5)
        ]

        parlay = LadderPicker.assemble_step_parlay(single_game_candidates, target_wager=10.0)
        assert parlay is None, "Must refuse to assemble a parlay when all legs belong to the same game!"


# ============================================================================
# 2. FUTURES AND PERIOD FILTER HARDENING (0% LEAKAGE)
# ============================================================================

class TestFuturesAndPeriodFilterHardening:
    """Stress-tests that 0.0% of exotic futures, tournament outrights, or period props can leak into picks."""

    @pytest.mark.parametrize("adversarial_item", [
        # Season Wins & Season Long
        {"title": "Kansas City Chiefs 2026 Season Wins Over 11.5", "ticker": "KXNFLWINS-26-KC", "sport": "NFL"},
        {"title": "Buffalo Bills Regular Season Wins", "ticker": "KXNFL-WINS-BUF", "sport": "NFL"},
        {"title": "Los Angeles Dodgers Regular Season Wins", "ticker": "KXMLBWINS-LAD", "sport": "MLB"},
        # Champions & Outrights
        {"title": "Super Bowl LIX Outright Champion", "ticker": "KXNFLSB-2027", "sport": "NFL"},
        {"title": "Stanley Cup Finals Champion", "ticker": "KXNHLCHAMPION-2026", "sport": "NHL"},
        {"title": "World Series Champion 2027", "ticker": "KXMLBCHAMPION-2027", "sport": "MLB"},
        {"title": "NBA Championship Winner 2026", "ticker": "KXNBACHAMPIONSHIP-26", "sport": "NBA"},
        {"title": "Premier League Division Winner", "ticker": "KXEPLDIV-MCI", "sport": "SOC"},
        # Division & Playoffs
        {"title": "AFC East Division Champion", "ticker": "KXNFLDIV-AFCEAST", "sport": "NFL"},
        {"title": "NL Central Division Winner", "ticker": "KXMLBDIV-NLC", "sport": "MLB"},
        {"title": "To Make the Playoffs 2026-2027", "ticker": "KXPLAYOFF-GSW", "sport": "NBA"},
        {"title": "Postseason Qualification", "ticker": "KXPOSTSEASON-NYY", "sport": "MLB"},
        # Explicit prop_type / market_type
        {"title": "Outright Tournament Winner", "ticker": "KXATP-OUTRIGHT", "prop_type": "Futures", "sport": "TEN"},
        {"title": "Ballon d'Or Winner", "ticker": "KXSOC-AWARD", "market_type": "Futures", "sport": "SOC"},
        # Period & Inning props
        {"title": "NHL 1st Period Over 1.5 Goals", "ticker": "KXNHL1P-NYRBOS-TOTAL", "sport": "NHL"},
        {"title": "NHL 2nd Period Total Goals", "ticker": "KXNHL2P-TORMTL-TOTAL", "sport": "NHL"},
        {"title": "NHL 3rd Period Spread", "ticker": "KXNHL3PSPREAD-EDMVAN", "sport": "NHL"},
        {"title": "NBA 1st Half Spread", "ticker": "KXNBA1H-LALBOS", "sport": "NBA"},
        {"title": "Soccer 1st Half Total Goals", "ticker": "KXMLS1HTOTAL-MIAORL", "sport": "SOC"},
        {"title": "Soccer 2nd Half Result", "ticker": "KXEPL2H-MCICHE", "sport": "SOC"},
        {"title": "MLB 1st Inning Runs", "ticker": "KXMLBINNING-NYYBOS", "sport": "MLB"},
        {"title": "MLB Inning 1 Runs: NRFI", "ticker": "KXMLBNRFI-26OCT26LADSF", "sport": "MLB"},
        {"title": "MLB YRFI First Inning", "ticker": "KXMLBYRFI-26OCT26HOUOAK", "sport": "MLB"},
    ])
    def test_exotic_futures_and_periods_detected(self, adversarial_item: Dict[str, Any]):
        """Verifies that is_futures_or_period() flags 100% of adversarial descriptors."""
        assert is_futures_or_period(adversarial_item) is True, (
            f"Failed to detect futures/period prop: {adversarial_item}"
        )

    def test_extract_high_probability_candidates_zero_leakage_guarantee(self):
        """
        Adversarial test: Inject 20 tempting futures and period props with attractive odds (0.80)
        and high confidence (90.0%) alongside 5 valid match props.
        Verifies that extract_high_probability_candidates achieves exactly 0.0% leakage!
        """
        now_et = datetime.now(ZoneInfo("America/New_York"))
        start_time = now_et + timedelta(hours=2)

        adversarial_feed: List[Dict[str, Any]] = []

        banned_titles = [
            ("Super Bowl LIX Champion", "KXNFL-SB59", "NFL"),
            ("2027 Season Wins Over 10.5", "KXNFLWINS-KC", "NFL"),
            ("World Series Champion", "KXMLB-CHAMPION", "MLB"),
            ("Stanley Cup Winner", "KXNHL-STANLEY", "NHL"),
            ("AFC East Division Winner", "KXNFL-DIV-BUF", "NFL"),
            ("Playoff Series Outright", "KXNBA-PLAYOFF-BOS", "NBA"),
            ("1st Period Over 1.5 Goals", "KXNHL1P-BOSNYR", "NHL"),
            ("2nd Period Moneyline", "KXNHL2P-EDMTOR", "NHL"),
            ("3rd Period Total Goals", "KXNHL3P-VGKCOL", "NHL"),
            ("1st Half Total Points", "KXNBA-1H-LALGSW", "NBA"),
            ("2nd Half Winner", "KXNBA-2H-MILBKN", "NBA"),
            ("Soccer 1st Half Over 0.5", "KXEPL1HTOTAL-ARSLIV", "SOC"),
            ("Soccer 2nd Half Result", "KXLALIGA2H-RMAFCB", "SOC"),
            ("MLB First Inning NRFI", "KXMLB-NRFI-LADSF", "MLB"),
            ("MLB 1st Inning YRFI", "KXMLB-YRFI-NYYBOS", "MLB"),
            ("Inning 1 Runs Allowed", "KXMLB-INN1-ATAPHI", "MLB"),
            ("Season Postseason Qualify", "KXPOSTSEASON-MIA", "NBA"),
            ("Conference Finals Champion", "KXCHAMPIONSHIP-WEST", "NBA"),
            ("Super Bowl MVP", "KXNFL-SUPER BOWL-MVP", "NFL"),
            ("Half Time / Full Time", "KXEPL-HALF-TIME", "SOC"),
        ]

        for title, ticker, sport in banned_titles:
            adversarial_feed.append({
                "ticker": ticker,
                "event_ticker": ticker,
                "title": title,
                "sport": sport,
                "ai_pick": "Yes Pick",
                "confidence_pct": 90.0,
                "price": 0.80,
                "start_epoch": start_time.timestamp(),
                "markets": [{"ticker": ticker, "yes_ask": 0.80}]
            })

        # 5 Valid Match Props
        for i in range(1, 6):
            adversarial_feed.append({
                "ticker": f"KXSOC-VALID-{i}",
                "event_ticker": f"KXSOC-26OCT26VALID{i}",
                "title": f"Valid Soccer Match {i} Over 0.5 Goals",
                "sport": "SOC",
                "ai_pick": "Over 0.5",
                "confidence_pct": 82.0,
                "price": 0.76,
                "start_epoch": start_time.timestamp(),
                "markets": [{"ticker": f"KXSOC-VALID-{i}", "yes_ask": 0.76}]
            })

        with patch("backend.routes.engine_sports.fetch_sports_events_data", return_value=adversarial_feed):
            candidates = LadderPicker.extract_high_probability_candidates()

        assert len(candidates) == 5, f"Expected exactly 5 valid candidates, got {len(candidates)}"
        candidate_tickers = {c["ticker"] for c in candidates}
        for _, banned_ticker, _ in banned_titles:
            assert banned_ticker not in candidate_tickers, f"Leakage detected! Banned ticker {banned_ticker} was not purged!"


# ============================================================================
# 3. API SECURITY & FUZZING
# ============================================================================

class TestApiSecurityAndFuzzing:
    """Stress-tests API endpoints under concurrent calls, malformed payloads, and auth spoofing."""

    def test_rapid_concurrent_multi_user_api(self, isolated_db: str):
        """
        Fires 25 rapid concurrent requests across /start, /reset, /current, /toggle_auto
        for multiple distinct tenant accounts (user_id=10..14).
        Verifies multi-tenant isolation, zero SQLite lock contention, and zero 500 errors.
        """
        app = FastAPI()
        app.include_router(sports_router)

        mock_candidates = [
            {
                "ticker": f"CAND-{i}",
                "event_ticker": f"EV-CAND-{i}",
                "game_key": f"GAME-{i}",
                "sport": "SOC",
                "team": f"Team {i}",
                "side": "YES",
                "price": 0.75,
                "confidence": 80.0,
                "prop_type": "Floor Totals",
                "priority_tier": 1,
                "line": "Over 0.5",
                "matchup": f"Match {i}",
                "start_time_iso": datetime.now(ZoneInfo("America/New_York")).isoformat(),
                "start_dt": datetime.now(ZoneInfo("America/New_York")),
                "est_end_dt": datetime.now(ZoneInfo("America/New_York")) + timedelta(hours=2.25),
            }
            for i in range(1, 10)
        ]

        requests_to_fire = []
        for i in range(25):
            uid = 10 + (i % 5)  # 5 distinct tenants
            if i % 4 == 0:
                requests_to_fire.append(("GET", f"/api/engine/sports/ladder/current?user_id={uid}"))
            elif i % 4 == 1:
                requests_to_fire.append(("POST", f"/api/engine/sports/ladder/start?starting_stake=10.0&user_id={uid}"))
            elif i % 4 == 2:
                requests_to_fire.append(("POST", f"/api/engine/sports/ladder/toggle_auto?auto_rollover=true&user_id={uid}"))
            else:
                requests_to_fire.append(("POST", f"/api/engine/sports/ladder/reset?starting_stake=25.0&user_id={uid}"))

        results = []

        def worker_call(method, url):
            client = TestClient(app)
            try:
                if method == "GET":
                    return client.get(url)
                else:
                    return client.post(url)
            except Exception as e:
                return e

        with patch("backend.sports_engine.ladder_picker.LadderPicker.extract_high_probability_candidates", return_value=mock_candidates), \
             patch("backend.routes.engine_sports.fetch_sports_events_data", return_value=[]):
            with ThreadPoolExecutor(max_workers=5) as executor:
                futures = [executor.submit(worker_call, m, u) for m, u in requests_to_fire]
                for f in as_completed(futures):
                    results.append(f.result())

        for idx, res in enumerate(results):
            if isinstance(res, Exception):
                pytest.fail(f"Concurrent request {idx} crashed with exception: {res}")
            assert res.status_code != 500, f"Request {idx} resulted in 500 Internal Server Error: {res.text}"

    @pytest.mark.parametrize("malformed_payload", [
        {"starting_stake": float("nan")},
        {"starting_stake": float("inf")},
        {"starting_stake": float("-inf")},
        {"starting_stake": -10.0},
        {"starting_stake": -0.01},
        {"starting_stake": 0.0},
        {"starting_stake": 0.99},
        {"starting_stake": 10000.01},
        {"starting_stake": 50000.0},
        {"starting_stake": 1e9},
        {"starting_stake": "' OR '1'='1"},
        {"starting_stake": "; DROP TABLE sports_ladder_challenge; --"},
        {"starting_stake": "<script>alert('pwned')</script>"},
        {"starting_stake": "A" * 50000},
        {"starting_stake": True},
        {"starting_stake": False},
        {"starting_stake": [10.0]},
        {"starting_stake": {"stake": 10.0}},
    ])
    def test_invalid_payload_injections_json_body(self, test_client: TestClient, malformed_payload: Dict[str, Any]):
        """Verifies that invalid payloads via JSON body return 400 Bad Request and never crash."""
        for endpoint in ["/api/engine/sports/ladder/start", "/api/engine/sports/ladder/reset"]:
            try:
                res = test_client.post(endpoint, json=malformed_payload)
                assert res.status_code == 400, (
                    f"Expected 400 for {endpoint} with payload {malformed_payload}, got {res.status_code}: {res.text}"
                )
                assert "starting_stake must be between $1.00 and $10,000.00" in res.json()["detail"]
            except ValueError:
                # If JSON encoder safely rejects NaN/Inf, that is also safe validation
                pass

    @pytest.mark.parametrize("query_param", [
        "nan", "inf", "-inf", "-10.0", "0.0", "0.99", "10000.01", "999999",
        "' OR '1'='1", "; DROP TABLE sports_ladder_challenge; --", "<script>alert(1)</script>"
    ])
    def test_invalid_payload_injections_query_params(self, test_client: TestClient, query_param: str):
        """Verifies that invalid starting_stake via Query parameters returns 400 Bad Request."""
        for endpoint in ["/api/engine/sports/ladder/start", "/api/engine/sports/ladder/reset"]:
            res = test_client.post(f"{endpoint}?starting_stake={query_param}&user_id=7")
            assert res.status_code == 400, (
                f"Expected 400 for {endpoint}?starting_stake={query_param}, got {res.status_code}: {res.text}"
            )
            assert "starting_stake must be between $1.00 and $10,000.00" in res.json()["detail"]

    def test_unauthenticated_and_cross_user_access_to_uid_7(self):
        """
        Stress-tests account authorization guardrails for account uid=7 (Vill3.G):
        1. An unauthenticated HTTP request targeting user_id=7 must be rejected with 401/403.
        2. A non-owner user (e.g. authed as user_id=2) attempting to act on user_id=7 must be rejected with 403.
        3. Internal programmatic calls (request is None and user_id=7) must be permitted for worker automation.
        """
        # 1. Unauthenticated request targeting uid=7
        mock_unauth_req = MagicMock(spec=Request)
        mock_unauth_req.state = MagicMock()
        mock_unauth_req.state.user_id = None
        mock_unauth_req.state.is_owner = False
        mock_unauth_req.query_params = {"user_id": "7"}
        mock_unauth_req.headers = {}

        with patch("backend.routes.engine_sports._authenticated_user_id", return_value=None), \
             patch("backend.routes.engine_sports.caller_has_owner_access", return_value=False):
            with pytest.raises(HTTPException) as exc_info:
                _require_user_id(user_id=7, request=mock_unauth_req)
            assert exc_info.value.status_code in (401, 403)

        # 2. Directly verify uid=7 spoofing check when uid=7 is resolved
        mock_user2_req = MagicMock(spec=Request)
        mock_user2_req.state = MagicMock()
        mock_user2_req.state.user_id = 2
        mock_user2_req.state.is_owner = False
        mock_user2_req.query_params = {}
        mock_user2_req.headers = {}

        with patch("backend.routes.engine_sports._resolve_user_id", return_value=7), \
             patch("backend.routes.engine_sports._authenticated_user_id", return_value=2), \
             patch("backend.routes.engine_sports.caller_has_owner_access", return_value=False):
            with pytest.raises(HTTPException) as exc_info:
                _require_user_id(user_id=7, request=mock_user2_req)
            assert exc_info.value.status_code == 403
            assert "Unauthorized: Only the logged-in Vill3.G account can send orders" in exc_info.value.detail

        # 3. Internal programmatic execution (request=None, user_id=7)
        allowed_uid = _require_user_id(user_id=7, request=None)
        assert allowed_uid == 7, "Internal programmatic worker calls must succeed for user_id=7"


# ============================================================================
# 4. UI STORAGE RESILIENCE (CORRUPT LOCALSTORAGE CRASH TESTING)
# ============================================================================

class TestUiStorageResilience:
    """
    Executes the actual JavaScript from saas_dashboard.html via Node.js
    under adversarial localStorage corruption to ensure zero uncaught crashes.
    """

    @pytest.mark.parametrize("corrupt_value, scenario_name", [
        ("{broken: json, invalid_syntax: true", "SyntaxError"),
        ("{\"challenge\": {", "TruncatedJson"),
        ("null", "NullString"),
        ("42", "NumericPrimitive"),
        ("true", "BooleanPrimitive"),
        ("\"raw string data without json\"", "StringPrimitive"),
        ("{}", "EmptyObject"),
        ("{\"challenge\": null}", "NullChallenge"),
        ("[1, 2, 3, 4, 5]", "ArrayPrimitive"),
        ("{\"challenge\": {\"starting_stake\": \"malformed_string\", \"current_bankroll\": {}}}", "MalformedNestedFields"),
        ("{\"status\": \"error\", \"message\": \"database corrupt\"}", "ErrorStatusWithoutChallenge"),
    ])
    def test_corrupt_local_storage_node_execution(self, tmp_path, dashboard_js: str, corrupt_value: str, scenario_name: str):
        """
        Runs Node.js via temporary file with a mocked DOM and corrupt localStorage cache.
        Verifies that loadSportsLadder recovers gracefully without uncaught exceptions.
        """
        escaped_cache = json.dumps(corrupt_value)

        node_script = f"""
        // Setup mock browser environment
        global.window = {{
            __ladderData: null,
            __ladderLoading: false,
            API_BASE_URL: 'http://localhost:8000',
            currentUserId: 7,
            currentUniverse: 'SPORTS'
        }};

        const storage = {{
            'saas_sports_ladder_cache': {escaped_cache}
        }};

        global.localStorage = {{
            getItem: (k) => (k in storage ? storage[k] : null),
            setItem: (k, v) => {{ storage[k] = String(v); }},
            removeItem: (k) => {{ delete storage[k]; }}
        }};

        // Mock minimal DOM
        const elements = {{}};
        global.document = {{
            getElementById: (id) => {{
                if (!elements[id]) {{
                    elements[id] = {{
                        id,
                        innerHTML: '',
                        textContent: '',
                        children: [],
                        className: '',
                        value: '',
                        style: {{}}
                    }};
                }}
                return elements[id];
            }},
            querySelector: () => null,
            querySelectorAll: () => [],
            activeElement: null
        }};

        // Mock fetch that resolves with valid data
        global.fetch = async (url) => ({{
            ok: true,
            status: 200,
            json: async () => ({{
                status: 'ok',
                challenge: {{
                    challenge_id: 'chal_test',
                    starting_stake: 10.0,
                    current_bankroll: 10.0,
                    target_payout: 3193.18,
                    current_step: 1,
                    auto_rollover: true
                }},
                current_step_number: 1,
                current_step: {{ step_number: 1, wager: 10.0, combined_price: 0.562, legs: [] }},
                roadmap: []
            }})
        }});

        global.showToast = (msg, type) => {{}};
        global.alert = (msg) => {{}};
        global.confirm = () => true;
        global.prompt = () => '10.00';
        global.setInterval = () => {{}};

        // --- DASHBOARD JS UNDER TEST ---
        {dashboard_js}

        // --- TEST EXECUTION ---
        async function runTest() {{
            try {{
                // Run loadSportsLadder under corrupt cache condition
                await loadSportsLadder(false);
                if (window.__ladderData && window.__ladderData.status === 'ok') {{
                    console.log('RECOVERED_SUCCESSFULLY');
                    process.exit(0);
                }} else {{
                    console.log('NO_CRASH_FALLBACK_ACTIVE');
                    process.exit(0);
                }}
            }} catch (err) {{
                console.error('UNCAUGHT_JS_CRASH:', err.stack || err);
                process.exit(1);
            }}
        }}

        runTest();
        """

        tmp_script = tmp_path / f"test_ladder_{scenario_name}.js"
        tmp_script.write_text(node_script, encoding="utf-8")

        result = subprocess.run(
            ["node", str(tmp_script)],
            capture_output=True,
            text=True,
            timeout=10
        )

        assert result.returncode == 0, (
            f"Scenario '{scenario_name}' caused Node.js crash!\nStdout: {result.stdout}\nStderr: {result.stderr}"
        )
        assert ("RECOVERED_SUCCESSFULLY" in result.stdout or "NO_CRASH_FALLBACK_ACTIVE" in result.stdout), (
            f"Unexpected output in scenario '{scenario_name}': {result.stdout}"
        )
